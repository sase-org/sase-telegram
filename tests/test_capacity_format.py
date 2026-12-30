"""The /capacity card must stay legible and editable at any queue depth."""

from dataclasses import replace
from datetime import UTC, timedelta, timezone
from xml.etree import ElementTree

import pytest
from rich.cells import cell_len
from sase.core.runner_slots import (
    CapacityHoldingRow,
    CapacityIdleGroup,
    CapacityLimitInfo,
    CapacityModelIdentity,
    CapacityQueuedRow,
    CapacityVerdict,
    MachineCapacityView,
)

from sase_telegram import formatting
from sase_telegram.agent_format import HTML_CHUNK_LIMIT
from sase_telegram.capacity_format import build_capacity_card

_CLAIM = CapacityHoldingRow(
    name="work",
    kind="worker",
    charged_weight=2,
    weight_source="explicit",
    since=None,
    authored_budget=None,
    owner_key="key",
    artifact_dir="dir",
    running_seconds=3660,
    model=CapacityModelIdentity("opus", "claude", "high"),
)
_QUEUED = CapacityQueuedRow(
    name="next",
    queue_position=1,
    requested_weight=1,
    admission_limit=6,
    blocker="blocked by capacity",
    blockers=("blocked by capacity",),
    eligible=False,
    slot_requested_at=None,
    waiting_seconds=120,
    model=_CLAIM.model,
)
_WAITING = CapacityIdleGroup("not_started", "waiting to start", 2, ("one", "two"))
_IDLE = MachineCapacityView(
    headline="",
    limit_line="",
    snapshot_line="",
    running_line=None,
    over_limit_note=None,
    riders=(),
    total_charged=0,
    queued=(),
    diagnostics=(),
    admission_blocked=False,
    accounting_unavailable=False,
    limit=8,
    free=8,
    computed_at=3661,
    verdict=CapacityVerdict("ok", "8 units free", None),
)
_BUSY = replace(
    _IDLE,
    occupied=6,
    total_charged=6,
    free=2,
    verdict=CapacityVerdict(
        "ok", "2 units free — room for 2 more default-weight agents", "queue head"
    ),
    charged=(
        replace(_CLAIM, rider_names=("rider",)),
        replace(
            _CLAIM,
            name="check",
            model=None,
            role="verify monitor",
            charged_weight=1,
            running_seconds=720,
        ),
        replace(
            _CLAIM, name="other", model=None, charged_weight=3, running_seconds=None
        ),
    ),
    zero_weight=(replace(_CLAIM, name="watch", charged_weight=0),),
    queued=(
        _QUEUED,
        replace(
            _QUEUED,
            name="last",
            queue_position=2,
            model=None,
            admission_limit=5.5,
            requested_weight=1.5,
        ),
    ),
    waiting_groups=(
        _WAITING,
        CapacityIdleGroup("pending_gate", "waiting on a gate", 1, ("paused",)),
    ),
    inactive_groups=(CapacityIdleGroup("done", "done", 1, ("finished",)),),
)


def _card(view=_BUSY, machine="athena", tzinfo=UTC):
    return build_capacity_card(view, machine=machine, tzinfo=tzinfo)


def test_busy_card() -> None:
    assert (
        _card()
        == """🔋 <b>Capacity</b> · athena
🟢 2 units free — room for 2 more default-weight agents

<code>██ ██ ██ ██ ██ ██ ░░ ░░</code>
6 of 8 units in use · 2 queued

⚡ <b>Using capacity</b> · 3 claims
🎭 <b>work</b> · opus@high · 2 units · 1h01m · +1 rider
⚙️ <b>check</b> · verify monitor · 12m
• <b>other</b> · 3 units · —
+1 at zero weight: watch

⏳ <b>Queued</b> · 2 (1 at budget 6, 1 at budget 5.5)
<i>No queued agent fits its lower budget at the current load.</i>
<blockquote expandable>#1 🎭 <b>next</b> · budget 6 · 2m
#2 • <b>last</b> · needs 1.5 · budget 5.5 · 2m</blockquote>

💤 Not running: 2 waiting to start · 1 waiting on a gate

<i>🕐 Checked 01:01:01</i>"""
    )


@pytest.mark.parametrize(
    ("tone", "dot"),
    [
        ("ok", "🟢"),
        ("tight", "🟡"),
        ("full", "🟠"),
        ("over", "🔴"),
        ("blocked", "⛔"),
        ("unknown", "⚪"),
    ],
)
def test_verdict_and_queue_detail(tone, dot) -> None:
    verdict = CapacityVerdict(tone, "verdict", "detail")
    card = _card(replace(_BUSY, verdict=verdict))
    assert f"{dot} verdict" in card
    assert ("<i>detail</i>" in card) == (tone not in {"ok", "tight", "full"})
    assert ("fits its lower budget" in card) == (tone in {"ok", "tight"})
    assert "<i>detail</i>" in _card(replace(_IDLE, verdict=verdict))


def test_idle_and_missing_verdict() -> None:
    card = _card(replace(_IDLE, verdict=None, limit=0))
    assert "⚪ Capacity is unknown" in card
    assert "0 of 0 units in use · nobody queued" in card
    assert "Nothing is using capacity." in card
    assert "<code>" not in card
    assert "Queued" not in card
    assert "blockquote" not in card


def test_over_budget_and_blocked_subtotal() -> None:
    view = replace(_IDLE, occupied=9.5, verdict=CapacityVerdict("over", "Over", None))
    assert "9.5 of 8 units in use · 1.5 over · nobody queued" in _card(view)
    for subtotal in (4, 9.5):
        card = _card(
            replace(
                view,
                occupied=subtotal,
                admission_blocked=True,
                verdict=CapacityVerdict("blocked", "Blocked", "See warnings"),
                attention_groups=(replace(_WAITING, reason_label="invalid weight"),),
                diagnostics=("bad weight",),
            )
        )
        assert "units in use · free unknown · nobody queued" in card
        assert "1.5 over" not in card
        assert "No known claims, so free capacity is unknown." in card
        assert (
            "⚠️ <b>Needs attention</b>\n<b>one</b> · invalid weight\n<b>two</b> · invalid weight\nbad weight"
            in card
        )


def test_unavailable_shows_totals_and_override_only() -> None:
    info = CapacityLimitInfo(5, 8, "TUI", 0, None, 19 * 86400, True)
    view = replace(
        _BUSY,
        limit=5,
        limit_info=info,
        accounting_unavailable=True,
        verdict=CapacityVerdict("unknown", "Totals only", "Cannot show holders"),
        diagnostics=("hidden",),
        attention_groups=(_WAITING,),
    )
    card = _card(view)
    assert "⚪ Totals only\n<i>Cannot show holders</i>" in card
    assert "6 of 5 units in use · 2 queued" in card
    assert "⚠️ Limit 5 is a TUI override (19d old, no end) · config says 8" in card
    assert "Checked" in card
    for hidden in (
        "Using capacity",
        "Queued",
        "Not running",
        "Needs attention",
        "hidden",
        "watch",
    ):
        assert hidden not in card


def test_expiring_override_uses_local_time_and_reported_source() -> None:
    info = CapacityLimitInfo(8, None, "CLI", 0, 7200, 3600, False)
    card = _card(replace(_IDLE, limit_info=info), tzinfo=timezone(timedelta(hours=-5)))
    assert "🎚️ Limit 8 is a CLI override (1h00m old, until 1969-12-31 21:00)" in card
    assert "config says" not in card
    assert "Checked 20:01:01" in card


def test_fractional_claim_zero_weight_and_riders() -> None:
    row = replace(_CLAIM, charged_weight=0.5, rider_names=("a", "b"))
    zero = tuple(replace(row, name=f"z{i}", charged_weight=0) for i in range(4))
    card = _card(replace(_IDLE, charged=(row,), occupied=0.5, zero_weight=zero))
    assert "0.5 of 8 units in use" in card
    assert "1 claim\n🎭 <b>work</b> · opus@high · 0.5 units · 1h01m · +2 riders" in card
    assert "+4 at zero weight: z0, z1, z2" in card
    assert "z3" not in card


@pytest.mark.parametrize("tone", ["ready", "held", "deferred", "never_fits", "other"])
def test_non_capacity_reasons_are_kept(tone) -> None:
    row = replace(_QUEUED, tone=tone, blocker=f"{tone} reason")
    card = _card(replace(_BUSY, queued=(row,)))
    assert f"<b>next</b> · {tone} reason · 2m" in card
    assert "fits its lower budget" not in card


def test_capacity_only_default_weight_and_budget_need_no_explanation() -> None:
    card = _card(replace(_BUSY, queued=(replace(_QUEUED, admission_limit=8),)))
    assert "<b>Queued</b> · 1\n<blockquote expandable>#1 🎭 <b>next</b> · 2m" in card


def test_hold_after_capacity_even_off_screen_suppresses_explanation() -> None:
    held = replace(
        _QUEUED,
        blockers=("capacity", "hold"),
        blocker="needs 1; held by tester",
        queue_position=21,
    )
    card = _card(replace(_BUSY, queued=(_QUEUED, held)))
    assert "needs 1; held by tester" in card
    assert "fits its lower budget" not in card
    hidden = _card(replace(_BUSY, queued=(_QUEUED,) * 20 + (held,)))
    assert "(21 at budget 6)" in hidden
    assert "… +1 more" in hidden
    assert "held by tester" not in hidden
    assert "fits its lower budget" not in hidden


def test_display_names_and_single_line_html(monkeypatch) -> None:
    def humanize(value):
        return value.replace("project_key", "ice & <fire>")

    monkeypatch.setattr(formatting, "display_cl_name", humanize)
    monkeypatch.setattr(formatting, "display_cl_names_in_text", humanize)
    row = replace(
        _CLAIM, name="project_key\nname", model=CapacityModelIdentity("model\n&<>")
    )
    queue = replace(_QUEUED, tone="held", name=row.name, blocker="held by\nproject_key")
    view = replace(
        _BUSY,
        charged=(row,),
        zero_weight=(row,),
        queued=(queue,),
        verdict=CapacityVerdict("blocked", "A & B", "see project_key"),
        attention_groups=(
            replace(_WAITING, members=(row.name,), reason_label="bad\n&"),
        ),
        diagnostics=("one\n<bad>", "two", "x" * 201, "fourth"),
    )
    card = _card(view, machine="h\n&<>")
    assert "h &amp;&lt;&gt;\n⛔ A &amp; B" in card
    assert "model &amp;&lt;&gt;" in card
    assert "project_key" not in card
    assert card.count("ice &amp; &lt;fire&gt; name") == 4
    assert "held by ice &amp; &lt;fire&gt;" in card
    assert "see ice &amp; &lt;fire&gt;" in card
    assert "bad &amp;\none &lt;bad&gt;\ntwo\n" + "x" * 199 + "…" in card
    assert "fourth" not in card


def _assert_fits(card: str) -> None:
    assert len(card) <= HTML_CHUNK_LIMIT
    xml = card.replace("<blockquote expandable>", "<blockquote>")
    ElementTree.fromstring(f"<card>{xml}</card>")
    assert "<blockquote></blockquote>" not in xml
    assert "Nothing is using" not in card


def test_large_lists_fit_with_complete_tags_and_counts() -> None:
    name = "begin" + "界" * 100 + "end"
    view = replace(
        _BUSY,
        charged=(replace(_CLAIM, name=name),) * 60,
        queued=(replace(_QUEUED, name=name),) * 200,
        attention_groups=(replace(_WAITING, count=37, members=(name,) * 37),),
        diagnostics=("x" * 500,) * 3,
    )
    card = _card(view)
    _assert_fits(card)
    shown = card.count("opus@high")
    assert shown in {2, 4, 8, 12}
    assert card.count("begin") == 3 * shown
    label = card.split("<b>begin", 1)[1].split("</b>", 1)[0]
    assert "…" in label and label.endswith("end")
    assert cell_len("begin" + label) <= 40
    for total in (37, 60, 200):
        assert f"… +{total - shown} more" in card
    assert "60 claims" in card
    assert "200 at budget 6" in card


def test_hiding_every_row_preserves_counts() -> None:
    name = "&" * 70
    view = replace(
        _BUSY,
        charged=(replace(_CLAIM, name=name),) * 60,
        queued=(replace(_QUEUED, name=name),) * 200,
        diagnostics=("&" * 200,) * 3,
    )
    card = _card(view)
    _assert_fits(card)
    assert "… +60 more" in card and "… +200 more" in card
    assert "blockquote" not in card


def test_summary_survives_huge_budget_breakdown_and_escaped_diagnostics() -> None:
    view = replace(
        _BUSY,
        charged=(_CLAIM,) * 60,
        admission_blocked=True,
        verdict=CapacityVerdict("blocked", "Blocked", "detail"),
        queued=tuple(replace(_QUEUED, admission_limit=i / 100) for i in range(200)),
        diagnostics=("&" * 200,) * 3,
    )
    card = _card(view, machine="&" * 1000)
    _assert_fits(card)
    assert "⛔ Blocked" in card
    assert "6 of 8 units in use · free unknown · 200 queued" in card
    assert "⚠️ Capacity accounting is invalid." in card
    assert "60 claims" in card and "3 diagnostics" in card
    assert "detail" not in card and "at budget" not in card
    assert card.endswith("<i>🕐 Checked 01:01:01</i>")
