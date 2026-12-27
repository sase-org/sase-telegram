"""Tests for asking Tailscale whether a machine is offline."""

from __future__ import annotations

import json
import logging
from subprocess import CompletedProcess, TimeoutExpired
from typing import Any
from unittest.mock import MagicMock

import pytest

from sase_telegram import machine_status
from sase_telegram.machine_status import is_offline


def _peer(host: str, *, online: bool, name: str = "") -> dict[str, Any]:
    return {
        "HostName": name or host,
        "DNSName": f"{host}.tail0.ts.net.",
        "Online": online,
    }


def _status(*peers: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "BackendState": "Running",
        "Self": _peer("athena", online=True),
        "Peer": {f"key{index}": peer for index, peer in enumerate(peers)},
        **fields,
    }


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    run = MagicMock()
    monkeypatch.setattr(machine_status.subprocess, "run", run)
    return run


def _answer(run: MagicMock, status: object) -> None:
    run.return_value = CompletedProcess((), 0, json.dumps(status).encode())


MAC = _peer("kellys-macbook-pro", online=False, name="Kelly’s MacBook Pro")


@pytest.mark.parametrize(
    ("status", "offline"),
    [
        (_status(MAC, _peer("apollo", online=True)), True),
        (_status({**MAC, "Online": True}), False),
        # Another tailnet can share a machine with the same first name.
        (_status(MAC, {**MAC, "Online": True}), False),
        (_status(_peer("kellys-macbook-pro-2", online=False)), False),
        (_status(), False),
        (_status(Peer=None), False),
        # When this machine is cut off, it sees all the others as offline.
        (_status(MAC, Self=_peer("athena", online=False)), False),
        (_status(MAC, BackendState="Stopped"), False),
    ],
)
def test_reads_the_status(run: MagicMock, status: object, offline: bool) -> None:
    _answer(run, status)
    assert is_offline("Kellys-MacBook-Pro") is offline


def test_the_display_name_does_not_count(run: MagicMock) -> None:
    _answer(run, _status(_peer("laptop", online=False, name="mac")))
    assert not is_offline("mac")


def test_waits_three_seconds_at_most(run: MagicMock) -> None:
    _answer(run, _status())
    is_offline("mac")
    assert run.call_args.kwargs["timeout"] == 3


@pytest.mark.parametrize(
    "outcome",
    [
        FileNotFoundError("tailscale"),
        TimeoutExpired("tailscale", 3),
        CompletedProcess((), 0, b"not json"),
        CompletedProcess((), 0, b"[]"),
        CompletedProcess((), 0, b"{}"),
    ],
)
def test_a_failed_check_counts_as_unknown(
    run: MagicMock, outcome: object, caplog: pytest.LogCaptureFixture
) -> None:
    run.side_effect = [outcome]
    with caplog.at_level(logging.WARNING):
        assert not is_offline("mac")
    assert "Could not ask Tailscale about mac" in caplog.text
