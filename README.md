# sase-telegram — Telegram Integration Jobs for sase

[![PyPI](https://img.shields.io/pypi/v/sase-telegram?logo=pypi&logoColor=white)](https://pypi.org/project/sase-telegram/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![mypy](https://img.shields.io/badge/type_checker-mypy-blue.svg)](https://mypy-lang.org/)
[![pytest](https://img.shields.io/badge/tests-pytest-blue.svg)](https://docs.pytest.org/)

## Overview

**sase-telegram** is a plugin for [sase](https://github.com/sase-org/sase) that provides two-way Telegram
integration. It sends SASE notifications to Telegram, and lets you respond to plan approvals, HITL requests, user
questions, and even launch new agents — all from Telegram.

## Installation

For a managed SASE install, install `sase-telegram` into the same `uv tool` environment as `sase` so its CLI scripts
are available to SASE's AXE job automation.

### Recommended: SASE Admin Center Updates tab

If SASE is already installed with `uv tool install sase`, open `sase tui`, press `#` for the SASE Admin Center, then go
to the **Updates** tab (`5`, or `[` / `]`). Highlight `sase-telegram` in the plugin list (`j` / `k`, or `/` to filter),
press `i` to install, and confirm the preview modal. The preview shows the exact `uv` command and resolved package set;
the install runs as a tracked background task and is discovered on the next `sase` run.

See the core SASE docs for the
[Updates tab](https://github.com/sase-org/sase/blob/master/docs/configuration.md#updates-tab) and
[`sase plugin` commands](https://github.com/sase-org/sase/blob/master/docs/plugins.md).

### Alternative: install SASE and the plugin together

```bash
uv tool install sase --with sase-telegram
```

Repeat `--with` for additional plugins, for example `--with sase-telegram --with sase-github`. Add `--force` to replace
an existing tool install.

### Equivalent CLI for an existing install

```bash
sase plugin install telegram
```

`pip install sase-telegram` is only an escape hatch for non-managed or library-style environments. It is not the normal
path for a `uv tool`-managed SASE command.

Requires `sase>=0.1.0` as a dependency (installed automatically).

## What's Included

### CLI Scripts

Installing sase-telegram adds the following commands:

| Command                    | Description                                                   |
| -------------------------- | ------------------------------------------------------------- |
| `sase_job_tg_outbound`    | Send pending notifications to Telegram (supports `--dry-run`) |
| `sase_job_tg_inbound`     | Poll Telegram for user responses and process them             |
| `sase telegram doctor`    | Show which bot this machine is and whether it works; changes nothing |

The legacy `sase_chop_tg_outbound` and `sase_chop_tg_inbound` entrypoints are still installed as compatibility aliases
for existing SASE configurations.

### Supported Notification Types

| Type               | Telegram Behavior                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------- |
| Plan / Epic Approval | Shows the planner's model and effort, an ordered frontmatter Properties card and plan body with approval controls; epic reviews include glanceable phase counts and validated size totals when available |
| HITL Request       | Shows request notes with Accept / Reject / Feedback buttons                                 |
| User Question      | Shows question with dynamic option buttons + Custom input                                   |
| Workflow Complete   | Sends a summary titled `✅ opus@high Complete` (or `❌ opus@high Failed`) with diff/chat/media attachments and a Fork copy button |
| Agent Launched      | Shows the model and effort (`🚀 opus@high Launched`), workspace number, prompt snippet, and Fork / Wait / Kill / Retry buttons |
| Agent Killed        | Confirms termination with a Redo copy button to re-launch with the same prompt              |
| Error Digest       | Sends error summary with digest file attachments                                            |
| Image Generated    | Sends model name and generated image inline                                                 |

### Features

- **Several machines, one group** — each machine speaks as its own bot in one private group, and `@<machine>` picks who
  runs a message ([guide](docs/group.md))
- **Late messages ask first** — in a group, a launch that arrives over 15 minutes late waits for your tap, and you are told
  when the machine you tagged is offline
- **Outbound notifications** — sends unread, non-silent SASE notifications to Telegram, minus rows suppressed by shared `ace.notification_rules` (`telegram: false`)
- **Rate limiting** — sliding-window rate limiter prevents message flooding
- **Exclusive outbound locking** — prevents concurrent outbound runs from duplicating sends
- **Two-step feedback** — press a Feedback/Custom button, then type your response; in a shared group a reply box opens for it
- **Agent launching** — send a text message to spawn a new sase agent from Telegram
- **Auto-naming** — agents launched from Telegram automatically get assigned names
- **macro expansion** — agent prompts expand macro references (e.g. `#mentor`)
- **Multi-model directives** — use `%{%m:opus | %m:sonnet}` to launch the same prompt across multiple models
- **Copy-text buttons** — Fork, Wait, Retry, Redo, plan, and Patch buttons copy pre-filled text to your clipboard, tagged with the machine when it isn't a shared group's default
- **Copyable gates** — values a custom gate declares get copy buttons below its decisions, and backtick text in gate
  notes is tappable code ([details](docs/outbound.md#copying-from-a-gate))
- **Photo/document handling** — send photos, albums, or image documents to launch agents with visual context
- **Slash commands** — built-in agent-management commands plus user-defined commands from `telegram.commands`, all registered with `set_my_commands` so they show up in the chat input UI
- **Kinship views** — `/show` indexes clans, sessions, and tribes; `/show <ref>` opens rich agent or group status with mobile drill-down and refresh buttons
- **Media attachments** — workflow completion attachments route static images, GIFs, videos, audio (MP3/M4A), and
  PDFs through the matching Telegram send method, with GIF/video/audio document fallback and one preferred
  motion-media representation per same-directory filename stem. Audio carries ID3 title/performer/duration metadata,
  and files over the 50 MB bot limit get a size note instead of an upload
- **PDF attachments** — Markdown attachments are rendered to PDF through the shared SASE renderer when possible
- **Large content handling** — keeps short plan properties open, makes metadata-heavy property cards expandable, and truncates oversized property values/body previews with an attachment fallback
- **Message splitting** — messages exceeding Telegram's 4096-character limit are automatically split
- **Parse mode fallback** — falls back to plain text if MarkdownV2 rendering fails

## Configuration

### Machine Enable Flag

The jobs are **no-ops unless `~/.sase/telegram_is_enabled` exists**. When the flag file is absent,
`sase_job_tg_outbound` and `sase_job_tg_inbound` exit immediately with status `0`, print nothing, and skip all heavy
imports, network calls, and locks. This lets the telegram routine be configured globally (on every machine) while
only explicitly-enabled machines actually talk to Telegram.

Enable a machine with:

```bash
touch ~/.sase/telegram_is_enabled
```

### Credentials

Bot token sources are checked in order:

| Source                              | Description                                      |
| ----------------------------------- | ------------------------------------------------ |
| `SASE_TELEGRAM_BOT_TOKEN`           | Bot token from the environment                   |
| `~/.sase/telegram_bot_token`        | Bot token file; must not be group/other-readable |
| `pass show telegram_sase_bot_token` | Bot token from `pass`                            |

A failed lookup is remembered for 60 seconds in `~/.sase/telegram/bot_token_unavailable.json`, so a broken
`pass`/gpg setup is not rerun on every five-second outbound tick. The env var and token file are still checked on
every call; a token that starts resolving through `pass` is picked up once the 60-second window expires.

The chat target and bot username are required separately, unless `telegram.group` lists the machine (see
[Shared Group](#shared-group)):

| Source                       | Description                 |
| ---------------------------- | --------------------------- |
| `SASE_TELEGRAM_BOT_CHAT_ID`  | Chat ID to send messages to |
| `SASE_TELEGRAM_BOT_USERNAME` | Bot username                |

When the receiver runs as the service-host `telegram_receiver` proc it does **not** inherit AXE routine `env:`. Give it
its own copy of the bot identity. The long-poll receiver itself registers
the bot command menu and runs inbound housekeeping (completion delivery,
`/usage` refresh finishing, media-group flushing, stale/handled button
cleanup) under a shared lock, so the AXE `tg_inbound` tick is optional there
(it remains supported for the legacy durable-proc receiver, where it also
re-arms the receiver every tick):

```yaml
service:
  procs:
    telegram_receiver:
      enabled: true
      env:
        SASE_TELEGRAM_BOT_USERNAME: sase_athena_bot
        SASE_TELEGRAM_BOT_CHAT_ID: "8990449281"
```

### Shared Group

To run several machines from one private group, give each machine its own bot and list them all under `telegram.group`:

```yaml
telegram:
  group:
    chat_id: "-1001234567890"
    owner_id: "123456789"
    default: athena
    machines:
      athena: { bot: sase_athena_bot }
      apollo: { bot: sase_apollo_bot }
```

The group then replaces `SASE_TELEGRAM_BOT_CHAT_ID` on the listed machines. [Several machines in one
group](docs/group.md) has the setup checklist, the rules for who acts, and the way back.

### Environment Variables

| Variable                                 | Default | Description |
| ---------------------------------------- | ------- | ----------- |
| `SASE_TELEGRAM_RATE_LIMIT`               | `8/15`  | Rate limit as `max_messages/window_seconds`; `18/60` by default in a shared group |
| `SASE_TELEGRAM_LAUNCH_AGENTS_DISABLED`  | unset   | When present with any value, inbound callbacks, feedback, and slash commands still work, but plain text/photo/image-document messages do not launch agents. |

### Custom Slash Commands

Declare additional commands in SASE configuration. The executable is parsed into an argument vector and run directly;
the inbound job never invokes a shell.

```yaml
telegram:
  commands:
    tasks:
      description: "📋 Obsidian tasks dashboard as a PDF"
      run: tg_cmd_tasks
      output: pdf
      timeout: 90s
```

`description` and `run` are required. `output` is `message` by default and may be set to `pdf`; `timeout` defaults to
`60s` and accepts seconds, minutes, or hours such as `30s`, `2m`, or `1h`. Configured commands are registered first in
deterministic name order, followed by built-ins, so they stay near the top of Telegram's command menu. Telegram clients
may show longer command lists in a scrollable sheet. Built-in names and the `beads` alias are reserved. See [the inbound
documentation](docs/inbound.md#custom-slash-commands) for the script-output contract.

## How It Works

### Outbound

The outbound script acquires an exclusive file lock (to prevent concurrent runs from duplicating sends), loads unsent
notifications using a versioned activity cursor (see [docs/outbound.md](docs/outbound.md#delivery-cursor)), filters them
through the shared `ace.notification_rules` Telegram permission (see
[docs/outbound.md](docs/outbound.md#telegram-suppression)), and formats
them as Telegram MarkdownV2 messages with inline
keyboards. Plan approvals present every parseable top-level frontmatter field in an ordered **Properties** card before
the Markdown body. Nested lists and mappings use indented multiline rows; long cards become expandable, and unusually
large values/body previews are truncated with a clear pointer to the complete plan attachment. Epic review headings
show the authored phase-sequence length at a glance (for example, `Epic Review · 3 phases`); the suffix is omitted when
the file or its `phases` metadata cannot be safely read. A validated epic also shows a separate summary such as
`Phase sizes: 2 small · 1 medium · 1 large`, always ordered small, medium, then large with zero buckets omitted. The
detailed `phases[].size` values remain visible in Properties, while legacy missing sizes normalize to `small`. If plan
validation or the required SASE capability is unavailable, the summary is quietly omitted without affecting delivery.
Chat
file attachments are trimmed to just the response portion, with commit messages and diffs embedded into the response
PDF when possible. Static images are sent as photos, GIFs as animations, videos as videos, MP3/M4A files as audio
(landing in Telegram's music player with ID3 title/performer/duration metadata), and PDFs as documents; GIFs, videos,
and audio retry as documents if Telegram rejects inline media delivery. Audio files over the 50 MB bot limit are
skipped with a short text note carrying the size and path. Workflow completions coalesce same-stem motion
media variants in one directory for delivery while retaining the complete underlying SASE artifact inventory.
Actionable notifications (plan approvals, HITL requests, user questions) are saved as pending actions for the inbound
script to match against.

### Inbound

The inbound script fetches Telegram button presses, text messages, and photo/document uploads. It processes inline
keyboard callbacks (approve/run/reject/select/epic, agent controls, and bead pickers), handles two-step feedback flows
(Feedback/Custom button followed by a reply or single active text response), and writes response files for sase to pick
up. Text messages that don't complete a feedback flow are dispatched as follows:

- **Built-in slash commands** (`/list [all|<name>|<project>]`, `/show [<agent|clan|session|@tribe>]`, `/kill [<name>]`, `/fork`, `/changes [project]`, `/macros`, `/bead [<id>]`, `/usage [provider]`, `/capacity`, `/update`) — agent and kinship status, management, Patch workflow tag lookup, macros catalog export, bead inspection, usage windows, runner capacity, and SASE updates
- **Configured slash commands** — execute the matching `telegram.commands` entry and deliver its Markdown stdout as a message or PDF
- **Other slash commands** (`/start`, unknown commands, etc.) — silently ignored
- **Everything else** — launches a new sase agent with the message as the prompt

Updates from any chat other than the configured chat (and callbacks from any other sender) are rejected before any
handler runs, and `requires_tty` gate options such as sudo approve are hidden from keyboards. When the chat id itself
is unconfigured, every update is rejected and the receiver refuses to start. To stop the receiver,
disable Telegram or remove its credentials: the job tick re-arms it and it survives `sase axe stop` and TUI updates.
Until `sase-11w` lands, a package upgrade requires manually retiring the running receiver so one running current code
starts.

Agent launches expand macro references, support multi-model directives, and auto-assign names. Launch confirmation
messages include Fork and Wait copy-text buttons plus Kill and Retry controls for quick follow-up actions.

`/show` opens a compact index of clans, sequential agent sessions, and effective tribes represented by live or recent
agents. `/show <ref>` resolves exact agents before clans and sessions, then bare tribe names; `/show @<tribe>` forces a
tribe lookup. The resulting HTML views include progress and status rollups, group-specific context, persisted
drill-down/refresh callbacks, and explicit truncation notes for large groups.

Photos and image documents launch agents with prompts that reference the downloaded local image path. Telegram albums
are staged briefly and then launched as one prompt containing a numbered list of all downloaded image paths, so prompt
image discovery can surface every file later.

Set `SASE_TELEGRAM_LAUNCH_AGENTS_DISABLED` on hosts that should process Telegram callbacks, feedback, and slash commands
without launching new agents from free-form text, photos, image documents, or albums. The check is presence-based, so an
empty value still disables launches; ignored launch messages are logged without a Telegram acknowledgement.

`/changes` lists active Patches, excluding Submitted, Archived, and Reverted entries. Use `/changes <project>` to
filter by exact project name. Each result has a copy-text button for the bare workflow tag, such as `#hg:foobar`.

`/bead` lists active beads across enabled SASE projects as picker buttons by first running
`sase project list --state=enabled --json`, then running
`sase bead list --status=open --status=in_progress --format=json` in each discovered project workspace. Project
discovery failures are reported in chat and do not fall back to the bot process directory; a successful zero-project
discovery still uses the legacy single-context fallback. The explicit active filters prevent the CLI's interactive
closed-bead fallback, so projects with only closed beads add no picker entries; if every project has only closed beads,
Telegram reports `No active beads.` `/bead <id>` runs `sase bead show <id>`, converts the output to Telegram MarkdownV2,
and sends the bead details in chat. If `SASE_TELEGRAM_BEAD_PROJECT` is set, bead commands are narrowed to that project
workspace. Without the override, detail lookup tries the remembered chat-scoped project first and then searches enabled
projects from `sase project list`; discovery failures stop that broad lookup instead of running an unscoped fallback.

`/update` starts the shared SASE chat update worker in a detached process and immediately replies with the worker log
path. The worker runs the built-in `sase update --json` engine, using SASE's normal managed-vs-dev update routing, then
ensures axe is running afterward. After the worker exits, the next inbound run sends a completion message that reports
the worker's update summary or the fallback failure exit code and includes the worker log path.

`/usage [provider]` shows every usage window for the configured LLM providers as capacity-left bars with attention
dots, reset times, and a health headline. The message carries a 🔄 Refresh button that starts a real provider refresh
and updates the same message in place when the refresh completes.

`/capacity` shows how many runner units are free, which agents use them, and why others are queued. Tap 🔄 Refresh
to rescan the machine and update the card. In a shared group, send `@apollo /capacity` to check Apollo or
`@all /capacity` to compare machines. See [Capacity](docs/inbound.md#capacity) for how to read the card.

Slash command registration is cached in `~/.sase/telegram/commands_registered_ts`, but the cache includes a fingerprint
of the command list so renamed commands are registered immediately after deployment.

### State Files

State files are stored under `~/.sase/telegram/`:

| File                        | Purpose                                      |
| --------------------------- | -------------------------------------------- |
| `pending_actions.json`      | Pending notification, kill, retry, bead, show, and late-message callback context |
| `rate_limit.json`           | Sliding-window send timestamps                |
| `update_offset.txt`         | Last processed Telegram update ID             |
| `awaiting_feedback.json`    | Active two-step feedback flow state, keyed by Telegram message |
| `media_groups.json`         | Staged Telegram photo/image-document albums waiting for the quiet window |
| `last_sent_ts`              | Versioned `(activity_at, id)` high-water cursor for outbound notifications |
| `partial_delivery.json`     | Delivered-chunk count of a notification that failed part-way, for resume |
| `degraded_outbound.json`, `degraded_receiver.json` | Current `credential_unavailable` or `network_degraded` state (entered time, last failure, count, `notice_id` once a notice is raised); `.lock` siblings serialize updates |
| `bot_token_unavailable.json` | Recent failed `pass` token lookup, reused for 60 seconds |
| `outbound.lock`             | Exclusive lock for outbound process           |
| `outbound_debug.log`        | Diagnostic log for outbound sends             |
| `commands_registered_ts`    | Cached timestamp and fingerprint for Telegram slash command registration |
| `images/`                   | Downloaded photos and image documents from Telegram messages |

## Requirements

- Python 3.12+
- [sase](https://github.com/sase-org/sase) >= 0.1.0
- [python-telegram-bot](https://python-telegram-bot.org/) >= 21.0
- [pass](https://www.passwordstore.org/) (for bot token retrieval)
- PDF tooling supported by SASE's shared Markdown renderer (optional, for PDF generation)

## Development

```bash
just install-venv    # Install in editable mode with dev deps
just fmt        # Auto-format code
just lint       # Run ruff + mypy
just test       # Run tests
just check      # All checks (lint + test)
just build      # Build distribution packages
just clean      # Remove build artifacts
```

## Project Structure

```
src/sase_telegram/
├── __init__.py              # Package init
├── callback_data.py         # Encode/decode inline keyboard callback data (64-byte limit)
├── custom_commands.py       # Config loading, subprocess execution, and stdout metadata
├── credentials.py           # Bot token sources, chat ID, and username
├── degraded.py              # Persisted credential/network outage states, one notice per transition
├── agent_format.py          # Shared pure HTML formatting for agent list/detail views
├── usage_format.py          # Pure HTML rendering for /usage windows
├── capacity_format.py       # Single HTML card for runner capacity
├── show_entities.py         # /show reference resolution and kinship index models
├── show_format.py           # Pure agent/clan/session/tribe HTML renderers
├── formatting.py            # Notification → Telegram MarkdownV2 formatting + inline keyboards
├── inbound.py               # Pure logic: callback decoding, two-step feedback, photo handling
├── inbound_handlers/        # Telegram update handlers (layered; script only wires run modes)
│   ├── common.py            # Shared chat/message/callback primitives
│   ├── group_messages.py    # Shared group: routing facts, short answers, and the 👀
│   ├── late_messages.py     # Asking before a late message runs
│   ├── typed_answers.py     # Waiting for a typed answer, with a reply box in a group
│   ├── project_context.py   # Project tag parsing and workspace resolution
│   ├── agent_launch.py      # Launching agents from Telegram
│   ├── questions.py         # User-question callbacks and answers
│   ├── keyboard_cleanup.py  # Inline-keyboard removal retries
│   ├── gate_completions.py  # Gate-answer completion delivery
│   ├── update_command.py    # /update worker and completion delivery
│   ├── macro_commands.py    # /changes and /macros
│   ├── beads.py             # /bead picker, show, and subprocess helpers
│   ├── images.py            # Photo and album staging and flushing
│   ├── agent_actions.py     # /kill, kill picker, retry, and /fork
│   ├── gate_response.py     # Gate response submission and input prompts
│   ├── agent_list.py        # /list overview, detail, and callbacks
│   ├── gate_input_steps.py  # Multi-step gate input collection
│   ├── agent_show.py        # /show rendering and callbacks
│   ├── usage_command.py     # /usage rendering, refresh, and tick delivery
│   ├── capacity_command.py  # /capacity snapshots and in-place refresh
│   ├── gate_callbacks.py    # Gate button entry point and option selection
│   ├── commands.py          # Slash-command router and command registration
│   ├── text_messages.py     # Text-message router and stale feedback cleanup
│   ├── late_answers.py      # Launch now / Discard for a late message
│   ├── callbacks.py         # Callback-query router and race guard
│   └── dispatch.py          # Per-update routing and poll-and-dispatch
├── group.py                 # Shared group config and the rules for who acts
├── token_check.py           # The token must belong to this machine's bot
├── machine_status.py        # Asks Tailscale whether another machine is offline
├── sase_command.py          # Mounts `sase telegram`
├── doctor.py                # `sase telegram doctor`
├── receiver.py              # Idempotent ensure/launch of the supervised long-poll receiver proc
├── bead_format.py           # Convert `sase bead` output to Markdown for Telegram rendering
├── outbound.py              # High-water mark tracking, exclusive lock, unsent detection
├── pending_actions.py       # Persist pending actions to JSON (24h stale cleanup)
├── rate_limit.py            # Sliding-window rate limiter (configurable via env var)
├── telegram_client.py       # Sync wrapper with retry/backoff and message splitting
├── pdf_convert.py           # Markdown to PDF via SASE's shared renderer
├── pdf_style.css            # CSS styling for rendered PDF output
└── scripts/
    ├── __init__.py           # Re-exports inbound_main and outbound_main
    ├── sase_tg_outbound.py   # Outbound entry point (--dry-run, --context)
    └── sase_tg_inbound.py    # Inbound entry point (--once, --receiver, --context); handlers live in inbound_handlers/
```

## License

MIT
