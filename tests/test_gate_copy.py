"""Tests for copyable text on Telegram gates: snippets and code in notes."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sase.notification_gates.models import GateOption
from sase.notifications.models import Notification

from sase_telegram import formatting, gate_flow
from sase_telegram.formatting import (
    COPY_TEXT_MAX,
    MAX_MESSAGE_LENGTH,
    NOTES_TRUNCATION_THRESHOLD,
    format_notification,
    render_gate_keyboard,
)
from sase_telegram.gate_flow import GateView


def _entities(text: str) -> list[str]:
    """Return what a tap on each code entity in MarkdownV2 *text* copies."""
    found: list[str] = []
    pos = 0
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
            continue
        fence = next((f for f in ("```", "`") if text.startswith(f, pos)), None)
        if fence is None:
            pos += 1
            continue
        pos += len(fence)
        content = ""
        while not text.startswith(fence, pos):
            pos += text[pos] == "\\"
            content += text[pos]
            pos += 1
        pos += len(fence)
        if fence == "```":
            content = content.split("\n", 1)[1].removesuffix("\n")
        found.append(content)
    return found


def _item(text: str, label: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(text=text, label=label)


def _view(
    items: Sequence[SimpleNamespace] = (),
    *,
    unavailable: int = 0,
    kind: str = "custom",
) -> GateView:
    options = tuple(
        GateOption.from_mapping(
            {
                "id": option_id,
                "label": option_id.title(),
                "command": {"argv": [f"commands/{option_id}"]},
            },
            index,
        )
        for index, option_id in enumerate(("proceed", "cancel"))
    )
    return GateView(
        bundle_path=Path("/nonexistent/bundle"),
        request_id="telegram-copy",
        kind=kind,
        options=options,
        groups=(),
        branches=(("proceed",), ("cancel",)),
        copy_items=tuple(items),
        copy_unavailable=unavailable,
    )


def _notification(
    notes: list[str], *, action: str = "CustomGate", **action_data: str
) -> Notification:
    return Notification(
        id="copy1234-0000",
        timestamp="2026-12-27T00:00:00+00:00",
        sender="safety-agent",
        notes=notes,
        action=action,
        action_data={"bundle_path": "/nonexistent/bundle", **action_data},
    )


def _format(
    monkeypatch: pytest.MonkeyPatch,
    notes: list[str],
    view: GateView,
    **kwargs: Any,
) -> tuple[str, Any]:
    monkeypatch.setattr(formatting, "load_gate_view", lambda *_a, **_k: view)
    text, keyboard, _ = format_notification(_notification(notes, **kwargs))
    return text, keyboard


def _rows(keyboard: Any) -> list[list[str]]:
    return [[button.text for button in row] for row in keyboard.inline_keyboard]


def test_copy_buttons_sit_below_unchanged_decisions() -> None:
    items = [
        _item("claude auth status", "Check sign-in"),
        _item("claude login", "Sign in"),
        _item("/tmp/report.md"),
    ]

    plain = render_gate_keyboard("copy1234", _view())
    keyboard = render_gate_keyboard("copy1234", _view(items))

    decisions = len(plain.inline_keyboard)
    assert keyboard.inline_keyboard[:decisions] == plain.inline_keyboard
    assert _rows(keyboard)[decisions:] == [
        ["📋 Check sign-in", "📋 Sign in"],
        ["📋 /tmp/report.md"],
    ]
    copied = [b for row in keyboard.inline_keyboard[decisions:] for b in row]
    assert [button.copy_text.text for button in copied] == [i.text for i in items]
    assert all(button.callback_data is None for button in copied)


def test_button_and_code_block_split_at_256_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fits, too_long = "x" * COPY_TEXT_MAX, "y" * (COPY_TEXT_MAX + 1)

    text, keyboard = _format(
        monkeypatch, ["Pick one"], _view([_item(fits, "fits"), _item(too_long, "long")])
    )

    assert COPY_TEXT_MAX == 256
    assert _rows(keyboard)[-1] == ["📋 fits"]
    assert keyboard.inline_keyboard[-1][0].copy_text.text == fits
    assert _entities(text) == [too_long]
    assert "• long\n" in text


def test_long_value_with_backticks_and_backslashes_copies_exactly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    value = "printf '%s\\n' `id -un` \\\n  | tee ```out``` # " + "z" * COPY_TEXT_MAX

    text, _ = _format(monkeypatch, ["Run it"], _view([_item(value, "a `b` \\ c")]))

    assert _entities(text) == [value]


def test_values_that_do_not_fit_are_dropped_whole_and_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [_item(letter * 1500, letter) for letter in "abcd"]
    small = _item("e" * 300, "e")

    text, keyboard = _format(monkeypatch, ["Pick one"], _view([*items, small]))

    assert len(text) <= MAX_MESSAGE_LENGTH
    # The two that fit are whole, and a later small one still gets its place.
    assert _entities(text) == ["a" * 1500, "b" * 1500, "e" * 300]
    assert "_2 snippets are only in the TUI \\(too long for this message\\)\\._" in text
    assert _rows(keyboard) == [["• Proceed", "• Cancel"]]


@pytest.mark.parametrize("budget_edge", [0, 1])
def test_a_value_is_printed_up_to_the_exact_budget(budget_edge: int) -> None:
    view = _view([_item("v" * 300, "v")])
    full = formatting._gate_copy_section(view, MAX_MESSAGE_LENGTH)

    section = formatting._gate_copy_section(view, len(full) - budget_edge)

    if budget_edge:
        assert _entities(section) == []
        assert "1 snippet is only in the TUI" in section
    else:
        assert section == full


@pytest.mark.parametrize("character", ["n", "."])
def test_long_notes_still_leave_room_to_report_dropped_values(
    monkeypatch: pytest.MonkeyPatch, character: str
) -> None:
    # Escaping doubles the dots, so those notes alone would overflow a message.
    notes = [character * (NOTES_TRUNCATION_THRESHOLD + 100)]

    text, _ = _format(
        monkeypatch, notes, _view([_item("v" * 2000, "v")], unavailable=1)
    )

    assert len(text) <= MAX_MESSAGE_LENGTH
    assert "see TUI for full output" in text
    assert "1 snippet is only in the TUI" in text
    assert "1 copyable item\\(s\\) unavailable" in text


def test_preview_shrinks_for_a_long_value_and_never_overflows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    preview = tmp_path / "preview.md"
    preview.write_text("preview line\n" * 400, encoding="utf-8")

    for size in (1000, 3700, 3900):
        value = "v" * size
        text, _ = _format(
            monkeypatch,
            ["Pick one"],
            _view([_item(value, "v")]),
            preview_path=str(preview),
        )

        assert len(text) <= MAX_MESSAGE_LENGTH
        assert _entities(text) == [value]
        assert "truncated, see attached" in text


def test_gate_without_snippets_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    text, keyboard = _format(monkeypatch, ["Pick one"], _view())

    assert text == "🛡️ *Custom Request*\n*From:* safety\\-agent\n\nPick one"
    assert _rows(keyboard) == [["• Proceed", "• Cancel"]]


class TestDeclaredCopy:
    def test_reads_the_stored_envelope(self) -> None:
        envelope = {
            "presentation": {
                "copy": [{"label": "Status", "text": "git status"}, {"text": 7}]
            }
        }

        items, unavailable = gate_flow._declared_copy(envelope)

        assert [(item.text, item.label) for item in items] == [("git status", "Status")]
        assert unavailable == 1

    @pytest.mark.parametrize("error", [ImportError, AttributeError])
    def test_older_sase_has_no_snippets(
        self, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
    ) -> None:
        def older_sase(_name: str) -> Any:
            if error is ImportError:
                raise ImportError("old sase")
            return SimpleNamespace()

        monkeypatch.setattr(gate_flow, "import_module", older_sase)

        assert gate_flow._declared_copy({"presentation": {}}) == ((), 0)

    def test_a_failed_read_never_reaches_the_gate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(_envelope: Any) -> Any:
            raise RuntimeError("binding is missing")

        monkeypatch.setattr(
            gate_flow,
            "import_module",
            lambda _name: SimpleNamespace(declared_gate_copy=broken),
        )

        assert gate_flow._declared_copy({"presentation": {}}) == ((), 0)


class TestGateNotesCode:
    @pytest.mark.parametrize(
        ("note", "rendered"),
        [
            ("Run `sase run -x` now.", "Run `sase run -x` now\\."),
            ("`a.b` and `c-d`", "`a.b` and `c-d`"),
            (r"Use `C:\tmp`", r"Use `C:\\tmp`"),
            ("Show ``echo `id` `` first", "Show `echo \\`id\\` ` first"),
            ("Show `` `id` `` first", "Show `\\`id\\`` first"),
            ("An odd ` stays", "An odd \\` stays"),
            ("Odd ``a` stays", "Odd \\`\\`a\\` stays"),
            ("Split `over\nlines` stays", "Split \\`over\nlines\\` stays"),
            ("Blank ` ` stays", "Blank \\` \\` stays"),
            ("```bash\necho 1\n\necho `x`\n```", "```\necho 1\n\necho \\`x\\`\n```"),
            ("```bash\necho 1", "\\`\\`\\`bash\necho 1"),
        ],
    )
    def test_backtick_text_becomes_code(self, note: str, rendered: str) -> None:
        assert formatting._format_gate_notes([note]) == rendered

    def test_long_notes_keep_code_inside_one_quote(self) -> None:
        notes = ["Run `sase run -x`.", "w" * 600, "```sh\nls -la\npwd\n```", "End `x`"]

        text = formatting._format_gate_notes(notes)

        assert text.startswith("**>Run `sase run -x`\\.\n>w")
        assert text.endswith("\n>`ls -la`\n>`pwd`\n>End `x`||")
        assert "```" not in text

    def test_a_span_cut_by_truncation_stays_plain(self) -> None:
        note = "w" * (NOTES_TRUNCATION_THRESHOLD - 5) + "`sase run -x` tail"

        text = formatting._format_gate_notes([note])

        assert _entities(text) == []
        assert "\\`sase\n" in text
        assert "see TUI for full output" in text

    def test_patch_names_are_rewritten_only_outside_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import sase.project_display_names as names

        monkeypatch.setattr(
            names,
            "humanize_cl_names_in_text",
            lambda text: text.replace("gh_org__sase", "sase"),
        )
        notes = [
            "Patch gh_org__sase: run `git switch gh_org__sase`",
            "```\ncd gh_org__sase\n```",
            "in gh_org__sase",
        ]

        assert formatting._format_gate_notes(notes) == (
            "Patch sase: run `git switch gh_org__sase`\n"
            "```\ncd gh_org__sase\n```\n"
            "in sase"
        )

    @pytest.mark.parametrize(
        "action", ["CustomGate", "HITL", "LaunchApproval", "PlanApproval"]
    )
    def test_every_gate_message_renders_code(
        self, monkeypatch: pytest.MonkeyPatch, action: str
    ) -> None:
        text, _ = _format(monkeypatch, ["Run `sase run -x`"], _view(), action=action)

        assert "Run `sase run -x`" in text

    def test_other_notifications_keep_literal_backticks(self) -> None:
        text, _, _ = format_notification(
            replace(_notification(["Run `sase run -x`"]), action=None)
        )

        assert "Run \\`sase run \\-x\\`" in text

    def test_fitted_notes_keep_code_and_stay_within_budget(self) -> None:
        notes = ["Run `sase run -x`. " + "a-b.c " * 100]

        text = formatting._fit_gate_notes(notes, 400)

        assert len(text) <= 400
        assert _entities(text) == ["sase run -x"]
        assert "see TUI for full output" in text
