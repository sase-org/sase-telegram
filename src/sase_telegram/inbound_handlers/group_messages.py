"""Messages in the shared group: routing facts, short answers and the 👀.

Every machine sees every group message. What Telegram showed this bot is
turned into the facts :func:`sase_telegram.group.route` decides on, and only
the machine that acts uses the rest of this module.
"""

from __future__ import annotations

from dataclasses import replace
import html
import threading
from typing import Any
from sase_telegram import telegram_client
from sase_telegram.group import (
    ALL_COMMANDS,
    ALL_TAG,
    Group,
    MessageFacts,
    Route,
    Verdict,
    route,
)
from sase_telegram.inbound import reconstruct_code_markers
from sase_telegram.machine_status import is_offline

import logging

log = logging.getLogger(__name__)


#: The reaction that means "this machine has your message".
_SEEN_EMOJI = "👀"


def _message_text(message: Any) -> str:
    """Return a message's text or caption with its code markers rebuilt.

    Telegram's formatting offsets count a leading tag, so the markers have to
    be rebuilt before the tag is removed.
    """
    text = getattr(message, "text", None)
    if text:
        return reconstruct_code_markers(text, getattr(message, "entities", None))
    return reconstruct_code_markers(
        getattr(message, "caption", None) or "",
        getattr(message, "caption_entities", None),
    )


def _message_facts(message: Any) -> MessageFacts:
    """Return what the routing rules need to know about *message*."""
    replied_to = getattr(message, "reply_to_message", None)
    author = getattr(replied_to, "from_user", None)
    return MessageFacts(
        text=_message_text(message),
        is_reply=replied_to is not None,
        replied_to_username=getattr(author, "username", None),
        has_thread_id=getattr(message, "message_thread_id", None) is not None,
        has_media=bool(
            getattr(message, "photo", None) or getattr(message, "document", None)
        ),
    )


def _route_message(
    facts: MessageFacts, group: Group, *, answers_prompt: bool = False
) -> Route:
    """Decide what this machine does with one group message.

    A reply keeps its whole text, because it may be the answer to a prompt.
    When it isn't one, a tag that names this machine is only an address, so
    it is removed like the tag of any other message.
    """
    routed = route(facts, group)
    if facts.is_reply and routed.verdict is Verdict.MINE and not answers_prompt:
        unreplied = route(replace(facts, is_reply=False, has_thread_id=False), group)
        if unreplied.tag == group.me.name:
            return unreplied
    return routed


def _send_group_reply(chat_id: str, message_id: int | None, text: str) -> None:
    """Answer one message with a line of HTML; a failed send is only logged."""
    try:
        telegram_client.send_message(
            chat_id, text, parse_mode="HTML", reply_to_message_id=message_id or None
        )
    except Exception:
        log.warning("Failed to answer a Telegram group message", exc_info=True)


def _explain_nothing_ran(
    routed: Route,
    facts: MessageFacts,
    group: Group,
    *,
    chat_id: str,
    message_id: int | None,
) -> bool:
    """Answer a message that this machine takes but that names no work.

    Returns False when there is work to do, without sending anything.
    """
    if routed.verdict is Verdict.UNKNOWN_NAME:
        names = ", ".join(f"<code>@{machine.name}</code>" for machine in group.machines)
        text = (
            f"No machine is called <code>@{html.escape(routed.tag or '')}</code>, "
            f"so nothing ran. The names are {names}."
        )
    elif routed.verdict is Verdict.REFUSED_ALL:
        *first, last = [
            f"<code>@{ALL_TAG} {command}</code>" for command in sorted(ALL_COMMANDS)
        ]
        accepted = f"{', '.join(first)} and {last}"
        text = f"Nothing ran. Only {accepted} go to every machine."
    elif routed.tag is not None and not routed.text.strip() and not facts.has_media:
        text = (
            "Nothing ran. Put your request after the tag, for example "
            f"<code>@{group.me.name} fix the flaky test</code>"
        )
    else:
        return False
    _send_group_reply(chat_id, message_id, text)
    return True


def _explain_asleep(
    routed: Route, group: Group, *, chat_id: str, message_id: int | None
) -> None:
    """Say so when a message is tagged for a machine that is offline.

    That machine can't answer for itself yet, so the default machine does.
    """
    if not group.is_default or routed.tag is None:
        return
    machine = group.machine_for_tag(routed.tag)
    if machine is None or not is_offline(machine.host):
        return
    _send_group_reply(
        chat_id,
        message_id,
        f"{machine.name.capitalize()} is asleep. It will get this when it wakes, "
        "unless that takes more than 24 hours.",
    )


def _point_to_group(group: Group, *, chat_id: str, message_id: int | None) -> None:
    """Answer a message in the owner's old private chat with this bot."""
    start = "" if group.is_default else f", starting with <code>@{group.me.name}</code>"
    _send_group_reply(
        chat_id,
        message_id,
        "Nothing ran, because this bot now works in the shared group. "
        f"Send your message there{start}.",
    )


def _show_seen(chat_id: str, message_id: int | None) -> None:
    """React with 👀, so the owner sees which machine has the message.

    One try on its own thread: a slow or failing reaction must neither delay
    the work nor stop it.
    """
    if not message_id:
        return
    try:
        threading.Thread(
            target=_send_seen_reaction,
            args=(chat_id, message_id),
            name="telegram-seen-reaction",
            daemon=True,
        ).start()
    except RuntimeError:
        log.warning("Could not start the Telegram reaction", exc_info=True)


def _send_seen_reaction(chat_id: str, message_id: int) -> None:
    try:
        telegram_client.set_message_reaction(chat_id, message_id, _SEEN_EMOJI)
    except Exception as exc:
        log.warning("Could not react to Telegram message %d: %s", message_id, exc)
