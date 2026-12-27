"""Messages that reach this machine late: ask before running them.

Telegram holds messages for up to 24 hours while a machine sleeps or is
offline. By then the owner may have done the work elsewhere, so in the group a
late message that would start or stop something gets a question first. What it
takes to run the message is stored with the question, and the tap on one of its
buttons is handled in ``late_answers``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
import time
from typing import Any, TypeGuard

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from sase_telegram import pending_actions, telegram_client
from sase_telegram.callback_data import encode
from sase_telegram.degraded import format_duration

_LATE_AFTER_SECONDS = 15 * 60

_LAUNCH_CHOICE = "launch"
_DISCARD_CHOICE = "discard"


def _sent_at(message: Any) -> float | None:
    """Return when *message* was sent, in seconds since the epoch."""
    date = getattr(message, "date", None)
    return date.timestamp() if isinstance(date, datetime) else None


def _is_late(sent_at: float | None) -> TypeGuard[float]:
    """Return whether a message sent at *sent_at* is late; unknown is not."""
    return sent_at is not None and time.time() - sent_at > _LATE_AFTER_SECONDS


def _late_action_id(message_id: int | str) -> str:
    """Return the key of a late message in the pending actions.

    It follows from the message, so a message that Telegram delivers twice
    still runs only once, whichever of its two questions is answered.
    """
    return f"late-{message_id}"


def _ask_about_late_message(
    chat_id: str,
    message_id: int,
    *,
    sent_at: float,
    text: str,
    items: Sequence[dict[str, Any]] = (),
) -> None:
    """Store a late message and ask whether to run it.

    *text* has no tag any more. *items* are the photos, as an album stages
    them, so they are downloaded only if the message runs.
    """
    pending_actions.add(
        _late_action_id(message_id),
        {"action": "late", "text": text, "items": list(items)},
    )
    age = format_duration((time.time() - sent_at) // 60 * 60)
    buttons = [
        InlineKeyboardButton(
            label, callback_data=encode("late", str(message_id), choice)
        )
        for label, choice in (
            ("Launch now", _LAUNCH_CHOICE),
            ("Discard", _DISCARD_CHOICE),
        )
    ]
    telegram_client.send_message(
        chat_id,
        f"⏰ This message is {age} old, so nothing ran yet.",
        reply_markup=InlineKeyboardMarkup([buttons]),
        reply_to_message_id=message_id,
    )
