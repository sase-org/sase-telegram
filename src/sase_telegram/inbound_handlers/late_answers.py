"""Taps on the question about a late message: run it now or discard it."""

from __future__ import annotations

from typing import Any
from sase_telegram import credentials, pending_actions, telegram_client
from sase_telegram.custom_commands import load_custom_commands
from sase_telegram.inbound_handlers.common import (
    _answer_callback,
    _message_id,
    _reply_dispatch_failure,
)
from sase_telegram.inbound_handlers.group_messages import _show_seen
from sase_telegram.inbound_handlers.late_messages import (
    _DISCARD_CHOICE,
    _LAUNCH_CHOICE,
    _late_action_id,
)
from sase_telegram.inbound_handlers.images import _launch_media_group
from sase_telegram.inbound_handlers.commands import _handle_command
from sase_telegram.inbound_handlers.text_messages import _launch_text

import logging

log = logging.getLogger(__name__)


def _handle_late_callback(callback_query: Any, message_id: str, choice: str) -> None:
    """Run or discard the late message *message_id*; the first tap wins."""
    if choice not in {_LAUNCH_CHOICE, _DISCARD_CHOICE}:
        _answer_callback(callback_query, "Invalid callback")
        return
    action_id = _late_action_id(message_id)
    stored = pending_actions.get(action_id)
    # Removing the record claims it, before anything runs: a launch that is
    # interrupted must not run a second time.
    if stored is None or not pending_actions.remove(action_id):
        _answer_callback(callback_query, "Already handled or expired")
        _close_question(callback_query, None)
        return
    if choice == _DISCARD_CHOICE:
        _answer_callback(callback_query, "Discarded")
        _close_question(callback_query, "🗑️ Discarded. Nothing ran.")
        return

    _answer_callback(callback_query, "Launching")
    _close_question(callback_query, "▶️ Launching now.")
    chat_id = credentials.get_chat_id()
    _show_seen(chat_id, int(message_id))
    try:
        _run_late_message(stored, chat_id)
    except Exception as exc:
        log.exception("Failed to run late Telegram message %s", message_id)
        _reply_dispatch_failure(callback_query.message, exc)


def _run_late_message(stored: dict[str, Any], chat_id: str) -> None:
    text = stored["text"]
    if stored["items"]:
        _launch_media_group(
            {"chat_id": chat_id, "items": stored["items"], "caption": text}
        )
    elif text.startswith("/"):
        _handle_command(text, None, load_custom_commands())
    else:
        _launch_text(text, None)


def _close_question(callback_query: Any, outcome: str | None) -> None:
    """Remove the question's buttons and show *outcome*, if there is one."""
    chat_id = credentials.get_chat_id()
    question_id = _message_id(callback_query.message)
    try:
        if outcome is None:
            telegram_client.edit_message_reply_markup(chat_id, question_id)
        else:
            telegram_client.edit_message_text(chat_id, question_id, outcome)
    except Exception as exc:
        log.warning("Could not close the question about a late message: %s", exc)
