"""Tests for message formatting."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from sase.notifications.models import Notification
import sase_telegram.formatting as formatting
from sase_telegram.formatting import (
    EXPANDABLE_THRESHOLD,
    MAX_MESSAGE_LENGTH,
    NOTES_TRUNCATION_THRESHOLD,
    build_fork_copy_text,
    _code_blocks_to_inline,
    _convert_inline,
    _escape_code_entity,
    _format_notes_text,
    _wrap_expandable_blockquote,
    escape_markdown_v2,
    format_answered_question,
    format_notification,
    format_questions_complete,
    markdown_to_telegram_v2,
    render_question_message,
)


def _make_notification(
    action: str | None = None,
    sender: str = "test",
    notes: list[str] | None = None,
    files: list[str] | None = None,
    action_data: dict[str, str] | None = None,
) -> Notification:
    return Notification(
        id="abcd1234-0000-0000-0000-000000000000",
        timestamp="2025-06-01T12:00:00+00:00",
        sender=sender,
        notes=notes or ["Test notification"],
        files=files or [],
        action=action,
        action_data=action_data or {},
    )


def _epic_plan_content(
    sizes: list[str | None],
    *,
    extra_frontmatter: str = "",
) -> str:
    lines = [
        "---",
        "tier: epic",
        "title: Telegram phase sizing",
        "goal: Verify normalized phase sizes",
    ]
    if extra_frontmatter:
        lines.extend(extra_frontmatter.splitlines())
    lines.append("phases:")
    for index, size in enumerate(sizes, start=1):
        lines.extend(
            [
                f"  - id: phase-{index}",
                f"    title: Phase {index}",
                (
                    "    depends_on: []"
                    if index == 1
                    else f"    depends_on: [phase-{index - 1}]"
                ),
                f'    description: "Phase {index} section: deliver phase {index}."',
            ]
        )
        if size is not None:
            lines.append(f"    size: {size}")
    lines.extend(["---", "", "# Epic", "", "Preview body.", ""])
    return "\n".join(lines)


def _install_validated_phase_sizes(monkeypatch, sizes: list[str]) -> None:
    def validate_plan(content: str, tier: str, *, mode: str):
        assert content
        assert tier == "epic"
        assert mode == "launch"
        return SimpleNamespace(
            ok=True,
            plan=SimpleNamespace(
                phases=tuple(SimpleNamespace(size=size) for size in sizes)
            ),
        )

    monkeypatch.setattr(
        formatting,
        "import_module",
        lambda _module_name: SimpleNamespace(validate_plan=validate_plan),
    )


class TestDisplayHumanizers:
    def test_display_cl_names_in_text_also_humanizes_vcs_refs(
        self, monkeypatch
    ) -> None:
        import sase.project_display_names as pdn

        monkeypatch.setattr(
            pdn,
            "humanize_vcs_refs_in_text",
            lambda text: text.replace("gh_sase-org__sase", "sase"),
        )
        monkeypatch.setattr(
            pdn,
            "humanize_cl_names_in_text",
            lambda text: text.replace("sase_task", "sase-task"),
        )

        assert (
            formatting.display_cl_names_in_text(
                "#gh:gh_sase-org__sase Continue sase_task"
            )
            == "#gh:sase Continue sase-task"
        )


class TestBuildForkCopyText:
    def test_returns_none_without_agent_name(self) -> None:
        assert build_fork_copy_text(None) is None
        assert build_fork_copy_text("  ") is None

    def test_builds_plain_fork_text(self) -> None:
        assert build_fork_copy_text("plan.agent") == "#fork:plan.agent "

    def test_uses_explicit_vcs_tag_and_cl_name(self) -> None:
        assert (
            build_fork_copy_text(
                "plan.agent",
                vcs_tag="#gh:sase",
                cl_name="sase_foobar_1",
            )
            == "#gh:sase_foobar_1 #fork:plan.agent "
        )

    def test_prompt_tag_takes_precedence_over_explicit_tag(self) -> None:
        assert (
            build_fork_copy_text(
                "plan.agent",
                prompt="#gh:from_prompt Fix the bug",
                vcs_tag="#gh:from_context ",
                cl_name="actual_cl",
            )
            == "#gh:actual_cl #fork:plan.agent "
        )

    def test_tag_prompt_renders_tag_form(self, _fake_tag_catalog) -> None:
        assert (
            build_fork_copy_text("plan.agent", prompt="+Sase Fix the bug")
            == "+sase #fork:plan.agent "
        )


class TestEscapeMarkdownV2:
    def test_escapes_all_special_chars(self):
        text = "Hello_World *bold* [link](url) ~strike~ `code` >quote #h +p -m =e |p {b} .d !e"
        result = escape_markdown_v2(text)
        for char in r"_*[]()~`>#+-=|{}.!":
            assert f"\\{char}" in result

    def test_plain_text_unchanged(self):
        assert escape_markdown_v2("hello world") == "hello world"

    def test_empty_string(self):
        assert escape_markdown_v2("") == ""


class TestEscapeCodeEntity:
    def test_escapes_backtick_and_backslash(self):
        assert _escape_code_entity("foo\\bar`baz") == "foo\\\\bar\\`baz"

    def test_plain_text_unchanged(self):
        assert _escape_code_entity("hello world") == "hello world"

    def test_preserves_other_special_chars(self):
        # Inside code entities, only \ and ` need escaping
        assert _escape_code_entity("a_b*c.d!e") == "a_b*c.d!e"


class TestConvertInline:
    def test_bold(self):
        assert _convert_inline("**hello**") == "*hello*"

    def test_italic(self):
        assert _convert_inline("*hello*") == "_hello_"

    def test_inline_code(self):
        result = _convert_inline("`foo.bar`")
        assert result == "`foo.bar`"

    def test_link(self):
        result = _convert_inline("[click](http://example.com)")
        assert result == "[click](http://example.com)"

    def test_mixed_formatting(self):
        result = _convert_inline("**File:** `src/app.py`")
        assert "*File:*" in result
        assert "`src/app.py`" in result

    def test_plain_text_escaped(self):
        result = _convert_inline("version 1.0")
        assert result == "version 1\\.0"

    def test_bold_with_special_chars(self):
        result = _convert_inline("**File:** path.txt")
        assert "*File:*" in result
        assert "path\\.txt" in result


class TestMarkdownToTelegramV2:
    def test_headers(self):
        result = markdown_to_telegram_v2("# Main Header\n\n## Sub Header")
        assert "*Main Header*" in result
        assert "*Sub Header*" in result

    def test_bullet_list(self):
        result = markdown_to_telegram_v2("- item one\n- item two")
        assert "• item one" in result
        assert "• item two" in result

    def test_numbered_list(self):
        result = markdown_to_telegram_v2("1. first\n2. second")
        assert "1\\." in result
        assert "first" in result
        assert "2\\." in result

    def test_code_block(self):
        md = "```python\ndef foo():\n    pass\n```"
        result = markdown_to_telegram_v2(md)
        assert "```python" in result
        assert "def foo():" in result
        assert "    pass" in result

    def test_code_block_escaping(self):
        md = "```\nfoo\\bar `baz`\n```"
        result = markdown_to_telegram_v2(md)
        assert "foo\\\\bar \\`baz\\`" in result

    def test_horizontal_rule(self):
        result = markdown_to_telegram_v2("text\n\n---\n\nmore text")
        assert "━━━━━━━━━━━━━━━━━━━━" in result

    def test_table_as_code_block(self):
        md = "| Col1 | Col2 |\n| --- | --- |\n| a | b |"
        result = markdown_to_telegram_v2(md)
        assert "```\n" in result
        assert "Col1" in result

    def test_yaml_frontmatter_stripped(self):
        md = "---\nbead_id: sase-0dw\n---\n\n# Plan Title"
        result = markdown_to_telegram_v2(md)
        assert "bead_id" not in result
        assert "*Plan Title*" in result

    def test_bold_in_bullet(self):
        result = markdown_to_telegram_v2("- **PLANNING** — agent sent a plan")
        assert "• *PLANNING* — agent sent a plan" in result

    def test_full_plan(self):
        md = (
            "---\nbead_id: sase-0dw\n---\n\n"
            "# Plan: Add feature X\n\n"
            "## Context\n\n"
            "Some context text.\n\n"
            "- **Item A** — description\n"
            "- **Item B** — description\n\n"
            "---\n\n"
            "## Phase 1\n\n"
            "### 1. Do thing\n\n"
            "**File:** `src/app.py`\n\n"
            "```python\ndef foo():\n    pass\n```\n"
        )
        result = markdown_to_telegram_v2(md)

        # Frontmatter stripped
        assert "bead_id" not in result
        # Headers converted to bold
        assert "*Plan: Add feature X*" in result
        assert "*Context*" in result
        assert "*Phase 1*" in result
        # Bullets with bold
        assert "• *Item A* — description" in result
        # Horizontal rule
        assert "━━━━━━━━━━━━━━━━━━━━" in result
        # Code block preserved
        assert "```python" in result
        assert "def foo():" in result

    def test_empty_lines_preserved(self):
        result = markdown_to_telegram_v2("line one\n\nline two")
        assert "\n\n" in result


class TestFormatPlanApproval:
    def test_epic_heading_shows_plural_count_with_review_metadata(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(
            monkeypatch,
            ["small", "medium", "small", "large"],
        )
        plan_file = tmp_path / "epic.md"
        plan_file.write_text(
            _epic_plan_content(["small", "medium", "small", "large"]),
            encoding="utf-8",
        )
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
            action_data={
                "agent_name": "test_agent",
                "llm_provider": "claude",
                "model": "opus",
                "runtime": "4m32s",
            },
        )

        text, _, _ = format_notification(notification)

        assert text.splitlines()[:3] == [
            "📋 *CLAUDE\\(opus\\) Epic Review · 4 phases*  _@test\\_agent_",
            "Phase sizes: 2 small · 1 medium · 1 large",
            "*Runtime:* 4m32s",
        ]

    def test_epic_heading_uses_singular_phase(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(monkeypatch, ["large"])
        plan_file = tmp_path / "epic.md"
        plan_file.write_text(
            _epic_plan_content(["large"]),
            encoding="utf-8",
        )
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
        )

        text, _, _ = format_notification(notification)

        assert text.splitlines()[:2] == [
            "📋 *Epic Review · 1 phase*",
            "Phase sizes: 1 large",
        ]

    def test_epic_size_summary_omits_zero_buckets(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(monkeypatch, ["medium", "medium", "medium"])
        plan_file = tmp_path / "repeated-sizes.md"
        plan_file.write_text(
            _epic_plan_content(["medium", "medium", "medium"]),
            encoding="utf-8",
        )

        text, _, _ = format_notification(
            _make_notification(
                action="EpicApproval",
                sender="epic",
                files=[str(plan_file)],
            )
        )

        assert text.splitlines()[1] == "Phase sizes: 3 medium"

    def test_epic_size_summary_normalizes_legacy_sizes_to_small(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(monkeypatch, ["small", "small"])
        plan_file = tmp_path / "legacy-sizes.md"
        plan_file.write_text(
            _epic_plan_content([None, None]),
            encoding="utf-8",
        )

        text, _, _ = format_notification(
            _make_notification(
                action="EpicApproval",
                sender="epic",
                files=[str(plan_file)],
            )
        )

        assert text.splitlines()[:2] == [
            "📋 *Epic Review · 2 phases*",
            "Phase sizes: 2 small",
        ]

    def test_epic_heading_handles_empty_phase_sequence(self, tmp_path: Path) -> None:
        plan_file = tmp_path / "empty-epic.md"
        plan_file.write_text(
            "---\ntier: epic\nphases: []\n---\n# Empty epic\n",
            encoding="utf-8",
        )
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
        )

        text, _, _ = format_notification(notification)

        assert text.splitlines()[0] == "📋 *Epic Review · 0 phases*"
        assert "Phase sizes:" not in text

    def test_tale_heading_omits_phase_count(self, tmp_path: Path) -> None:
        plan_file = tmp_path / "tale.md"
        plan_file.write_text(
            "---\ntier: tale\nphases:\n  - one\n  - two\n---\n# Tale\n",
            encoding="utf-8",
        )
        notification = _make_notification(
            action="PlanApproval",
            sender="plan",
            files=[str(plan_file)],
        )

        text, _, _ = format_notification(notification)

        assert text.splitlines()[0] == "📋 *Plan Review*"

    def test_epic_heading_omits_unverified_phase_counts(self, tmp_path: Path) -> None:
        contents = {
            "plain.md": "# Plain epic\n",
            "malformed.md": "---\nphases: [broken\n---\n# Malformed epic\n",
            "scalar.md": "---\ntier: epic\nphases: three\n---\n# Scalar phases\n",
            "mapping.md": "---\ntier: epic\nphases: {first: one}\n---\n# Mapping phases\n",
        }
        for filename, content in contents.items():
            plan_file = tmp_path / filename
            plan_file.write_text(content, encoding="utf-8")
            notification = _make_notification(
                action="EpicApproval",
                sender="epic",
                files=[str(plan_file)],
            )

            text, keyboard, attachments = format_notification(notification)

            assert text.splitlines()[0] == "📋 *Epic Review*"
            assert "Phase sizes:" not in text
            assert keyboard is None
            assert attachments == [str(plan_file)]

        missing_file = tmp_path / "missing.md"
        text, keyboard, attachments = format_notification(
            _make_notification(
                action="EpicApproval",
                sender="epic",
                files=[str(missing_file)],
            )
        )
        assert text.splitlines()[0] == "📋 *Epic Review*"
        assert "Phase sizes:" not in text
        assert keyboard is None
        assert attachments == []

    def test_invalid_epic_validation_keeps_raw_count_and_preview(
        self, tmp_path: Path
    ) -> None:
        contents = {
            "invalid-size.md": _epic_plan_content(["huge"]),
            "invalid-structure.md": _epic_plan_content(
                ["small"],
                extra_frontmatter="unknown_field: true",
            ),
        }
        for filename, content in contents.items():
            plan_file = tmp_path / filename
            plan_file.write_text(content, encoding="utf-8")

            text, keyboard, attachments = format_notification(
                _make_notification(
                    action="EpicApproval",
                    sender="epic",
                    files=[str(plan_file)],
                )
            )

            assert text.splitlines()[0] == "📋 *Epic Review · 1 phase*"
            assert "Phase sizes:" not in text
            assert "*Epic*" in text
            assert keyboard is None
            assert attachments == [str(plan_file)]

    def test_validator_failures_omit_sizes_without_weakening_preview(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        plan_file = tmp_path / "epic.md"
        plan_file.write_text(_epic_plan_content(["small"]), encoding="utf-8")

        def import_failure(_module_name: str):
            raise ImportError("validator unavailable")

        def validation_failure(*_args, **_kwargs):
            raise RuntimeError("binding unavailable")

        loaders = (
            import_failure,
            lambda _module_name: SimpleNamespace(),
            lambda _module_name: SimpleNamespace(validate_plan=validation_failure),
            lambda _module_name: SimpleNamespace(
                validate_plan=lambda *_args, **_kwargs: SimpleNamespace(
                    ok=False,
                    plan=None,
                )
            ),
            lambda _module_name: SimpleNamespace(
                validate_plan=lambda *_args, **_kwargs: SimpleNamespace(
                    ok=True,
                    plan=SimpleNamespace(phases=()),
                )
            ),
            lambda _module_name: SimpleNamespace(
                validate_plan=lambda *_args, **_kwargs: SimpleNamespace(
                    ok=True,
                    plan=SimpleNamespace(),
                )
            ),
            lambda _module_name: SimpleNamespace(
                validate_plan=lambda *_args, **_kwargs: SimpleNamespace(
                    ok=True,
                    plan=SimpleNamespace(phases=(SimpleNamespace(size="unexpected"),)),
                )
            ),
        )
        for loader in loaders:
            with monkeypatch.context() as context:
                context.setattr(formatting, "import_module", loader)

                text, keyboard, attachments = format_notification(
                    _make_notification(
                        action="EpicApproval",
                        sender="epic",
                        files=[str(plan_file)],
                    )
                )

            assert text.splitlines()[0] == "📋 *Epic Review · 1 phase*"
            assert "Phase sizes:" not in text
            assert "*Epic*" in text
            assert keyboard is None
            assert attachments == [str(plan_file)]

    def test_verified_count_survives_property_rendering_fallback(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(monkeypatch, ["small", "large"])
        plan_file = tmp_path / "epic.md"
        plan_file.write_text(
            _epic_plan_content(["small", "large"]),
            encoding="utf-8",
        )

        def fail_properties(_frontmatter):
            raise ValueError("bad property")

        monkeypatch.setattr(
            formatting,
            "_ordered_plan_properties",
            fail_properties,
        )
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
        )

        text, keyboard, attachments = format_notification(notification)

        assert text.splitlines()[0] == "📋 *Epic Review · 2 phases*"
        assert text.splitlines()[1] == "Phase sizes: 1 small · 1 large"
        assert "*Epic*" in text
        assert keyboard is None
        assert attachments == [str(plan_file)]

    def test_epic_v1_envelope_does_not_render_compatibility_choices(
        self, tmp_path: Path
    ) -> None:
        plan_file = tmp_path / "epic.md"
        plan_file.write_text("# Epic\n", encoding="utf-8")
        request_file = tmp_path / "request.json"
        request_file.write_text(
            json.dumps(
                {
                    "kind": "epic_plan",
                    "choices": [
                        {"id": "epic", "label": "Epic"},
                        {"id": "reject", "label": "Reject"},
                        {"id": "feedback", "label": "Send Feedback"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
            action_data={"request_path": str(request_file)},
        )

        text, keyboard, attachments = format_notification(notification)

        assert "Epic Review" in text
        assert attachments == [str(plan_file)]
        assert keyboard is None

    def test_epic_gate_with_unreadable_envelope_never_falls_back_to_legacy_choices(
        self, tmp_path: Path
    ) -> None:
        plan_file = tmp_path / "epic.md"
        plan_file.write_text("# Epic\n", encoding="utf-8")
        notification = _make_notification(
            action="EpicApproval",
            sender="epic",
            files=[str(plan_file)],
            action_data={
                "request_id": "epic-request",
                "request_path": str(tmp_path / "missing-request.json"),
            },
        )

        text, keyboard, _attachments = format_notification(notification)

        assert "Epic Review" in text
        assert keyboard is None

    def test_short_tale_renders_exact_properties_card(self, tmp_path: Path) -> None:
        plan_file = tmp_path / "tale.md"
        plan_file.write_text(
            "---\n"
            "tier: tale\n"
            "title: Ship safely\n"
            "goal: Keep users safe\n"
            "---\n\n"
            "# Implementation\n\n"
            "Body only.\n",
            encoding="utf-8",
        )
        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review: tale.md"],
            files=[str(plan_file)],
        )

        text, keyboard, attachments = format_notification(n)

        assert text == (
            "📋 *Plan Review*\n\n"
            "Plan ready for review: tale\\.md\n\n"
            "🧾 *Properties*\n"
            "*Title:* Ship safely\n"
            "*Tier:* tale\n"
            "*Goal:* Keep users safe\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "*Implementation*\n\n"
            "Body only\\."
        )
        assert text.count("Ship safely") == 1
        assert text.count("Keep users safe") == 1
        assert text.index("🧾 *Properties*") < text.index("*Implementation*")
        assert attachments == [str(plan_file)]
        assert keyboard is None

    def test_property_rich_epic_renders_nested_and_unknown_values(
        self, tmp_path: Path
    ) -> None:
        plan_file = tmp_path / "epic.md"
        plan_file.write_text(
            """---
phases:
  - name: Parse [frontmatter]
    tasks:
      - Escape *everything*.
      - null
depends_on:
  - sase-1
  - α.beta
z_future: café & tea!
empty_value:
unicode_value: مرحبا_日本
empty_list: []
empty_map: {}
enabled: true
retries: 3
ratio: 1.5
status: wip
created_at: 2026-07-16
kind: implementation
tier: epic
title: Epic _metadata_
goal: Ship safely!
---

# Epic body

Details.
""",
            encoding="utf-8",
        )
        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready"],
            files=[str(plan_file)],
        )

        text, _, _ = format_notification(n)

        labels = [
            "Title",
            "Tier",
            "Kind",
            "Status",
            "Created at",
            "Goal",
            "Depends on",
            "Empty list",
            "Empty map",
            "Empty value",
            "Enabled",
            "Phases",
            "Ratio",
            "Retries",
            "Unicode value",
            "Z future",
        ]
        positions = [text.index(f"*{label}:*") for label in labels]
        assert positions == sorted(positions)
        assert "Epic \\_metadata\\_" in text
        assert "Ship safely\\!" in text
        assert "Parse \\[frontmatter\\]" in text
        assert "Escape \\*everything\\*\\." in text
        assert "• sase\\-1" in text
        assert "• α\\.beta" in text
        assert "*Empty value:* —" in text
        assert "*Empty list:* \\[\\]" in text
        assert "*Empty map:* \\{\\}" in text
        assert "*Enabled:* true" in text
        assert "*Ratio:* 1\\.5" in text
        assert "*Retries:* 3" in text
        assert "مرحبا\\_日本" in text
        assert "café & tea\\!" in text
        assert text.index("🧾 *Properties*") < text.index("*Epic body*")

    def test_large_properties_and_body_share_one_budget(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        _install_validated_phase_sizes(monkeypatch, ["small", "medium", "large"])
        plan_file = tmp_path / "large-epic.md"
        goal = "safe_goal " * 500
        prompt = "prompt_value " * 500
        phase_details = "phase_detail " * 500
        body = "\n".join(
            f"## Section {index}\n\nBody line {index}." for index in range(250)
        )
        plan_file.write_text(
            "---\n"
            "title: Large epic\n"
            "tier: epic\n"
            f"goal: {goal}\n"
            f"prompt: {prompt}\n"
            "phases:\n"
            "  - id: foundation\n"
            "    title: Foundation\n"
            "    depends_on: []\n"
            f"    description: {phase_details}\n"
            "    size: small\n"
            "  - id: delivery\n"
            "    title: Delivery\n"
            "    depends_on: [foundation]\n"
            "    size: medium\n"
            "  - id: verification\n"
            "    title: Verification\n"
            "    depends_on: [delivery]\n"
            "    size: large\n"
            "---\n\n"
            f"{body}\n",
            encoding="utf-8",
        )
        n = _make_notification(
            action="EpicApproval",
            sender="epic",
            notes=["Plan ready"],
            files=[str(plan_file)],
        )

        text, keyboard, attachments = format_notification(n)

        assert len(text) <= MAX_MESSAGE_LENGTH
        assert text.splitlines()[0] == "📋 *Epic Review · 3 phases*"
        assert text.splitlines()[1] == ("Phase sizes: 1 small · 1 medium · 1 large")
        for label in ("Title", "Tier", "Goal", "Phases", "Prompt"):
            assert f"*{label}:*" in text
        properties_block = text[text.index("🧾 *Properties*") : text.index("━" * 20)]
        assert "**>" in properties_block
        assert "Foundation" in properties_block
        assert "see attached plan" in text
        assert "body truncated, see attached plan" in text
        assert attachments == [str(plan_file)]
        assert keyboard is None

    def test_unusable_frontmatter_keeps_body_only_preview(self, tmp_path: Path) -> None:
        contents = {
            "plain.md": "# Plain body\n\nLegacy text.\n",
            "malformed.md": "---\ntitle: [broken\n---\n\n# Malformed body\n",
            "non-mapping.md": "---\n- one\n- two\n---\n\n# List body\n",
            "unclosed.md": "---\ntitle: Unclosed\n# Hidden legacy body\n",
        }

        for filename, content in contents.items():
            plan_file = tmp_path / filename
            plan_file.write_text(content, encoding="utf-8")
            n = _make_notification(
                action="PlanApproval",
                sender="plan",
                notes=["Plan ready"],
                files=[str(plan_file)],
            )

            text, keyboard, attachments = format_notification(n)

            assert "Properties" not in text
            assert "Plan Review" in text
            assert keyboard is None
            assert attachments == [str(plan_file)]

        assert (
            "*Plain body*"
            in format_notification(
                _make_notification(
                    action="PlanApproval",
                    sender="plan",
                    notes=["Plan ready"],
                    files=[str(tmp_path / "plain.md")],
                )
            )[0]
        )
        assert (
            "*Malformed body*"
            in format_notification(
                _make_notification(
                    action="PlanApproval",
                    sender="plan",
                    notes=["Plan ready"],
                    files=[str(tmp_path / "malformed.md")],
                )
            )[0]
        )
        assert (
            "*List body*"
            in format_notification(
                _make_notification(
                    action="PlanApproval",
                    sender="plan",
                    notes=["Plan ready"],
                    files=[str(tmp_path / "non-mapping.md")],
                )
            )[0]
        )

    def test_invalid_utf8_and_unreadable_plans_still_attach(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        invalid_file = tmp_path / "invalid.md"
        invalid_file.write_bytes(b"\xff\xfe\x00")
        invalid = _make_notification(
            action="EpicApproval",
            sender="epic",
            notes=["Plan ready"],
            files=[str(invalid_file)],
        )

        text, keyboard, attachments = format_notification(invalid)

        assert "Epic Review" in text
        assert "Phase sizes:" not in text
        assert "Properties" not in text
        assert keyboard is None
        assert attachments == [str(invalid_file)]

        unreadable_file = tmp_path / "unreadable.md"
        unreadable_file.write_text("# Secret", encoding="utf-8")
        original_read_text = Path.read_text

        def fail_for_unreadable(path: Path, *args, **kwargs) -> str:
            if path == unreadable_file:
                raise PermissionError("not readable")
            return original_read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", fail_for_unreadable)
        unreadable = _make_notification(
            action="EpicApproval",
            sender="epic",
            notes=["Plan ready"],
            files=[str(unreadable_file)],
        )

        text, keyboard, attachments = format_notification(unreadable)

        assert "Epic Review" in text
        assert "Phase sizes:" not in text
        assert keyboard is None
        assert attachments == [str(unreadable_file)]

    def test_with_short_plan(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write("# Short Plan\n\nSome content here.")
            plan_file = f.name

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review: test.md"],
            files=[plan_file],
            action_data={"response_dir": "/tmp/test", "session_id": "s1"},
        )
        text, keyboard, attachments = format_notification(n)

        assert "Plan Review" in text
        # Plan content is now richly formatted (not in a raw code block)
        assert "*Short Plan*" in text
        assert "Some content here" in text
        assert keyboard is None
        assert attachments == [plan_file]

        Path(plan_file).unlink()

    def test_with_large_plan(self):
        # Generate content that exceeds MAX_MESSAGE_LENGTH after conversion
        large_content = "\n".join(
            f"## Section {i}\n\nContent line {i}." for i in range(200)
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write(large_content)
            plan_file = f.name

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review: big.md"],
            files=[plan_file],
        )
        text, keyboard, attachments = format_notification(n)

        # Plan should be in expandable blockquote and truncated to fit
        assert text.startswith("📋 *Plan Review*")
        assert "**>" in text  # expandable blockquote marker
        assert "truncated" in text
        assert len(text) <= MAX_MESSAGE_LENGTH
        assert plan_file in attachments
        assert keyboard is None

        Path(plan_file).unlink()

    def test_includes_runtime_before_notes_and_plan_body(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write("# Short Plan\n\nSome content here.")
            plan_file = f.name

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review: test.md"],
            files=[plan_file],
            action_data={
                "response_dir": "/tmp/test",
                "session_id": "s1",
                "agent_name": "test_agent",
                "llm_provider": "claude",
                "model": "opus",
                "runtime": "4m32s",
            },
        )
        text, _, _ = format_notification(n)

        assert text.startswith(
            "📋 *CLAUDE\\(opus\\) Plan Review*  _@test\\_agent_\n*Runtime:* 4m32s\n\n"
        )
        assert text.index("*Runtime:* 4m32s") < text.index("Plan ready")
        assert text.index("Plan ready") < text.index("*Short Plan*")

        Path(plan_file).unlink()

    def test_plan_with_code_blocks_no_triple_backticks_in_blockquote(self):
        """Code blocks inside expandable blockquotes are converted to inline code."""
        # Content must exceed EXPANDABLE_THRESHOLD (500 chars) after conversion
        padding = "\n".join(f"Step {i}: do thing {i}." for i in range(30))
        medium_content = (
            "# Plan\n\n## Phase 1\n\n" + padding + "\n\n"
            "```python\ndef foo():\n    pass\n```\n\n"
            "## Phase 2\n\nMore text.\n\n"
            "```bash\necho hello\n```\n"
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write(medium_content)
            plan_file = f.name

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready"],
            files=[plan_file],
        )
        text, _, _ = format_notification(n)

        # Blockquote should not contain ``` code blocks (causes splitting)
        blockquote_start = text.index("**>")
        blockquote_content = text[blockquote_start:]
        assert "```" not in blockquote_content
        # But should still have inline code
        assert "`def foo():`" in text
        assert "`echo hello`" in text

        Path(plan_file).unlink()

    def test_medium_plan_in_blockquote_no_truncation(self):
        # Plan longer than EXPANDABLE_THRESHOLD but fits in one message
        medium_content = "\n".join(f"## Step {i}\n\nDo thing {i}." for i in range(20))
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write(medium_content)
            plan_file = f.name

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready"],
            files=[plan_file],
        )
        text, keyboard, attachments = format_notification(n)

        # Should be in expandable blockquote but NOT truncated
        assert "**>" in text
        assert "||" in text
        assert "truncated" not in text
        assert attachments == [plan_file]
        assert keyboard is None

        Path(plan_file).unlink()

    def test_missing_plan_file(self):
        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review"],
            files=["/nonexistent/plan.md"],
        )
        text, keyboard, attachments = format_notification(n)
        assert "Plan Review" in text
        assert keyboard is None
        assert attachments == []

    def test_humanizes_agent_name_in_header(self, monkeypatch):
        monkeypatch.setattr(
            formatting,
            "display_cl_name",
            lambda name: "SASE Core_plan" if name == "sase_plan" else name,
        )

        n = _make_notification(
            action="PlanApproval",
            sender="plan",
            notes=["Plan ready for review"],
            files=["/nonexistent/plan.md"],
            action_data={"agent_name": "sase_plan"},
        )
        text, _, _ = format_notification(n)

        assert "_@SASE Core\\_plan_" in text


class TestFormatLaunchApproval:
    def test_with_preview_and_keyboard(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
            f.write("# Launch Preview\n\n- Start agent A\n- Start agent B")
            preview_file = f.name

        n = _make_notification(
            action="LaunchApproval",
            sender="launch",
            notes=["Launch approval requested: 2 slots", "Source: telegram"],
            files=[preview_file],
            action_data={
                "response_dir": "/tmp/launch",
                "request_id": "req_123",
                "source_surface": "telegram",
                "slot_count": "2",
            },
        )
        text, keyboard, attachments = format_notification(n)

        assert text.startswith("🚀 *Launch Approval*")
        assert "*Slots:* 2 slots" in text
        assert "*Source:* telegram" in text
        assert "*Request:* `req_123`" in text
        assert "**>" in text
        assert "*Launch Preview*" in text
        assert "Start agent A" in text
        assert attachments == [preview_file]
        assert keyboard is None

        Path(preview_file).unlink()

    def test_missing_preview_file_still_attaches_path(self):
        n = _make_notification(
            action="LaunchApproval",
            sender="launch",
            notes=["Launch approval requested: 1 slot", "Source: cli"],
            files=["/nonexistent/launch_preview.md"],
            action_data={"slot_count": "1", "source_surface": "cli"},
        )
        text, keyboard, attachments = format_notification(n)

        assert "Launch Approval" in text
        assert "*Slots:* 1 slot" in text
        assert keyboard is None
        assert attachments == ["/nonexistent/launch_preview.md"]


class TestFormatHITL:
    def test_format_and_keyboard(self):
        n = _make_notification(
            action="HITL",
            sender="hitl",
            notes=["HITL waiting: step 'review' in my-workflow"],
        )
        text, keyboard, attachments = format_notification(n)

        assert "HITL Request" in text
        assert "review" in text
        assert keyboard is None
        assert attachments == []


class TestFormatUserQuestion:
    def test_with_options(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            request_file = Path(tmpdir) / "question_request.json"
            request_data = {
                "questions": [
                    {
                        "question": "Which DB?",
                        "options": [
                            {"label": "PostgreSQL"},
                            {"label": "SQLite"},
                        ],
                    }
                ]
            }
            request_file.write_text(json.dumps(request_data))

            n = _make_notification(
                action="UserQuestion",
                sender="question",
                notes=["Claude is asking a question"],
                action_data={"response_dir": tmpdir, "session_id": "s1"},
            )
            text, keyboard, attachments = format_notification(n)

        assert "Question" in text
        assert keyboard is not None
        buttons = keyboard.inline_keyboard
        # 2 option buttons + 1 Custom button
        assert len(buttons) == 3
        assert "PostgreSQL" in buttons[0][0].text
        assert "SQLite" in buttons[1][0].text
        assert "Custom" in buttons[2][0].text
        assert attachments == []

    def test_multi_question_numbering(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            request_file = Path(tmpdir) / "question_request.json"
            request_data = {
                "questions": [
                    {"question": "First?", "options": [{"label": "A"}]},
                    {"question": "Second?", "options": [{"label": "B"}]},
                ]
            }
            request_file.write_text(json.dumps(request_data))

            n = _make_notification(
                action="UserQuestion",
                sender="question",
                notes=["Claude is asking a question"],
                action_data={"response_dir": tmpdir, "session_id": "s1"},
            )
            text, keyboard, _ = format_notification(n)

        assert "Question 1 of 2" in text
        assert "First?" in text
        assert keyboard is not None
        assert keyboard.inline_keyboard[0][0].text == "A"

    def test_without_request_file(self):
        n = _make_notification(
            action="UserQuestion",
            sender="question",
            notes=["Claude is asking a question"],
            action_data={"response_dir": "/nonexistent", "session_id": "s1"},
        )
        text, keyboard, _ = format_notification(n)
        assert "Question" in text
        assert keyboard is not None
        # Only Custom button when request file is missing
        assert len(keyboard.inline_keyboard) == 1
        assert "Custom" in keyboard.inline_keyboard[0][0].text


class TestQuestionRenderingHelpers:
    @staticmethod
    def _copy_display(items, unavailable=0):
        return SimpleNamespace(items=items, unavailable=unavailable)

    @staticmethod
    def _copy_item(text, label=None):
        return SimpleNamespace(text=text, label=label)

    def test_copy_buttons_are_added_after_answer_controls_and_packed_by_label(
        self, monkeypatch
    ):
        items = [
            self._copy_item("/tmp/a", "A"),
            self._copy_item("/tmp/b", "B"),
            self._copy_item("/tmp/long", "This label is over twenty"),
        ]
        monkeypatch.setattr(
            formatting,
            "import_module",
            lambda name: SimpleNamespace(
                display_question_copy_items=lambda _q: self._copy_display(items)
            ),
        )

        _, keyboard = render_question_message(
            {"question": "Pick?", "options": [{"label": "One"}, {"label": "Two"}]},
            index=0,
            total=1,
            selected=None,
            prefix="copy1234",
        )

        rows = keyboard.inline_keyboard
        assert rows[0][0].text == "One"
        assert rows[1][0].text == "Two"
        assert rows[2][0].text == "💬 Custom"
        assert [button.text for button in rows[3]] == ["📋 A", "📋 B"]
        assert [button.text for button in rows[4]] == ["📋 This label is over twenty"]
        assert rows[3][0].copy_text.text == "/tmp/a"

    def test_copy_text_boundary_and_copyable_prose_section(self, monkeypatch):
        items = [
            self._copy_item("x" * 256, "short in prose"),
            self._copy_item("y" * 257, "long"),
            self._copy_item("/outside/path", "outside"),
        ]
        monkeypatch.setattr(
            formatting,
            "import_module",
            lambda name: SimpleNamespace(
                display_question_copy_items=lambda _q: self._copy_display(items)
            ),
        )

        text, keyboard = render_question_message(
            {"question": "The short value is " + "x" * 256 + "."},
            index=0,
            total=1,
            selected=None,
            prefix="copy1234",
        )

        assert len(keyboard.inline_keyboard[-1]) == 2
        assert keyboard.inline_keyboard[-1][0].copy_text.text == "x" * 256
        assert keyboard.inline_keyboard[-1][1].copy_text.text == "/outside/path"
        assert all(
            button.copy_text.text != "y" * 257
            for row in keyboard.inline_keyboard
            for button in row
            if button.copy_text is not None
        )
        assert "*Copyable*" in text
        assert "long" in text
        assert "outside" in text
        assert "y" * 257 in text
        assert "/outside/path" in text

    def test_copyable_code_entity_escapes_backticks_and_backslashes(self, monkeypatch):
        item = self._copy_item(r"`echo \hello`", "shell `arg`")
        monkeypatch.setattr(
            formatting,
            "import_module",
            lambda name: SimpleNamespace(
                display_question_copy_items=lambda _q: self._copy_display(
                    [item], unavailable=2
                )
            ),
        )

        text, _ = render_question_message(
            {"question": "Run the command"},
            index=0,
            total=1,
            selected=None,
            prefix="copy1234",
        )

        assert "shell \\`arg\\`" in text
        assert "\\`echo \\\\hello\\`" in text
        assert "_2 copyable item\\(s\\) unavailable\\._" in text

    def test_copy_metadata_is_ignored_when_facade_is_unavailable(self, monkeypatch):
        def missing_facade(_name):
            raise ImportError("old sase")

        monkeypatch.setattr(formatting, "import_module", missing_facade)
        question = {"question": "Same output?", "copy": ["secret"]}

        text, keyboard = render_question_message(
            question,
            index=0,
            total=1,
            selected=None,
            prefix="copy1234",
        )

        assert text == "❓ *Question*\n\nSame output?"
        assert len(keyboard.inline_keyboard) == 1
        assert keyboard.inline_keyboard[0][0].text == "💬 Custom"

    def test_multi_select_buttons_include_checks_and_submit(self):
        text, keyboard = render_question_message(
            {
                "question": "Which DB?",
                "options": [{"label": "PostgreSQL"}, {"label": "SQLite"}],
                "multiSelect": True,
            },
            index=1,
            total=3,
            selected=["PostgreSQL"],
            prefix="abcd1234",
        )

        assert "Question 2 of 3" in text
        assert "Which DB?" in text
        buttons = keyboard.inline_keyboard
        assert buttons[0][0].text == "☑️ PostgreSQL"
        assert buttons[1][0].text == "⬜ SQLite"
        assert buttons[2][0].text == "✅ Submit"
        assert buttons[2][1].text == "💬 Custom"
        assert buttons[2][0].callback_data == "question:abcd1234:submit"

    def test_answered_question_escapes_summary_and_question(self):
        text = format_answered_question(
            {"question": "Use v2.0?", "header": "API"},
            index=1,
            total=2,
            selected=["REST"],
            custom_feedback=None,
        )

        assert "Question 2 of 2" in text
        assert "REST" in text
        assert "Use v2\\.0?" in text

    def test_completion_summary_numbers_answers(self):
        text = format_questions_complete(
            [
                {"selected": ["PostgreSQL", "SQLite"], "custom_feedback": None},
                {"selected": ["Other"], "custom_feedback": "Use v2.0"},
            ]
        )

        assert "All 2 questions answered" in text
        assert "1\\. PostgreSQL, SQLite" in text
        assert '2\\. "Use v2\\.0" \\(custom\\)' in text


class TestFormatWorkflowComplete:
    def test_no_keyboard(self):
        n = _make_notification(
            sender="crs",
            notes=["Workflow completed successfully"],
        )
        text, keyboard, attachments = format_notification(n)

        assert "Complete" in text
        assert keyboard is None
        assert attachments == []

    def test_resolves_oversized_prompt_before_building_fork_action(self, monkeypatch):
        full_prompt = "work " * 500 + "\n#gh:sase continue the work"
        n = _make_notification(
            action="JumpToAgent",
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "agent_name": "sase_agent",
                "cl_name": "sase_project",
                "prompt": "sase-notification-blob:v1:deadbeef:20000",
            },
        )
        captured: dict[str, str | None] = {}

        def resolved_action_data(_path, action_data):
            return {**action_data, "prompt": full_prompt}

        def build_fork_copy_text(
            agent_name, *, prompt=None, cl_name=None, vcs_tag=None
        ):
            captured["prompt"] = prompt
            return "full-prompt-copy"

        monkeypatch.setattr(
            "sase.notifications.payloads.resolve_notification_action_data",
            resolved_action_data,
        )
        monkeypatch.setattr(
            "sase.notifications.payloads.resolve_notification_notes",
            lambda _path, notes: list(notes),
        )
        monkeypatch.setattr(formatting, "build_fork_copy_text", build_fork_copy_text)

        text, keyboard, _ = format_notification(n)

        assert "sase-notification-blob:v1:" not in text
        assert captured["prompt"] == full_prompt
        assert keyboard is not None
        assert keyboard.inline_keyboard[0][0].copy_text is not None
        assert keyboard.inline_keyboard[0][0].copy_text.text == "full-prompt-copy"

    def test_includes_agent_name(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={"agent_name": "c"},
        )
        text, keyboard, attachments = format_notification(n)

        assert "Complete" in text
        assert "_@c_" in text
        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.text == "🍴 Fork"
        assert button.copy_text is not None
        assert button.copy_text.text == "#fork:c "

    def test_includes_bead_display_and_fork_button(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "agent_name": "sase-x.3",
                "bead_display": "sase-x.3 - Fix the thing",
            },
        )
        text, keyboard, _ = format_notification(n)

        assert "*Bead:* sase\\-x\\.3 \\- Fix the thing" in text
        assert text.index("_@sase\\-x\\.3_") < text.index("*Bead:*")
        assert text.index("*Bead:*") < text.index("Agent completed")
        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.copy_text is not None
        assert button.copy_text.text == "#fork:sase-x.3 "

    def test_humanizes_visible_text_and_copy_vcs_but_keeps_agent_ref_raw(
        self, monkeypatch
    ):
        monkeypatch.setattr(
            formatting,
            "display_cl_name",
            lambda name: "SASE Core_task" if name == "sase_task" else name,
        )
        monkeypatch.setattr(
            formatting,
            "display_cl_names_in_text",
            lambda text: text.replace("gh_sase-org__sase", "sase").replace(
                "sase_task", "SASE Core_task"
            ),
        )
        monkeypatch.setattr(
            formatting,
            "display_vcs_refs_in_text",
            lambda text: text.replace("gh_sase-org__sase", "sase"),
        )
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: sase_task"],
            action_data={
                "agent_name": "sase_task",
                "bead_display": "sase_task - Fix the thing",
                "prompt": "#gh:gh_sase-org__sase Continue sase_task",
                "cl_name": "gh_sase-org__sase_foo",
            },
        )

        from unittest.mock import patch

        with patch(
            "sase.macro.extract_vcs_workflow_tag",
            return_value="#gh:gh_sase-org__sase ",
        ):
            text, keyboard, _ = format_notification(n)

        assert "_@SASE Core\\_task_" in text
        assert "*Bead:* SASE Core\\_task \\- Fix the thing" in text
        assert "Agent completed: SASE Core\\_task" in text
        assert "\\#gh:sase Continue SASE Core\\_task" in text
        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.copy_text is not None
        assert button.copy_text.text == "#gh:sase_foo #fork:sase_task "

    def test_includes_runtime_without_changing_existing_fields(self):
        from unittest.mock import patch

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as png:
            png.write(b"\x89PNG\r\n\x1a\n")
            png_file = png.name

        n = _make_notification(
            sender="user-agent",
            notes=["CLAUDE(opus) completed: my-workflow"],
            files=[png_file],
            action_data={
                "agent_name": "sase-x.3",
                "bead_display": "sase-x.3 - Fix the thing",
                "llm_provider": "claude",
                "model": "opus",
                "prompt": "#gh:sase Fix the bug",
                "cl_name": "sase_foobar_1",
                "runtime": "4m32s",
            },
        )
        with patch(
            "sase.macro.extract_vcs_workflow_tag",
            return_value="#gh:sase ",
        ):
            text, keyboard, attachments = format_notification(n)

        assert "CLAUDE\\(opus\\) Complete" in text
        assert "*Bead:* sase\\-x\\.3 \\- Fix the thing" in text
        assert "*Runtime:* 4m32s" in text
        assert "📝 *Prompt:*\n\\#gh:sase Fix the bug" in text
        assert text.index("*Bead:*") < text.index("*Runtime:*")
        assert text.index("*Runtime:*") < text.index("CLAUDE\\(opus\\) completed")
        assert attachments == [png_file]
        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.text == "🍴 Fork"
        assert button.copy_text is not None
        assert button.copy_text.text == "#gh:sase_foobar_1 #fork:sase-x.3 "

        Path(png_file).unlink()

    def test_renders_output_variables_sorted_and_escaped(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "output_variables": json.dumps(
                    {
                        "status": "ok",
                        "report_path": "dist/report.md",
                        "STOP": "1",
                    }
                )
            },
        )
        text, _, _ = format_notification(n)

        assert "📤 *Output Variables:*" in text
        assert "• *report\\_path:* `dist/report.md`" in text
        assert "• *status:* `ok`" in text
        assert "STOP" not in text
        assert text.index("report\\_path") < text.index("*status:*")

    def test_renders_multiline_output_variable_as_code_block(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "output_variables": json.dumps({"notes": "line 1\nline `2`\\end"})
            },
        )
        text, _, _ = format_notification(n)

        assert "• *notes:*\n```\nline 1\nline \\`2\\`\\\\end\n```" in text

    def test_renders_structured_output_variables_with_canonical_blocks(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "output_variables": json.dumps(
                    {
                        "config": {
                            "retries": 3,
                            "targets": [
                                "unit",
                                {"name": "smoke", "required": True},
                            ],
                        },
                        "empty_list": [],
                        "empty_map": {},
                    }
                )
            },
        )
        text, _, _ = format_notification(n)

        assert (
            "• *config:*\n```\n"
            "retries: 3\n"
            "targets:\n"
            "  - unit\n"
            "  - name: smoke\n"
            "    required: true\n"
            "```"
        ) in text
        assert "• *empty\\_list:*\n```\n[]\n```" in text
        assert "• *empty\\_map:*\n```\n{}\n```" in text

    def test_structured_output_variable_truncates_at_line_boundary(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "output_variables": json.dumps(
                    {
                        "config": {
                            "a": "a" * 120,
                            "b": "b" * 120,
                            "c": "c" * 120,
                        }
                    }
                )
            },
        )
        text, _, _ = format_notification(n)

        section = text[text.index("• *config:*") :]
        assert f"a: {'a' * 120}" in section
        assert f"b: {'b' * 120}" in section
        assert "\nc:" not in section
        assert f"b: {'b' * 120}\n…\n```" in section

    def test_output_variables_appear_after_pr_and_before_prompt(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "pr_url": "https://github.com/example/repo/pull/123",
                "output_variables": json.dumps({"status": "ok"}),
                "prompt": "#gh:sase Fix the bug",
            },
        )
        text, _, _ = format_notification(n)

        assert text.index("🔗 *PR:*") < text.index("📤 *Output Variables:*")
        assert text.index("📤 *Output Variables:*") < text.index("📝 *Prompt:*")

    def test_omits_output_variables_for_missing_or_malformed_json(self):
        missing = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
        )
        malformed = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={"output_variables": "{not json"},
        )

        missing_text, _, _ = format_notification(missing)
        malformed_text, _, _ = format_notification(malformed)

        assert "📤 *Output Variables:*" not in missing_text
        assert "📤 *Output Variables:*" not in malformed_text

    def test_omits_output_variables_when_only_stop_is_present(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={"output_variables": json.dumps({"STOP": "1"})},
        )
        text, _, _ = format_notification(n)

        assert "📤 *Output Variables:*" not in text

    def test_output_variable_empty_and_long_values(self):
        long_value = "x" * (formatting.OUTPUT_VARIABLE_VALUE_MAX + 5)
        truncated = "x" * formatting.OUTPUT_VARIABLE_VALUE_MAX + "…"
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "output_variables": json.dumps({"empty": "", "long": long_value})
            },
        )
        text, _, _ = format_notification(n)

        assert "• *empty:* _\\(empty\\)_" in text
        assert f"• *long:* `{truncated}`" in text

    def test_output_variables_cap_displayed_count(self):
        variables = {
            f"k{i:02d}": "v"
            for i in range(formatting.OUTPUT_VARIABLES_MAX_DISPLAYED + 3)
        }
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={"output_variables": json.dumps(variables)},
        )
        text, _, _ = format_notification(n)

        assert "• *k00:* `v`" in text
        assert "• *k19:* `v`" in text
        assert "• *k20:* `v`" not in text
        assert "• _…and 3 more_" in text

    def test_omits_bead_display_line_when_absent(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={"agent_name": "sase-x.3"},
        )
        text, _, _ = format_notification(n)

        assert "*Bead:*" not in text

    def test_shows_provider_model_label(self):
        n = _make_notification(
            sender="user-agent",
            notes=["CLAUDE(opus) completed: my-workflow"],
            action_data={
                "agent_name": "c",
                "llm_provider": "claude",
                "model": "opus",
            },
        )
        text, _, _ = format_notification(n)

        assert "CLAUDE\\(opus\\) Complete" in text
        assert "_@c_" in text

    def test_diff_icon_when_diff_present(self):
        with tempfile.NamedTemporaryFile(suffix=".diff", delete=False) as f:
            f.write(b"diff --git a/foo.py b/foo.py\n")
            diff_file = f.name

        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            files=[diff_file],
        )
        text, _, _ = format_notification(n)
        assert "✅✏️" in text
        assert "Complete" in text

        Path(diff_file).unlink()

    def test_no_diff_icon_without_diff(self):
        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
        )
        text, _, _ = format_notification(n)
        assert text.startswith("✅ ")
        assert "✏️" not in text

    def test_fork_uses_cl_name_over_project(self):
        from unittest.mock import patch

        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "agent_name": "c",
                "prompt": "#gh:sase Fix the bug",
                "cl_name": "sase_foobar_1",
            },
        )
        with patch(
            "sase.macro.extract_vcs_workflow_tag",
            return_value="#gh:sase ",
        ):
            _, keyboard, _ = format_notification(n)

        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.copy_text is not None
        assert button.copy_text.text == "#gh:sase_foobar_1 #fork:c "

    def test_fork_without_cl_name_uses_original_tag(self):
        from unittest.mock import patch

        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: my-workflow"],
            action_data={
                "agent_name": "c",
                "prompt": "#gh:sase Fix the bug",
            },
        )
        with patch(
            "sase.macro.extract_vcs_workflow_tag",
            return_value="#gh:sase ",
        ):
            _, keyboard, _ = format_notification(n)

        assert keyboard is not None
        button = keyboard.inline_keyboard[0][0]
        assert button.copy_text is not None
        assert button.copy_text.text == "#gh:sase #fork:c "

    def test_preserves_workflow_complete_media_attachments(self):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as png:
            png.write(b"\x89PNG\r\n\x1a\n")
            png_file = png.name
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as jpg:
            jpg.write(b"\xff\xd8\xff")
            jpg_file = jpg.name
        with tempfile.NamedTemporaryFile(suffix=".gif", delete=False) as gif:
            gif.write(b"GIF89a")
            gif_file = gif.name
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as mp4:
            mp4.write(b"\x00\x00\x00\x18ftypmp42")
            mp4_file = mp4.name
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as mp3:
            mp3.write(b"ID3\x04\x00\x00\x00\x00\x00\x00")
            mp3_file = mp3.name
        with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as m4a:
            m4a.write(b"\x00\x00\x00\x18ftypM4A ")
            m4a_file = m4a.name

        n = _make_notification(
            sender="user-agent",
            notes=["Agent completed: media-update"],
            files=[
                png_file,
                jpg_file,
                gif_file,
                mp4_file,
                mp3_file,
                m4a_file,
                "/missing/not-attached.gif",
            ],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [
            png_file,
            jpg_file,
            gif_file,
            mp4_file,
            mp3_file,
            m4a_file,
        ]

        Path(png_file).unlink()
        Path(jpg_file).unlink()
        Path(gif_file).unlink()
        Path(mp4_file).unlink()
        Path(mp3_file).unlink()
        Path(m4a_file).unlink()

    def test_coalesces_motion_media_variants_at_the_groups_original_position(
        self, tmp_path: Path
    ):
        first_mp4 = tmp_path / "first.mp4"
        marker = tmp_path / "notes.txt"
        first_gif = tmp_path / "first.gif"
        second_gif = tmp_path / "second.gif"
        second_mp4 = tmp_path / "second.mp4"
        for path in (first_mp4, marker, first_gif, second_gif, second_mp4):
            path.touch()

        n = _make_notification(
            sender="user-agent",
            files=[
                str(p) for p in (first_mp4, marker, first_gif, second_gif, second_mp4)
            ],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(first_gif), str(marker), str(second_gif)]

    def test_retains_video_only_and_distinct_stem_media_in_order(self, tmp_path: Path):
        video_only = tmp_path / "video-only.mov"
        animation = tmp_path / "animation.gif"
        different_video = tmp_path / "different.mp4"
        for path in (video_only, animation, different_video):
            path.touch()

        n = _make_notification(
            sender="user-agent",
            files=[str(p) for p in (video_only, animation, different_video)],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(video_only), str(animation), str(different_video)]

    def test_retains_same_stem_motion_media_in_different_directories(
        self, tmp_path: Path
    ):
        first_dir = tmp_path / "first"
        second_dir = tmp_path / "second"
        first_dir.mkdir()
        second_dir.mkdir()
        animation = first_dir / "demo.gif"
        video = second_dir / "demo.mp4"
        animation.touch()
        video.touch()

        n = _make_notification(
            sender="user-agent",
            files=[str(animation), str(video)],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(animation), str(video)]

    def test_retains_static_image_beside_preferred_same_stem_animation(
        self, tmp_path: Path
    ):
        poster = tmp_path / "demo.png"
        video = tmp_path / "demo.mp4"
        animation = tmp_path / "demo.gif"
        for path in (poster, video, animation):
            path.touch()

        n = _make_notification(
            sender="user-agent",
            files=[str(poster), str(video), str(animation)],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(poster), str(animation)]

    def test_motion_media_priority_is_case_insensitive_and_deterministic(
        self, tmp_path: Path
    ):
        clip_webm = tmp_path / "clip.WEBM"
        clip_mov = tmp_path / "clip.MOV"
        clip_m4v = tmp_path / "clip.M4V"
        clip_mp4 = tmp_path / "clip.MP4"
        demo_webm = tmp_path / "demo.WEBM"
        demo_gif = tmp_path / "demo.GIF"
        for path in (
            clip_webm,
            clip_mov,
            clip_m4v,
            clip_mp4,
            demo_webm,
            demo_gif,
        ):
            path.touch()

        n = _make_notification(
            sender="user-agent",
            files=[
                str(clip_webm),
                str(demo_webm),
                str(clip_mov),
                str(clip_m4v),
                str(clip_mp4),
                str(demo_gif),
            ],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(clip_mp4), str(demo_gif)]


class TestFormatErrorDigest:
    def test_with_digest_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("Error details here")
            digest_file = f.name

        n = _make_notification(
            sender="axe",
            notes=["3 error(s) in the last hour"],
            files=[digest_file],
        )
        text, keyboard, attachments = format_notification(n)

        assert "Error Digest" in text
        assert keyboard is None
        assert digest_file in attachments

        Path(digest_file).unlink()

    def test_missing_digest_file(self):
        n = _make_notification(
            sender="axe",
            notes=["2 error(s) in the last hour"],
            files=["/nonexistent/digest.txt"],
        )
        text, keyboard, attachments = format_notification(n)

        assert "Error Digest" in text
        assert attachments == []


class TestFormatImage:
    def test_with_existing_image_file(self):
        with tempfile.NamedTemporaryFile(mode="wb", suffix=".png", delete=False) as f:
            f.write(b"\x89PNG\r\n\x1a\n")
            image_file = f.name

        n = _make_notification(
            sender="image",
            notes=["Generated image with gemini-3-pro-image-preview"],
            files=[image_file],
            action_data={"model": "gemini-3-pro-image-preview"},
        )
        text, keyboard, attachments = format_notification(n)

        assert "Image Generated" in text
        assert "gemini\\-3\\-pro\\-image\\-preview" in text
        assert keyboard is None
        assert image_file in attachments

        Path(image_file).unlink()

    def test_preserves_explicit_same_stem_motion_media_variants(self, tmp_path: Path):
        animation = tmp_path / "generated.gif"
        video = tmp_path / "generated.mp4"
        animation.touch()
        video.touch()

        n = _make_notification(
            sender="image",
            files=[str(animation), str(video)],
        )
        _text, _keyboard, attachments = format_notification(n)

        assert attachments == [str(animation), str(video)]


class TestFormatGeneric:
    def test_fallback_format(self):
        n = _make_notification(
            sender="unknown-sender",
            notes=["Something happened"],
        )
        text, keyboard, attachments = format_notification(n)

        assert "unknown\\-sender" in text
        assert "Something happened" in text
        assert keyboard is None
        assert attachments == []


class TestCodeBlocksToInline:
    def test_simple_code_block(self):
        text = "before\n```python\ndef foo():\n    pass\n```\nafter"
        result = _code_blocks_to_inline(text)
        assert "```" not in result
        assert "`def foo():`" in result
        assert "`    pass`" in result
        assert "before" in result
        assert "after" in result

    def test_code_block_without_language(self):
        text = "```\nsome code\n```"
        result = _code_blocks_to_inline(text)
        assert result == "`some code`"

    def test_no_code_blocks(self):
        text = "plain text with `inline code`"
        assert _code_blocks_to_inline(text) == text

    def test_multiple_code_blocks(self):
        text = "```py\na\n```\ntext\n```js\nb\n```"
        result = _code_blocks_to_inline(text)
        assert "```" not in result
        assert "`a`" in result
        assert "`b`" in result
        assert "text" in result

    def test_blank_lines_in_code(self):
        text = "```\nline1\n\nline2\n```"
        result = _code_blocks_to_inline(text)
        lines = result.split("\n")
        assert lines[0] == "`line1`"
        assert lines[1] == ""  # blank line preserved (not wrapped)
        assert lines[2] == "`line2`"


class TestExpandableBlockquote:
    def test_single_line(self):
        result = _wrap_expandable_blockquote("hello world")
        assert result == "**>hello world||"

    def test_multi_line(self):
        result = _wrap_expandable_blockquote("line one\nline two\nline three")
        assert result == "**>line one\n>line two\n>line three||"

    def test_empty_string(self):
        assert _wrap_expandable_blockquote("") == ""

    def test_code_block_at_end(self):
        # Code block closing ``` at end should put || on its own line
        result = _wrap_expandable_blockquote("some code\n```")
        assert result.endswith("\n>||")
        assert "```||" not in result

    def test_preserves_inner_formatting(self):
        result = _wrap_expandable_blockquote("*bold*\n`code`")
        assert result == "**>*bold*\n>`code`||"

    def test_blank_lines_use_zwsp(self):
        """Blank lines become zero-width spaces so Telegram keeps one blockquote."""
        result = _wrap_expandable_blockquote("header\n\nbody")
        assert result == "**>header\n>\u200b\n>body||"

    def test_consecutive_blank_lines_collapsed(self):
        result = _wrap_expandable_blockquote("a\n\n\n\nb")
        assert result == "**>a\n>\u200b\n>b||"

    def test_leading_trailing_blanks_stripped(self):
        result = _wrap_expandable_blockquote("\n\nfirst\nlast\n\n")
        assert result == "**>first\n>last||"

    def test_content_with_sections_stays_single_blockquote(self):
        """Simulates plan content with headers and code blocks."""
        content = "\n*Design*\n\nSome paragraph\n\n```yaml\ncode\n```\n\n*Decisions*\n"
        result = _wrap_expandable_blockquote(content)
        # Should be one continuous blockquote (single **> at start, single || at end)
        assert result.count("**>") == 1
        assert result.endswith(">*Decisions*||")


class TestFormatNotesText:
    def test_short_notes_plain(self):
        notes = ["Short note"]
        result = _format_notes_text(notes)
        assert "**>" not in result  # no blockquote
        assert "Short note" in result

    def test_long_notes_in_blockquote(self):
        long_note = "x" * (EXPANDABLE_THRESHOLD + 100)
        result = _format_notes_text([long_note])
        assert result.startswith("**>")
        assert "||" in result

    def test_very_long_notes_truncated_in_blockquote(self):
        long_note = "x" * (NOTES_TRUNCATION_THRESHOLD + 500)
        result = _format_notes_text([long_note])
        assert result.startswith("**>")
        assert "see TUI for full output" in result


class TestNoteTruncation:
    def test_short_notes_not_truncated(self):
        n = _make_notification(
            action="HITL",
            sender="hitl",
            notes=["Short HITL output"],
        )
        text, _, _ = format_notification(n)
        assert "see TUI for full output" not in text

    def test_long_hitl_notes_truncated(self):
        long_note = "x" * (NOTES_TRUNCATION_THRESHOLD + 500)
        n = _make_notification(
            action="HITL",
            sender="hitl",
            notes=[long_note],
        )
        text, _, _ = format_notification(n)
        assert "see TUI for full output" in text

    def test_long_notes_use_expandable_blockquote(self):
        long_note = "x" * (EXPANDABLE_THRESHOLD + 100)
        n = _make_notification(
            action="HITL",
            sender="hitl",
            notes=[long_note],
        )
        text, _, _ = format_notification(n)
        assert "**>" in text  # expandable blockquote marker

    def test_long_generic_notes_truncated(self):
        long_note = "y" * (NOTES_TRUNCATION_THRESHOLD + 100)
        n = _make_notification(
            sender="unknown",
            notes=[long_note],
        )
        text, _, _ = format_notification(n)
        assert "see TUI for full output" in text

    def test_long_error_digest_notes_truncated(self):
        long_note = "z" * (NOTES_TRUNCATION_THRESHOLD + 100)
        n = _make_notification(
            sender="axe",
            notes=[long_note],
            files=["/nonexistent/digest.txt"],
        )
        text, _, _ = format_notification(n)
        assert "see TUI for full output" in text
