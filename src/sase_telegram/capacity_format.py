"""Render the shared runner capacity view as a single editable Telegram card."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from itertools import islice
from typing import Any

from sase.core.runner_slots import (
    CapacityHoldingRow,
    CapacityQueuedRow,
    MachineCapacityView,
    capacity_gauge_cells,
    format_capacity_duration,
)
from sase.integrations.provider_badges import provider_emoji_badge
from sase.llm_provider.model_label import compact_model_token, middle_truncate

from sase_telegram import formatting
from sase_telegram.agent_format import HTML_CHUNK_LIMIT, html_escape

_DOTS = {
    "ok": "🟢",
    "tight": "🟡",
    "full": "🟠",
    "over": "🔴",
    "blocked": "⛔",
    "unknown": "⚪",
}
_ROW_LIMITS = (20, 12, 8, 4, 2, 0)


def _text(value: str, *, name: bool = False) -> str:
    line = " ".join(value.split())
    if name:
        line = middle_truncate(line, 40)
    return html_escape(line if len(line) <= 200 else line[:199] + "…")


def _name(value: str) -> str:
    return _text(formatting.display_cl_name(value), name=True)


def _quantity(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _title(view: MachineCapacityView, machine: str) -> str:
    verdict = view.verdict
    dot = _DOTS[verdict.tone] if verdict else _DOTS["unknown"]
    title = verdict.title if verdict else "Capacity is unknown"
    return f"🔋 <b>Capacity</b> · {_text(machine, name=True)}\n{dot} {_text(title)}"


def _totals(view: MachineCapacityView) -> str:
    parts = [f"{_quantity(view.occupied)} of {_quantity(view.limit)} units in use"]
    if view.admission_blocked:
        parts.append("free unknown")
    elif view.verdict and view.verdict.tone == "over":
        parts.append(f"{_quantity(view.occupied - view.limit)} over")
    parts.append(f"{len(view.queued)} queued" if view.queued else "nobody queued")
    return " · ".join(parts)


def _override(view: MachineCapacityView, tzinfo: Any) -> str:
    info = view.limit_info
    if not info or not info.override_source:
        return ""
    icon = "⚠️" if info.override_long_lived else "🎚️"
    details = []
    age = info.override_age_seconds
    if age is not None:
        duration = (
            f"{int(age // 86400)}d" if age >= 86400 else format_capacity_duration(age)
        )
        details.append(f"{duration} old")
    if info.override_expires_at is None:
        details.append("no end")
    else:
        end = datetime.fromtimestamp(info.override_expires_at, tzinfo)
        details.append(f"until {end:%Y-%m-%d %H:%M}")
    source = _text(info.override_source)
    line = f"{icon} Limit {_quantity(info.effective)} is a {source} override ({', '.join(details)})"
    if info.configured is not None:
        line += f" · config says {_quantity(info.configured)}"
    return line


def _identity(row: CapacityHoldingRow | CapacityQueuedRow) -> str:
    provider = row.model.provider if row.model else None
    badge = "⚙️" if row.role else provider_emoji_badge(provider) or "•"
    return f"{badge} <b>{_name(row.name)}</b>"


def _claim(row: CapacityHoldingRow) -> str:
    parts = [_identity(row)]
    if row.role:
        parts.append(_text(row.role))
    elif row.model and row.model.model:
        parts.append(_text(compact_model_token(row.model).plain))
    if row.charged_weight != 1:
        parts.append(f"{_quantity(row.charged_weight)} units")
    parts.append(format_capacity_duration(row.running_seconds))
    if riders := len(row.rider_names):
        parts.append(f"+{riders} rider" if riders == 1 else f"+{riders} riders")
    return " · ".join(parts)


def _capacity_only(row: CapacityQueuedRow) -> bool:
    # The tone reflects only the first blocker. A hold can follow it.
    return row.tone == "capacity" and len(row.blockers) == 1


def _queued(row: CapacityQueuedRow, limit: float) -> str:
    parts = [f"#{row.queue_position} {_identity(row)}"]
    if _capacity_only(row):
        if row.requested_weight != 1:
            parts.append(f"needs {_quantity(row.requested_weight)}")
        if row.admission_limit != limit:
            parts.append(f"budget {_quantity(row.admission_limit)}")
    elif row.blocker:
        parts.append(_text(formatting.display_cl_names_in_text(row.blocker)))
    parts.append(format_capacity_duration(row.waiting_seconds))
    return " · ".join(parts)


def _queue_heading(view: MachineCapacityView) -> str:
    """Describe the full queue, even when some of its rows won't fit."""
    budgets = Counter(
        row.admission_limit for row in view.queued if row.admission_limit != view.limit
    )
    heading = f"⏳ <b>Queued</b> · {len(view.queued)}"
    if budgets:
        breakdown = ", ".join(
            f"{budgets[value]} at budget {_quantity(value)}"
            for value in sorted(budgets, reverse=True)
        )
        heading += f" ({breakdown})"
    if (
        view.verdict
        and view.verdict.tone in {"ok", "tight"}
        and all(
            _capacity_only(row) and row.admission_limit < view.limit
            for row in view.queued
        )
    ):
        heading += "\n<i>No queued agent fits its lower budget at the current load.</i>"
    return heading


def _preview(rows: list[str], count: int, limit: int) -> list[str]:
    visible = rows[:limit]
    if count > len(visible):
        visible.append(f"… +{count - len(visible)} more")
    return visible


def _claims(view: MachineCapacityView, rows: list[str], limit: int) -> str:
    count = len(view.charged)
    lines = [
        f"⚡ <b>Using capacity</b> · {count} {'claim' if count == 1 else 'claims'}"
    ]
    if count:
        lines.extend(_preview(rows, count, limit))
    elif view.admission_blocked:
        lines.append("No known claims, so free capacity is unknown.")
    else:
        lines.append("Nothing is using capacity.")
    if view.zero_weight:
        total = len(view.zero_weight)
        names = [_name(row.name) for row in view.zero_weight[: min(3, limit)]]
        lines.append(
            f"+{total} at zero weight: " + ", ".join(_preview(names, total, limit))
        )
    return "\n".join(lines)


def _sections(*sections: str) -> str:
    return "\n\n".join(section for section in sections if section)


def _summary(view: MachineCapacityView, title: str, totals: str, footer: str) -> str:
    """Retain only bounded fields when even the zero-row card overflows."""
    if view.accounting_unavailable:
        summary = _sections(title, totals, "⚠️ Holder accounting unavailable.", footer)
    else:
        counts = (
            (len(view.charged), "claims"),
            (len(view.zero_weight), "at zero weight"),
            (len(view.queued), "queued"),
            (sum(g.count for g in view.attention_groups), "needing attention"),
            (len(view.diagnostics), "diagnostics"),
            (sum(g.count for g in view.waiting_groups), "waiting"),
        )
        omitted = " · ".join(f"{n} {label}" for n, label in counts if n)
        warning = "⚠️ Capacity accounting is invalid." if view.admission_blocked else ""
        summary = _sections(
            title, totals, warning, f"Omitted: {omitted}" if omitted else "", footer
        )
    assert len(summary) <= HTML_CHUNK_LIMIT
    return summary


def build_capacity_card(view: MachineCapacityView, *, machine: str, tzinfo: Any) -> str:
    """Keep the entire escaped HTML in one message so Refresh can edit it."""
    title = _title(view, machine)
    header = title
    verdict = view.verdict
    if (
        verdict
        and verdict.detail
        and not (view.queued and verdict.tone in {"ok", "tight", "full"})
    ):
        header += (
            f"\n<i>{_text(formatting.display_cl_names_in_text(verdict.detail))}</i>"
        )
    gauge = "".join(cell.char for cell in capacity_gauge_cells(view, 29)).rstrip()
    totals = _totals(view)
    meter = f"<code>{html_escape(gauge)}</code>\n{totals}" if gauge else totals
    top = _sections(header, meter, _override(view, tzinfo))
    checked = datetime.fromtimestamp(view.computed_at, tzinfo)
    footer = f"<i>🕐 Checked {checked:%H:%M:%S}</i>"
    if view.accounting_unavailable:
        card = _sections(top, footer)
        if len(card) <= HTML_CHUNK_LIMIT:
            return card
        return _summary(view, title, totals, footer)

    # Format at most one screenful once, then shorten whole lists together.
    max_rows = _ROW_LIMITS[0]
    members = (
        (name, group.reason_label)
        for group in view.attention_groups
        for name in group.members
    )
    attention_count = sum(len(group.members) for group in view.attention_groups)
    attention = [
        f"<b>{_name(name)}</b> · {_text(reason)}"
        for name, reason in islice(members, max_rows)
    ]
    diagnostics = _preview(
        [_text(formatting.display_cl_names_in_text(d)) for d in view.diagnostics[:3]],
        len(view.diagnostics),
        3,
    )
    claims = [_claim(row) for row in view.charged[:max_rows]]
    queue_heading = _queue_heading(view) if view.queued else ""
    queued = [_queued(row, view.limit) for row in view.queued[:max_rows]]
    waiting = " · ".join(
        f"{group.count} {_text(group.reason_label)}" for group in view.waiting_groups
    )
    bottom = _sections(f"💤 Not running: {waiting}" if waiting else "", footer)

    for limit in _ROW_LIMITS:
        warnings = _preview(attention, attention_count, limit) + diagnostics
        if warnings:
            warnings.insert(0, "⚠️ <b>Needs attention</b>")
        queue = ""
        if view.queued:
            rows = "\n".join(_preview(queued, len(view.queued), limit))
            if limit:
                rows = f"<blockquote expandable>{rows}</blockquote>"
            queue = f"{queue_heading}\n{rows}"
        card = _sections(
            top, "\n".join(warnings), _claims(view, claims, limit), queue, bottom
        )
        if len(card) <= HTML_CHUNK_LIMIT:
            return card

    return _summary(view, title, totals, footer)
