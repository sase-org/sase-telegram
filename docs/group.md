# Several machines in one group

One private Telegram group can hold several machines. Each machine runs its own bot there, so the bot's name and picture
tell you which machine is speaking, and `@<machine>` at the start of a message picks the machine that runs it.

```text
 You     @apollo +sase fix the flaky gate test   👀
 Apollo  🚀 Launched · sase-2c1
         [ Fork ]  [ Wait ]  [ Kill ]  [ Retry ]
 Athena  ✅ research.final finished
```

A machine without the `telegram.group` setting keeps its private chat with one bot. Nothing changes for it.

Every machine needs its own bot, because Telegram lets only one process read a bot.

## Who acts on a message

Every bot sees every message. The machines apply the same rules in order, and one of them acts:

| # | You do this | Who acts |
| - | ----------- | -------- |
| 1 | Tap a button | The machine whose bot sent it |
| 2 | Reply to a bot's message | That bot's machine, even if the reply starts with another tag |
| 3 | Start with `@apollo`, or with the bot's username | That machine. The tag is removed first |
| 4 | Send `@all /capacity`, `@all /list` or `@all /usage` | Every machine answers for itself |
| 5 | Start with an unknown name, such as `@apolo` | The default machine lists the names and runs nothing |
| 6 | Anything else | The default machine |

- **👀** on your message means that a machine has it and starts to work.
- A tag is the first word only, in upper or lower case, with an optional `,` or `:` after it. An `@` later in the text
  belongs to the prompt.
- The tag comes before a command: `@apollo /list`. `/list@sase_apollo_bot` works too.
- To answer a prompt, reply to it. Text that replies to nothing is a message for some machine, never an answer.
- Only messages and taps from `owner_id` count. The bots ignore everyone else in the group.

[Inbound](inbound.md#shared-group) has the details.

### When a machine was offline

Telegram holds messages for up to 24 hours. Two things happen when a machine sleeps or loses its connection:

- **You tag a machine that is offline.** The default machine answers, for example: "Mac is asleep. It will get this when
  it wakes, unless that takes more than 24 hours." It asks Tailscale, so this needs Tailscale on the default machine. If
  the check fails, it says nothing.
- **A machine gets your message more than 15 minutes late.** If the message would launch an agent, or run `/kill`,
  `/update` or a custom command, the machine replies with the message's age and `[Launch now] [Discard]`. The first tap
  wins, and the question expires after 24 hours. Answers to prompts and the other commands run right away.

A button tap has no time of its own, so late taps are not held back. An answer to a gate that has expired or was already
given is refused by the gate.

## Set it up

### 1. Make the bots and the group

1. In BotFather, create one bot per machine and name it after the machine, such as "Apollo". A matching picture helps.
2. In BotFather, turn **privacy mode off** for each bot with `/setprivacy`. Do this before you add the bot to the group.
   A bot that is already in the group has to be removed and added again.
3. Create a private group and add the bots. Set the chat history for new members to visible, which turns the group into
   a supergroup.
4. Leave **Topics off**. Topics put a thread ID on every message, and the bots take a thread ID without an original as a
   reply to another bot.

### 2. Give each machine its token

Save the token of the machine's own bot in `~/.sase/telegram_bot_token`, readable only by you:

```bash
install -m 600 /dev/null ~/.sase/telegram_bot_token
"${EDITOR:-vi}" ~/.sase/telegram_bot_token
```

Then turn Telegram on for the machine with `touch ~/.sase/telegram_is_enabled`. The outbound job and the receiver must be
enabled there too.

### 3. Find the two IDs

Do this on a machine whose receiver isn't running yet, because only one process can read a bot. Send "hi" to the group,
then run this with the Python that has `sase-telegram` installed:

```bash
"$(uv tool dir)/sase/bin/python" - <<'EOF'
from sase_telegram.telegram_client import get_updates

for update in get_updates():
    if message := update.message:
        print(message.chat.type, "chat_id:", message.chat.id, "owner_id:", message.from_user.id)
EOF
```

Use the line that starts with `supergroup`. Its chat ID is negative.

### 4. Configure the group

Put the section in the SASE configuration that all the machines share, so that they agree on the names:

```yaml
telegram:
  group:
    chat_id: "-1001234567890"
    owner_id: "123456789"
    default: athena
    machines:
      athena: { bot: sase_athena_bot }
      apollo: { bot: sase_apollo_bot }
      mac: { bot: sase_mac_bot, machine_name: work_laptop, host: work-macbook-pro }
```

| Key | Meaning |
| --- | ------- |
| `chat_id` | The group's ID, in quotes |
| `owner_id` | Your Telegram user ID, in quotes. The only account whose messages count |
| `default` | The machine that takes messages without a tag |
| `machines` | One entry per machine. The key is its tag: lowercase letters, digits and underscores, but not `all` |
| `bot` | The username of the machine's bot, without `@` |
| `machine_name` | The machine's name in SASE. Defaults to the key |
| `host` | The first part of the machine's DNS name in Tailscale. Defaults to the key |

All keys but the last two are required. A machine that isn't listed keeps its private chat. In a repository's own
configuration the section is ignored, so a project can't redirect your chat.

### 5. Restart and check

On each machine, restart the receiver and the scheduler, which runs the outbound job:

```bash
sase service proc restart telegram_receiver
sase scheduler restart
sase telegram doctor
```

`sase telegram doctor` shows which bot the token belongs to, whether the bot is in the group and can read its messages,
and when the machine last got an update and sent a notification. It sends nothing and changes nothing. It exits with 1
when something needs fixing.

Then send `@<machine> /list` in the group for each machine.

## Add a machine later

Make its bot and add it to the group (step 1), save the token and turn Telegram on (step 2), and add the machine to the
shared configuration (step 4). Apply the configuration on **every** machine and restart each one. A machine with an old
list doesn't know the new name.

## Go back to private chats

Remove `telegram.group`, or only the entry of the machine that should leave, and restart the receiver and the scheduler
on the machines it affects. Each machine then uses the private chat with its own bot again. For that it needs
`SASE_TELEGRAM_BOT_CHAT_ID` and `SASE_TELEGRAM_BOT_USERNAME` in the `env` of both the routine and the receiver, as the
[README](../README.md#credentials) describes. If you removed them when you moved to the group, put them back first.

Buttons that a bot sent to the group stop working then. Answer those prompts in SASE.

## When something is wrong

Run `sase telegram doctor` on the machine first.

| What you see | Cause |
| ------------ | ----- |
| No bot reacts, and doctor reports privacy mode | Turn it off in BotFather, then remove the bot from the group and add it again |
| A machine stopped, with a SASE notification that names two bots | Its token belongs to another machine's bot |
| A machine stopped, with a SASE notification about `telegram.group` | The section is broken. The machine doesn't fall back to the private chat |
| Two machines run the same message, or none does | Their lists differ. Apply the same configuration everywhere and restart |
