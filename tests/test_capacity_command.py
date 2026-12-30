"""Route real commands and button data without contacting Telegram."""

from dataclasses import replace
from datetime import UTC
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from inbound_namespace import INBOUND as inbound
from sase_telegram.custom_commands import RESERVED_COMMAND_NAMES
from sase_telegram.inbound_handlers.callbacks import _handle_callback
from sase_telegram.inbound_handlers.commands import _handle_command, _SLASH_COMMANDS


@pytest.fixture
def client(monkeypatch):
    fake = Mock()
    monkeypatch.setattr(inbound, "telegram_client", fake)
    monkeypatch.setattr(inbound.credentials, "get_chat_id", lambda: "configured")
    monkeypatch.setattr(inbound, "_display_timezone", lambda: UTC)
    monkeypatch.setattr(inbound, "refresh_project_display_snapshot", Mock())
    return fake


def _button(delivery):
    assert delivery.kwargs["parse_mode"] == "HTML"
    ((button,),) = delivery.kwargs["reply_markup"].inline_keyboard
    assert button.text == "🔄 Refresh"
    assert button.callback_data == "capacity:card:refresh"
    return button.callback_data


def _tap(data="capacity:card:refresh", chat_id=7, message_id=42):
    return SimpleNamespace(
        id="tap",
        data=data,
        message=SimpleNamespace(chat_id=chat_id, message_id=message_id),
    )


def test_reserved_and_registered():
    assert "capacity" in RESERVED_COMMAND_NAMES
    i = _SLASH_COMMANDS.index(
        ("capacity", "Show free capacity, what uses it, and the queue")
    )
    assert _SLASH_COMMANDS[i - 1][0] == "usage"
    assert _SLASH_COMMANDS[i + 1][0] == "update"


def test_private_command_and_actual_refresh_button(client, capacity_scan):
    _handle_command("/capacity", message=SimpleNamespace(chat_id=7))
    client.send_message.assert_called_once()
    sent = client.send_message.call_args
    assert sent.args[0] == "7"
    assert sent.args[1].startswith("🔋 <b>Capacity</b> · local-runner\n")
    assert "🟢 8 units free" in sent.args[1]
    assert "<code>░░ ░░ ░░ ░░ ░░ ░░ ░░ ░░</code>" in sent.args[1]
    capacity_scan.assert_called_once_with(force_rescan=True)
    inbound.refresh_project_display_snapshot.assert_called_once_with()

    capacity_scan.return_value = replace(capacity_scan.return_value, computed_at=3601)
    _handle_callback(_tap(_button(sent)), {})
    assert capacity_scan.call_args_list == [call(force_rescan=True)] * 2
    assert inbound.refresh_project_display_snapshot.call_count == 2
    client.send_message.assert_called_once()
    client.edit_message_text.assert_called_once()
    edited = client.edit_message_text.call_args
    assert edited.args[:2] == ("7", 42)
    assert edited.args[2].endswith("Checked 01:00:01</i>")
    assert _button(edited) == _button(sent)
    client.answer_callback_query.assert_called_once_with("tap", "Refreshed")
    assert client.method_calls[-1] == call.answer_callback_query("tap", "Refreshed")


@pytest.mark.parametrize("arg", ["", "athena", "unknown"])
def test_group_name_and_configured_chat_fallback(
    client, capacity_scan, join_group, arg
):
    join_group("athena")
    _handle_command(f"/capacity {arg}")
    capacity_scan.assert_called_once_with(force_rescan=True)
    sent = client.send_message.call_args
    assert sent.args[0] == "configured"
    assert sent.args[1].startswith("🔋 <b>Capacity</b> · athena\n")
    _button(sent)


@pytest.mark.parametrize(
    ("arg", "expected"),
    [
        ("apollo", "This is athena. Send <code>@apollo /capacity</code> for apollo."),
        (
            "@SASE_APOLLO_bot",
            "This is athena. Send <code>@apollo /capacity</code> for apollo.",
        ),
        ("all", "Send <code>@all /capacity</code> for every machine."),
        ("@ALL", "Send <code>@all /capacity</code> for every machine."),
    ],
)
def test_misplaced_machine_hint_before_scan(
    client, capacity_scan, join_group, arg, expected
):
    join_group("athena")
    _handle_command(
        f"/capacity {arg}", message=SimpleNamespace(chat_id=7, message_id=42)
    )
    client.send_message.assert_called_once_with(
        "7", expected, parse_mode="HTML", reply_to_message_id=42
    )
    capacity_scan.assert_not_called()
    inbound.refresh_project_display_snapshot.assert_not_called()


def test_command_leaves_exceptions_to_dispatcher(client, capacity_scan):
    capacity_scan.side_effect = RuntimeError("scan failed")
    with pytest.raises(RuntimeError, match="scan failed"):
        _handle_command("/capacity")
    client.send_message.assert_not_called()


@pytest.mark.parametrize(
    ("tap", "answer"),
    [
        (_tap("capacity:card:other"), "Invalid capacity action"),
        (_tap(message_id=None), "Couldn't find the capacity card"),
        (_tap(chat_id=None), "Couldn't find the capacity card"),
    ],
)
def test_invalid_tap_stops_before_scan(client, capacity_scan, monkeypatch, tap, answer):
    monkeypatch.setattr(inbound.credentials, "get_chat_id", lambda: None)
    _handle_callback(tap, {})
    capacity_scan.assert_not_called()
    assert client.method_calls == [call.answer_callback_query("tap", answer)]


def test_failed_refresh_keeps_card(client, capacity_scan):
    capacity_scan.side_effect = ValueError("scan failed")
    _handle_callback(_tap(), {})
    capacity_scan.assert_called_once_with(force_rescan=True)
    assert client.method_calls == [
        call.answer_callback_query("tap", "Couldn't read capacity")
    ]


@pytest.mark.parametrize("resend_fails", [False, True])
def test_resend_same_card_once_after_failed_edit(
    client, capacity_scan, join_group, resend_fails
):
    join_group("apollo")
    client.edit_message_text.side_effect = RuntimeError("edit failed")
    if resend_fails:
        client.send_message.side_effect = RuntimeError("send failed")
    _handle_callback(_tap(), {})
    capacity_scan.assert_called_once_with(force_rescan=True)
    client.edit_message_text.assert_called_once()
    edit = client.edit_message_text.call_args
    assert edit.args[:2] == ("7", 42)
    assert edit.args[2].startswith("🔋 <b>Capacity</b> · apollo\n")
    client.send_message.assert_called_once_with("7", edit.args[2], **edit.kwargs)
    assert _button(client.send_message.call_args) == _button(edit)
    answer = "Couldn't send capacity" if resend_fails else "Refreshed"
    client.answer_callback_query.assert_called_once_with("tap", answer)
    assert client.method_calls[-1] == call.answer_callback_query("tap", answer)
