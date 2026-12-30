# Inbound

The inbound job (`sase_job_tg_inbound`) polls Telegram for user responses and dispatches them back to sase.
The legacy `sase_chop_tg_inbound` executable remains available as a compatibility alias.

## Machine Enable Flag

The job is a **no-op unless `~/.sase/telegram_is_enabled` exists**. When the flag file is absent, the script exits
immediately with status `0`, prints nothing, and skips all heavy imports and network calls. Enable a machine with
`touch ~/.sase/telegram_is_enabled`.

## CLI Usage

```bash
sase_job_tg_inbound              # Local cleanup, then ensure the long-poll receiver is running
sase_job_tg_inbound --once       # Process pending updates once (no long-polling) and exit
sase_job_tg_inbound --receiver   # Run the persistent long-poll receiver loop (internal use)
sase_job_tg_inbound --context X  # Pass context string for logging
```

The long-poll receiver itself registers the bot command menu and runs
inbound housekeeping (completion delivery, `/usage` refresh finishing,
media-group flushing, stale/handled button cleanup) under a shared lock.
Under the service host the AXE `tg_inbound` tick is therefore optional. It
remains supported for the legacy durable-proc receiver, where it also
re-arms the receiver every tick.

## Long-Poll Receiver

Telegram updates are fetched by one persistent, supervised long-poll receiver per
configured bot, not by the five-second job tick itself. The receiver itself
registers the bot command menu and runs inbound housekeeping (completion
delivery, `/usage` refresh finishing, media-group flushing, stale/handled
button cleanup) under a shared lock on every iteration, so under the service
host the AXE `tg_inbound` tick is optional. Each tick calls
`ensure_receiver_running`, an idempotent, non-blocking durable-proc submission
(`sase.procs.submit_proc_request` with a fingerprint/concurrency key derived from the
configured chat id): a receiver already active for that bot replays the same proc row,
so re-arming on every tick never spawns a second `getUpdates` consumer. Because SASE's
proc supervisor does not auto-relaunch a crashed supervised proc, this per-tick re-arm
is also how a killed or crashed receiver comes back — within one tick interval, not
after a manual restart — for the legacy durable-proc receiver.

While follow-up work is pending the receiver shortens its `getUpdates`
long-poll timeout from 30 s to 5 s so completions, refreshes, and albums land
promptly; only records modified within the last 10 minutes select the fast
cadence, so a stuck record cannot pin fast polling forever.

The receiver self-terminates (rather than waiting for an external stop signal) once it
notices Telegram has been disabled (`~/.sase/telegram_is_enabled` removed) or its
credentials stop resolving; the next enabled, credentialed tick then re-arms a fresh
one. It is a detached supervised proc like any other (e.g. a submitted gate answer), so
it is not tied to the lifetime of the job tick or the AXE routine that launched it,
and it survives `sase axe stop` and TUI updates. The real stop procedure is to disable
Telegram (or remove its credentials): the job tick re-arms a killed receiver, so
`sase proc kill` alone only restarts it. Until `sase-11w` lands, a package upgrade
requires manually retiring the running receiver so one running current code starts.

Before its first poll the receiver resolves the configured chat id. When the chat id
is missing the receiver logs an error, upserts one deduped `telegram` notification
(`telegram-receiver-chat-id-missing`), and exits `78` (EX_CONFIG) without polling, so
Telegram keeps unfetched updates for redelivery after the fix and the service host
applies its `restart: on-failure` backoff instead of showing a healthy receiver. When
the bot token cannot be resolved (for example `gpg-agent` is not yet usable after
login), the receiver exits `75` (EX_TEMPFAIL) without polling, so
the service host retries with capped backoff until the credential resolves instead of
ending the episode as a clean exit. In a shared group (`telegram.group`), the receiver
also asks `getMe` whose token it has before it polls. It exits `78` without polling when
the section is broken or the token belongs to another machine's bot, and it keeps
retrying when Telegram doesn't answer. A machine that the group lists takes its chat and
bot from there and needs no `env:`. For a private chat, set both
`SASE_TELEGRAM_BOT_USERNAME` and `SASE_TELEGRAM_BOT_CHAT_ID` under
`service.procs.telegram_receiver.env`, because the receiver does not inherit AXE routine
`env:` under the service host.

The process is long-lived but generation-aware, so an in-place SASE, `sase-telegram`, or
`sase_core_rs` update does not leave a mixed old/new interpreter consuming Telegram
updates. At start it fingerprints the canonical `sase_job_tg_inbound` executable plus
the resolved installed code roots for `sase`, `sase_telegram`, and `sase_core_rs`
(relative path, size, and nanosecond mtime of regular runtime files;
`__pycache__` / `.pyc` / other interpreter cache churn is ignored). It rechecks that
generation before every long poll and again immediately after `getUpdates` returns,
before dispatching. If the generation changed, or a scan fails because the tree is
mid-update, the receiver stops polling, waits up to 30 seconds for two consecutive observations to agree,
and then `exec`s the canonical `sase_job_tg_inbound --receiver` argv in the same
environment. If the tree does not settle, it logs one actionable line and exits `75` so
supervision launches a clean interpreter with current import paths. It does not dispatch
or advance offsets across refresh. Re-exec keeps the existing supervised process slot and concurrency
ownership under both the legacy durable-proc supervisor and the service-host
`restart: on-failure` proc, so a second `getUpdates` consumer is never started. An
update fetched across that boundary is not offset-advanced; the fresh runtime fetches
it again. If re-exec fails, the receiver logs a one-line diagnostic and exits nonzero
so the five-second `tg_inbound` tick (legacy) or `restart: on-failure` (service host)
can replace it. A disabled Telegram exits `0` and does not loop: the service host
parks the proc as given up, so after `~/.sase/telegram_is_enabled` comes back, revive
it with `sase service proc start telegram_receiver` (or restart the host). A missing
bot token exits `75` and retries with backoff instead.

Credential and network outages collapse into one persisted degraded state in
`~/.sase/telegram/degraded_receiver.json`, which survives the restarts above. An
unresolvable bot token enters `credential_unavailable`, a broken `telegram.group` enters
`group_invalid`, and another bot's token enters `bot_mismatch`; a poll that fails with
`TimedOut` or `NetworkError` (including 5xx Bad Gateway, but never `BadRequest`) after
the client's own retries enters `network_degraded`. Entering a state logs one WARNING
line without a traceback. Every state but `network_degraded` raises one SASE notification
immediately; `network_degraded` raises that notice only after the outage has lasted
120 seconds, so a sub-minute flap logs without paging. Notices use sender `telegram`
with the dedup key `telegram-degraded:receiver:<state>`; `group_invalid` and
`bot_mismatch` share theirs with outbound (see [outbound](outbound.md#degraded-states)). Further failures are counted
and summarized at most once per 15 minutes. Recovery logs one INFO line and settles
the notice when one was raised (a `recovered after …` note, then dismissed): a
token that resolves and passes the check clears every state but `network_degraded`, and
a successful poll clears any state. A transient
housekeeping failure logs one line without becoming a state; unexpected poll or
housekeeping errors keep their tracebacks. Outbound delivers an open receiver notice
to Telegram like any other notification and skips it once it is settled.

Adopting the receiver on an existing installation needs no manual config edit: the first
tick after upgrading calls `ensure_receiver_running` exactly like every later one.
`--once` still runs the old poll-once-and-exit path directly (no receiver involved), for
diagnostics and tests. In-flight state predates this change in shape only, not
semantics: the on-disk offset (`update_offset.txt`), pending actions, and awaiting-
feedback records are read and written the same way by `--once` and by the receiver, so
switching between them (or running `--once` manually while a receiver is active) never
duplicates or loses that state.

## Update Processing

Both `--once` and the receiver fetch updates from Telegram starting from the stored
offset in `update_offset.txt` and dispatch each update by type, in order. The offset is
saved after each update finishes — successfully, or with a caught and logged handler
error — rather than once for the whole batch, so a killed receiver never silently loses
an update it had not yet reached; redelivery on restart resumes at exactly that update.
A single update whose handler raises is logged and skipped (the offset still advances
past it), so one bad update cannot wedge every later one behind it.

Updates from anyone else are logged and dropped without an answer. In a private chat, the chat and the person who
taps a button must both match the configured chat id.

### Shared Group

With `telegram.group` in SASE's config, every machine's bot sees every message in the group. Only messages and taps
from `owner_id` count. Each machine runs the same rules on a message before any handler sees it, and one acts:

| Message | Who acts |
| ------- | -------- |
| A reply to a bot's message | That bot's machine |
| Starts with `@<machine>` or the bot's username, or is a command such as `/list@<bot>` | That machine, without the tag |
| `@all /capacity`, `@all /list` or `@all /usage` | Every machine |
| Starts with an unknown name, or `@all` with anything else | The default machine says so and runs nothing |
| Anything else | The default machine |

The other machines stay silent, also when something fails. The rules are in `group.py`; `group_messages.py` collects
the facts they need. [Several machines in one group](group.md) explains the setup. A few details:

- **👀** The machine that acts reacts to the message before it starts work. It tries once, on a thread of its own, so
  a slow or failing reaction never holds up the message. Messages that run nothing get an answer and no reaction.
- **Replies** keep their whole text, so feedback that starts with a machine's name stays feedback. If the reply
  answers no prompt, a tag that names the machine itself is removed. A reply that Telegram shows without its original
  belongs to another bot.
- **Commands** that reach a machine by a reply or a tag but name another bot, such as `/list@<other bot>`, are not
  run. The machine says so.
- **A tag alone** gets a one-line example. A photo with only a tag as its caption is still a launch.
- **The old private chat** with each bot keeps its buttons working. A message there gets one line that points to the
  group and runs nothing.

#### Late Messages

Telegram holds messages for up to 24 hours. In a group, a machine that gets a message more than 15 minutes after it was
sent asks before it starts or stops something. It replies with the message's age and `[Launch now] [Discard]` when the
message would launch an agent, or run `/kill`, `/update` or a configured command. Everything else runs right away:
answers to prompts, the other built-in commands, and messages that run nothing anyway.

- What it takes to run the message is kept in `pending_actions.json` under `late-<message id>`: the text without the tag,
  and the file IDs of photos. Photos are downloaded only when they launch.
- The first tap wins. It removes the record before anything runs, so a second tap, or a message that Telegram delivers
  twice, can't launch twice. An unanswered question expires after 24 hours.
- **Launch now** adds the 👀 to the original message.
- An album counts as late by the time it was sent, and gets one question.

#### Machines That Are Offline

When a message is tagged for another machine, the default machine runs `tailscale status --json`. If that machine is
offline, it replies "Mac is asleep. It will get this when it wakes, unless that takes more than 24 hours." It compares the
machine's `host` with the first part of `DNSName`. It says nothing when Tailscale is missing, fails, takes longer than
three seconds, doesn't know the machine, or is offline itself. Replies to a bot's message are not checked.

### Callback Queries (Button Presses)

When a user presses an inline keyboard button, Telegram sends a callback query with encoded data. The callback data
format is:

```
{action_type}:{notif_id_prefix}:{choice}
```

- **action_type**: `gate`, `question`, `kill`, `retry`, `bead`, `list`, `show`, `usage`, `capacity`, `late`
- **notif_id_prefix**: First N characters of the notification ID (enough to match uniquely)
- **choice**: For gates, a compact branch/group token derived from the normalized envelope; for questions and agent
  controls, the selected option or command token.

The 64-byte total limit (Telegram API constraint) is enforced at encoding time.

#### Direct Actions

For most choices, the callback is matched against `pending_actions.json`, the response is written to the
notification's response file, and the pending action is removed. The inline keyboard is also edited to show the
selected action. Non-question gates resolve their action and kind through SASE's notification-gate adapter registry;
only adapters marked branch-actionable enter the shared gate executor. A newly registered actionable kind therefore
uses the same callback path without a Telegram-specific action table.

Gate callbacks answer Telegram's callback query before durable submission starts, so the
button tap receives a local "submitting" acknowledgement even when the shared executor
must run a blocked command, archive output, or launch a successor in a supervised proc.
Success and failure are then delivered through the normal completion record or chat
message, and keyboard cleanup still runs after the accepted or terminal state.

Plan decision reviews submit only selected schemas with the displayed
`review_revision`; reject sends an empty input object. A stale card answers
with `↻ Refresh review`, which reloads current prose and controls, retains
still-valid drafts, and requires a second tap to approve. Settled cards edit
once into truthful receipts (true verdict, decider/surface/time, yes/no and
`★`/`●` values, full core summary) with the keyboard removed in the same
request; already-identical edits count as success and retries repeat the
receipt edit.

#### Two-Step Actions

A gate branch whose selected options declare `feedback: required` always routes through the two-step flow below. A
branch whose selection declares `feedback: optional` renders an extra `f<branch>` button next to its primary control, so
the one-tap path stays available and the same two-step flow is entered only when the user asks to attach feedback.

For `feedback` and `custom` choices, the flow is:

1. The callback is saved to `awaiting_feedback.json` with the pending action context
2. The entry is keyed by the originating Telegram `message_id`, so multiple feedback flows can be active at once
3. Plan reviews answer `Reply to the review message with feedback`. Generic gates answer `Send the required feedback as a text message`.
   Both remove the original inline keyboard. When 💬 Custom prompts you to type a reply, the question keeps only its
   📋 copy buttons until you answer.
4. The next reply to that Telegram message completes the action (feedback carries the current decision vector as provisional values with its displayed `review_revision`, and can itself become stale); if only one feedback flow exists, a plain text
   message can complete it as a compatibility fallback (never in a shared group, where only a reply answers a prompt):
   - The feedback/custom text is written to the response file
   - Every `awaiting_feedback.json` entry of this action is cleared
   - The pending action is removed

##### In a Shared Group

With `telegram.group`, a typed answer has to be a reply, because unreplied text is an ordinary message for some machine:

- After a `feedback` or `custom` tap, the bot sends `✍️ Reply to this message with your feedback.` (or `answer`) under
  the card, which opens Telegram's reply box. A reply to that message or to the card completes the action, and both
  stop waiting. If the message can't be sent, the card keeps its buttons.
- Gate input prompts keep their Skip and Cancel buttons, because one message can't have both buttons and a reply box.
  They end with `✍️ Reply to this message.` unless only their buttons can answer.
- A reply to one of these prompts after it was answered or cancelled gets `This action has already been handled` and
  launches nothing.
- A tap on an old card in the private chat works too. Its reply box and input prompts appear in the group.

### Text Messages

Text messages are dispatched in priority order:

1. **Two-step completion** — If `awaiting_feedback.json` has an active flow, the text completes it (see above). When several prompts await replies, unreplied text asks the user to reply to the appropriate message and never launches an agent; single-waiter plain-text compatibility, reply-ID isolation, explicit slash commands, and stale-flow cleanup are preserved
2. **Slash commands** — Messages starting with `/` are agent management commands (registered with `set_my_commands` so they appear in the chat input UI):
   - `/list` — Lists running agents with model and effort (`opus@high`), status, context, activity, prompt snippet, and overview buttons
   - `/list all` — Includes recently finished and failed agents
   - `/list <name>` — Shows a detail view for one agent with Fork/Wait/Kill/Retry buttons
   - `/list <project>` — Filters the overview to one project (agent names win when a name and project match)
   - `/show` — Shows a mobile-friendly index of known clans, sessions, and tribes
   - `/show <ref>` — Shows a rich detail view for an agent, clan, session, or tribe
   - `/show @<tribe>` — Forces tribe interpretation when a name is shared with another entity
   - `/kill` — Shows an inline keyboard of running agents with rich descriptions
   - `/kill <name>` — Terminates the named agent (sends a 🔄 Redo button on success)
   - `/fork` — Shows fork copy buttons for named running agents
   - `/changes [project]` — Shows copy buttons for active Patch workflow tags, optionally filtered by exact project name
   - `/macros` — Builds the macros catalog PDF and reports its path (`/xprompts` stays an unlisted alias)
   - `/bead [<id>]` — Shows active beads as picker buttons, or renders `sase bead show <id>` output in chat
   - `/usage [provider]` — Shows every usage window for configured providers with capacity bars and resets
   - `/capacity` — Shows free runner units, current claims and the queue
   - `/update` — Starts the detached SASE update worker and replies with its log path
3. **Configured slash commands** — A command in `telegram.commands` runs its executable and returns Markdown as a message or PDF
4. **Other slash commands** — Unknown commands (e.g. `/start`) are silently ignored
5. **Agent launch** — Everything else launches a new sase agent with the message as the prompt

If `SASE_TELEGRAM_LAUNCH_AGENTS_DISABLED` is present in the environment, step 5 is skipped. Two-step completions and
slash commands still run normally, but free-form text that would launch an agent is logged and ignored without sending a
Telegram acknowledgement. The check is presence-based, so an empty value still disables launches.

### Photos, Albums, and Image Documents

Single photos or image documents sent to the bot are:
1. Downloaded to `~/.sase/telegram/images/` with a timestamped filename
2. Used to build an agent prompt that references the downloaded image path
3. A new sase agent is launched with the visual context

Telegram albums are delivered as multiple updates with the same `media_group_id`. The inbound script stages those
updates in `~/.sase/telegram/media_groups.json`, waits for a small quiet window so split deliveries can join the same
album, then downloads every image and launches one agent prompt with a numbered list of all local image paths. If a
download fails, the bot sends one error message, removes the staged album, and does not launch an agent.

In a shared group every machine stages the album, because the caption sits on only one of its photos. When the album is
complete each machine applies the rules to it. One downloads it and the others drop it. An album or photo that arrives
[late](#late-messages) is downloaded after you tap **Launch now**.

When `SASE_TELEGRAM_LAUNCH_AGENTS_DISABLED` is present, photos, image documents, and albums are ignored before staging
or file download, so disabled hosts do not call Telegram's file API or create local image files for launch prompts.

## Agent Launching

When a text message or photo triggers an agent launch:

- **Macro expansion**: References like `#mentor` or `#gh(...)` in the message are expanded
- **Project tags**: Telegram launch prompts target a project with `+<project>` (for example `+sase`), resolved
  case-insensitively just like every other SASE surface. The `#gh:`/`#git:` spellings keep working unchanged
- **VCS shorthand**: Telegram launch prompts can use `#gh@<patch>` for Patch refs; it is normalized to `#gh:<patch>`
  before launch
- **Multi-model directives**: `%{%m:opus | %m:sonnet}` launches the prompt across multiple models
- **Auto-naming**: Agents launched from Telegram are automatically assigned names
- **Code reconstruction**: Telegram strips backtick formatting from messages; `reconstruct_code_markers()` re-inserts
  them using Telegram's entity metadata
- **Project context**: If the launch prompt names a project (`+sase` or `#gh:sase`), the bot remembers that
  chat-scoped project in `~/.sase/telegram/project_context.json` for later `/bead` commands
- **Launch confirmation**: A message is sent back with Fork and Wait copy-text buttons, plus Kill and Retry controls

### Copied Prompts in a Shared Group

An untagged message runs on the group's default machine. So on every other machine, each prompt the bot offers to copy
starts with `@<machine> `: Fork, Wait, Retry and Redo, `/fork`, the Fork buttons in `/show`, and the `/changes` tags.
The tag counts toward the 256 characters a copy button can hold. A longer Retry or Redo prompt is sent as a message, also
with the tag. Copy buttons for values, such as question and gate snippets, stay as they are.

## Patch Tags

`/changes` lists active Patches, excluding Submitted, Archived, and Reverted entries. `/changes <project>` filters by
exact project name. Each listed Patch gets a copy-text button containing only the workflow tag, for example
`#hg:foobar`, or `@apollo #hg:foobar` from a [non-default machine](#copied-prompts-in-a-shared-group).

If workflow detection fails for some entries, the command still shows the entries it can resolve and includes a skipped
count. Large result sets are split across multiple Telegram messages without dropping entries.

## Beads

`/bead` enumerates enabled SASE projects with `sase project list --state=enabled --json`, runs
`sase bead list --status=open --status=in_progress --format=json` in each returned project workspace, parses the active
results, and shows up to 80 picker buttons. Project discovery failures, including a missing `sase` executable, nonzero
`sase project list` exit, malformed JSON, or a non-list JSON payload, are reported in chat and do not fall back to an
unscoped `sase bead` subprocess in the bot's current working directory. If project discovery succeeds but returns no
projects, the command keeps the legacy single-context fallback.

The explicit active filters disable the CLI's interactive closed-bead fallback: a project with only closed beads
contributes no buttons, and Telegram reports `No active beads.` when no project has active work. `/bead <id>` runs
`sase bead show <id>`, converts the plain-text output to Markdown, then escapes it for Telegram MarkdownV2.

If `SASE_TELEGRAM_BEAD_PROJECT` is set, bead commands are narrowed to that project workspace. Without the override,
picker callbacks carry the source project when possible, and manual detail lookup first tries the remembered Telegram
chat context. If that context does not resolve the bead, lookup searches the enabled projects returned by
`sase project list`; discovery failures stop the broad lookup instead of falling back to the bot process directory.

## Update

`/update` calls the shared SASE chat-install launcher. The inbound handler does not stop axe or run the update inline;
it only starts a detached worker, then posts an acknowledgement that distinguishes an already-running worker from a
launched worker with a log path. The worker runs the built-in `sase update --json` engine, using SASE's normal
managed-vs-dev update routing, then ensures axe is running afterward. When the detached worker writes its final
completion record, the next inbound run sends a second message with the worker's update summary when present, falling
back to the failure exit code, and includes the same worker log path. Pending completion deliveries live under
`~/.sase/telegram/update_completions/` and are retried until Telegram accepts the message.

## Usage windows

`/usage [provider]` renders one HTML message with every usage window SASE tracks for the configured LLM providers:
capacity-left bars, attention dots, reset times, and a health headline naming the tightest window. An optional provider
filter matches the provider key or display name case-insensitively; unknown filters suggest the configured provider
keys. The message carries a 🔄 Refresh button.

Tapping Refresh calls the `sase.integrations.usage_windows` facade, which submits an explicit chat-origin refresh and
returns immediately. The handler edits the message to a `⏳ Refreshing …` state with a busy keyboard, then persists a
pending record under `~/.sase/telegram/usage_refreshes/{chat_id}_{message_id}.json`. The long-poll receiver and the 5-second job tick deliver
completions via `_finish_ready_usage_refreshes()`: while refresh operations are still live and the deadline has not
passed the record waits for a later tick, otherwise the original message is edited in place with a `✅ Refreshed` or
timeout status line. Records are deleted only after a successful edit; failed edits retry on later ticks, and malformed
or more than 10-minutes-past-deadline records are deleted with a log warning. The refresh timeout is
`USAGE_WINDOWS_REFRESH_TIMEOUT_SECONDS` (`USAGE_REFRESH_BATCH_DEADLINE_SECONDS + 30`).

Command registration is cached in `~/.sase/telegram/commands_registered_ts`; the cache includes a command-list
fingerprint so deploys with command changes re-register immediately instead of waiting for the hourly refresh. In a
shared group (`telegram.group`), only the default machine registers commands; the others clear their own menu once.

## Capacity

Send `/capacity` to check this machine in a private chat or the default machine in a shared group. Put the tag
first to check a specific machine (`@apollo /capacity`) or compare them all (`@all /capacity`). Each bot answers
for its own machine when it receives the message.

Filled cells show runner units **in use**. The bars in `/usage` show provider allowance **remaining**. A default
agent uses one unit. Heavier agents use more, and several agents can share one claim. The card counts the claim
once and shows how many riders share it. Agents with zero weight use no units.

Expand the queue to see why each agent is waiting. A budget can be lower than the machine limit. For example,
if 6 of 8 units are in use, an agent with a budget of 6 still has to wait for a unit to free up. Long lists
show how many rows were omitted. Use `/list` to manage agents.

Each request forces a fresh scan, just like `sase agent load -r`. The time at the bottom tells you when the
machine checked its load. Tap **🔄 Refresh** to rescan that machine and update the card in place. If the scan
fails, the old card stays visible. If Telegram refuses the edit, the bot sends the new card in the same chat.

## Agent Kinship Views

`/show <ref>` resolves references in a deterministic order: an `@name` is always a tribe; otherwise an exact agent
name wins, followed by a clan, a session, and finally a case-insensitive bare tribe name. Agent members such as
`review.worker` and session members such as `migrate--planner` are ordinary exact agent names. If a non-tribe target
shares its name with a tribe, the response includes a `/show @name` hint. Unknown references offer up to six matching
agent, clan, session, or tribe buttons.

Agent views reuse `/list <name>` details and add Clan, Tribe, Session, Parent, and Children rows when available. Clan
views show generation progress, an effective tribe and summary, status rollups, and member drill-downs. Session views
show the sequential launch chain, current phase activity, and the active prompt. Tribe views group effective members by
clan, session, and standalone agent. Bare `/show` provides an index over every group represented by live or recent
entries.

Every open or refresh button stores the full reference in `pending_actions.json` and puts only a short generated key in
Telegram callback data, keeping arbitrary-length names below Telegram's 64-byte callback limit. Selections expire with
the normal 24-hour pending-action cleanup. Refresh edits a one-message view in place; views that need multiple chunks
are sent as fresh messages. Text is HTML-escaped, long views use the same chunking as `/list`, and oversized button sets
are capped with an explicit truncation note.

## Custom Slash Commands

Custom commands are read once at the start of each inbound poll from SASE's merged configuration, with project-local
configuration disabled so behavior does not depend on the job's working directory. For example:

```yaml
telegram:
  commands:
    tasks:
      description: "📋 Obsidian tasks dashboard as a PDF"
      run: tg_cmd_tasks --note dash.md
      output: pdf
      timeout: 90s
```

Command names must contain 1–32 lowercase letters, digits, or underscores. `description` is required and appears in
Telegram's `/` menu. Configured commands are registered first in deterministic name order, followed by built-ins, so
personalized commands remain near the top of the menu. Telegram clients may present longer command lists in a
scrollable sheet. `run` is parsed with `shlex.split`; its executable may be a bare name on `PATH` or an absolute or `~`
path. No shell is used. `output` defaults to `message`; `timeout` defaults to `60s` and accepts `s`, `m`, or `h`. Built-in
command names, including the accepted `beads` alias, are reserved and cannot be shadowed. Invalid entries are logged and
skipped without preventing other commands or inbound updates from running.

Anything typed after the slash command is appended to the configured argument vector as one trailing argument, without
shell splitting, and is also available as `SASE_TELEGRAM_COMMAND_ARGS`. The command name is exported as
`SASE_TELEGRAM_COMMAND`. Each invocation runs in a new temporary working directory with stdout and stderr captured.

Successful stdout is Markdown. It may begin with YAML frontmatter:

```markdown
---
caption: "📋 *Tasks Dashboard* — 7 WIP · 6 NEXT · 23 READY"
filename: tasks_dashboard_2026-07-16.pdf
---

# 📋 Tasks Dashboard

...
```

For `message` output, the Markdown body is converted to Telegram MarkdownV2 and sent using the normal auto-splitting
and parse-mode fallback. Frontmatter is ignored. For `pdf` output, the bot immediately acknowledges the command,
renders the body with the shared SASE PDF renderer, and sends it as a document. `caption` defaults to the command
description, is converted to MarkdownV2, and is safely limited to 1024 characters. `filename` defaults to
`<command>_<YYYY-MM-DD>.pdf`. If rendering fails, the bot sends the Markdown body as a message instead.

A timed-out command reports its configured limit. A non-zero exit reports the exit code and a bounded stderr tail in
an expandable blockquote. Successful empty stdout gets an explicit empty-output response, so every recognized command
produces visible feedback.
