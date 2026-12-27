"""Tests for the check that a token belongs to this machine's bot."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from telegram.error import TimedOut

from sase_telegram import token_check
from sase_telegram.credentials import TelegramCredentialError
from sase_telegram.group import Group, GroupMachine, TelegramGroupConfigError
from sase_telegram.token_check import TelegramBotMismatchError, check_token

TOKEN = "42:very-secret"


def _group(me: str = "apollo", **bots: str) -> Group:
    names = {"athena": "sase_athena2_bot", "apollo": "sase_apollo_bot", **bots}
    machines = {
        name: GroupMachine(name=name, bot=bot, machine_name=name, host=name)
        for name, bot in names.items()
    }
    return Group(
        chat_id="-1001",
        owner_id="7",
        default="athena",
        machines=tuple(machines.values()),
        me=machines[me],
    )


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    stubs = SimpleNamespace(
        load_group=MagicMock(return_value=_group()),
        token=MagicMock(return_value=TOKEN),
        get_me=MagicMock(return_value=_bot("sase_apollo_bot")),
        store_notice=MagicMock(),
        path=tmp_path / "telegram" / "verified_bot.json",
    )
    monkeypatch.setattr(token_check, "load_group", stubs.load_group)
    monkeypatch.setattr(token_check, "get_bot_token", stubs.token)
    monkeypatch.setattr(token_check.telegram_client, "get_me", stubs.get_me)
    monkeypatch.setattr(token_check, "_store_privacy_notice", stubs.store_notice)
    monkeypatch.setattr(token_check, "verified_bot_path", lambda: stubs.path)
    return stubs


def _bot(username: str, *, reads_all: bool = True) -> SimpleNamespace:
    return SimpleNamespace(username=username, can_read_all_group_messages=reads_all)


def test_without_a_group_nothing_is_checked(stubs: SimpleNamespace) -> None:
    stubs.load_group.return_value = None

    check_token()

    stubs.token.assert_not_called()
    stubs.get_me.assert_not_called()
    assert not stubs.path.exists()


def test_good_token_is_remembered_without_its_secret(stubs: SimpleNamespace) -> None:
    stubs.get_me.return_value = _bot("SASE_Apollo_Bot")

    for _run in range(5):
        check_token()

    stubs.get_me.assert_called_once_with()
    assert json.loads(stubs.path.read_text()) == {
        "version": 1,
        "bot_id": "42",
        "bot": "sase_apollo_bot",
    }
    assert [p.name for p in stubs.path.parent.iterdir()] == [stubs.path.name]


def test_wrong_token_names_both_bots_and_is_never_remembered(
    stubs: SimpleNamespace,
) -> None:
    stubs.get_me.return_value = _bot("sase_athena2_bot")

    for _run in range(2):
        with pytest.raises(TelegramBotMismatchError) as exc:
            check_token()

    message = str(exc.value)
    assert "belongs to @sase_athena2_bot, the bot for athena" in message
    assert "apollo is @sase_apollo_bot" in message
    assert "very-secret" not in message
    assert isinstance(exc.value, TelegramCredentialError)
    assert stubs.get_me.call_count == 2
    assert not stubs.path.exists()


def test_unlisted_bot_is_refused(stubs: SimpleNamespace) -> None:
    stubs.get_me.return_value = _bot("old_private_bot")

    with pytest.raises(TelegramBotMismatchError, match="@old_private_bot, but"):
        check_token()


@pytest.mark.parametrize("change", ["token", "config"])
def test_new_token_or_new_config_is_checked_again(
    stubs: SimpleNamespace, change: str
) -> None:
    check_token()
    if change == "token":
        stubs.token.return_value = "43:other"
        stubs.get_me.return_value = _bot("sase_athena2_bot")
    else:
        stubs.load_group.return_value = _group(apollo="renamed_bot")

    with pytest.raises(TelegramBotMismatchError):
        check_token()

    assert stubs.get_me.call_count == 2


@pytest.mark.parametrize("content", ["", "{", "[]", '{"version": 0}'])
def test_unusable_record_is_replaced(stubs: SimpleNamespace, content: str) -> None:
    stubs.path.parent.mkdir()
    stubs.path.write_text(content)

    check_token()

    stubs.get_me.assert_called_once_with()
    assert json.loads(stubs.path.read_text())["bot_id"] == "42"


def test_unwritable_record_does_not_stop_a_good_token(
    stubs: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    stubs.path.parent.write_text("a file where the directory belongs")

    check_token()
    check_token()

    assert stubs.get_me.call_count == 2
    assert "Could not remember the checked Telegram bot" in caplog.text


@pytest.mark.parametrize("error", [TimedOut(), TelegramGroupConfigError("broken")])
def test_an_unfinished_check_is_not_a_pass(
    stubs: SimpleNamespace, error: Exception
) -> None:
    failing = stubs.get_me if isinstance(error, TimedOut) else stubs.load_group
    failing.side_effect = error

    with pytest.raises(type(error)):
        check_token()

    assert not stubs.path.exists()


def test_privacy_mode_warns_once_and_keeps_going(
    stubs: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    stubs.get_me.return_value = _bot("sase_apollo_bot", reads_all=False)

    with caplog.at_level(logging.WARNING):
        for _run in range(3):
            check_token()

    stubs.store_notice.assert_called_once_with(
        "sase_apollo_bot", "telegram-privacy-mode:42"
    )
    assert caplog.text.count("Privacy mode is on") == 1


def test_failed_privacy_notice_does_not_stop_telegram(
    stubs: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    stubs.get_me.return_value = _bot("sase_apollo_bot", reads_all=False)
    stubs.store_notice.side_effect = OSError("disk full")

    check_token()

    assert "disk full" in caplog.text


_REAL_STORE_PRIVACY_NOTICE = token_check._store_privacy_notice


def test_privacy_notice_says_how_to_fix_it(monkeypatch: pytest.MonkeyPatch) -> None:
    upsert = MagicMock()
    monkeypatch.setattr("sase.notifications.store.upsert_notification", upsert)

    _REAL_STORE_PRIVACY_NOTICE("sase_apollo_bot", "telegram-privacy-mode:42")

    (notification,) = upsert.call_args.args
    assert notification.sender == "telegram"
    assert notification.dedup_key == "telegram-privacy-mode:42"
    assert "@sase_apollo_bot" in notification.notes[0]
    assert "/setprivacy" in notification.notes[1]
