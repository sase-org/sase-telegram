"""Tests for ``sase telegram doctor``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import json
import os
from pathlib import Path
import time
import tomllib
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from telegram.error import BadRequest, Forbidden, InvalidToken, TimedOut

from sase_telegram import credentials, doctor, inbound, rate_limit, sase_command
from sase_telegram import group as group_module

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "42:very-secret"
GROUP_CHAT = "-1001234567890"

JoinGroup = Callable[[str], None]


@pytest.fixture
def telegram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, join_group: JoinGroup
) -> Iterator[MagicMock]:
    """A healthy apollo; tests break one thing each."""
    client = MagicMock(spec=["get_me", "get_chat_member"])
    client.get_me.return_value = _bot("sase_apollo_bot")
    client.get_chat_member.return_value = SimpleNamespace(status="member")
    monkeypatch.setattr(doctor, "telegram_client", client)
    monkeypatch.setattr(doctor, "get_machine_name", lambda: "apollo")
    monkeypatch.setenv("SASE_TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(inbound, "UPDATE_OFFSET_PATH", tmp_path / "offset")
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_PATH", tmp_path / "rate.json")
    monkeypatch.setenv("COLUMNS", "300")
    credentials.get_bot_token.cache_clear()
    join_group("apollo")
    yield client
    credentials.get_bot_token.cache_clear()


def _bot(username: str, *, reads_all: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=42, username=username, can_read_all_group_messages=reads_all
    )


def _report(capsys: pytest.CaptureFixture[str], *, exit_code: int) -> str:
    assert sase_command.main(["doctor"]) == exit_code
    return capsys.readouterr().out


@pytest.mark.usefixtures("telegram")
def test_healthy_machine(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    now = time.time()
    inbound.save_offset(1001)
    os.utime(tmp_path / "offset", (now - 130, now - 130))
    (tmp_path / "rate.json").write_text(json.dumps([now - 7300, now - 3600]))
    before = sorted(p.name for p in tmp_path.iterdir())

    report = _report(capsys, exit_code=0)

    lines = [line.split(maxsplit=1) for line in report.splitlines()[1:]]
    assert report.startswith("Telegram on apollo\n")
    assert [line[0] for line in lines] == ["✓", "✓", "✓", "·", "·"]
    assert "@sase_apollo_bot, the bot for apollo" in report
    assert f"In the group {GROUP_CHAT}" in report
    assert "Can read every message" in report
    assert "2m 1" in report and "(update 1000)" in report
    assert "1h ago" in report
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_asks_about_its_own_bot_in_the_group(telegram: MagicMock) -> None:
    doctor.examine()
    telegram.get_chat_member.assert_called_once_with(GROUP_CHAT, 42)


@pytest.mark.usefixtures("telegram")
def test_fresh_machine(capsys: pytest.CaptureFixture[str]) -> None:
    assert _report(capsys, exit_code=0).count("None yet") == 2


@pytest.mark.parametrize("username", ["sase_athena2_bot", "someone_else_bot"])
def test_another_bots_token(
    telegram: MagicMock, capsys: pytest.CaptureFixture[str], username: str
) -> None:
    telegram.get_me.return_value = _bot(username)
    report = _report(capsys, exit_code=1)
    assert f"belongs to @{username}" in report
    assert "apollo is @sase_apollo_bot" in report


@pytest.mark.parametrize("failure", [BadRequest("Chat not found"), Forbidden("kicked")])
def test_bot_outside_the_group(
    telegram: MagicMock, capsys: pytest.CaptureFixture[str], failure: Exception
) -> None:
    telegram.get_chat_member.side_effect = failure
    report = _report(capsys, exit_code=1)
    assert f"@sase_apollo_bot is not in the group {GROUP_CHAT} ({failure})" in report
    assert "Can read" not in report


@pytest.mark.parametrize("status", ["left", "kicked"])
def test_bot_that_left_the_group(
    telegram: MagicMock, capsys: pytest.CaptureFixture[str], status: str
) -> None:
    telegram.get_chat_member.return_value.status = status
    assert "is not in the group" in _report(capsys, exit_code=1)


@pytest.mark.parametrize(("status", "exit_code"), [("member", 1), ("administrator", 0)])
def test_privacy_mode_blinds_only_ordinary_members(
    telegram: MagicMock,
    capsys: pytest.CaptureFixture[str],
    status: str,
    exit_code: int,
) -> None:
    telegram.get_me.return_value = _bot("sase_apollo_bot", reads_all=False)
    telegram.get_chat_member.return_value.status = status
    report = _report(capsys, exit_code=exit_code)
    assert ("/setprivacy" in report) is (exit_code == 1)


@pytest.mark.parametrize("call", ["get_me", "get_chat_member"])
@pytest.mark.parametrize(
    "failure", [TimedOut(), InvalidToken(f"The token `{TOKEN}` was rejected [/red]")]
)
def test_failed_calls_never_print_the_token(
    telegram: MagicMock,
    capsys: pytest.CaptureFixture[str],
    call: str,
    failure: Exception,
) -> None:
    getattr(telegram, call).side_effect = failure
    report = _report(capsys, exit_code=1)
    assert "Could not" in report
    assert type(failure).__name__ in report
    assert "very-secret" not in report


def test_missing_token_leaves_the_jobs_alone(
    telegram: MagicMock,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("SASE_TELEGRAM_BOT_TOKEN")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        credentials.subprocess, "run", MagicMock(side_effect=FileNotFoundError)
    )
    assert "token unavailable" in _report(capsys, exit_code=1)
    telegram.get_me.assert_not_called()
    # The jobs would stop looking for a token while this file is fresh.
    assert not credentials.bot_token_negative_cache_path().exists()
    with pytest.raises(credentials.TelegramCredentialError):
        credentials.get_bot_token()
    assert credentials.bot_token_negative_cache_path().exists()


def test_without_a_group_only_the_bot_is_checked(
    telegram: MagicMock,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(group_module, "_load_telegram_config", lambda: {})
    report = _report(capsys, exit_code=0)
    assert "private chat" in report
    assert "@sase_apollo_bot" in report
    telegram.get_chat_member.assert_not_called()


@pytest.mark.usefixtures("telegram")
def test_broken_group_and_unreadable_state(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(group_module, "_load_telegram_config", lambda: {"group": {}})
    (tmp_path / "offset").write_text("?")
    (tmp_path / "rate.json").write_text("?")
    report = _report(capsys, exit_code=1)
    assert "telegram.group.chat_id must be" in report
    assert "@sase_apollo_bot" in report
    assert "Unknown" in report


class TestCommand:
    def test_is_declared_for_sase(self) -> None:
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
        commands = pyproject["project"]["entry-points"]["sase_commands"]
        assert commands == {"telegram": "sase_telegram.sase_command"}
        assert sase_command.SASE_COMMAND_API == 1
        assert sase_command.SUMMARY

    def test_bare_command_prints_help(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert sase_command.main([], prog="sase telegram") == 0
        help_text = capsys.readouterr().out
        assert "usage: sase telegram" in help_text
        assert "doctor" in help_text

    def test_doctor_help_says_what_it_does(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit) as stop:
            sase_command.main(["doctor", "--help"])
        assert stop.value.code == 0
        assert "changes nothing" in capsys.readouterr().out
