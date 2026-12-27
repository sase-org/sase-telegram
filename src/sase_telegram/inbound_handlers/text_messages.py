"""Text-message router and stale feedback cleanup."""

from __future__ import annotations

from typing import Any
from sase_telegram import pending_actions, telegram_client
from sase_telegram.custom_commands import CustomCommand
from sase_telegram.group import Route
from sase.notification_gates.models import GateError
from sase_telegram.gate_flow import (
    clear_progress as clear_gate_progress,
    load_gate_view,
)
from sase_telegram.inbound import (
    load_awaiting_feedback,
    normalize_launch_macro_at_refs,
    process_text_message,
)
from sase_telegram.inbound_handlers.common import (
    _STALE_AWAITING_FEEDBACK_TEXT,
    _telegram_agent_launches_disabled,
    _message_chat_id,
    _configured_chat_id,
    _message_id,
    _resolve_response,
    _gate_error_answer_text,
    _send_confirmation,
    _clear_awaiting_feedback_entry,
)
from sase_telegram.inbound_handlers.group_messages import _message_text
from sase_telegram.inbound_handlers.project_context import _record_project_context
from sase_telegram.inbound_handlers.agent_launch import _launch_agent
from sase_telegram.inbound_handlers.questions import _handle_question_text_message
from sase_telegram.inbound_handlers.gate_input_steps import (
    _handle_gate_input_text_message,
)
from sase_telegram.inbound_handlers.typed_answers import _asked_for_typed_answer
from sase_telegram.inbound_handlers.commands import _handle_command

import logging

log = logging.getLogger(__name__)


#: Reply key of a group message that replies to nothing. It matches no prompt,
#: while ``None`` would match the only open one.
_NO_REPLY_KEY = ""


def _awaiting_feedback_prefix(reply_key: str | None) -> str | None:
    awaiting = load_awaiting_feedback(reply_key)
    if not isinstance(awaiting, dict):
        return None

    prefix = awaiting.get("prefix")
    if not isinstance(prefix, str) or not prefix:
        return None
    return prefix


def _pending_action_exists(prefix: str) -> bool:
    try:
        return pending_actions.get(prefix) is not None
    except Exception:
        log.warning(
            "Failed to load pending action for awaiting-feedback cleanup",
            exc_info=True,
        )
        return True


def _clear_stale_awaiting_feedback(reply_key: str | None) -> str | None:
    prefix = _awaiting_feedback_prefix(reply_key)
    if prefix is None or _pending_action_exists(prefix):
        return None

    _clear_awaiting_feedback_entry(reply_key, prefix)
    return prefix


def _send_stale_awaiting_feedback_reply(message: Any) -> None:
    chat_id = _message_chat_id(message) or _configured_chat_id()
    if chat_id is None:
        return

    kwargs: dict[str, Any] = {}
    message_id = _message_id(message)
    if message_id:
        kwargs["reply_to_message_id"] = message_id
    try:
        telegram_client.send_message(
            chat_id,
            _STALE_AWAITING_FEEDBACK_TEXT,
            **kwargs,
        )
    except Exception:
        log.warning("Failed to send stale feedback reply", exc_info=True)


def _is_decision_plan_feedback(action: Any, response: Any) -> bool:
    """Return whether *response* is feedback on a decision plan.

    Only the matched awaiting-feedback entry is cleared immediately; the
    pending action and gate progress stay until settlement edits the card.
    """
    try:
        selected = tuple(getattr(response, "selected_option_ids", ()) or ())
    except Exception:
        return False
    if "feedback" not in [str(s) for s in selected]:
        return False
    try:
        action_data = action.get("action_data") if isinstance(action, dict) else None
    except Exception:
        return False
    if not isinstance(action_data, dict):
        return False
    try:
        view = load_gate_view(action_data)
    except Exception:
        return False
    return bool(view.decisions)


def _replied_to_key(message: Any) -> str | None:
    """Return the ID of the message being replied to, which keys its prompt."""
    replied_to = getattr(message, "reply_to_message", None)
    message_id = getattr(replied_to, "message_id", None)
    return str(message_id) if message_id is not None else None


def _answers_prompt(message: Any) -> bool:
    """Return whether *message* replies to a prompt, open or already finished."""
    reply_key = _replied_to_key(message)
    if reply_key is not None and load_awaiting_feedback(reply_key) is not None:
        return True
    return _asked_for_typed_answer(getattr(message, "reply_to_message", None))


def _handle_text_message(
    message: Any,
    custom_commands: dict[str, CustomCommand] | None = None,
    routed: Route | None = None,
) -> None:
    """Handle a text message: command dispatch, feedback, or new agent launch.

    *routed* is set in a group. There the text no longer has the tag that
    chose this machine, and only a reply can answer a prompt.
    """
    text = _message_text(message) if routed is None else routed.text
    reply_key = _replied_to_key(message)
    if reply_key is None and routed is not None:
        reply_key = _NO_REPLY_KEY

    # Slash commands are user-visible commands even when an old two-step
    # feedback flow is still recorded.
    if text.startswith("/"):
        _clear_stale_awaiting_feedback(reply_key)
        if custom_commands is None:
            _handle_command(text, message)
        else:
            _handle_command(text, message, custom_commands)
        return

    stale_prefix = _clear_stale_awaiting_feedback(reply_key)
    if stale_prefix is not None and reply_key is not None:
        _send_stale_awaiting_feedback_reply(message)
        return

    if _handle_question_text_message(message, text, reply_key=reply_key):
        return

    if _handle_gate_input_text_message(message, text, reply_key=reply_key):
        return

    from sase_telegram.inbound import load_all_awaiting_feedback as _all_awaiting

    response = process_text_message(text, key=reply_key)
    if response is None and reply_key is None:
        try:
            pending_flows = _all_awaiting()
        except Exception:
            pending_flows = {}
        if isinstance(pending_flows, dict) and len(pending_flows) > 1:
            chat_id = _message_chat_id(message) or _configured_chat_id()
            if chat_id is not None:
                try:
                    telegram_client.send_message(
                        chat_id,
                        "Reply to the appropriate message to answer that prompt.",
                        reply_to_message_id=message.message_id,
                    )
                except Exception:
                    log.warning("Failed to send multi-prompt reply hint", exc_info=True)
            return
    if response is not None:
        action = pending_actions.get(response.notif_id_prefix)
        try:
            _resolve_response(response, action)
        except GateError as exc:
            chat_id = _message_chat_id(message) or _configured_chat_id()
            if chat_id is not None:
                telegram_client.send_message(
                    chat_id,
                    _gate_error_answer_text(exc),
                    reply_to_message_id=message.message_id,
                )
            if exc.code in {
                "already_answered",
                "gate_cancelled",
                "not_found",
            }:
                pending_actions.remove(response.notif_id_prefix)
                _clear_awaiting_feedback_entry(reply_key, response.notif_id_prefix)
            return
        # Clear only this answer's entries — leaves other concurrent flows
        # intact.
        _clear_awaiting_feedback_entry(reply_key, response.notif_id_prefix)
        if _is_decision_plan_feedback(action, response):
            # Decision-plan feedback settles later: keep the pending action
            # and progress (including the review message id) so the receipt
            # edits the original card even when source_message_id is null.
            # Generic gate behavior stays as it is.
            _send_confirmation(response, message.message_id)
            return
        pending_actions.remove(response.notif_id_prefix)
        action_data = action.get("action_data") if isinstance(action, dict) else None
        if isinstance(action_data, dict) and action_data.get("bundle_path"):
            try:
                clear_gate_progress(load_gate_view(action_data))
            except GateError:
                pass
        _send_confirmation(response, message.message_id)
        return

    if _asked_for_typed_answer(getattr(message, "reply_to_message", None)):
        # The reply box stays open on the phone after the prompt was answered
        # elsewhere. This text was meant for that prompt, not for an agent.
        _send_stale_awaiting_feedback_reply(message)
        return

    _launch_text(text, message)


def _launch_text(text: str, message: Any | None) -> None:
    """Launch a new agent with *text* as the prompt."""
    if _telegram_agent_launches_disabled():
        log.info("Ignoring Telegram text launch because agent launches are disabled")
        return

    text = normalize_launch_macro_at_refs(text)
    _record_project_context(text, message)
    _launch_agent(text)
