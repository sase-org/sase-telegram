"""Check that this machine's bot token belongs to this machine's bot.

In the group every machine has its own bot. A token copied to the wrong
machine would make two machines read one bot, which Telegram doesn't allow,
and would send one machine's messages under another machine's name. So before
the receiver polls or the outbound job sends, ``getMe`` must name the bot that
``telegram.group`` lists for this machine.

A good result is remembered in ``~/.sase/telegram/verified_bot.json`` under the
bot ID at the front of the token, because the outbound job is a fresh process
every few seconds. A new token or a new bot name in the config checks again.
Without a group there is nothing to compare with, so nothing is checked.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sase_telegram import telegram_client
from sase_telegram.credentials import TelegramCredentialError, get_bot_token
from sase_telegram.group import Group, load_group

log = logging.getLogger(__name__)

_VERIFIED_BOT_FILE = Path(".sase") / "telegram" / "verified_bot.json"
_VERIFIED_BOT_VERSION = 1
_NOTICE_SENDER = "telegram"
_PRIVACY_NOTICE_DEDUP_PREFIX = "telegram-privacy-mode"


class TelegramBotMismatchError(TelegramCredentialError):
    """Raised when the bot token belongs to another machine's bot."""


def verified_bot_path() -> Path:
    """Return the file that remembers the last token that passed the check."""
    return Path.home() / _VERIFIED_BOT_FILE


def check_token() -> None:
    """Raise unless the bot token belongs to this machine's bot.

    Raises :class:`TelegramBotMismatchError` for another bot's token, and lets
    config, credential and Telegram errors through: an unchecked token must
    not be used either.
    """
    group = load_group()
    if group is None:
        return
    # A token is "<bot id>:<secret>". Only the ID is ever written to disk.
    bot_id = get_bot_token().partition(":")[0]
    verified = {
        "version": _VERIFIED_BOT_VERSION,
        "bot_id": bot_id,
        "bot": group.me.bot,
    }
    if _load_verified() == verified:
        return

    bot = telegram_client.get_me()
    actual = bot.username or ""
    if actual.casefold() != group.me.bot.casefold():
        raise TelegramBotMismatchError(mismatch_message(group, actual))
    _remember_verified(verified)
    if bot.can_read_all_group_messages is False:
        _warn_privacy_mode(group.me.bot, bot_id)


def mismatch_message(group: Group, actual: str) -> str:
    """Say that this machine's token belongs to the bot *actual*."""
    owner = group.machine_for_bot(actual)
    whose = f", the bot for {owner.name}" if owner is not None else ""
    return (
        f"The Telegram token on {group.me.name} belongs to @{actual}{whose}, but "
        f"telegram.group says {group.me.name} is @{group.me.bot}. Put the token "
        f"for @{group.me.bot} on this machine or correct telegram.group."
    )


def _load_verified() -> Any:
    try:
        return json.loads(verified_bot_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _remember_verified(verified: dict[str, object]) -> None:
    path = verified_bot_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(verified, handle)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        log.warning("Could not remember the checked Telegram bot: %s", exc)


def _warn_privacy_mode(bot: str, bot_id: str) -> None:
    """Warn once per bot that it can't see ordinary group messages."""
    log.warning(
        "Privacy mode is on for @%s, so it can't read ordinary group messages", bot
    )
    try:
        _store_privacy_notice(bot, f"{_PRIVACY_NOTICE_DEDUP_PREFIX}:{bot_id}")
    except Exception as exc:
        log.warning("Could not store the Telegram privacy mode notice: %s", exc)


def _store_privacy_notice(bot: str, dedup_key: str) -> None:
    from sase.notifications.models import Notification, normalize_notification_tags
    from sase.notifications.store import upsert_notification

    # The receiver and the outbound job can both get here on the first run. The
    # dedup key keeps that to one row, and a dismissed row stays dismissed.
    upsert_notification(
        Notification(
            id=str(uuid4()),
            timestamp=datetime.now(UTC).isoformat(),
            sender=_NOTICE_SENDER,
            notes=[
                f"Privacy mode is on for @{bot}, so this machine misses messages "
                "in the Telegram group.",
                "In BotFather, turn it off with /setprivacy, then remove the bot "
                "from the group and add it again.",
            ],
            tags=normalize_notification_tags(["telegram", "receiver", "error"]),
            dedup_key=dedup_key,
        ),
        plus_one_note=f"Privacy mode is still on for @{bot}",
    )


__all__ = [
    "TelegramBotMismatchError",
    "check_token",
    "mismatch_message",
    "verified_bot_path",
]
