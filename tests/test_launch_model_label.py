"""Which model a launch title names, and when it says ``Agent`` instead."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from sase_telegram.inbound_handlers import agent_launch
from sase_telegram.macro_compat import extract_prompt_directives

_RESOLVER = "sase.llm_provider.launch_selection.resolve_launch_selection"


class _Clock:
    """Stand in for ``time``; each sleep can also change the world."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps = 0
        self.on_sleep: Any = None

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.sleeps += 1
        if self.on_sleep is not None:
            self.on_sleep()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(agent_launch, "time", fake)
    return fake


def _selection(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "provider": "claude",
        "model": "opus",
        "reasoning_effort": "high",
        "alias_trail": ("large",),
        "cursor_alias": None,
        "pacing": None,
        "explicit_concrete_model_directive": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _use_selection(monkeypatch: pytest.MonkeyPatch, selection: Any) -> None:
    monkeypatch.setattr(_RESOLVER, lambda *_args, **_kwargs: selection)


def _fail_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_RESOLVER, MagicMock(side_effect=RuntimeError("no provider")))


def _write_meta(artifacts_dir: Path, **meta: Any) -> None:
    artifacts_dir.mkdir(exist_ok=True)
    (artifacts_dir / "agent_meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _result(artifacts_dir: Path | None, name: str | None = "a") -> SimpleNamespace:
    return SimpleNamespace(
        pid=1,
        workspace_num=3,
        agent_name=name,
        artifacts_dir=str(artifacts_dir) if artifacts_dir else "",
    )


def _label(prompt: str, artifacts_dir: Path | None, clock: _Clock) -> str:
    return agent_launch._launch_model_label(
        extract_prompt_directives(prompt)[1],
        _result(artifacts_dir),
        deadline=clock.now + 8.0,
    )


_ASTRA = {
    "model": "gpt-6.3-astra",
    "llm_provider": "codex",
    "reasoning_effort": "xhigh",
}


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("%model:opus@high hi", "opus@high"),
        ("%model:claude/opus@high hi", "opus@high"),
        ("%model:opus %effort:low hi", "opus@low"),
    ],
)
def test_concrete_directive_does_not_wait(
    prompt: str, expected: str, tmp_path: Path, clock: _Clock
) -> None:
    assert _label(prompt, tmp_path, clock) == expected
    assert clock.sleeps == 0


def test_concrete_directive_on_the_minimum_sase_version(
    tmp_path: Path, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _selection(alias_trail=())
    del old.explicit_concrete_model_directive
    del old.pacing
    _use_selection(monkeypatch, old)

    assert _label("%model:opus hi", tmp_path, clock) == "opus@high"
    assert clock.sleeps == 0

    old.alias_trail = ("large",)
    old.cursor_alias = "large"
    assert _label("%model:@large hi", tmp_path, clock) == "Agent"


def test_alias_reads_the_run_record(tmp_path: Path, clock: _Clock) -> None:
    clock.on_sleep = lambda: _write_meta(tmp_path, name="a", **_ASTRA)

    assert _label("%model:@large hi", tmp_path, clock) == "gpt-6.3-astra@xhigh"
    assert clock.sleeps == 1


def test_alias_override_names_the_overriding_model(
    tmp_path: Path, clock: _Clock
) -> None:
    label = _label(
        "%model(@large, large=claude/sonnet) %effort:low hi", tmp_path, clock
    )

    assert label == "sonnet@low"


def test_provisional_choice_waits_for_admission(tmp_path: Path, clock: _Clock) -> None:
    _write_meta(
        tmp_path,
        model="opus",
        llm_provider="claude",
        reasoning_effort="high",
        model_alias_reservation={"provisional": True},
    )
    clock.on_sleep = lambda: _write_meta(
        tmp_path, **_ASTRA, model_alias_reservation={"provisional": False}
    )

    assert _label("%model:@large hi", tmp_path, clock) == "gpt-6.3-astra@xhigh"


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        (_selection(), "opus@high"),
        (_selection(cursor_alias="large"), "Agent"),
        (_selection(pacing={"size": "medium"}), "Agent"),
    ],
)
def test_timeout_only_trusts_a_stable_choice(
    selection: SimpleNamespace,
    expected: str,
    tmp_path: Path,
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_selection(monkeypatch, selection)

    assert _label("%model:@large hi", tmp_path, clock) == expected
    assert clock.now == pytest.approx(108.0, abs=0.2)


def test_timeout_on_a_provisional_record_is_not_trusted(
    tmp_path: Path, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_selection(monkeypatch, _selection())
    _write_meta(tmp_path, model="opus", model_alias_reservation={"provisional": True})

    assert _label("%model:@large hi", tmp_path, clock) == "Agent"


def test_unknown_artifacts_directory_skips_the_wait(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_selection(monkeypatch, _selection())

    assert _label("%model:@large hi", None, clock) == "opus@high"
    assert clock.sleeps == 0


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("%model:claude/opus@high hi", "opus@high"),
        (
            "%model:opencode/anthropic/claude-sonnet-4-5 hi",
            "anthropic/claude-sonnet-4-5",
        ),
        ("%model:@large hi", "Agent"),
        ("hi", "Agent"),
    ],
)
def test_failed_resolution_uses_only_an_explicit_model(
    prompt: str, expected: str, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_resolver(monkeypatch)

    assert _label(prompt, None, clock) == expected


def _launch(
    prompt: str, results: list[SimpleNamespace], monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    """Launch *prompt* for real except for the agents, and return the titles."""
    telegram = MagicMock()
    monkeypatch.setattr(agent_launch, "telegram_client", telegram)
    monkeypatch.setattr(agent_launch, "pending_actions", MagicMock())
    monkeypatch.setattr(agent_launch, "credentials", MagicMock())
    monkeypatch.setattr(
        "sase.agent.launcher.launch_agents_from_cwd",
        lambda *_args, **_kwargs: results,
    )
    agent_launch._launch_agent(prompt)
    return [
        call.args[1].splitlines()[0] for call in telegram.send_message.call_args_list
    ]


def test_all_agents_and_both_lookups_share_one_deadline(
    tmp_path: Path, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_selection(monkeypatch, _selection(cursor_alias="large"))
    ready = tmp_path / "ready"
    _write_meta(ready, name="c", **_ASTRA)
    results = [
        _result(tmp_path / "slow", name=None),
        _result(tmp_path / "slower"),
        _result(ready, name=None),
    ]

    titles = _launch("%{a | b | c} %model:@large hi", results, monkeypatch)

    assert titles == [
        "🚀 *Agent Launched*",
        "🚀 *Agent Launched*  _@a_",
        "🚀 *gpt\\-6\\.3\\-astra@xhigh Launched*  _@c_",
    ]
    assert clock.now == pytest.approx(108.0, abs=0.2)


def test_each_fanout_slot_names_its_own_model(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "sase.agent.repeat_launcher", None)
    titles = _launch(
        "%{%m:opus@high | %m:sonnet@low} hi",
        [_result(None, "a"), _result(None, "b")],
        monkeypatch,
    )

    assert titles == [
        "🚀 *opus@high Launched*  _@a_",
        "🚀 *sonnet@low Launched*  _@b_",
    ]


def test_segments_do_not_borrow_each_others_model(
    tmp_path: Path, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_meta(tmp_path, **_ASTRA)

    titles = _launch(
        "First\n\n---\n%m:sonnet Second",
        [_result(tmp_path, "a"), _result(None, "b")],
        monkeypatch,
    )

    assert titles == [
        "🚀 *gpt\\-6\\.3\\-astra@xhigh Launched*  _@a_",
        "🚀 *Agent Launched*  _@b_",
    ]


def test_lookup_failure_never_hides_the_message(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        agent_launch,
        "_known_launch_model_label",
        MagicMock(side_effect=RuntimeError("boom")),
    )

    titles = _launch("hi", [_result(None)], monkeypatch)

    assert titles == ["🚀 *Agent Launched*  _@a_"]
