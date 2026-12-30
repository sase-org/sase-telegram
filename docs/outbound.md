# Outbound

The outbound job (`sase_job_tg_outbound`) sends sase notifications to Telegram.
The legacy `sase_chop_tg_outbound` executable remains available as a compatibility alias.

## Machine Enable Flag

The job is a **no-op unless `~/.sase/telegram_is_enabled` exists**. When the flag file is absent, the script exits
immediately with status `0`, prints nothing, and skips all heavy imports, network calls, and locks. Enable a machine
with `touch ~/.sase/telegram_is_enabled`.

## CLI Usage

```bash
sase_job_tg_outbound              # Normal run
sase_job_tg_outbound --dry-run    # Print what would be sent and advance the high-water mark
sase_job_tg_outbound --context X  # Pass context string for logging
```

## Pipeline

1. **Lock acquisition** — `try_acquire_outbound_lock()` takes an exclusive lock on `~/.sase/telegram/outbound.lock`.
   If another outbound process is running, this one exits immediately.
2. **Load unsent** — `get_unsent_notifications()` performs a current-state notification read and returns the rows past
   the high-water cursor in `last_sent_ts`, filtered to `read == False`, `silent == False`, and `muted == False`, sorted
   oldest-first by activity cursor, then filtered through the shared `ace.notification_rules` resolver (only rows whose
   resolved `telegram` is true are kept). Dismissed notifications are **not** filtered out because TUI dismissal is a UI
   cleanup action, not a notification-read signal. See [Delivery Cursor](#delivery-cursor) and
   [Telegram suppression](#telegram-suppression) below.
3. **Stale cleanup** — `cleanup_stale()` removes pending actions older than 24 hours.
4. **Format and send** — Each notification is formatted by `format_notification()` into MarkdownV2 text with an inline
   keyboard, then sent via `telegram_client.py`. Rate limiting is checked before each send. See
   [Retries and Partial Delivery](#retries-and-partial-delivery) below.
5. **Save pending** — Every action registered in SASE's notification-gate adapter registry is saved to
   `pending_actions.json` with its Telegram `message_id` so inbound can resolve it and edit the keyboard later.
6. **Advance HWM** — `mark_sent()` updates the high-water cursor after each successfully delivered notification. Because
   the batch is processed oldest-first and the cursor is never advanced past an event that failed to send, a crash or a
   failed send mid-batch retries exactly the undelivered remainder.
7. **Release lock** — `release_outbound_lock()` releases the file lock.

## Retries and Partial Delivery

Text longer than Telegram's 4096-character limit is split into chunks, and only the last chunk carries the inline
keyboard. Each chunk is retried on its own: timeouts, network errors, and rate limits get up to 4 attempts, so a chunk
that keeps failing costs at most 4 sends and a delivered chunk is never resent. The plain-text fallback fires only when
Telegram rejects the MarkdownV2 entities; every other error stops the send unchanged.

When a chunk exhausts its retries after earlier chunks landed, outbound records the delivered-chunk count in
`~/.sase/telegram/partial_delivery.json`, keyed by the notification's id and activity cursor plus a digest of its
formatted text. The cursor does not advance, so the next run picks the same notification first and resumes at its first
undelivered chunk. If the notification's formatted text changed in between, it is sent again from the start. The record
is cleared after the next successful send.

## Degraded States

Outbound folds setup, credential and network failures into one persisted state in
`~/.sase/telegram/degraded_outbound.json` instead of logging a traceback per failed tick:

| State                    | Raised by                                                                  |
| ------------------------ | -------------------------------------------------------------------------- |
| `credential_unavailable` | `TelegramCredentialError`: the bot token or chat id cannot be resolved     |
| `group_invalid`          | `TelegramGroupConfigError`: `telegram.group` is present but broken         |
| `bot_mismatch`           | `TelegramBotMismatchError`: the token belongs to another machine's bot     |
| `network_degraded`       | `TimedOut` or `NetworkError`, including 5xx Bad Gateway (not `BadRequest`) |

- **Entering** a state logs one WARNING line without a traceback. Every state but `network_degraded` raises one SASE
  notification immediately from sender `telegram` with the stable dedup key `telegram-degraded:outbound:<state>`.
  `network_degraded` waits 120 seconds before raising that notice, so a sub-minute flap logs without paging. Moving
  to another state settles the old notice (when one was raised) and starts the new state's grace or raise.
- **While degraded**, each further failure only updates the state's count and `last_seen`; at most one summary line per
  15 minutes reports how many failures were suppressed. A `network_degraded` episode that outlasts the grace raises
  its notice on the first failure past 120 seconds.
- **Recovery** -- the next successful send -- logs one INFO line with the outage's duration and failure count. If a
  notice was raised, it adds a `recovered after …` note and dismisses it. A flap that recovered inside the grace
  settles nothing.
- `group_invalid` and `bot_mismatch` stop outbound and the receiver for the same reason, so the two share one
  notification with the dedup key `telegram-degraded:setup:<state>`. It appears in SASE only, never in Telegram.
- Outbound never delivers its own degraded notices, and it skips a receiver degraded notice once recovery has settled
  it. A missing chat id counts as `credential_unavailable` and exits `0` with `reason=credential_unavailable`; a
  tick that failed while degraded appends `degraded=<state>` to its summary line.
- Unexpected errors (for example `Forbidden` or a non-parse `BadRequest`) still log their traceback. Retry attempts
  inside the client log at DEBUG, so an outage costs one line on entry, not three retry warnings per tick.

## Shared Group

With `telegram.group` in SASE's config, every machine sends its notifications to the same
[group](group.md), each through its own bot. The bot's name and picture show which machine a message is from, so the text
doesn't repeat it.

- Before it sends, the job checks once per token that the token belongs to this machine's bot. Another bot's token stops
  it with `bot_mismatch`.
- The default rate limit is 18 messages per 60 seconds, because Telegram allows a bot 20 a minute in a group.
- A button works only for the machine that sent it, because Telegram reports the tap to that bot alone.

`sase telegram doctor` shows when this job last sent something, along with the state of the bot.

## Delivery Cursor

`~/.sase/telegram/last_sent_ts` holds a versioned JSON cursor written atomically through a tempfile and `os.replace`:

```json
{"version":2,"activity_at":"2026-08-01T13:05:00Z","id":"7f3c…"}
```

The cursor is an **activity** cursor, not a creation-time cursor. A notification's activity time is `resurfaced_at` when
a snooze has expired and `timestamp` otherwise, and the `id` component is the tie-breaker that keeps two rows sharing an
activity instant from hiding one another. This is the same `(activity_at, id)` contract the SASE store, CLI, and mobile
gateway use.

Consequences for delivery:

- A notification that was snoozed before it was ever delivered stays muted and undelivered until its deadline, then is
  delivered exactly once when its resurfaced generation crosses the cursor.
- A notification that was already delivered and is later snoozed becomes eligible **again** exactly once, when its
  resurface generation appears. Its original `timestamp` is unchanged, so only the activity cursor makes this possible.
- Explicitly unmuted and dismissed snoozes never create a resurface generation, so they never produce a second delivery.
- On first run, outbound initializes the cursor to "now" and sends nothing, preserving first-run backlog suppression.
- A legacy file containing a bare epoch timestamp is read with a maximal ID component — preserving the old strict
  timestamp comparison so nothing is re-delivered — and is migrated to the versioned form atomically on that read.

The outbound read prefers the host store's current-state API, which atomically expires due snoozes before projecting, so
an offline-then-online job catches up on the next run rather than losing the reminder. Older `sase` installs fall back
to the equivalent expiring snapshot read.

## Telegram suppression

Shared `ace.notification_rules` may set `telegram: false` to suppress Telegram delivery for matching rows, or
`telegram: true` to allow it (omission leaves the field to later rules; the default is permitted). Telegram is
resolved independently of the TUI `toast` and `sound` fields with the same priority, glob matching, tab
classification, and config layering, so a rule setting only Telegram is effective and an earlier TUI-only rule never
blocks a later Telegram rule.

Suppression is evaluated at each outbound poll, before rate limiting, formatting, PDF conversion, network sends, and
pending-action creation — suppressed rows never reach those operations. It applies to quiet decision receipts too,
after their existing silent-row eligibility exception. It does not mutate the notification or advance the delivery
cursor: a later eligible row still advances the cursor normally, and removing a rule may make older unread rows ahead
of the cursor eligible again. There is no suppression ledger or backfill. An evaluation error never falls back to
sending the batch; the failure surfaces and the cursor is retained for retry.

Direct inbound command responses and cleanup of already-sent keyboards are outside this filtering. Stored
notifications, unread counts, gate requests, TUI access, and existing messages are unchanged.

Example (machine overlay):

```yaml
ace:
  notification_rules:
    - name: quiet-task-beads-telegram
      description: Keep Beads notifications in SASE without sending them to Telegram.
      match:
        tab: beads
      telegram: false
```

## Notification Formatting

### Message Structure

Each notification is formatted as a Telegram message with:
- A header line (notification type, agent name, workspace number)
- Content body (plan properties and Markdown, HITL notes, question options, etc.)
- An inline keyboard with action buttons

### Content Handling

| Content Size | Behavior |
|---|---|
| < 500 chars | Inline in the message body |
| 500–3500 chars | Wrapped in an expandable blockquote (Telegram Bot API 7.4+) |
| > 3500 chars | Truncated in the message; the complete attachment remains available as a document |

Plan approvals split the attached file once with SASE's safe frontmatter parser. Every parseable top-level field is
shown in a **Properties** card before the rich Markdown body: identity/lifecycle fields use a predictable semantic
order, and unfamiliar fields follow alphabetically. Lists and mappings render as indented multiline values, while
empty values and containers remain explicit. Short cards stay open; metadata-heavy cards use an expandable blockquote.
Epic approval headings also show the top-level phase-sequence length at a glance, such as
`Epic Review · 3 phases` or `Epic Review · 1 phase`. The suffix is best-effort and is omitted when the plan cannot be
read or parsed, `phases` is absent, or its value is not a sequence; tale review headings remain unchanged.
Successfully validated, nonempty epics add a separate line such as
`Phase sizes: 2 small · 1 medium · 1 large`. Buckets always appear in `small`, `medium`, `large` order and zero buckets
are omitted. This compact line complements the complete nested `phases[].size` values in Properties; legacy missing
sizes normalize to `small` in launch-consumption mode. Validation errors, unavailable validator capabilities, and
preview-time validator failures quietly omit the line without changing the raw phase count, attachment, or controls.

The header, review note, Properties card, and body share Telegram's 4096-character budget. Property labels are retained
when space is tight; only large displayed values and then the body preview are truncated, each with a pointer to the
attached plan. Missing, unreadable, invalid-UTF-8, malformed, or non-mapping frontmatter falls back to the established
body-only preview without blocking the approval keyboard. An existing plan file remains attached even if its preview
cannot be parsed.

### Notification Types

Gate capabilities come from SASE's notification-gate adapter registry. Telegram keeps specialized bodies for plans,
launch approvals, HITL, and user questions; registry actions without a specialized body use the shared envelope-driven
gate formatter. Registering a new branch-actionable kind therefore gives it pending tracking, buttons, attachments,
and callback handling without another Telegram action allowlist.

| Type | Body Content | Buttons |
|---|---|---|
| Plan Approval | Static Decisions sheet + ordered Properties card (decision bookkeeping hidden) + plan body + optional `opus@xhigh` model label and agent name | Decision rows + `✅ Tale · defaults` / `✅ Tale · N changes` (`✅ Epic · …` for epics) + `↺ Reset` + `↻ Refresh review` on stale + Reject + Feedback (reply to review) |
| HITL Request | Request notes | Accept, Reject, Feedback |
| User Question | Question text + options | One button per option, 💬 Custom, and 📋 copy buttons for declared values up to 256 characters |
| Generic Gate (including Task Triage and Custom Gate) | Notes + long declared snippets + inline Markdown preview | One button per declared branch, plus a "with feedback" button for a branch whose selection declares `feedback: optional`, then copy buttons for declared snippets |
| Workflow Complete | `✅ opus@high Complete` or `❌ opus@high Failed` title, summary, optional PR URL, prompt snippet + attachments | Fork (copy-text) |
| Agent Launched | `🚀 opus@high Launched` title, workspace number, prompt snippet | Fork, Wait, Kill, Retry |
| Agent Killed | Termination confirmation | Redo |
| Error Digest | Error summary | — |
| Image Generated | Model name | Sends image inline |

Titles name the model and effort the agent's run recorded, without the provider. The effort is left out when none was
recorded or when the model's name already ends with it (`gemini-4-neon-xhigh`). With no recorded model, finished and
launched titles say `Agent` and review titles say only `Plan Review` or `Epic Review`. A launch title waits up to eight
seconds, shared by all agents of one launch, for the run to record its model. If a model pool or a usage-paced size is
still undecided by then, the title says `Agent` rather than guess.

Plan reviews approve as displayed: the primary button takes exactly the values shown (`✅ Tale · defaults` or `✅ Tale · N changes`, `✅ Epic · …` for epics). Editing a decision never submits; `↺ Reset` restores effective defaults. A tap on a stale card answers `This plan changed since this card was shown.` with `↻ Refresh review`, which reloads prose and the sheet, keeps still-valid drafts, and requires another tap to approve.

When a decision plan settles here or on another surface, the review message is edited once into its answered receipt (verdict, decider/surface/time, numbered accepted values with `● (★ default)`, memory selectors, and the full core summary) with the keyboard removed in the same request. An accepted plan whose coder could not start reads `Approved with these choices · coder could not start · retry`.

Quiet auto receipts: plan-decision `%auto` notifications tagged `plan_decisions_receipt` are delivered with `disable_notification=True`; other silent rows stay suppressed, and muted/read filtering is preserved.

Plan PDFs prepend a Decisions table before Properties/body with decision callouts as labelled blockquotes; every branch is retained.

In a shared group, the Fork, Wait and Retry prompts of a non-default machine
[start with its tag](inbound.md#copied-prompts-in-a-shared-group).

#### Copying from a gate

A custom gate can declare exact values in `presentation.copy`. Each one of up to 256 characters, Telegram's limit for a
copy button, becomes a `📋` button below the decisions. The buttons are part of the gate's keyboard, so they stay when a
tap redraws it, and copying never answers the gate. An open plan choice hides them until it closes.

Longer values are printed as code blocks under **Copyable**, whole or not at all. Values that do not fit in the message
are counted in a line such as `2 snippets are only in the TUI`. Notes keep their place first, and the preview shrinks to
make room. An installed sase that does not support declared snippets shows no copy buttons.

Backtick text in the notes of any gate, inline or in a closed ` ``` ` fence, is sent as code, so a tap copies it. It is
sent exactly as written: Patch and project names are shortened only outside code. An unmatched backtick stays a plain
character. Other notifications still show backticks as text.

### Attachments

- **Plan attachments**: Plan files are attached whenever present, including when preview parsing fails; Markdown files
  are rendered to PDF through SASE's shared Markdown renderer when possible
- **Diff sections**: Diffs from chat files and commit messages are embedded into the response PDF
- **Research files**: Detected research files in diffs are mentioned in the notification
- **Digest files**: Error digest files are sent as document attachments
- **Media and PDFs**: Static images are sent inline as photos, GIFs as animations, videos as videos, MP3/M4A files
  as audio (via `sendAudio`, so episodes land in Telegram's music player), and existing PDFs
  as documents without conversion. If Telegram rejects a GIF, video, or audio file as inline media, outbound retries
  that file as a document.
- **Audio metadata and size guard**: MP3/M4A attachments carry ID3 title (TIT2), performer (TPE1), and duration
  metadata read with `mutagen`; any read failure falls back to no metadata. Files over the 50 MB bot limit skip the
  upload and get a short text note with the size and path instead. Workflow completions send one motion-media representation for files with the same normalized directory and
  filename stem, preferring GIF, MP4, M4V, MOV, then WEBM. Other artifacts remain separate, and every discovered file
  remains available in the underlying SASE notification and artifact inventory.
