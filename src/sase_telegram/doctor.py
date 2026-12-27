"""``sase telegram doctor``: which bot this machine is, and whether it works.

Only reads. It asks Telegram about the bot and its place in the group, and
looks at the files in which the receiver and the outbound job keep their
position. It never fetches updates, because those belong to the receiver.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from rich.console import Console
from rich.table import Table
from rich.text import Text
from sase.config import get_machine_name
from telegram import ChatMember, User
from telegram.error import BadRequest, Forbidden

from sase_telegram import inbound, rate_limit, telegram_client
from sase_telegram.credentials import TelegramCredentialError, get_bot_token
from sase_telegram.degraded import describe_failure, format_duration
from sase_telegram.group import Group, load_group
from sase_telegram.token_check import mismatch_message

_ADMIN_STATUSES = {ChatMember.OWNER, ChatMember.ADMINISTRATOR}


@dataclass(frozen=True)
class Finding:
    """One line of the report."""

    label: str
    text: str
    ok: bool | None = None
    """Whether this is as it should be, or ``None`` for a plain fact."""


def run_doctor() -> int:
    """Print the report and return 0, or 1 when something needs fixing."""
    console = Console()
    with console.status("Asking Telegram…"):
        findings = examine()

    marks = {True: ("✓", "green"), False: ("✗", "bold red"), None: ("·", "dim")}
    table = Table.grid(padding=(0, 2))
    for finding in findings:
        mark, style = marks[finding.ok]
        # Text, not str: errors from outside must not be read as Rich markup.
        table.add_row(
            Text(mark, style=style),
            Text(finding.label, style="bold"),
            Text(finding.text),
        )
    machine = get_machine_name() or "this machine"
    console.print(Text(f"Telegram on {machine}", style="bold cyan"))
    console.print(table)
    return 1 if any(finding.ok is False for finding in findings) else 0


def examine() -> list[Finding]:
    """Return what there is to say about this machine's Telegram setup."""
    group: Group | None = None
    findings: list[Finding] = []
    try:
        group = load_group()
    except TelegramCredentialError as exc:
        findings.append(Finding("Config", str(exc), ok=False))
    else:
        if group is None:
            text = "No shared group lists this machine, so it uses its private chat"
            findings.append(Finding("Config", text))
    return [*findings, *_bot_findings(group), _last_update(), _last_send()]


def _bot_findings(group: Group | None) -> list[Finding]:
    try:
        token = get_bot_token(remember_failure=False)
    except TelegramCredentialError as exc:
        return [Finding("Bot", str(exc), ok=False)]
    try:
        bot = telegram_client.get_me()
    except Exception as exc:
        return [Finding("Bot", _failure("identify the bot", exc, token), ok=False)]

    username = bot.username or ""
    if group is None:
        return [Finding("Bot", f"@{username}", ok=True)]
    if group.machine_for_bot(username) == group.me:
        identity = Finding("Bot", f"@{username}, the bot for {group.me.name}", ok=True)
    else:
        identity = Finding("Bot", mismatch_message(group, username), ok=False)
    return [identity, *_group_findings(group, bot, token)]


def _group_findings(group: Group, bot: User, token: str) -> list[Finding]:
    outside = f"@{bot.username} is not in the group {group.chat_id}"
    try:
        member = telegram_client.get_chat_member(group.chat_id, bot.id)
    except (BadRequest, Forbidden) as exc:
        # Telegram doesn't show a private group to a bot that isn't in it.
        return [Finding("Group", f"{outside} ({exc})", ok=False)]
    except Exception as exc:
        return [Finding("Group", _failure("look into the group", exc, token), ok=False)]
    if member.status in {ChatMember.LEFT, ChatMember.BANNED}:
        return [Finding("Group", outside, ok=False)]

    if member.status in _ADMIN_STATUSES or bot.can_read_all_group_messages:
        messages = Finding("Messages", "Can read every message in the group", ok=True)
    else:
        messages = Finding(
            "Messages",
            "Can't read ordinary messages, because privacy mode is on. In BotFather, "
            "turn it off with /setprivacy, then remove the bot from the group and "
            "add it again.",
            ok=False,
        )
    return [Finding("Group", f"In the group {group.chat_id}", ok=True), messages]


def _failure(attempt: str, exc: Exception, token: str) -> str:
    """Describe a failed Telegram call; the token must never be printed."""
    return f"Could not {attempt}: {describe_failure(exc)}".replace(token, "<token>")


def _last_update() -> Finding:
    """Say when the receiver last finished an update."""
    label = "Last update"
    next_offset = inbound.get_last_offset()
    try:
        handled_at = inbound.UPDATE_OFFSET_PATH.stat().st_mtime
    except OSError:
        next_offset = None
    if next_offset is None:
        return Finding(label, "None yet")
    return Finding(label, f"{_ago(handled_at)} (update {next_offset - 1})")


def _last_send() -> Finding:
    """Say when the outbound job last sent a notification."""
    label = "Last send"
    try:
        sent_at = rate_limit.last_send_time()
    except (OSError, ValueError) as exc:
        return Finding(label, f"Unknown: {describe_failure(exc)}")
    return Finding(label, "None yet" if sent_at is None else _ago(sent_at))


def _ago(moment: float) -> str:
    clock = time.strftime("%Y-%m-%d %H:%M", time.localtime(moment))
    return f"{format_duration(time.time() - moment)} ago, at {clock}"


__all__ = ["Finding", "examine", "run_doctor"]
