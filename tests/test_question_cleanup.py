"""Telegram question buttons across polls, with the real SASE pending store."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from telegram import ForceReply, InlineKeyboardMarkup

from group_machines import GROUP, message_update, tap_update
from inbound_namespace import INBOUND
from sase.notification_gates.service import create_gate
from sase.notifications import pending_actions as shared
from sase.notifications.models import Notification
from sase.notifications.store import load_notifications
from sase.user_question_actions import (
    UserQuestionActionContext,
    execute_user_question_response,
    user_question_gate_spec,
)
from sase_telegram import inbound, pending_actions
from sase_telegram.formatting import format_notification
from sase_telegram.inbound_handlers.dispatch import _dispatch_one_update
from sase_telegram.scripts.sase_tg_inbound import _run_post_poll_cleanup
from sase_telegram.scripts.sase_tg_outbound import _register_shared_transport

CHAT = str(GROUP)
CARD = 42
BOX = 43
COPY_VALUE = "Use the alternate route"


@pytest.fixture
def telegram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, join_group: Callable[[str], None]
) -> MagicMock:
    join_group("apollo")
    client = MagicMock()
    client.send_message.return_value = SimpleNamespace(message_id=BOX)
    monkeypatch.setattr(INBOUND, "telegram_client", client)
    monkeypatch.setattr(INBOUND, "_launch_agent", MagicMock())
    monkeypatch.setattr(INBOUND, "_show_seen", MagicMock())
    monkeypatch.setattr(INBOUND, "_MEDIA_GROUPS_PATH", tmp_path / "media.json")
    monkeypatch.setattr(INBOUND, "_GATE_KEYBOARD_CLEANUP_DIR", tmp_path / "cleanup")
    monkeypatch.setattr(inbound, "AWAITING_FEEDBACK_PATH", tmp_path / "awaiting.json")
    for module in (shared, pending_actions):
        monkeypatch.setattr(module, "PENDING_ACTIONS_PATH", tmp_path / "pending.json")
    return client


def _question(
    copy_text: str = COPY_VALUE,
    *,
    follow_up: dict[str, object] | None = None,
) -> tuple[Notification, Path, InlineKeyboardMarkup]:
    questions = [
        {
            "question": "Which route?",
            "options": [{"label": "Fast"}, {"label": "Safe"}],
            "copy": [{"label": "Alternate", "text": copy_text}],
        }
    ]
    if follow_up is not None:
        questions.append(follow_up)
    gate = create_gate(
        user_question_gate_spec(questions, session_id="telegram-cleanup")
    )
    [notification] = load_notifications()
    _, keyboard, _ = format_notification(notification)
    assert keyboard is not None
    pending_actions.add(
        notification.id[:8],
        {
            "notification_id": notification.id,
            "action": notification.action,
            "action_data": notification.action_data,
            "message_id": CARD,
            "chat_id": CHAT,
        },
    )
    _register_shared_transport(notification, CARD, CHAT)
    return notification, gate.response_path, keyboard


def _tap(keyboard: InlineKeyboardMarkup, label: str, message_id: int = CARD) -> None:
    [button] = [b for row in keyboard.inline_keyboard for b in row if b.text == label]
    assert isinstance(button.callback_data, str)
    update = tap_update(message_id=message_id, data=button.callback_data)
    assert _dispatch_one_update(update, {}) == "callback"


def test_open_question_keeps_its_buttons_and_accepts_a_tap(telegram: MagicMock) -> None:
    notification, path, keyboard = _question()
    buttons = [b for row in keyboard.inline_keyboard for b in row]
    assert [b.text for b in buttons] == ["Fast", "Safe", "💬 Custom", "📋 Alternate"]
    assert buttons[-1].copy_text.text == COPY_VALUE

    assert _run_post_poll_cleanup() == 0
    telegram.edit_message_reply_markup.assert_not_called()
    telegram.edit_message_text.assert_not_called()
    assert pending_actions.get(notification.id[:8]) is not None

    _tap(keyboard, "Safe")
    response = json.loads(path.read_text())
    assert response["source"] == "telegram"
    assert response["option_results"][0]["result"]["answers"] == [
        {"question": "Which route?", "selected": ["Safe"], "custom_feedback": None}
    ]
    assert pending_actions.get(notification.id[:8]) is None


@pytest.mark.parametrize("trigger", ["bundle files", "shared store"])
def test_external_resolution_dismisses_once(
    telegram: MagicMock, caplog: pytest.LogCaptureFixture, trigger: str
) -> None:
    notification, path, _ = _question()
    if trigger == "bundle files":
        execute_user_question_response(
            UserQuestionActionContext(notification.id, notification.action_data),
            {"answers": [{"question": "Which route?", "selected": ["Fast"]}]},
            source="tui",
        )
        assert path.exists()
    else:
        assert shared.mark_already_handled(notification.id, source="tui")
        assert not path.exists()

    with caplog.at_level(logging.INFO, logger="sase_telegram.scripts.sase_tg_inbound"):
        assert _run_post_poll_cleanup() == 1
        assert _run_post_poll_cleanup() == 0
    prefix = notification.id[:8]
    assert pending_actions.get(prefix) is None
    telegram.edit_message_reply_markup.assert_called_once_with(
        CHAT, CARD, reply_markup=None
    )
    [dismissal] = [message for message in caplog.messages if prefix in message]
    assert trigger in dismissal


def test_custom_keeps_only_copy_buttons_until_the_group_reply(
    telegram: MagicMock,
) -> None:
    notification, path, keyboard = _question()
    _tap(keyboard, "💬 Custom")
    assert isinstance(
        telegram.send_message.call_args.kwargs["reply_markup"], ForceReply
    )
    assert _run_post_poll_cleanup() == 0
    assert set(inbound.load_all_awaiting_feedback()) == {str(CARD), str(BOX)}
    [copy_button] = keyboard.inline_keyboard[-1]
    telegram.edit_message_reply_markup.assert_called_once_with(
        CHAT, CARD, reply_markup=InlineKeyboardMarkup([[copy_button]])
    )

    answer = f"@apollo {COPY_VALUE}\nOnly after 10:00, please."
    reply = message_update(answer, reply_to="apollo", reply_id=BOX)
    assert _dispatch_one_update(reply, {}) == "text"
    response = json.loads(path.read_text())
    assert response["source"] == "telegram"
    assert (
        response["option_results"][0]["result"]["answers"][0]["custom_feedback"]
        == answer
    )
    assert inbound.load_all_awaiting_feedback() == {}
    assert pending_actions.get(notification.id[:8]) is None
    INBOUND._launch_agent.assert_not_called()
    telegram.edit_message_text.assert_called_once()
    assert telegram.edit_message_text.call_args.args[:2] == (CHAT, CARD)
    assert telegram.edit_message_text.call_args.kwargs["reply_markup"] is None


def test_custom_only_offers_copies_for_the_current_question(
    telegram: MagicMock,
) -> None:
    _, _, first = _question(
        follow_up={
            "question": "Any notes?",
            "copy": [{"text": "Leave early"}, {"text": "Arrive late"}],
        }
    )
    second_id = 44
    telegram.send_message.return_value = SimpleNamespace(message_id=second_id)
    _tap(first, "Fast")
    second = telegram.send_message.call_args.kwargs["reply_markup"]
    telegram.send_message.return_value = SimpleNamespace(message_id=BOX)
    _tap(second, "💬 Custom", second_id)

    [row] = telegram.edit_message_reply_markup.call_args.kwargs[
        "reply_markup"
    ].inline_keyboard
    assert [button.copy_text.text for button in row] == ["Leave early", "Arrive late"]


def test_custom_without_eligible_copies_clears_keyboard(telegram: MagicMock) -> None:
    _, _, keyboard = _question("x" * 257)
    _tap(keyboard, "💬 Custom")
    telegram.edit_message_reply_markup.assert_called_once_with(
        CHAT, CARD, reply_markup=None
    )


def test_failed_reply_box_keeps_all_buttons(telegram: MagicMock) -> None:
    notification, _, keyboard = _question()
    telegram.send_message.side_effect = RuntimeError("Reply box unavailable")
    _tap(keyboard, "💬 Custom")
    assert _run_post_poll_cleanup() == 0
    telegram.send_message.assert_called_once()
    telegram.edit_message_reply_markup.assert_not_called()
    telegram.edit_message_text.assert_not_called()
    assert pending_actions.get(notification.id[:8]) is not None
