"""Message formatting and MarkdownV2 escaping for Telegram notifications."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence, Set
from datetime import date
from importlib import import_module
from pathlib import Path
from typing import Any

from telegram import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from sase.core.output_variable_display import (
    format_var_value_block,
    var_value_is_container,
)
from sase.core.output_variable_values import coerce_var_map
from sase.notification_gates.models import GateOption
from sase.notification_gates.registry import adapter_for_action
from sase.notifications.models import Notification
from sase_telegram.macro_compat import InputType

from sase_telegram import callback_data
from sase_telegram.gate_flow import (
    GateProgress,
    GateView,
    feedback_mode,
    group_for_branch,
    initial_progress,
    load_gate_view,
    load_progress,
    option_for_id,
    option_index,
)
from sase_telegram.gate_inputs import GateInputStep, encode_input_token
from sase_telegram.group import copied_prompt_tag
from sase_telegram.question_flow import (
    CUSTOM_SELECTED_LABEL,
    is_multi_select,
    load_question_request,
)

log = logging.getLogger(__name__)

# Telegram message limit
MAX_MESSAGE_LENGTH = 4096

# Truncation threshold for notes/plan content (hard cap before blockquote wrapping)
NOTES_TRUNCATION_THRESHOLD = 3500

# Content longer than this is wrapped in an expandable blockquote (Bot API 7.4+)
EXPANDABLE_THRESHOLD = 500

# Telegram's limit for the text one copy button can hold
COPY_TEXT_MAX = 256

#: How a prompt in the shared group asks for a typed answer. Inbound looks for
#: it in the message being replied to, so it can recognise a finished prompt.
REPLY_REQUEST = "Reply to this message"

# Max chars of prompt text to display in workflow-complete messages
PROMPT_DISPLAY_MAX = 1000

# Workflow completions send one representative for alternate encodings of the
# same motion-media artifact. Lower values are preferred.
_MOTION_MEDIA_EXTENSION_PRIORITY = {
    ".gif": 0,
    ".mp4": 1,
    ".m4v": 2,
    ".mov": 3,
    ".webm": 4,
}

_GATE_DEFAULT_ICONS = {
    "CustomGate": "🛡️",
    "EpicApproval": "📋",
    "HITL": "🔧",
    "LaunchApproval": "🚀",
    "PlanApproval": "📋",
    "UserQuestion": "❓",
}

_GENERIC_GATE_TITLES = {
    "CustomGate": "Custom Request",
}

# Max chars of each output-variable value to display in workflow-complete messages.
# Structured blocks truncate at a complete-line boundary when possible.
OUTPUT_VARIABLE_VALUE_MAX = 300

# Max output variables to display in workflow-complete messages
OUTPUT_VARIABLES_MAX_DISPLAYED = 20

# Keep plan properties aligned with the ordering in ACE's Plans detail surface.
_PLAN_PROPERTY_ORDER = (
    "title",
    "tier",
    "kind",
    "status",
    "create_time",
    "created",
    "created_at",
    "goal",
)

# Plan messages share one Telegram message budget.  Metadata-heavy plans reserve
# a useful body preview while short review notes retain their existing rendering.
_PLAN_BODY_RESERVE = 900
_PLAN_NOTES_MAX_LENGTH = 800
_PLAN_VALUE_TRUNCATION_MARKER = "… (see attached plan)"
_PLAN_BODY_TRUNCATION_MARKER = "… (body truncated, see attached plan)"
_PROPERTIES_DIVIDER = "━" * 20

# Characters that must be escaped in MarkdownV2
_MARKDOWN_V2_SPECIAL = r"_*[]()~`>#+-=|{}.!"

# Matches ``` code blocks in MarkdownV2 output (language specifier optional)
_CODE_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)\n```", re.DOTALL)

# Matches code in gate notes: a closed ``` fence, or backtick runs of one length
# around text on a single line. Anything else keeps its backticks as text.
_NOTE_CODE_RE = re.compile(
    r"^ {0,3}(?P<fence>`{3,})[^`\n]*\n(?P<block>[\s\S]*?)\n {0,3}(?P=fence)`*[ \t]*$"
    r"|(?<!`)(?P<ticks>`+)(?!`)(?P<code>[^\n]+?)(?<!`)(?P=ticks)(?!`)",
    re.MULTILINE,
)

# Regex for inline markdown formatting (order matters: code > bold > italic > link)
_INLINE_PATTERN = re.compile(
    r"(`[^`]+`)"  # inline code
    r"|(\*\*(.+?)\*\*)"  # bold
    r"|(\*([^*]+?)\*)"  # italic
    r"|(\[([^\]]+)\]\(([^)]+)\))"  # links
)


def display_project_name(project: str) -> str:
    """Return the Telegram-visible project name for a canonical project key."""
    try:
        from sase.project_display_names import project_display_name_for
    except ImportError:
        return project

    try:
        return project_display_name_for(project)
    except Exception:
        return project


def display_cl_name(name: str) -> str:
    """Return the Telegram-visible Patch/agent name."""
    try:
        from sase.project_display_names import humanize_cl_name
    except ImportError:
        return name

    try:
        return humanize_cl_name(name)
    except Exception:
        return name


def display_cl_names_in_text(text: str) -> str:
    """Humanize project refs and standalone Patch/agent names in visible text."""
    display_text = display_vcs_refs_in_text(text)
    try:
        from sase.project_display_names import humanize_cl_names_in_text
    except ImportError:
        return display_text

    try:
        return humanize_cl_names_in_text(display_text)
    except Exception:
        return display_text


def display_vcs_refs_in_text(text: str) -> str:
    """Humanize canonical project refs in Telegram copy/display text."""
    try:
        from sase.project_display_names import humanize_vcs_refs_in_text
    except ImportError:
        return text

    try:
        return humanize_vcs_refs_in_text(text)
    except Exception:
        return text


def build_fork_copy_text(
    agent_name: str | None,
    *,
    prompt: str | None = None,
    vcs_tag: str | None = None,
    cl_name: str | None = None,
) -> str | None:
    """Build Telegram copy text for forking an agent on this machine."""
    if not isinstance(agent_name, str) or not agent_name.strip():
        return None

    agent_name = agent_name.strip()
    fork_text = f"#fork:{agent_name} "
    resolved_vcs_tag = vcs_tag if isinstance(vcs_tag, str) and vcs_tag.strip() else ""

    if isinstance(prompt, str) and prompt:
        from sase.project_tags import effective_vcs_workflow_tag

        resolved_vcs_tag = effective_vcs_workflow_tag(prompt) or resolved_vcs_tag

    if resolved_vcs_tag:
        from sase_telegram.macro_compat import replace_ref_in_vcs_tag

        if isinstance(cl_name, str) and cl_name:
            resolved_vcs_tag = replace_ref_in_vcs_tag(resolved_vcs_tag, cl_name)
        displayed_vcs_tag = display_vcs_refs_in_text(resolved_vcs_tag).strip()
        if displayed_vcs_tag:
            fork_text = f"{displayed_vcs_tag} {fork_text}"

    return f"{copied_prompt_tag()}{fork_text}"


def display_safe_stem(stem: str) -> str:
    """Return the Telegram-visible filename stem for safe project prefixes."""
    try:
        from sase.project_display_names import humanize_safe_stem
    except ImportError:
        return stem

    try:
        return humanize_safe_stem(stem)
    except Exception:
        return stem


def escape_markdown_v2(text: str) -> str:
    """Escape special characters for Telegram MarkdownV2 format."""
    return re.sub(r"([" + re.escape(_MARKDOWN_V2_SPECIAL) + r"])", r"\\\1", text)


def _escape_code_entity(text: str) -> str:
    """Escape content inside code/pre entities for MarkdownV2.

    Inside pre and code entities, only '\\' and '`' need escaping.
    """
    return text.replace("\\", "\\\\").replace("`", "\\`")


def _escape_link_url(url: str) -> str:
    """Escape URL inside MarkdownV2 link parentheses.

    Inside (...) of inline links, only ')' and '\\' need escaping.
    """
    return url.replace("\\", "\\\\").replace(")", "\\)")


def _convert_inline(text: str) -> str:
    """Convert inline markdown formatting to Telegram MarkdownV2.

    Handles: inline code, **bold**, *italic*, and [text](url) links.
    All other text is escaped for MarkdownV2.
    """
    parts: list[str] = []
    pos = 0

    for match in _INLINE_PATTERN.finditer(text):
        # Escape plain text before this match
        if match.start() > pos:
            parts.append(escape_markdown_v2(text[pos : match.start()]))

        if match.group(1):  # inline code
            code = match.group(1)[1:-1]
            parts.append(f"`{_escape_code_entity(code)}`")
        elif match.group(2):  # bold **...**
            inner = match.group(3)
            parts.append(f"*{_convert_inline(inner)}*")
        elif match.group(4):  # italic *...*
            inner = match.group(5)
            parts.append(f"_{_convert_inline(inner)}_")
        elif match.group(6):  # link [text](url)
            link_text = match.group(7)
            link_url = match.group(8)
            parts.append(
                f"[{escape_markdown_v2(link_text)}]({_escape_link_url(link_url)})"
            )

        pos = match.end()

    # Escape remaining text after last match
    if pos < len(text):
        parts.append(escape_markdown_v2(text[pos:]))

    return "".join(parts)


def markdown_to_telegram_v2(md: str) -> str:
    """Convert standard markdown to Telegram MarkdownV2 format.

    Handles headers, bold/italic, bullet/numbered lists, code blocks,
    horizontal rules, tables, links, and YAML frontmatter stripping.
    """
    lines = md.split("\n")
    result: list[str] = []
    i = 0

    # Strip YAML frontmatter
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() != "---":
            i += 1
        if i < len(lines):
            i += 1  # skip closing ---
        # Skip blank line after frontmatter
        while i < len(lines) and not lines[i].strip():
            i += 1

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # Code blocks
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            code_content = "\n".join(code_lines)
            escaped_code = _escape_code_entity(code_content)
            result.append(f"```{lang}\n{escaped_code}\n```")
            if i < len(lines):
                i += 1  # skip closing ```
            continue

        # Headers
        header_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if header_match:
            header_text = header_match.group(2)
            converted = _convert_inline(header_text)
            result.append(f"\n*{converted}*\n")
            i += 1
            continue

        # Horizontal rules
        if re.match(r"^[-*_]{3,}$", stripped):
            result.append("━━━━━━━━━━━━━━━━━━━━")
            i += 1
            continue

        # Table rows — collect and render as code block
        if stripped.startswith("|") and stripped.endswith("|"):
            table_lines: list[str] = []
            while (
                i < len(lines)
                and lines[i].strip().startswith("|")
                and lines[i].strip().endswith("|")
            ):
                table_lines.append(lines[i])
                i += 1
            table_content = "\n".join(table_lines)
            escaped_table = _escape_code_entity(table_content)
            result.append(f"```\n{escaped_table}\n```")
            continue

        # Bullet lists
        bullet_match = re.match(r"^(\s*)-\s+(.+)$", line)
        if bullet_match:
            indent = len(bullet_match.group(1))
            content = bullet_match.group(2)
            prefix = "  " * (indent // 2) + "•"
            result.append(f"{prefix} {_convert_inline(content)}")
            i += 1
            continue

        # Numbered lists
        num_match = re.match(r"^(\s*)(\d+)\.\s+(.+)$", line)
        if num_match:
            indent = len(num_match.group(1))
            num = num_match.group(2)
            content = num_match.group(3)
            prefix = "  " * (indent // 2) + escape_markdown_v2(f"{num}.")
            result.append(f"{prefix} {_convert_inline(content)}")
            i += 1
            continue

        # Regular text (or blank lines)
        if stripped:
            result.append(_convert_inline(stripped))
        else:
            result.append("")
        i += 1

    return "\n".join(result)


def _code_blocks_to_inline(text: str) -> str:
    """Convert ``` code blocks to per-line inline code for blockquote compat.

    Telegram's MarkdownV2 parser splits expandable blockquotes when they
    contain ``` code blocks.  This replaces each code block with per-line
    inline code (single backticks) which renders correctly inside blockquotes.
    """

    def _replace(m: re.Match[str]) -> str:
        lines = m.group(1).split("\n")
        return "\n".join(f"`{line}`" if line.strip() else line for line in lines)

    return _CODE_BLOCK_RE.sub(_replace, text)


def _wrap_expandable_blockquote(text: str) -> str:
    """Wrap text in a Telegram MarkdownV2 expandable blockquote (Bot API 7.4+).

    First line starts with ``**>``, subsequent lines with ``>``,
    and the closing ``||`` is appended to the last line.

    Empty lines use a zero-width space (``\\u200B``) so Telegram does not
    split the content into multiple separate blockquotes.
    """
    if not text:
        return text
    # Strip leading/trailing blank lines, collapse consecutive blanks, and
    # replace remaining blank lines with a zero-width space to keep the
    # blockquote continuous.
    raw_lines = text.strip("\n").split("\n")
    lines: list[str] = []
    prev_blank = False
    for line in raw_lines:
        if line.strip():
            lines.append(line)
            prev_blank = False
        elif not prev_blank:
            lines.append("\u200b")
            prev_blank = True
    # Drop trailing blank placeholder
    while lines and lines[-1] == "\u200b":
        lines.pop()
    if not lines:
        return text

    result = [f"**>{lines[0]}"]
    for line in lines[1:]:
        result.append(f">{line}")
    # If the last line could interfere with || (e.g. code block closing ```),
    # put the closing marker on its own blockquote line.
    if result[-1].rstrip().endswith("```"):
        result.append(">||")
    else:
        result[-1] += "||"
    return "\n".join(result)


def wrap_expandable_blockquote(text: str) -> str:
    """Public wrapper for the expandable-blockquote renderer."""
    return _wrap_expandable_blockquote(text)


def _format_notes_text(
    notes: list[str],
    max_length: int = NOTES_TRUNCATION_THRESHOLD,
) -> str:
    """Format notes for Telegram, using expandable blockquote for long content.

    Short notes are returned as escaped MarkdownV2 text.
    Long notes (> EXPANDABLE_THRESHOLD) are wrapped in an expandable blockquote.
    Very long notes (> max_length) are truncated before wrapping.
    """
    text = display_cl_names_in_text("\n".join(notes))
    use_blockquote = len(text) > EXPANDABLE_THRESHOLD
    text = _truncate_notes(text, max_length)
    escaped = escape_markdown_v2(text)
    if use_blockquote:
        return _wrap_expandable_blockquote(escaped)
    return escaped


def _truncate_notes(text: str, max_length: int) -> str:
    if len(text) <= max_length:
        return text
    return text[:max_length] + "\n\n... (see TUI for full output)"


def _format_gate_notes(notes: list[str]) -> str:
    """Format gate notes like other notes, with their code tappable to copy.

    Code is found after truncation, so a span the cut broke stays plain text.
    """
    text = _gate_notes_display_text(notes)
    return _render_gate_notes(
        _truncate_notes(text, NOTES_TRUNCATION_THRESHOLD),
        quoted=len(text) > EXPANDABLE_THRESHOLD,
    )


def _gate_notes_display_text(notes: list[str]) -> str:
    """Join gate notes, humanizing names everywhere except inside code.

    Code is there to be copied, so it must stay exactly what the author wrote.
    """
    text = "\n".join(notes)
    parts: list[str] = []
    pos = 0
    for match in _NOTE_CODE_RE.finditer(text):
        parts.append(display_cl_names_in_text(text[pos : match.start()]))
        parts.append(match.group(0))
        pos = match.end()
    parts.append(display_cl_names_in_text(text[pos:]))
    return "".join(parts)


def _render_gate_notes(text: str, *, quoted: bool) -> str:
    """Escape gate notes for MarkdownV2, turning backtick text into code."""
    parts: list[str] = []
    pos = 0
    for match in _NOTE_CODE_RE.finditer(text):
        block, code = match.group("block"), match.group("code")
        content = block if block is not None else code
        if not content.strip():
            continue
        parts.append(escape_markdown_v2(text[pos : match.start()]))
        if block is not None:
            parts.append(f"```\n{_escape_code_entity(block)}\n```")
        else:
            # As in Markdown, one space of padding is not part of the code.
            if code.startswith(" ") and code.endswith(" "):
                code = code[1:-1]
            parts.append(f"`{_escape_code_entity(code)}`")
        pos = match.end()
    parts.append(escape_markdown_v2(text[pos:]))
    rendered = "".join(parts)
    if quoted:
        return _wrap_expandable_blockquote(_code_blocks_to_inline(rendered))
    return rendered


def _read_plan_document(
    plan_file: str,
) -> tuple[str, dict[Any, Any], str]:
    """Read and safely split a plan into source, frontmatter, and body.

    Preview failures are intentionally represented as empty metadata/content so
    they cannot prevent delivery of the approval controls or attachment.
    """
    try:
        content = Path(plan_file).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "", {}, ""

    try:
        from sase.sdd.frontmatter import parse_frontmatter

        frontmatter, body, _had_frontmatter = parse_frontmatter(content)
    except Exception:
        return content, {}, content
    return content, dict(frontmatter), body


def _epic_phase_summary(
    action: str | None,
    frontmatter: Mapping[object, object],
) -> str:
    """Return a compact phase summary for a verified epic phase sequence."""
    if action != "EpicApproval":
        return ""

    phases = frontmatter.get("phases")
    if not isinstance(phases, Sequence) or isinstance(phases, (str, bytes, bytearray)):
        return ""

    count = len(phases)
    label = "phase" if count == 1 else "phases"
    return f" · {count} {label}"


def _epic_phase_size_summary(action: str | None, content: str) -> str:
    """Return normalized epic phase sizes when validation is available."""
    if action != "EpicApproval" or not content:
        return ""

    try:
        plan_validate = import_module("sase.sdd.plan_validate")
        validate_plan = plan_validate.validate_plan
        validation = validate_plan(content, "epic", mode="launch")
        if not validation.ok or validation.plan is None:
            return ""

        phases = validation.plan.phases
        if not phases:
            return ""

        counts = {"small": 0, "medium": 0, "large": 0}
        for phase in phases:
            if phase.size not in counts:
                return ""
            counts[phase.size] += 1
    except Exception:
        # Older SASE installations and preview-time validator failures must not
        # interfere with Telegram notification delivery.
        return ""

    breakdown = " · ".join(f"{count} {size}" for size, count in counts.items() if count)
    return f"Phase sizes: {breakdown}"


def _plan_file_exists(plan_file: str) -> bool:
    """Return whether a plan can still be offered as an attachment."""
    try:
        return Path(plan_file).is_file()
    except OSError:
        return False


def _plan_scalar_text(value: object) -> str:
    """Stringify one YAML scalar predictably for display."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value if value else "—"
    return str(value)


def _plan_mapping_key_text(value: object) -> str:
    """Render a YAML mapping key without treating it as Markdown."""
    if isinstance(value, (Mapping, Sequence, Set)) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        return str(value)
    return _plan_scalar_text(value)


def _render_plan_value_lines(
    value: object,
    *,
    seen: set[int] | None = None,
) -> list[str]:
    """Recursively render a YAML value as deterministic indented lines."""
    if seen is None:
        seen = set()

    if isinstance(value, Mapping):
        if not value:
            return ["{}"]
        value_id = id(value)
        if value_id in seen:
            return ["↻ recursive reference"]
        seen.add(value_id)
        lines: list[str] = []
        try:
            for key, nested_value in value.items():
                key_text = _plan_mapping_key_text(key)
                nested_lines = _render_plan_value_lines(nested_value, seen=seen)
                if len(nested_lines) == 1:
                    lines.append(f"{key_text}: {nested_lines[0]}")
                else:
                    lines.append(f"{key_text}:")
                    lines.extend(f"  {line}" for line in nested_lines)
        finally:
            seen.remove(value_id)
        return lines

    if isinstance(value, Set) and not isinstance(value, (str, bytes, bytearray)):
        if not value:
            return ["[]"]
        ordered_values = sorted(
            value, key=lambda item: _plan_scalar_text(item).casefold()
        )
        return _render_plan_value_lines(ordered_values, seen=seen)

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if not value:
            return ["[]"]
        value_id = id(value)
        if value_id in seen:
            return ["↻ recursive reference"]
        seen.add(value_id)
        lines = []
        try:
            for nested_value in value:
                nested_lines = _render_plan_value_lines(nested_value, seen=seen)
                if len(nested_lines) == 1:
                    lines.append(f"• {nested_lines[0]}")
                else:
                    lines.append("•")
                    lines.extend(f"  {line}" for line in nested_lines)
        finally:
            seen.remove(value_id)
        return lines

    return _plan_scalar_text(value).split("\n")


def _humanize_plan_property_label(key: object) -> str:
    """Turn a frontmatter key into a compact, readable label."""
    key_text = _plan_mapping_key_text(key)
    return key_text.replace("_", " ").strip().capitalize() or "—"


def _ordered_plan_properties(
    frontmatter: Mapping[object, object],
) -> list[tuple[str, str]]:
    """Return every top-level property in ACE-compatible semantic order."""
    known_order = {key: index for index, key in enumerate(_PLAN_PROPERTY_ORDER)}
    items = list(frontmatter.items())
    items.sort(
        key=lambda item: (
            known_order.get(
                _plan_mapping_key_text(item[0]).casefold(), len(known_order)
            ),
            _plan_mapping_key_text(item[0]).casefold(),
            _plan_mapping_key_text(item[0]),
        )
    )
    return [
        (
            _humanize_plan_property_label(key),
            "\n".join(_render_plan_value_lines(value)),
        )
        for key, value in items
    ]


def _truncate_property_value(value: str, max_length: int | None) -> str:
    """Escape a property value, truncating only its data when necessary."""
    escaped = escape_markdown_v2(value)
    if max_length is None or len(escaped) <= max_length:
        return escaped

    marker = escape_markdown_v2(_PLAN_VALUE_TRUNCATION_MARKER)
    if max_length <= len(marker):
        return marker

    low = 0
    high = len(value)
    best = ""
    while low <= high:
        midpoint = (low + high) // 2
        prefix = value[:midpoint].rstrip()
        candidate = f"{escape_markdown_v2(prefix)}\n{marker}" if prefix else marker
        if len(candidate) <= max_length:
            best = prefix
            low = midpoint + 1
        else:
            high = midpoint - 1

    if "\n" in best:
        line_end = best.rfind("\n")
        if line_end >= len(best) // 2:
            best = best[:line_end].rstrip()
    return f"{escape_markdown_v2(best)}\n{marker}" if best else marker


def _render_property_rows(
    properties: list[tuple[str, str]],
    *,
    value_max_length: int | None,
) -> str:
    """Render property label/value rows as Telegram MarkdownV2."""
    rows: list[str] = []
    for label, value in properties:
        escaped_label = escape_markdown_v2(label)
        escaped_value = _truncate_property_value(value, value_max_length)
        if "\n" in escaped_value:
            indented_value = "\n".join(
                f"  {line}" for line in escaped_value.split("\n")
            )
            rows.append(f"*{escaped_label}:*\n{indented_value}")
        else:
            rows.append(f"*{escaped_label}:* {escaped_value}")
    return "\n".join(rows)


def _render_properties_card_with_cap(
    properties: list[tuple[str, str]],
    value_max_length: int | None,
) -> str:
    rows = _render_property_rows(
        properties,
        value_max_length=value_max_length,
    )
    if len(rows) > EXPANDABLE_THRESHOLD:
        rows = _wrap_expandable_blockquote(rows)
    return f"🧾 *Properties*\n{rows}\n{_PROPERTIES_DIVIDER}"


def _render_properties_card(
    properties: list[tuple[str, str]],
    max_length: int | None = None,
) -> str:
    """Render a complete Properties card within its assigned budget."""
    full_card = _render_properties_card_with_cap(properties, None)
    if max_length is None or len(full_card) <= max_length:
        return full_card

    # A small non-zero floor keeps nulls and empty containers distinct while
    # still reducing every unusually large value to the attachment marker.
    low = 32
    high = max(
        (len(escape_markdown_v2(value)) for _, value in properties),
        default=low,
    )
    best = _render_properties_card_with_cap(properties, low)
    if len(best) > max_length:
        return best

    while low <= high:
        midpoint = (low + high) // 2
        candidate = _render_properties_card_with_cap(properties, midpoint)
        if len(candidate) <= max_length:
            best = candidate
            low = midpoint + 1
        else:
            high = midpoint - 1
    return best


def _compact_markdown_v2_spacing(text: str) -> str:
    """Collapse repeated body blanks while preserving fenced-code spacing."""
    compacted: list[str] = []
    in_code_block = False
    previous_blank = False
    for line in text.split("\n"):
        is_fence = line.strip().startswith("```")
        is_blank = not line.strip()
        if not in_code_block and is_blank:
            if previous_blank:
                continue
            previous_blank = True
        else:
            previous_blank = False
        compacted.append(line)
        if is_fence:
            in_code_block = not in_code_block
    return "\n".join(compacted)


def _render_plan_body(body: str, max_length: int | None = None) -> str:
    """Render and, if needed, safely truncate a rich plan-body preview."""
    if not body:
        return ""

    body = body.lstrip("\n")
    converted = _compact_markdown_v2_spacing(markdown_to_telegram_v2(body).strip("\n"))
    use_blockquote = len(converted) > EXPANDABLE_THRESHOLD
    if use_blockquote:
        converted = _code_blocks_to_inline(converted)
        full_preview = _wrap_expandable_blockquote(converted)
    else:
        full_preview = converted
    if max_length is None or len(full_preview) <= max_length:
        return full_preview
    if max_length <= 0:
        return ""

    marker = escape_markdown_v2(_PLAN_BODY_TRUNCATION_MARKER)

    def render_prefix(prefix: str) -> str:
        prefix_converted = _compact_markdown_v2_spacing(
            markdown_to_telegram_v2(prefix).strip("\n")
        )
        if use_blockquote:
            prefix_converted = _code_blocks_to_inline(prefix_converted)
        preview = f"{prefix_converted}\n\n{marker}" if prefix_converted else marker
        return _wrap_expandable_blockquote(preview) if use_blockquote else preview

    marker_only = render_prefix("")
    if len(marker_only) > max_length:
        return ""

    low = 0
    high = len(body)
    best_prefix = ""
    best_preview = marker_only
    while low <= high:
        midpoint = (low + high) // 2
        prefix = body[:midpoint].rstrip()
        candidate = render_prefix(prefix)
        if len(candidate) <= max_length:
            best_prefix = prefix
            best_preview = candidate
            low = midpoint + 1
        else:
            high = midpoint - 1

    if "\n" in best_prefix:
        line_end = best_prefix.rfind("\n")
        if line_end >= len(best_prefix) // 2:
            line_preview = render_prefix(best_prefix[:line_end].rstrip())
            if len(line_preview) <= max_length:
                best_preview = line_preview
    return best_preview


def _fit_gate_notes(notes: list[str], max_length: int) -> str:
    """Render gate notes within their share of the message budget."""
    if max_length <= 0 or not notes:
        return ""
    full = _format_gate_notes(notes)
    if len(full) <= max_length:
        return full

    raw = _gate_notes_display_text(notes)
    use_blockquote = len(raw) > EXPANDABLE_THRESHOLD
    marker = "... (see TUI for full output)"

    def render_prefix(prefix: str) -> str:
        preview = f"{prefix.rstrip()}\n\n{marker}" if prefix.rstrip() else marker
        return _render_gate_notes(preview, quoted=use_blockquote)

    marker_only = render_prefix("")
    if len(marker_only) > max_length:
        return ""

    low = 0
    high = len(raw)
    best = marker_only
    while low <= high:
        midpoint = (low + high) // 2
        candidate = render_prefix(raw[:midpoint])
        if len(candidate) <= max_length:
            best = candidate
            low = midpoint + 1
        else:
            high = midpoint - 1
    return best


def _join_message_sections(*sections: str) -> str:
    return "\n\n".join(section for section in sections if section)


def _format_plan_properties_preview(
    header_text: str,
    notes: list[str],
    properties: list[tuple[str, str]],
    body: str,
) -> str:
    """Assemble plan context, properties, and body under one hard budget."""
    minimum_card = _render_properties_card(properties, 0)
    full_body = _render_plan_body(body)
    body_reserve = min(_PLAN_BODY_RESERVE, len(full_body))

    # Account for the separators around notes/card/body before giving notes
    # their bounded share.  Ordinary short notes render exactly as before.
    separators = 2  # header -> card
    if notes:
        separators += 2
    if full_body:
        separators += 2
    notes_budget = max(
        0,
        MAX_MESSAGE_LENGTH
        - len(header_text)
        - len(minimum_card)
        - body_reserve
        - separators,
    )
    notes_text = _fit_gate_notes(
        notes,
        min(_PLAN_NOTES_MAX_LENGTH, notes_budget),
    )

    prefix = _join_message_sections(header_text, notes_text)
    property_budget = MAX_MESSAGE_LENGTH - len(prefix) - 2
    if full_body:
        property_budget -= 2
    property_target = max(
        len(minimum_card),
        property_budget - body_reserve,
    )
    property_target = min(property_target, property_budget)
    property_card = _render_properties_card(properties, property_target)

    prefix_with_card = _join_message_sections(prefix, property_card)
    if not full_body:
        return prefix_with_card

    body_budget = MAX_MESSAGE_LENGTH - len(prefix_with_card) - 2
    body_preview = _render_plan_body(body, body_budget)
    return _join_message_sections(prefix_with_card, body_preview)


def _format_plan_with_decision_sheet(
    header_text: str,
    notes: list[str],
    sheet_text: str,
    properties: list[tuple[str, str]],
    body: str,
) -> str:
    """Assemble header/notes/sheet/properties/body under the 4,096 budget.

    The Decisions sheet is protected: every ask and its starred default
    line survive whole. Optional notes/Properties/body shrink first by
    whole sections (re-escaped), never by slicing MarkdownV2 strings.
    """
    # Sheet text arrives already budgeted whole-field; never slice it here
    # (a fixed-length cut could split an escape or a decision in half).
    sheet = sheet_text
    minimum_card = _render_properties_card(properties, 0)
    full_body = _render_plan_body(body)
    body_reserve = min(_PLAN_BODY_RESERVE, len(full_body))
    separators = 4  # header -> sheet -> card (+ body)
    if notes:
        separators += 2
    if full_body:
        separators += 2
    notes_budget = max(
        0,
        MAX_MESSAGE_LENGTH
        - len(header_text)
        - len(sheet)
        - len(minimum_card)
        - body_reserve
        - separators,
    )
    notes_text = _fit_gate_notes(notes, min(_PLAN_NOTES_MAX_LENGTH, notes_budget))
    prefix = _join_message_sections(header_text, notes_text, sheet)
    property_budget = MAX_MESSAGE_LENGTH - len(prefix) - 2
    if full_body:
        property_budget -= 2
    property_target = max(len(minimum_card), property_budget - body_reserve)
    property_target = min(property_target, property_budget)
    property_card = _render_properties_card(properties, property_target)
    prefix_with_card = _join_message_sections(prefix, property_card)
    if not full_body:
        return _safe_decision_message(prefix_with_card, header_text, sheet)
    body_budget = MAX_MESSAGE_LENGTH - len(prefix_with_card) - 2
    body_preview = _render_plan_body(body, body_budget)
    return _safe_decision_message(
        _join_message_sections(prefix_with_card, body_preview),
        header_text,
        sheet,
        notes_text=notes_text,
        property_card=property_card,
    )


def _safe_decision_message(
    text: str,
    header_text: str,
    sheet: str,
    *,
    notes_text: str = "",
    property_card: str = "",
) -> str:
    """Keep a decision review within budget without slicing escapes.

    Drops optional body, then Properties, then notes by whole sections,
    always retaining the header and the complete protected sheet.
    """
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text
    # Body already budgeted; drop it first.
    fallback = _join_message_sections(header_text, notes_text, sheet, property_card)
    if len(fallback) <= MAX_MESSAGE_LENGTH:
        return fallback
    fallback = _join_message_sections(header_text, notes_text, sheet)
    if len(fallback) <= MAX_MESSAGE_LENGTH:
        return fallback
    fallback = _join_message_sections(header_text, sheet)
    if len(fallback) <= MAX_MESSAGE_LENGTH:
        return fallback
    # Header + sheet always fit for valid inputs (sheet ≤1800); return
    # them whole rather than splitting an escape.
    return fallback


def _ensure_message_budget(text: str) -> str:
    """Keep the complete escaped message within Telegram's limit.

    Generic messages may truncate with an ellipsis; decision reviews use
    the protected path above and never slice.
    """
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text
    return text[: MAX_MESSAGE_LENGTH - 1] + "…"


def _format_legacy_plan_preview(
    header_text: str,
    notes_text: str,
    plan_content: str,
) -> str:
    """Preserve the frontmatter-free plan preview behavior."""
    if not plan_content:
        return f"{header_text}\n\n{notes_text}"

    converted = markdown_to_telegram_v2(plan_content)
    header = f"{header_text}\n\n{notes_text}\n\n"

    if len(converted) <= EXPANDABLE_THRESHOLD:
        return f"{header}{converted}"

    # Telegram's MarkdownV2 parser splits expandable blockquotes when they
    # contain ``` code blocks.  Convert to inline code.
    converted = _code_blocks_to_inline(converted)
    plan_block = _wrap_expandable_blockquote(converted)
    text = f"{header}{plan_block}"
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text

    suffix = f"\n\n{escape_markdown_v2('... (truncated, see attached)')}"
    budget = MAX_MESSAGE_LENGTH - len(header) - len(suffix)
    target = int(budget * 0.75)
    while target > 100:
        trunc_pos = converted.rfind("\n", 0, target)
        if trunc_pos == -1:
            trunc_pos = target
        plan_block = _wrap_expandable_blockquote(converted[:trunc_pos] + suffix)
        text = f"{header}{plan_block}"
        if len(text) <= MAX_MESSAGE_LENGTH:
            break
        target = int(target * 0.8)
    return text


def format_notification(
    notification: Notification,
    *,
    has_research: bool = False,
    has_non_research_diff: bool | None = None,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    """Format a notification for Telegram.

    Returns (message_text, keyboard_or_None, attachment_file_paths).

    Args:
        has_research: True when the agent created new research/*.md files.
        has_non_research_diff: When set, overrides the diff-file heuristic
            for the pencil icon.  ``None`` means "use default logic".
    """
    match notification.action:
        case "PlanApproval" | "EpicApproval":
            return _format_plan_approval(notification)
        case "LaunchApproval":
            return _format_launch_approval(notification)
        case "HITL":
            return _format_hitl(notification)
        case "UserQuestion":
            return _format_user_question(notification)
        case _:
            if adapter_for_action(notification.action) is not None:
                return _format_gate(notification)
            # Dispatch by sender for non-action notifications
            if notification.sender == "image":
                return _format_image_generated(notification)
            if notification.sender == "axe" and notification.files:
                return _format_error_digest(notification)
            if notification.sender in (
                "crs",
                "fix-hook",
                "query",
                "run-agent",
                "user-agent",
                "user-workflow",
            ):
                return _format_workflow_complete(
                    notification,
                    has_research=has_research,
                    has_non_research_diff=has_non_research_diff,
                )
            return _format_generic(notification)


def _notif_prefix(n: Notification) -> str:
    """First 8 chars of notification ID, used in callback data."""
    return n.id[:8]


def _notification_gate_icon(n: Notification) -> str:
    if n.icon:
        return n.icon
    if n.action in _GATE_DEFAULT_ICONS:
        return _GATE_DEFAULT_ICONS[n.action]
    if adapter_for_action(n.action) is not None:
        return "🛡️"
    return "🔔"


def _generic_gate_title(action: str) -> str:
    if action in _GENERIC_GATE_TITLES:
        return _GENERIC_GATE_TITLES[action]
    return re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
        " ",
        action,
    )


def _option_button_text(option: GateOption) -> str:
    icon = option.icon or "•"
    return f"{icon} {option.label}"


def _feedback_button_text(label: str) -> str:
    return f"💬 {label} with feedback"


def _bound_gate_token(
    base: str, view: GateView, progress: GateProgress | None = None
) -> str:
    """Bind a verdict/AND token to the revision actually displayed."""
    if not view.decisions:
        return base
    try:
        if progress is not None and progress.displayed_revision is not None:
            rev = int(progress.displayed_revision)
        else:
            rev = int(view.review_revision)
    except (TypeError, ValueError):
        rev = int(view.review_revision)
    return f"{base}r{rev}"


def _and_set_token(
    view: GateView, progress: GateProgress, option_id: str, currently_selected: bool
) -> str:
    """Return an explicit set-state AND token for decision plans.

    Emits ``x<index>=<0|1>r<rev>`` (e.g. ``x0=0r4``) bound to the displayed
    revision; replaying it leaves the same selection. Generic gates keep
    legacy flip tokens via the caller.
    """
    from sase_telegram.gate_flow import option_index

    idx = option_index(view, option_id)
    target = "0" if currently_selected else "1"
    base = f"x{idx}={target}"
    return _bound_gate_token(base, view, progress)


def render_gate_keyboard(
    prefix: str,
    view: GateView,
    progress: GateProgress | None = None,
) -> InlineKeyboardMarkup:
    """Render every gate kind from its verified option-query branches.

    Options that ``requires_tty`` (sudo ``approve``, in particular) are
    never rendered: Telegram has no controlling TTY to satisfy them, and a
    submitted answer for one would fail after the gate's other options --
    including Deny -- had already been removed from the keyboard.

    For decision plans, decision rows render above the AND controls, the
    primary button shows the short summary, and every verdict/AND token
    carries the displayed revision.

    Copy buttons for declared snippets come last, below every decision. They
    are part of the keyboard itself, so each redraw keeps them.
    """
    progress = progress or initial_progress(view)
    rows: list[list[InlineKeyboardButton]] = []
    if view.decisions:
        from sase_telegram.decision_keyboard import decision_rows
        from sase_telegram.plan_decisions import (
            current_values,
            effective_values,
            sheet_for,
        )

        _defs = [dict(item) for item in view.decisions]
        _vals = current_values(
            _defs,
            progress.decision_values
            if progress.decision_values is not None
            else effective_values(_defs),
        )
        sheet = sheet_for(
            _defs,
            _vals,
            view.review_revision,
        )
        if sheet is None:
            unavailable = escape_markdown_v2("Decisions unavailable")
            rows.append(
                [
                    InlineKeyboardButton(
                        f"⚠️ {unavailable}",
                        callback_data=callback_data.encode(
                            "gate", prefix, f"dzr{view.review_revision}"
                        ),
                    )
                ]
            )
            return InlineKeyboardMarkup(rows)
        try:
            rows.extend(decision_rows(prefix, view, progress))
        except Exception:
            pass
        if progress.open_choice_index is not None:
            # An open choice is modal: the sub-keyboard (ending with Back)
            # replaces the decision area until a value or Back is tapped.
            return InlineKeyboardMarkup(rows)
    singleton_row: list[InlineKeyboardButton] = []

    def flush_singletons() -> None:
        if singleton_row:
            rows.append(list(singleton_row))
            singleton_row.clear()

    by_id = {option.id: option for option in view.options}
    selected_ids = set(progress.selected_option_ids)
    from sase_telegram.decision_keyboard import primary_label as _primary_label

    use_decision_primary = bool(view.decisions)
    decision_primary = ""
    if use_decision_primary:
        try:
            decision_primary = _primary_label(view, progress)
        except Exception:
            decision_primary = ""

    def _primary_button(text: str, token: str) -> InlineKeyboardButton:
        """Primary Tale/Epic action uses success styling when supported."""
        try:
            from sase_telegram.decision_keyboard import primary_button as _styled

            return _styled(text, token, prefix)
        except Exception:
            return InlineKeyboardButton(
                text, callback_data=callback_data.encode("gate", prefix, token)
            )

    _primary_used = False
    for branch_index, branch in enumerate(view.branches):
        if len(branch) == 1:
            option = by_id[branch[0]]
            if option.requires_tty:
                continue
            label = _option_button_text(option)
            is_primary = (
                use_decision_primary
                and decision_primary
                and option.id in {"approve", "commit"}
            )
            if is_primary:
                # Keep sealed semantics; presentation shows the summary.
                label = decision_primary if len(singleton_row) == 0 else label
            token = _bound_gate_token(f"c{branch_index}", view, progress)
            if is_primary and not _primary_used and len(singleton_row) == 0:
                singleton_row.append(_primary_button(label, token))
                _primary_used = True
            else:
                singleton_row.append(
                    InlineKeyboardButton(
                        label,
                        callback_data=callback_data.encode("gate", prefix, token),
                    )
                )
            if feedback_mode(view, branch) == "optional":
                flush_singletons()
                rows.append(
                    [
                        InlineKeyboardButton(
                            _feedback_button_text(option.label),
                            callback_data=callback_data.encode(
                                "gate",
                                prefix,
                                _bound_gate_token(f"f{branch_index}", view, progress),
                            ),
                        )
                    ]
                )
            continue

        flush_singletons()
        group = group_for_branch(view, branch)
        if group is None:
            continue
        visible_members = tuple(
            option_id for option_id in branch if not by_id[option_id].requires_tty
        )
        if not visible_members:
            continue
        group_text = (
            f"{group.icon or '•'} {group.label or by_id[visible_members[0]].label}"
        )
        is_group_primary = bool(use_decision_primary and decision_primary)
        if is_group_primary:
            group_text = decision_primary
        if progress.expanded_branch_index != branch_index:
            token = _bound_gate_token(f"c{branch_index}", view, progress)
            if is_group_primary and not _primary_used:
                rows.append([_primary_button(group_text, token)])
                _primary_used = True
            else:
                rows.append(
                    [
                        InlineKeyboardButton(
                            group_text,
                            callback_data=callback_data.encode("gate", prefix, token),
                        )
                    ]
                )
            continue
        for option_id in visible_members:
            option = by_id[option_id]
            checked = "☑️" if option_id in selected_ids else "⬜"
            if view.decisions:
                token = _and_set_token(
                    view, progress, option_id, option_id in selected_ids
                )
            else:
                token = _bound_gate_token(
                    f"x{option_index(view, option_id)}", view, progress
                )
            rows.append(
                [
                    InlineKeyboardButton(
                        f"{checked} {_option_button_text(option)}",
                        callback_data=callback_data.encode("gate", prefix, token),
                    )
                ]
            )
        group_submit_token = _bound_gate_token(f"s{branch_index}", view, progress)
        if is_group_primary and not _primary_used:
            submit_row = [_primary_button(group_text, group_submit_token)]
            _primary_used = True
        else:
            submit_row = [
                InlineKeyboardButton(
                    group_text,
                    callback_data=callback_data.encode(
                        "gate", prefix, group_submit_token
                    ),
                )
            ]
        branch_selection = tuple(
            option_id for option_id in visible_members if option_id in selected_ids
        )
        if feedback_mode(view, branch_selection) == "optional":
            submit_row.append(
                InlineKeyboardButton(
                    _feedback_button_text(
                        group.label or by_id[visible_members[0]].label
                    ),
                    callback_data=callback_data.encode(
                        "gate",
                        prefix,
                        _bound_gate_token(f"f{branch_index}", view, progress),
                    ),
                )
            )
        rows.append(submit_row)

    flush_singletons()
    rows.extend(_copy_button_rows(view.copy_items))
    return InlineKeyboardMarkup(rows)


def _gate_input_header(step: GateInputStep) -> str:
    return f"📝 *Input {step.position}/{step.total}*"


def format_gate_input_prompt(
    step: GateInputStep, *, ask_for_reply: bool = False
) -> str:
    """Render one declared-input step prompt for the Telegram step flow.

    *ask_for_reply* says that a typed value has to be a reply. A message can't
    carry both buttons and a reply box, and this one needs its buttons.
    """
    field = step.field
    lines = [
        _gate_input_header(step),
        "",
        f"*{escape_markdown_v2(field.label)}*",
        f"_{escape_markdown_v2(field.type.value)}_",
    ]
    if field.help:
        lines.append(escape_markdown_v2(field.help))
    if field.placeholder:
        lines.append(escape_markdown_v2(f"Example: {field.placeholder}"))
    if not field.required:
        lines.append(escape_markdown_v2("Optional — use Skip to leave it unset."))
    if field.repeatable and field.type is not InputType.ENUM:
        lines.append(escape_markdown_v2("Send one value per line."))
    if ask_for_reply and field.type is not InputType.ENUM:
        lines.append(escape_markdown_v2(f"✍️ {REPLY_REQUEST}."))
    return "\n".join(lines)


def render_gate_input_keyboard(
    prefix: str, step: GateInputStep, values: Mapping[str, Any]
) -> InlineKeyboardMarkup:
    """Render the keyboard for one declared-input step."""
    field = step.field
    rows: list[list[InlineKeyboardButton]] = []

    if field.type is InputType.ENUM:
        selected = set(
            values.get(field.id, []) if field.repeatable else [values.get(field.id)]
        )
        for choice_index, choice in enumerate(field.choices):
            text = choice.label or choice.value
            if field.repeatable:
                checked = "☑️" if choice.value in selected else "⬜"
                text = f"{checked} {text}"
            rows.append(
                [
                    InlineKeyboardButton(
                        text,
                        callback_data=callback_data.encode(
                            "gate",
                            prefix,
                            encode_input_token(step.index, f"v{choice_index}"),
                        ),
                    )
                ]
            )
        if field.repeatable:
            rows.append(
                [
                    InlineKeyboardButton(
                        "✅ Done",
                        callback_data=callback_data.encode(
                            "gate", prefix, encode_input_token(step.index, "d")
                        ),
                    )
                ]
            )

    control_row: list[InlineKeyboardButton] = []
    if not field.required:
        control_row.append(
            InlineKeyboardButton(
                "⏭️ Skip",
                callback_data=callback_data.encode(
                    "gate", prefix, encode_input_token(step.index, "k")
                ),
            )
        )
    control_row.append(
        InlineKeyboardButton(
            "✖️ Cancel",
            callback_data=callback_data.encode(
                "gate", prefix, encode_input_token(step.index, "c")
            ),
        )
    )
    rows.append(control_row)
    return InlineKeyboardMarkup(rows)


def _format_gate(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    adapter = adapter_for_action(n.action)
    if adapter is None:
        return _format_generic(n)
    icon = _notification_gate_icon(n)
    sender = escape_markdown_v2(display_cl_name(n.sender))
    title = escape_markdown_v2(_generic_gate_title(adapter.action))
    header = f"{icon} *{title}*\n*From:* {sender}"
    try:
        view = load_gate_view(n.action_data, expected_kind=adapter.kind)
    except Exception:
        text = _join_message_sections(header, _format_gate_notes(n.notes))
        unavailable = escape_markdown_v2(
            "Controls unavailable: the gate request could not be read."
        )
        return _join_message_sections(text, f"⚠️ _{unavailable}_"), None, list(n.files)
    text = _format_gate_body(header, n.notes, view)

    preview_content = ""
    preview_path = n.action_data.get("preview_path")
    if isinstance(preview_path, str) and preview_path:
        try:
            preview_content = Path(preview_path).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            preview_content = ""
    text = _format_preview_message(text, preview_content)
    progress = load_progress(view)
    keyboard = render_gate_keyboard(_notif_prefix(n), view, progress)
    return text, keyboard, list(n.files)


def _format_gate_body(header: str, notes: list[str], view: GateView) -> str:
    """Join a gate's header, notes and long snippets within the message budget.

    Notes come before snippets, but leave room to say which are missing.
    """
    reserved = _gate_copy_section(view, 0)
    notes_text = _fit_gate_notes(
        notes, MAX_MESSAGE_LENGTH - len(_join_message_sections(header, reserved)) - 2
    )
    text = _join_message_sections(header, notes_text)
    section = _gate_copy_section(view, MAX_MESSAGE_LENGTH - len(text) - 2)
    return _join_message_sections(text, section)


def _gate_copy_section(view: GateView, budget: int) -> str:
    """Print the snippets a button cannot hold, for as many as fit *budget*.

    A snippet is printed whole or not at all: part of a command looks complete
    once it is copied. The rest are counted, even when nothing fits.
    """
    blocks = [
        _copy_item_block(item)
        for item in view.copy_items
        if len(item.text) > COPY_TEXT_MAX
    ]
    notices = (
        [_copy_unavailable_notice(view.copy_unavailable)]
        if view.copy_unavailable
        else []
    )
    section = _copyable_section([*blocks, *notices])
    if len(section) <= budget:
        return section

    kept: list[str] = []
    for block in blocks:
        candidate = [*kept, block, _tui_only_notice(len(blocks)), *notices]
        if len(_copyable_section(candidate)) <= budget:
            kept.append(block)
    if omitted := len(blocks) - len(kept):
        notices.insert(0, _tui_only_notice(omitted))
    return _copyable_section([*kept, *notices])


def _tui_only_notice(count: int) -> str:
    snippets = "1 snippet is" if count == 1 else f"{count} snippets are"
    notice = f"{snippets} only in the TUI (too long for this message)."
    return f"_{escape_markdown_v2(notice)}_"


def _format_preview_message(header: str, preview_content: str) -> str:
    """Render one attached Markdown preview within Telegram's message budget."""
    if not preview_content:
        return header

    converted = _code_blocks_to_inline(markdown_to_telegram_v2(preview_content))
    block = _wrap_expandable_blockquote(converted)
    text = f"{header}\n\n{block}"
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text

    suffix = f"\n\n{escape_markdown_v2('... (truncated, see attached)')}"
    budget = MAX_MESSAGE_LENGTH - len(header) - len(suffix) - 2
    target = int(budget * 0.75)
    while target > 100:
        trunc_pos = converted.rfind("\n", 0, target)
        if trunc_pos == -1:
            trunc_pos = target
        block = _wrap_expandable_blockquote(converted[:trunc_pos] + suffix)
        text = f"{header}\n\n{block}"
        if len(text) <= MAX_MESSAGE_LENGTH:
            return text
        target = int(target * 0.8)
    # No room left for a useful preview; the attachment still has all of it.
    text = f"{header}{suffix}"
    return text if len(text) <= MAX_MESSAGE_LENGTH else header


def _format_plan_approval(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    prefix = _notif_prefix(n)
    notes_text = _format_gate_notes(n.notes)
    attachments: list[str] = []

    plan_content = ""
    plan_body = ""
    frontmatter: dict[Any, Any] = {}
    if n.files:
        plan_file = n.files[0]
        if _plan_file_exists(plan_file):
            attachments.append(plan_file)
        plan_content, frontmatter, plan_body = _read_plan_document(plan_file)

    from sase.llm_provider.registry import format_provider_model_label

    agent_name = n.action_data.get("agent_name")
    if isinstance(agent_name, str) and agent_name:
        escaped_name = escape_markdown_v2(display_cl_name(agent_name))
        name_line = f"  _@{escaped_name}_"
    else:
        name_line = ""

    raw_provider = n.action_data.get("llm_provider")
    raw_model = n.action_data.get("model")
    phase_summary = _epic_phase_summary(n.action, frontmatter)
    phase_size_summary = _epic_phase_size_summary(n.action, plan_content)
    if raw_provider or raw_model:
        label = escape_markdown_v2(format_provider_model_label(raw_provider, raw_model))
        review_kind = "Epic" if n.action == "EpicApproval" else "Plan"
        plan_title = f"📋 *{label} {review_kind} Review{phase_summary}*"
    else:
        review_kind = "Epic" if n.action == "EpicApproval" else "Plan"
        plan_title = f"📋 *{review_kind} Review{phase_summary}*"
    header_text = f"{plan_title}{name_line}"
    if phase_size_summary:
        header_text += f"\n{phase_size_summary}"
    runtime = n.action_data.get("runtime")
    if runtime:
        header_text += f"\n*Runtime:* {escape_markdown_v2(runtime)}"

    expected_kind = "epic_plan" if n.action == "EpicApproval" else "plan"
    view: GateView | None = None
    if n.action_data.get("bundle_path"):
        try:
            view = load_gate_view(n.action_data, expected_kind=expected_kind)
        except Exception:
            view = None
    else:
        view = None
    decision_sheet_text = ""
    if view is not None and view.decisions:
        try:
            from sase_telegram.decision_sheet import render_decision_sheet

            decision_sheet_text = render_decision_sheet(
                [dict(item) for item in view.decisions],
                None,
                view.review_revision,
            )
        except Exception:
            decision_sheet_text = ""
    if frontmatter:
        try:
            from sase_telegram.decision_sheet import strip_decision_bookkeeping

            clean_frontmatter = strip_decision_bookkeeping(frontmatter)
            properties = _ordered_plan_properties(clean_frontmatter)
            if decision_sheet_text:
                text = _format_plan_with_decision_sheet(
                    header_text,
                    n.notes,
                    decision_sheet_text,
                    properties,
                    plan_body,
                )
            else:
                text = _format_plan_properties_preview(
                    header_text,
                    n.notes,
                    properties,
                    plan_body,
                )
        except Exception:
            # Formatting metadata is best-effort.  Fall back to the established
            # body-only preview while retaining controls and the attachment.
            text = _format_legacy_plan_preview(
                header_text,
                notes_text,
                plan_content,
            )
            if decision_sheet_text:
                text = _join_message_sections(header_text, decision_sheet_text, text)
    else:
        text = _format_legacy_plan_preview(
            header_text,
            notes_text,
            plan_body if plan_content else "",
        )
        if decision_sheet_text:
            text = _join_message_sections(header_text, decision_sheet_text, text)

    if view is None and n.action_data.get("bundle_path"):
        unavailable = escape_markdown_v2(
            "Controls unavailable: the gate request could not be read."
        )
        return _join_message_sections(text, f"⚠️ _{unavailable}_"), None, attachments
    if view is None:
        return text, None, attachments
    if view.decisions and decision_sheet_text == "":
        # Available API failing to build a sheet for a decision-bearing gate
        # shows unavailable controls and keeps approval disabled.
        unavailable = escape_markdown_v2(
            "Decisions unavailable: approval is disabled for this review."
        )
        text = _join_message_sections(text, f"⚠️ _{unavailable}_")
        keyboard = render_gate_keyboard(prefix, view, load_progress(view))
        return text, keyboard, attachments
    keyboard = render_gate_keyboard(prefix, view, load_progress(view))
    # During edits only the keyboard changes; settlement replaces the sheet
    # with its receipt. Explicit stale refresh re-renders via this path.
    text = _ensure_message_budget(text)
    return text, keyboard, attachments


def _format_launch_approval(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    prefix = _notif_prefix(n)
    details: list[str] = []
    slot_count = n.action_data.get("slot_count")
    if slot_count:
        label = "slot" if str(slot_count) == "1" else "slots"
        details.append(f"*Slots:* {escape_markdown_v2(str(slot_count))} {label}")
    source = n.action_data.get("source_surface") or n.action_data.get("source")
    if source:
        details.append(f"*Source:* {escape_markdown_v2(str(source))}")
    request_id = n.action_data.get("request_id")
    if request_id:
        details.append(f"*Request:* `{_escape_code_entity(str(request_id))}`")
    if not details and n.notes:
        details.append(_format_gate_notes(n.notes))

    header = "🚀 *Launch Approval*"
    if details:
        header = f"{header}\n" + "\n".join(details)

    attachments: list[str] = []
    preview_content = ""
    if n.files:
        preview_file = n.files[0]
        attachments.append(preview_file)
        try:
            preview_content = Path(preview_file).read_text()
        except OSError:
            preview_content = ""

    text = _format_preview_message(header, preview_content)

    if not n.action_data.get("bundle_path"):
        return text, None, attachments
    try:
        view = load_gate_view(n.action_data, expected_kind="launch")
    except Exception:
        unavailable = escape_markdown_v2(
            "Controls unavailable: the launch gate could not be read."
        )
        return _join_message_sections(text, f"⚠️ _{unavailable}_"), None, attachments
    keyboard = render_gate_keyboard(prefix, view, load_progress(view))
    return text, keyboard, attachments


def _format_hitl(n: Notification) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    prefix = _notif_prefix(n)
    notes_text = _format_gate_notes(n.notes)
    text = f"{_notification_gate_icon(n)} *HITL Request*\n\n{notes_text}"

    if not n.action_data.get("bundle_path"):
        return text, None, []
    try:
        view = load_gate_view(n.action_data, expected_kind="hitl")
    except Exception:
        unavailable = escape_markdown_v2(
            "Controls unavailable: the HITL request could not be read."
        )
        return _join_message_sections(text, f"⚠️ _{unavailable}_"), None, []
    return text, render_gate_keyboard(prefix, view, load_progress(view)), []


def _question_header(index: int, total: int) -> str:
    if total > 1:
        return f"❓ *Question {index + 1} of {total}*"
    return "❓ *Question*"


def _answered_question_header(index: int, total: int) -> str:
    if total > 1:
        return f"✅ *Question {index + 1} of {total}*"
    return "✅ *Question answered*"


def _question_text(question: dict[str, Any]) -> str:
    text = question.get("question")
    return text if isinstance(text, str) else ""


def _question_header_detail(question: dict[str, Any]) -> str:
    header = question.get("header")
    return header if isinstance(header, str) else ""


def _option_label(option: Any, index: int) -> str:
    if isinstance(option, dict):
        label = option.get("label")
        if isinstance(label, str) and label:
            return label
    return f"Option {index + 1}"


def _question_options(question: dict[str, Any]) -> list[Any]:
    options = question.get("options", [])
    return options if isinstance(options, list) else []


def _display_question_copy(question: dict[str, Any]) -> Any | None:
    """Read copy metadata when supported by the installed sase version."""
    try:
        facade = import_module("sase.core.question_copy_facade")
        display_question_copy_items = facade.display_question_copy_items
    except (ImportError, AttributeError):
        return None
    return display_question_copy_items(question)


def _copy_button_label(item: Any) -> str:
    label = item.label
    value = label if isinstance(label, str) and label else item.text
    if len(value) > 32:
        value = f"{value[:29]}…"
    return f"📋 {value}"


def _copy_button_rows(items: Sequence[Any]) -> list[list[InlineKeyboardButton]]:
    """Return copy buttons for the items short enough for one, in order."""
    rows: list[list[InlineKeyboardButton]] = []
    pending: InlineKeyboardButton | None = None
    pending_short = False

    for item in items:
        if len(item.text) > COPY_TEXT_MAX:
            continue
        label = item.label if isinstance(item.label, str) and item.label else item.text
        button = InlineKeyboardButton(
            _copy_button_label(item),
            copy_text=CopyTextButton(text=item.text),
        )
        short = len(label) <= 20
        if pending is not None:
            if pending_short and short:
                rows.append([pending, button])
                pending = None
                continue
            rows.append([pending])
        pending = button
        pending_short = short

    if pending is not None:
        rows.append([pending])
    return rows


def render_question_copy_keyboard(
    question: dict[str, Any],
) -> InlineKeyboardMarkup | None:
    """Keep eligible copy buttons available while the user types an answer."""
    display = _display_question_copy(question)
    rows = _copy_button_rows(display.items) if display is not None else []
    return InlineKeyboardMarkup(rows) if rows else None


def _copy_item_block(item: Any) -> str:
    """Return one item as a complete code block under its label."""
    label = item.label if isinstance(item.label, str) and item.label else ""
    prefix = f"• {escape_markdown_v2(label)}\n" if label else "• "
    return f"{prefix}```\n{_escape_code_entity(item.text)}\n```"


def _copy_unavailable_notice(count: int) -> str:
    return f"_{escape_markdown_v2(f'{count} copyable item(s) unavailable.')}_"


def _copyable_section(lines: list[str]) -> str:
    return "*Copyable*\n" + "\n".join(lines) if lines else ""


def _question_copy_section(
    question_text: str,
    items: list[Any],
    unavailable: int,
) -> str | None:
    lines: list[str] = []
    for item in items:
        if len(item.text) <= COPY_TEXT_MAX and item.text in question_text:
            continue
        lines.append(_copy_item_block(item))

    if unavailable:
        lines.append(_copy_unavailable_notice(unavailable))
    return _copyable_section(lines) or None


def render_question_message(
    question: dict[str, Any],
    *,
    index: int,
    total: int,
    selected: list[str] | None,
    prefix: str,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render one live user question and its inline keyboard."""
    selected_set = set(selected or [])
    lines = [_question_header(index, total), ""]
    header = _question_header_detail(question)
    if header:
        lines.extend([f"_{escape_markdown_v2(header)}_", ""])
    question_text = _question_text(question)
    lines.append(escape_markdown_v2(question_text))

    display = _display_question_copy(question)
    copy_items = list(display.items) if display is not None else []
    copy_section = (
        _question_copy_section(question_text, copy_items, display.unavailable)
        if display is not None
        else None
    )
    if copy_section:
        lines.extend(["", copy_section])
    text = "\n".join(lines).rstrip()

    buttons: list[list[InlineKeyboardButton]] = []
    options = _question_options(question)
    multi_select = is_multi_select(question)
    for i, opt in enumerate(options):
        label = _option_label(opt, i)
        if multi_select:
            checked = "☑️" if label in selected_set else "⬜"
            button_text = f"{checked} {label}"
        else:
            button_text = label
        buttons.append(
            [
                InlineKeyboardButton(
                    button_text,
                    callback_data=callback_data.encode("question", prefix, str(i)),
                )
            ]
        )

    if multi_select and options:
        buttons.append(
            [
                InlineKeyboardButton(
                    "✅ Submit",
                    callback_data=callback_data.encode("question", prefix, "submit"),
                ),
                InlineKeyboardButton(
                    "💬 Custom",
                    callback_data=callback_data.encode("question", prefix, "custom"),
                ),
            ]
        )
    else:
        buttons.append(
            [
                InlineKeyboardButton(
                    "💬 Custom",
                    callback_data=callback_data.encode("question", prefix, "custom"),
                )
            ]
        )

    buttons.extend(_copy_button_rows(copy_items))

    return text, InlineKeyboardMarkup(buttons)


def _answer_summary(selected: list[str] | None, custom_feedback: str | None) -> str:
    selected = list(selected or [])
    custom = (custom_feedback or "").strip()
    non_custom = [label for label in selected if label != CUSTOM_SELECTED_LABEL]
    if custom and non_custom:
        return f'{", ".join(non_custom)}; "{custom}" (custom)'
    if custom:
        return f'"{custom}" (custom)'
    if non_custom:
        return ", ".join(non_custom)
    if CUSTOM_SELECTED_LABEL in selected:
        return CUSTOM_SELECTED_LABEL
    return "No selection"


def format_answered_question(
    question: dict[str, Any],
    *,
    index: int,
    total: int,
    selected: list[str] | None,
    custom_feedback: str | None,
) -> str:
    """Render a collapsed answered-question message."""
    summary = _answer_summary(selected, custom_feedback)
    lines = [
        f"{_answered_question_header(index, total)} · {escape_markdown_v2(summary)}",
        "",
    ]
    header = _question_header_detail(question)
    if header:
        lines.extend([f"_{escape_markdown_v2(header)}_", ""])
    lines.append(escape_markdown_v2(_question_text(question)))
    return "\n".join(lines).rstrip()


def format_questions_complete(answers: list[dict[str, Any]]) -> str:
    """Render the final completion summary for a question sequence."""
    total = len(answers)
    if total == 1:
        lines = ["✅ *Answer received*"]
    else:
        lines = [f"✅ *All {total} questions answered*"]
    for i, answer in enumerate(answers, 1):
        selected = answer.get("selected") if isinstance(answer, dict) else []
        if not isinstance(selected, list):
            selected = []
        custom = answer.get("custom_feedback") if isinstance(answer, dict) else None
        summary = _answer_summary(selected, custom if isinstance(custom, str) else None)
        lines.append(f"{i}\\. {escape_markdown_v2(summary)}")
    return "\n".join(lines)


def _format_user_question(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    prefix = _notif_prefix(n)
    notes_text = _format_notes_text(n.notes)
    text = f"❓ *Question*\n\n{notes_text}"

    # Try to load question options from request file
    response_dir = n.action_data.get("response_dir", "")
    if response_dir:
        try:
            request_data = load_question_request(response_dir)
            questions = request_data.get("questions", [])
            if questions:
                text, keyboard = render_question_message(
                    questions[0],
                    index=0,
                    total=len(questions),
                    selected=[],
                    prefix=prefix,
                )
                return text, keyboard, []
        except (OSError, json.JSONDecodeError):
            pass

    # Always add a Custom button
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "💬 Custom",
                    callback_data=callback_data.encode("question", prefix, "custom"),
                )
            ]
        ]
    )
    return text, keyboard, []


def _format_output_variables_section(action_data: dict[str, str]) -> str:
    raw_variables = action_data.get("output_variables")
    if not raw_variables:
        return ""

    try:
        loaded = json.loads(raw_variables)
    except (TypeError, json.JSONDecodeError):
        return ""
    if not isinstance(loaded, dict):
        return ""

    variables = coerce_var_map(loaded)
    variables.pop("STOP", None)
    if not variables:
        return ""

    keys = sorted(variables)
    displayed_keys = keys[:OUTPUT_VARIABLES_MAX_DISPLAYED]
    remaining_count = len(keys) - len(displayed_keys)

    lines = ["📤 *Output Variables:*"]
    for key in displayed_keys:
        value = variables[key]
        escaped_key = escape_markdown_v2(key)
        if value == "":
            lines.append(f"• *{escaped_key}:* _{escape_markdown_v2('(empty)')}_")
        elif var_value_is_container(value):
            display_value, _ = format_var_value_block(value)
            display_value = _truncate_output_variable_block(display_value)
            lines.append(
                f"• *{escaped_key}:*\n```\n{_escape_code_entity(display_value)}\n```"
            )
        else:
            if isinstance(value, str):
                is_multiline = "\n" in value or "\r" in value
                display_value = (
                    value
                    if len(value) <= OUTPUT_VARIABLE_VALUE_MAX
                    else value[:OUTPUT_VARIABLE_VALUE_MAX] + "…"
                )
            else:
                display_value, _ = format_var_value_block(value)
                is_multiline = False
            if is_multiline:
                lines.append(
                    f"• *{escaped_key}:*\n"
                    f"```\n{_escape_code_entity(display_value)}\n```"
                )
                continue
            lines.append(f"• *{escaped_key}:* `{_escape_code_entity(display_value)}`")

    if remaining_count > 0:
        lines.append(f"• _…and {remaining_count} more_")

    return "\n".join(lines)


def _truncate_output_variable_block(value: str) -> str:
    """Bound a structured block while preferring complete rendered lines."""
    if len(value) <= OUTPUT_VARIABLE_VALUE_MAX:
        return value

    marker = "…"
    line_budget = OUTPUT_VARIABLE_VALUE_MAX - len("\n") - len(marker)
    lines: list[str] = []
    length = 0
    for line in value.split("\n"):
        added = len(line) + (1 if lines else 0)
        if length + added > line_budget:
            break
        lines.append(line)
        length += added

    if lines:
        return f"{'\n'.join(lines)}\n{marker}"

    prefix_budget = max(OUTPUT_VARIABLE_VALUE_MAX - len(marker), 0)
    return value[:prefix_budget].rstrip() + marker


def _select_workflow_complete_attachments(attachments: Sequence[str]) -> list[str]:
    """Coalesce alternate motion-media encodings while preserving group order.

    A logical group is identified by its normalized parent directory and exact
    filename stem. Representatives are preferred in this deterministic order:
    GIF, MP4, M4V, MOV, then WEBM. Static images and all other file types remain
    independent attachments.
    """
    selected_by_group: dict[tuple[Path, str], tuple[int, str]] = {}

    def group_key(file_path: str) -> tuple[Path, str] | None:
        path = Path(file_path)
        if path.suffix.lower() not in _MOTION_MEDIA_EXTENSION_PRIORITY:
            return None
        return path.parent.resolve(strict=False), path.stem

    for file_path in attachments:
        key = group_key(file_path)
        if key is None:
            continue
        priority = _MOTION_MEDIA_EXTENSION_PRIORITY[Path(file_path).suffix.lower()]
        current = selected_by_group.get(key)
        if current is None or priority < current[0]:
            selected_by_group[key] = (priority, file_path)

    selected: list[str] = []
    emitted_groups: set[tuple[Path, str]] = set()
    for file_path in attachments:
        key = group_key(file_path)
        if key is None:
            selected.append(file_path)
        elif key not in emitted_groups:
            selected.append(selected_by_group[key][1])
            emitted_groups.add(key)
    return selected


def _format_workflow_complete(
    n: Notification,
    *,
    has_research: bool = False,
    has_non_research_diff: bool | None = None,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    from sase.llm_provider.registry import format_provider_model_label

    action_data, notes = _resolved_completion_values(n)
    notes_text = _format_notes_text(notes)
    agent_name = action_data.get("agent_name")
    has_diff = any(Path(f).suffix.lower() == ".diff" for f in n.files)
    if has_non_research_diff is not None:
        has_diff = has_non_research_diff
    icon_parts = ["✅"]
    if has_diff:
        icon_parts.append("✏️")
    if has_research:
        icon_parts.append("📚")
    icon = "".join(icon_parts)
    label = escape_markdown_v2(
        format_provider_model_label(
            action_data.get("llm_provider"),
            action_data.get("model"),
        )
    )
    if isinstance(agent_name, str) and agent_name:
        escaped_name = escape_markdown_v2(display_cl_name(agent_name))
        name_line = f"  _@{escaped_name}_"
    else:
        name_line = ""
    header = f"{icon} *{label} Complete*{name_line}"
    bead_display = action_data.get("bead_display")
    if isinstance(bead_display, str) and bead_display:
        header += (
            f"\n*Bead:* {escape_markdown_v2(display_cl_names_in_text(bead_display))}"
        )
    runtime = action_data.get("runtime")
    if runtime:
        header += f"\n*Runtime:* {escape_markdown_v2(runtime)}"
    text = f"{header}\n\n{notes_text}"

    pr_url = action_data.get("pr_url")
    if pr_url:
        escaped_url = escape_markdown_v2(pr_url)
        text += f"\n\n🔗 *PR:* {escaped_url}"

    output_variables_section = _format_output_variables_section(action_data)
    if output_variables_section:
        text += f"\n\n{output_variables_section}"

    prompt = _completion_prompt(action_data)
    if isinstance(prompt, str) and prompt:
        display_prompt = display_cl_names_in_text(prompt)
        truncated = (
            display_prompt
            if len(display_prompt) <= PROMPT_DISPLAY_MAX
            else (display_prompt[:PROMPT_DISPLAY_MAX] + "…")
        )
        text += f"\n\n📝 *Prompt:*\n{escape_markdown_v2(truncated)}"

    existing_attachments = [
        str(p) for f in n.files if (p := Path(f).expanduser()).exists()
    ]
    attachments = _select_workflow_complete_attachments(existing_attachments)

    keyboard: InlineKeyboardMarkup | None = None
    fork_text = build_fork_copy_text(
        agent_name,
        prompt=prompt,
        cl_name=action_data.get("cl_name"),
    )
    if fork_text:
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🍴 Fork",
                        copy_text=CopyTextButton(text=fork_text),
                    ),
                ]
            ]
        )

    return text, keyboard, attachments


def _resolved_completion_values(
    notification: Notification,
) -> tuple[dict[str, str], list[str]]:
    """Resolve fields this completion message consumes from payload sidecars."""
    if not any(
        "sase-notification-blob:v1:" in value
        for value in [*notification.action_data.values(), *notification.notes]
    ):
        return dict(notification.action_data), list(notification.notes)

    from sase.notifications.payloads import (
        resolve_notification_action_data,
        resolve_notification_notes,
    )
    from sase.notifications.store import notifications_file_path

    try:
        path = notifications_file_path()
        resolved_action_data = resolve_notification_action_data(
            path, notification.action_data
        )
        resolved_notes = resolve_notification_notes(path, notification.notes)
    except Exception:
        log.warning(
            "Could not resolve notification completion payloads",
            exc_info=True,
        )
        return (
            {
                key: value
                for key, value in notification.action_data.items()
                if not value.startswith("sase-notification-blob:v1:")
            },
            list(notification.notes),
        )

    action_data = {
        key: value
        for key, value in resolved_action_data.items()
        if isinstance(value, str)
    }
    notes = [
        value if value is not None else original
        for value, original in zip(resolved_notes, notification.notes, strict=True)
    ]
    return action_data, notes


def _completion_prompt(action_data: dict[str, str]) -> str | None:
    prompt = action_data.get("prompt")
    if isinstance(prompt, str) and prompt:
        return prompt

    raw_path = action_data.get("prompt_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    try:
        return Path(raw_path).expanduser().read_text(encoding="utf-8")
    except OSError:
        return None


def _format_error_digest(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    notes_text = _format_notes_text(n.notes)
    text = f"⚠️ *Error Digest*\n\n{notes_text}"
    attachments = [f for f in n.files if Path(f).exists()]
    return text, None, attachments


def _format_image_generated(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    notes_text = _format_notes_text(n.notes)
    model = escape_markdown_v2(n.action_data.get("model", "gemini"))
    text = f"🖼️ *Image Generated* \\[{model}\\]\n\n{notes_text}"
    attachments = [f for f in n.files if Path(f).exists()]
    return text, None, attachments


def _format_generic(
    n: Notification,
) -> tuple[str, InlineKeyboardMarkup | None, list[str]]:
    sender = escape_markdown_v2(n.sender)
    notes_text = _format_notes_text(n.notes)
    text = f"🔔 *{sender}*\n\n{notes_text}"
    return text, None, []
