"""Per-update routing and poll-and-dispatch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from sase_telegram import pending_actions, telegram_client
from sase_telegram.credentials import TelegramCredentialError
from sase_telegram.custom_commands import CustomCommand
from sase_telegram.group import Group, Route, load_group
from sase_telegram.inbound import save_offset
from sase_telegram.inbound_handlers.common import (
    _configured_chat_id,
    _message_chat_id,
    _message_id,
    _reply_dispatch_failure,
    _telegram_agent_launches_disabled,
)
from sase_telegram.inbound_handlers.group_messages import (
    _explain_asleep,
    _explain_nothing_ran,
    _message_facts,
    _point_to_group,
    _route_message,
    _show_seen,
)
from sase_telegram.inbound_handlers.late_messages import (
    _ask_about_late_message,
    _is_late,
    _sent_at,
)
from sase_telegram.inbound_handlers.images import (
    _media_group_id,
    _media_group_item_from_message,
    _message_caption,
    _stage_media_group_image,
    _handle_photo_message,
    _handle_document_image,
)
from sase_telegram.inbound_handlers.commands import _command_asks_when_late
from sase_telegram.inbound_handlers.callbacks import _handle_callback
from sase_telegram.inbound_handlers.text_messages import (
    _answers_prompt,
    _handle_text_message,
)

import logging

log = logging.getLogger(__name__)


def _sender_id(source: Any) -> str | None:
    """Return who sent a message or tapped a button."""
    user_id = getattr(getattr(source, "from_user", None), "id", None)
    return str(user_id) if user_id is not None else None


def _update_is_allowed(update: Any, group: Group | None) -> bool:
    """Return whether *update* comes from the right chat and the right person.

    Any Telegram account that discovers the bot can message or tap a
    callback button on it; nothing before this checked identity, so every
    handler -- including agent launch -- was reachable by a stranger.

    A private chat has the ID of its only member. A group has members, so
    there the sender has to be the owner. The owner's private chat with this
    bot stays allowed, because buttons sent before the move to the group
    still work.

    When the configured chat id itself cannot be resolved there is nothing
    trustworthy to compare against, so every update is rejected: fail
    closed rather than letting strangers through unfiltered.
    """
    callback_query = update.callback_query
    message = update.message
    if callback_query is None and message is None:
        return True
    source = message if callback_query is None else callback_query
    chat_id = _message_chat_id(
        message if callback_query is None else getattr(callback_query, "message", None)
    )

    if group is not None:
        return _sender_id(source) == group.owner_id and chat_id in {
            group.chat_id,
            group.owner_id,
        }

    configured = _configured_chat_id()
    if configured is None:
        log.warning(
            "Rejecting Telegram update (update_id=%d) because the chat id "
            "is not configured",
            getattr(update, "update_id", -1),
        )
        return False
    if callback_query is not None and _sender_id(callback_query) != configured:
        return False
    return chat_id == configured


def _message_kind(message: Any) -> str:
    """Return the summary bucket of a message."""
    if message.photo:
        return "photo"
    document = message.document
    if document and document.mime_type and document.mime_type.startswith("image/"):
        return "document"
    return "text" if message.text else "unsupported"


def _dispatch_one_update(
    update: Any, custom_commands: dict[str, CustomCommand] | None
) -> str | None:
    """Process one Telegram update; return its summary bucket, if any.

    Reloads pending actions fresh for each callback instead of sharing one
    snapshot across a whole poll batch, since the long-poll receiver can
    return much larger batches than the old zero-timeout poll ever did --
    a stale batch-start snapshot would make a later update in the same
    batch miss an action removed by an earlier one.
    """
    try:
        group = load_group()
    except TelegramCredentialError as exc:
        log.warning(
            "Rejecting Telegram update (update_id=%d): %s", update.update_id, exc
        )
        return None
    if not _update_is_allowed(update, group):
        log.warning(
            "Rejecting Telegram update from an unauthorized chat or sender "
            "(update_id=%d)",
            update.update_id,
        )
        return None
    if update.callback_query:
        log.info("Processing callback (update_id=%d)", update.update_id)
        _handle_callback(update.callback_query, pending_actions.list_all())
        return "callback"
    if update.message:
        return _dispatch_message(
            update.update_id, update.message, custom_commands, group
        )
    return None


def _asks_when_late(
    kind: str,
    text: str,
    group: Group,
    *,
    answers_prompt: bool,
    custom_commands: dict[str, CustomCommand] | None,
) -> bool:
    """Return whether a message would start or stop something.

    An answer to a prompt runs right away: the prompt itself refuses an answer
    that comes too late.
    """
    if kind == "text":
        if text.startswith("/"):
            return _command_asks_when_late(text, group, custom_commands)
        if answers_prompt:
            return False
    return not _telegram_agent_launches_disabled()


def _ask_to_run(message: Any, kind: str, routed: Route, *, sent_at: float) -> None:
    """Ask about a late message, keeping its photo for when it runs."""
    text = routed.text
    items = []
    if kind != "text":
        text = _message_caption(message, routed) or ""
        item = _media_group_item_from_message(message, kind)
        if item is None:
            raise ValueError("the image has no file")
        items = [item]
    _ask_about_late_message(
        str(_message_chat_id(message)),
        _message_id(message),
        sent_at=sent_at,
        text=text,
        items=items,
    )


def _dispatch_message(
    update_id: int,
    message: Any,
    custom_commands: dict[str, CustomCommand] | None,
    group: Group | None,
) -> str | None:
    """Handle one allowed message; return its summary bucket.

    In a group every machine gets here with the same message. Returns ``None``
    on the machines that leave it to another one, which stay silent.
    """
    kind = _message_kind(message)
    if kind in {"photo", "document"} and _media_group_id(message):
        # An album is decided once it is complete (see _claim_media_group).
        log.info("Staging grouped %s message", kind)
        try:
            _stage_media_group_image(message, kind)
        except Exception as exc:
            if group is None:
                _reply_dispatch_failure(message, exc)
            raise
        return kind

    routed: Route | None = None
    answers_prompt = False
    if group is not None:
        chat_id = _message_chat_id(message)
        message_id = _message_id(message)
        if chat_id != group.chat_id:
            log.info("Pointing to the group (update_id=%d)", update_id)
            _point_to_group(group, chat_id=str(chat_id), message_id=message_id)
            return kind
        if kind == "unsupported":
            log.info("Skipping unsupported message type (update_id=%d)", update_id)
            return kind
        facts = _message_facts(message)
        answers_prompt = kind == "text" and _answers_prompt(message)
        routed = _route_message(facts, group, answers_prompt=answers_prompt)
        if not routed.acts:
            log.info("Leaving a message to another machine (update_id=%d)", update_id)
            _explain_asleep(routed, group, chat_id=chat_id, message_id=message_id)
            return None
        if _explain_nothing_ran(
            routed, facts, group, chat_id=chat_id, message_id=message_id
        ):
            log.info("Explained why nothing ran (update_id=%d)", update_id)
            return kind

    try:
        if group is not None and routed is not None:
            sent_at = _sent_at(message)
            if _is_late(sent_at) and _asks_when_late(
                kind,
                routed.text,
                group,
                answers_prompt=answers_prompt,
                custom_commands=custom_commands,
            ):
                log.info("Asking about a late message (update_id=%d)", update_id)
                _ask_to_run(message, kind, routed, sent_at=sent_at)
                return kind
            _show_seen(group.chat_id, _message_id(message))
        if kind == "photo":
            log.info("Processing photo message")
            _handle_photo_message(message, routed)
        elif kind == "document":
            log.info("Processing document image: %s", message.document.file_name)
            _handle_document_image(message, routed)
        elif kind == "text":
            log.info("Processing text message (update_id=%d)", update_id)
            _handle_text_message(message, custom_commands, routed)
        else:
            log.info("Skipping unsupported message type (update_id=%d)", update_id)
    except Exception as exc:
        _reply_dispatch_failure(message, exc)
        raise
    return kind


@dataclass(frozen=True)
class _PollResult:
    updates: list[Any]
    next_offset: int | None
    counts: dict[str, int]


def _poll_and_dispatch_updates(
    offset: int | None,
    *,
    timeout: int,
    custom_commands: dict[str, CustomCommand] | None,
) -> _PollResult:
    """Fetch one batch of updates and dispatch each, durably, in order.

    The offset advances after each update finishes (successfully or with a
    caught, logged error) instead of once for the whole batch, so a killed
    receiver never silently loses an update that arrived but was not yet
    claimed -- redelivery on restart resumes at exactly the first update
    this process never got to. A single update whose handler raises is
    logged and skipped (offset still advances past it) rather than wedging
    every later update behind it forever, matching a real process crash's
    effective behavior today.
    """
    updates = telegram_client.get_updates(offset=offset, timeout=timeout)
    return _dispatch_fetched_updates(
        updates, offset=offset, custom_commands=custom_commands
    )


def _dispatch_fetched_updates(
    updates: list[Any],
    *,
    offset: int | None,
    custom_commands: dict[str, CustomCommand] | None,
) -> _PollResult:
    """Dispatch an already-fetched batch, advancing the offset per update."""
    counts = {"callback": 0, "text": 0, "photo": 0, "document": 0, "unsupported": 0}
    next_offset: int | None = None
    if updates:
        log.info("Received %d update(s) (offset=%s)", len(updates), offset)
        for update in updates:
            try:
                bucket = _dispatch_one_update(update, custom_commands)
            except Exception:
                log.warning(
                    "Failed to process Telegram update_id=%d",
                    update.update_id,
                    exc_info=True,
                )
                bucket = None
            if bucket is not None:
                counts[bucket] += 1
            next_offset = update.update_id + 1
            save_offset(next_offset)
    return _PollResult(updates=updates, next_offset=next_offset, counts=counts)
