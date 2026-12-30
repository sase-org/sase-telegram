"""The model label and the finished and review titles that use it."""

from __future__ import annotations

import pytest
from sase.notifications.models import Notification

from sase_telegram.formatting import format_notification
from sase_telegram.model_label import format_model_label


@pytest.mark.parametrize(
    ("model", "effort", "provider", "expected"),
    [
        ("opus", "high", "claude", "opus@high"),
        ("opus", None, "claude", "opus"),
        ("opus", "", None, "opus"),
        ("claude/opus", "high", "claude", "opus@high"),
        ("claude/opus", "high", None, "claude/opus@high"),
        (
            "anthropic/claude-sonnet-4-5",
            "high",
            "opencode",
            "anthropic/claude-sonnet-4-5@high",
        ),
        ("gemini-4-neon-xhigh", "xhigh", "agy", "gemini-4-neon-xhigh"),
        ("gemini-4-neon-xhigh", "high", "agy", "gemini-4-neon-xhigh@high"),
        ("opus@high", "high", "claude", "opus@high"),
        (None, "high", "claude", None),
        ("", "high", "claude", None),
    ],
)
def test_format_model_label(
    model: str | None, effort: str | None, provider: str | None, expected: str | None
) -> None:
    assert format_model_label(model, effort, provider) == expected


def _title(
    action: str | None,
    action_data: dict[str, str],
    *,
    sender: str = "user-agent",
    files: list[str] | None = None,
) -> str:
    text, _, _ = format_notification(
        Notification(
            id="abcd1234-0000-0000-0000-000000000000",
            timestamp="2026-12-30T12:00:00+00:00",
            sender=sender,
            notes=["CLAUDE(opus) @a completed: run"],
            files=files or [],
            action=action,
            action_data=action_data,
        )
    )
    # The first note keeps its own spelling of the model.
    assert "CLAUDE\\(opus\\) @a completed: run" in text
    return text.splitlines()[0]


_OPUS = {"model": "opus", "llm_provider": "claude", "reasoning_effort": "high"}
_ASTRA = {
    "model": "gpt-6.3-astra",
    "llm_provider": "codex",
    "reasoning_effort": "xhigh",
}


@pytest.mark.parametrize(
    ("action", "action_data", "expected"),
    [
        ("JumpToAgent", _OPUS, "✅ *opus@high Complete*"),
        ("JumpToAgent", _ASTRA, "✅ *gpt\\-6\\.3\\-astra@xhigh Complete*"),
        ("JumpToAgent", {"model": "opus"}, "✅ *opus Complete*"),
        ("JumpToAgent", {"llm_provider": "claude"}, "✅ *Agent Complete*"),
        ("ViewErrorReport", _OPUS, "❌ *opus@high Failed*"),
        ("ViewErrorReport", {}, "❌ *Agent Failed*"),
        ("JumpToAgent", {**_OPUS, "outcome": "failed"}, "❌ *opus@high Failed*"),
        ("PlanApproval", _OPUS, "📋 *opus@high Plan Review*"),
        ("EpicApproval", _ASTRA, "📋 *gpt\\-6\\.3\\-astra@xhigh Epic Review*"),
        ("PlanApproval", {"llm_provider": "claude"}, "📋 *Plan Review*"),
        ("EpicApproval", {"llm_provider": "claude"}, "📋 *Epic Review*"),
    ],
)
def test_titles(action: str, action_data: dict[str, str], expected: str) -> None:
    assert _title(action, action_data) == expected


def test_failed_title_keeps_the_diff_icon() -> None:
    title = _title("ViewErrorReport", _OPUS, files=["/tmp/missing/run.diff"])

    assert title == "❌✏️ *opus@high Failed*"
