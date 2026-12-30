"""Telegram /capacity command and in-place refresh."""

from __future__ import annotations

import logging
from typing import Any

from sase.core.runner_slots import capacity_view, machine_capacity_report
from sase.project_display_names import refresh_project_display_snapshot
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from sase_telegram import credentials, telegram_client
from sase_telegram.agent_format import html_escape
from sase_telegram.callback_data import encode
from sase_telegram.capacity_format import build_capacity_card
from sase_telegram.group import ALL_TAG, Group, load_group
from sase_telegram.inbound_handlers.common import (
    _answer_callback,
    _callback_chat_id,
    _callback_origin_message_id,
    _display_timezone,
    _message_chat_id,
)
from sase_telegram.inbound_handlers.group_messages import _send_group_reply

log = logging.getLogger(__name__)

_REFRESH = InlineKeyboardMarkup(
    [
        [
            InlineKeyboardButton(
                "🔄 Refresh", callback_data=encode("capacity", "card", "refresh")
            )
        ]
    ]
)


def _capacity_card(group: Group | None) -> str:
    report = machine_capacity_report(force_rescan=True)
    view = capacity_view(report)
    refresh_project_display_snapshot()
    return build_capacity_card(
        view,
        machine=group.me.name if group else report.machine,
        tzinfo=_display_timezone(),
    )


def _address_hint(group: Group, args: str) -> str | None:
    tag = args.strip().removeprefix("@")
    if tag.casefold() == ALL_TAG:
        return "Send <code>@all /capacity</code> for every machine."
    target = group.machine_for_tag(tag)
    if target is None or target == group.me:
        return None
    name = html_escape(target.name)
    return f"This is {html_escape(group.me.name)}. Send <code>@{name} /capacity</code> for {name}."


def _send_card(chat_id: str, card: str) -> None:
    telegram_client.send_message(
        chat_id, card, parse_mode="HTML", reply_markup=_REFRESH
    )


def _handle_capacity_command(args: str = "", message: Any | None = None) -> None:
    group = load_group()
    chat_id = _message_chat_id(message) or credentials.get_chat_id()
    if group and args and (hint := _address_hint(group, args)):
        _send_group_reply(chat_id, getattr(message, "message_id", None), hint)
        return
    _send_card(chat_id, _capacity_card(group))


def _handle_capacity_callback(callback_query: Any, choice: str) -> None:
    if choice != "refresh":
        _answer_callback(callback_query, "Invalid capacity action")
        return
    chat_id = _callback_chat_id(callback_query, None)
    message_id = _callback_origin_message_id(callback_query, None)
    if not chat_id or not message_id:
        _answer_callback(callback_query, "Couldn't find the capacity card")
        return

    try:
        card = _capacity_card(load_group())
    except Exception:
        log.exception("Failed to build /capacity card")
        _answer_callback(callback_query, "Couldn't read capacity")
        return
    try:
        telegram_client.edit_message_text(
            chat_id, message_id, card, parse_mode="HTML", reply_markup=_REFRESH
        )
    except Exception:
        log.warning("Failed to edit /capacity card", exc_info=True)
        try:
            _send_card(chat_id, card)
        except Exception:
            log.exception("Failed to resend /capacity card")
            _answer_callback(callback_query, "Couldn't send capacity")
            return
    _answer_callback(callback_query, "Refreshed")
