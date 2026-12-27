"""Waiting for the user to type an answer, with a reply box in the group.

In the private chat, the next message answers the prompt. In the shared group,
only a reply does: unreplied text is an ordinary message for some machine. So
there the bot also opens Telegram's reply box, which makes the next message a
reply without the user having to pick the card.
"""

from __future__ import annotations

from typing import Any

from telegram import ForceReply

from sase_telegram import telegram_client
from sase_telegram.formatting import REPLY_REQUEST
from sase_telegram.group import load_group
from sase_telegram.inbound import save_awaiting_feedback
from sase_telegram.inbound_handlers.common import _answer_callback

import logging

log = logging.getLogger(__name__)


def _await_typed_answer(
    callback_query: Any | None,
    prefix: str,
    action_info: dict[str, Any],
    *,
    wanted: str,
    private_toast: str,
    card_chat_id: str | None,
    card_message_id: int | None,
) -> bool:
    """Record that *prefix* waits for typed text, and ask the user for it.

    *wanted* names the text, such as ``"feedback"``. In the group, a reply to
    the card or to the reply box completes the answer. Returns whether the
    user was asked; if not, the card should keep its buttons for another try.
    """
    group = load_group()
    # A card from before the group is still in the private chat. Text sent
    # there runs nothing, and its message ID may belong to another message in
    # the group, so only the reply box can take the answer.
    card_is_here = group is None or card_chat_id == group.chat_id
    if card_is_here:
        key = str(card_message_id) if card_message_id is not None else prefix
        save_awaiting_feedback(key, prefix, action_info)
    if group is None:
        _answer_callback(callback_query, private_toast)
        return True

    where = "" if card_is_here else " in the group"
    _answer_callback(callback_query, f"Reply{where} with your {wanted}")
    try:
        box = telegram_client.send_message(
            group.chat_id,
            f"✍️ {REPLY_REQUEST} with your {wanted}.",
            reply_markup=ForceReply(input_field_placeholder=f"Your {wanted}"),
            reply_to_message_id=card_message_id if card_is_here else None,
        )
    except Exception:
        log.warning("Failed to open a Telegram reply box", exc_info=True)
        return False
    save_awaiting_feedback(str(box.message_id), prefix, action_info)
    return True


def _asked_for_typed_answer(message: Any | None) -> bool:
    """Return whether *message* is a bot's prompt that asked for a reply."""
    if not getattr(getattr(message, "from_user", None), "is_bot", False):
        return False
    text = getattr(message, "text", None)
    return isinstance(text, str) and REPLY_REQUEST in text.rpartition("\n")[2]
