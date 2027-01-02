"""Launching SASE agents from Telegram."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sase_telegram import credentials, pending_actions, telegram_client
from sase_telegram.callback_data import encode
from telegram import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup
from sase_telegram.formatting import (
    display_cl_name,
    display_cl_names_in_text,
    display_vcs_refs_in_text,
    escape_markdown_v2,
)
from sase_telegram.group import copied_prompt_tag
from sase_telegram.inbound import normalize_launch_macro_at_refs
from sase_telegram.inbound_handlers.common import _COPY_TEXT_MAX
from sase_telegram.model_label import format_model_label

import logging

log = logging.getLogger(__name__)

# One launch's messages share this wait for their agents' ``agent_meta.json``.
_LAUNCH_META_BUDGET_SECONDS = 8.0
_LAUNCH_META_POLL_SECONDS = 0.1


def _get_agent_retry_prompt(name: str) -> str | None:
    """Read the source prompt for retrying a named agent.

    Reads raw_prompt.md first, then raw_xprompt.md for agents archived before
    the rename, when the pending action is missing (e.g. due to a file-level
    race between concurrent inbound/outbound handlers). The caller owns
    formatting the prompt for the target Telegram action.
    """
    from sase.agent.names import find_named_agent

    agent = find_named_agent(name)
    if agent is None:
        return None

    prompt: str | None = None
    for filename in ("raw_prompt.md", "raw_xprompt.md"):
        try:
            prompt = (
                (Path(agent.artifacts_dir) / filename)
                .read_text(encoding="utf-8")
                .strip()
            )
        except (FileNotFoundError, OSError):
            continue
        if prompt:
            break
    if not prompt:
        return None

    return prompt


def _build_retry_prompt_for_agent(
    agent_name: str,
    source_prompt: str | None,
) -> str | None:
    """Return Telegram copy/send text for retrying ``agent_name``."""
    source_prompt = source_prompt.strip() if source_prompt is not None else ""
    if not source_prompt:
        return None

    try:
        from sase.agent.names import allocate_retry_name
        from sase.agent.retry_prompt import rewrite_retry_prompt_name

        retry_name = allocate_retry_name(agent_name)
        return rewrite_retry_prompt_name(
            source_prompt,
            retry_name,
            directive_alias="i",
        )
    except Exception:
        log.warning(
            "Failed to build Telegram retry prompt for agent %s",
            agent_name,
            exc_info=True,
        )
        return source_prompt


def _launch_agent(prompt: str) -> None:
    """Launch one or more background sase agents from a Telegram prompt.

    Routes both single-agent and multi-model fan-out launches through the
    canonical ``launch_agents_from_cwd`` pipeline, which handles workspace
    allocation, naming, and retries through a single shared code path.
    """
    prompt = normalize_launch_macro_at_refs(prompt)
    log.info("Launching agent for prompt: %s", prompt[:120])
    _launch_agents_with_notifications(prompt)


def _prompt_has_pr_macro(prompt: str) -> bool:
    """Check if a prompt contains the #pr macro."""
    from sase_telegram.macro_compat import extract_macro_calls

    return any(call.name == "pr" for call in extract_macro_calls(prompt))


def _extract_launch_directives(expanded: str) -> Any | None:
    """Extract single-prompt directives or validate multi-segment ones.

    Multi-segment prompts (separated by ``---``) carry independent directives
    per segment, so each segment is validated separately and ``None`` is
    returned so slots never borrow another segment's directives.
    """
    from sase.agent.multi_prompt import is_multi_prompt, parse_multi_prompt
    from sase_telegram.macro_compat import extract_prompt_directives

    if is_multi_prompt(expanded):
        for segment in parse_multi_prompt(expanded).segments:
            extract_prompt_directives(segment)
        return None
    _, directives = extract_prompt_directives(expanded)
    return directives


def _launch_agents_with_notifications(original_prompt: str) -> None:
    """Launch one or more agents via the canonical pipeline and notify Telegram.

    Unifies the single-agent and multi-model fan-out paths:
    ``%{%m:opus | %m:sonnet}`` and friends are dispatched through
    ``launch_agents_from_cwd`` (plural) so
    workspace allocation, naming, and retries follow the same retry-aware code
    path as every other multi-model launch surface.  One Telegram notification
    is emitted per spawned ``AgentLaunchResult``.
    """
    from sase.agent.launcher import launch_agents_from_cwd
    from sase_telegram.macro_compat import process_macro_references

    try:
        expanded = process_macro_references(original_prompt)
    except Exception:
        log.warning("Failed to expand macros, using raw prompt", exc_info=True)
        expanded = original_prompt

    # Naming is owned by the core launch path. Telegram must not turn an
    # internally generated name into an explicit launch directive before the
    # child has claimed it.
    prompt = original_prompt

    chat_id = credentials.get_chat_id()
    try:
        directives = _extract_launch_directives(expanded)
        log.info("Calling launch_agents_from_cwd")
        # Prompts newly authored by Telegram users are typed human input.
        results = launch_agents_from_cwd(prompt, origin="typed")
        log.info("Spawned %d agent(s)", len(results))
    except Exception as e:
        log.error("Failed to launch agent: %s", e, exc_info=True)
        try:
            telegram_client.send_message(
                chat_id,
                f"Failed to launch agent: {e}",
            )
        except Exception:
            log.error("Failed to send error message to Telegram", exc_info=True)
        return

    if not results:
        return

    # Recover per-slot prompts so each notification reflects the model
    # actually launched. Agent names come from the spawned artifact metadata
    # so Telegram does not race the core name allocator.
    slot_prompts = _resolve_slot_prompts(prompt, len(results))
    model_directives = _resolve_model_directives(expanded, directives, len(results))
    deadline = time.monotonic() + _LAUNCH_META_BUDGET_SECONDS

    for result, slot_prompt, slot_directives in zip(
        results, slot_prompts, model_directives, strict=True
    ):
        result_name = getattr(result, "agent_name", None)
        if isinstance(result_name, str) and result_name:
            resolved_agent_name: str | None = result_name
        else:
            resolved_agent_name = _resolve_launch_result_agent_name(
                result, deadline=deadline
            )
            if resolved_agent_name is None:
                artifacts_dir = _launch_result_artifacts_dir(result)
                meta_path = (
                    artifacts_dir / "agent_meta.json"
                    if artifacts_dir is not None
                    else None
                )
                log.warning(
                    "Telegram launch fallback: result.agent_name unset and "
                    "agent_meta.json poll timed out "
                    "(pid=%s, timestamp=%s, path=%s)",
                    getattr(result, "pid", None),
                    getattr(result, "timestamp", None),
                    meta_path,
                )
        _send_launch_notification(
            slot_prompt=slot_prompt,
            original_prompt=original_prompt,
            result=result,
            chat_id=chat_id,
            single_directives=directives if len(results) == 1 else None,
            resolved_agent_name=resolved_agent_name,
            label=_launch_model_label(slot_directives, result, deadline=deadline),
        )


def _resolve_slot_prompts(prompt: str, expected_count: int) -> list[str]:
    """Return per-slot prompts that match the launched ``AgentLaunchResult`` order.

    Falls back to repeating *prompt* when fan-out planning yields a different
    number of slots than were actually launched. Agent names are read from
    launch artifacts first; a slot's own name directive is the fallback.
    """
    from sase_telegram.macro_compat import plan_prompt_fanout_variants

    if expected_count <= 1:
        return [prompt]

    try:
        plan = plan_prompt_fanout_variants(prompt)
    except Exception:
        log.warning("Failed to plan per-slot prompts", exc_info=True)
        return [prompt] * expected_count
    if plan is None or len(plan.slots) != expected_count:
        return [prompt] * expected_count
    return [slot.prompt for slot in plan.slots]


def _resolve_model_directives(
    expanded_prompt: str,
    directives: Any | None,
    expected_count: int,
) -> list[Any | None]:
    """Return the directives that choose each launched agent's model.

    A slot is ``None`` when its own prompt cannot be told apart from the
    others', for example in a multi-segment prompt.
    """
    if expected_count == 1:
        return [directives]

    from sase_telegram.macro_compat import (
        extract_prompt_directives,
        plan_prompt_fanout_variants,
    )

    try:
        plan = plan_prompt_fanout_variants(expanded_prompt)
        if plan is not None and len(plan.slots) == expected_count:
            return [extract_prompt_directives(slot.prompt)[1] for slot in plan.slots]
    except Exception:
        log.warning("Failed to read per-slot model directives", exc_info=True)
        return [None] * expected_count
    return [None] * expected_count


def _poll_launch_meta[T](
    result: Any,
    pick: Callable[[dict[str, Any]], T | None],
    *,
    deadline: float,
) -> T | None:
    """Return the first value *pick* takes from the agent's ``agent_meta.json``.

    Reads once even after *deadline*, so a slow agent cannot hide the record
    of a later one that is already written.
    """
    artifacts_dir = _launch_result_artifacts_dir(result)
    if artifacts_dir is None:
        return None

    meta_path = artifacts_dir / "agent_meta.json"
    while True:
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        value = pick(data) if isinstance(data, dict) else None
        if value is not None:
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(_LAUNCH_META_POLL_SECONDS)


def _resolve_launch_result_agent_name(result: Any, *, deadline: float) -> str | None:
    """Return the actual claimed agent name written to ``agent_meta.json``."""

    def pick(meta: dict[str, Any]) -> str | None:
        name = meta.get("name")
        return name if isinstance(name, str) and name else None

    return _poll_launch_meta(result, pick, deadline=deadline)


def _launch_result_artifacts_dir(result: Any) -> Path | None:
    """Best-effort artifact directory lookup for an ``AgentLaunchResult``."""
    artifacts_dir = getattr(result, "artifacts_dir", None)
    if isinstance(artifacts_dir, Path):
        return artifacts_dir.expanduser()
    if isinstance(artifacts_dir, str) and artifacts_dir:
        return Path(artifacts_dir).expanduser()

    project_name = getattr(result, "project_name", None)
    timestamp = getattr(result, "timestamp", None)
    if not isinstance(project_name, str) or not project_name:
        return None
    if not isinstance(timestamp, str) or not timestamp:
        return None

    try:
        from sase.artifacts import convert_timestamp_to_artifacts_format
        from sase.core.agent_artifact_paths import (
            resolve_agent_artifact_timestamp_path,
        )

        artifacts_timestamp = convert_timestamp_to_artifacts_format(timestamp)
        return resolve_agent_artifact_timestamp_path(
            project_name,
            "ace-run",
            artifacts_timestamp,
        )
    except Exception:
        log.warning("Failed to derive artifacts dir for launch result", exc_info=True)
        return None


def _launch_model_label(directives: Any | None, result: Any, *, deadline: float) -> str:
    """Return the model this agent runs, or ``Agent`` when that is not certain."""
    try:
        return _known_launch_model_label(directives, result, deadline) or "Agent"
    except Exception:
        log.warning("Failed to label the launched agent's model", exc_info=True)
        return "Agent"


def _known_launch_model_label(
    directives: Any | None, result: Any, deadline: float
) -> str | None:
    selection = _resolve_launch_selection(directives)
    resolved_label = (
        format_model_label(
            selection.model, selection.reasoning_effort, selection.provider
        )
        if selection is not None
        else None
    )
    if selection is not None and _names_concrete_model(directives, selection):
        return resolved_label

    # The runner can still change a provisional model when it starts.
    provisional = False

    def pick(meta: dict[str, Any]) -> str | None:
        nonlocal provisional
        reservation = meta.get("model_alias_reservation")
        provisional = isinstance(reservation, dict) and bool(
            reservation.get("provisional")
        )
        if provisional:
            return None
        return format_model_label(
            meta.get("model"), meta.get("reasoning_effort"), meta.get("llm_provider")
        )

    recorded_label = _poll_launch_meta(result, pick, deadline=deadline)
    if recorded_label is not None:
        return recorded_label
    if selection is None:
        return _explicit_model_label(directives)
    # A pool's cursor already points at the next agent's model by now, and a
    # paced choice is only a preview.
    if provisional or selection.cursor_alias or getattr(selection, "pacing", None):
        return None
    return resolved_label


def _resolve_launch_selection(directives: Any | None) -> Any | None:
    """Resolve *directives* the way the runner does, without consuming a pool turn."""
    if directives is None:
        return None
    try:
        from sase.llm_provider.launch_selection import resolve_launch_selection

        return resolve_launch_selection(
            directives, directives.model_alias_overrides, consume=False
        )
    except Exception:
        log.warning("Failed to resolve the launch model", exc_info=True)
        return None


def _names_concrete_model(directives: Any, selection: Any) -> bool:
    """Return whether the prompt itself names the model, not an alias."""
    # sase 0.17.0 does not report this on the selection.
    concrete = getattr(selection, "explicit_concrete_model_directive", None)
    if concrete is not None:
        return bool(concrete)
    return bool(_concrete_directive_model(directives) and not selection.alias_trail)


def _concrete_directive_model(directives: Any | None) -> str | None:
    if directives is None or getattr(directives, "model_alias", None) is not None:
        return None
    model = directives.model
    return model if isinstance(model, str) and model else None


def _explicit_model_label(directives: Any | None) -> str | None:
    """Label the model the prompt names when it could not be resolved."""
    model = _concrete_directive_model(directives)
    if directives is None or model is None:
        return None
    provider: str | None = None
    try:
        from sase.llm_provider.registry import resolve_model_provider

        provider, model = resolve_model_provider(model)
    except Exception:
        log.warning("Using the launch model %r as written", model, exc_info=True)
    return format_model_label(model, directives.reasoning_effort, provider)


def _agent_vcs_prefix(prompt: str | None, agent_name: str) -> str:
    if not prompt:
        return ""
    from sase.project_tags import effective_vcs_workflow_tag
    from sase_telegram.macro_compat import replace_ref_in_vcs_tag

    vcs_tag = effective_vcs_workflow_tag(prompt)
    if not vcs_tag:
        return ""
    if _prompt_has_pr_macro(prompt):
        vcs_tag = replace_ref_in_vcs_tag(vcs_tag, f"@{agent_name}")
    return display_vcs_refs_in_text(vcs_tag)


def _build_agent_action_keyboard(
    agent_name: str,
    *,
    prompt_for_vcs: str | None,
    retry_source_prompt: str | None,
    include_kill: bool = True,
) -> InlineKeyboardMarkup:
    """Build the standard per-agent Fork/Wait/Kill/Retry controls."""
    machine_tag = copied_prompt_tag()
    vcs_prefix = _agent_vcs_prefix(prompt_for_vcs, agent_name)
    fork_text = f"{machine_tag}{vcs_prefix}#fork:{agent_name} "
    wait_text = f"{machine_tag}{vcs_prefix}%w:{agent_name} "

    retry_prompt = _build_retry_prompt_for_agent(agent_name, retry_source_prompt)
    if retry_prompt:
        retry_prompt = display_vcs_refs_in_text(retry_prompt)
    if retry_prompt and len(machine_tag) + len(retry_prompt) <= _COPY_TEXT_MAX:
        retry_button = InlineKeyboardButton(
            "🔄 Retry",
            copy_text=CopyTextButton(text=f"{machine_tag}{retry_prompt}"),
        )
    elif retry_prompt:
        pending_actions.add(
            f"retry-{agent_name}",
            {"action": "retry", "prompt": retry_prompt},
        )
        retry_button = InlineKeyboardButton(
            "🔄 Retry",
            callback_data=encode("retry", agent_name, "go"),
        )
    else:
        retry_button = None

    rows = [
        [
            InlineKeyboardButton(
                "🍴 Fork",
                copy_text=CopyTextButton(text=fork_text),
            ),
            InlineKeyboardButton(
                "⏳ Wait",
                copy_text=CopyTextButton(text=wait_text),
            ),
        ]
    ]
    agent_buttons: list[InlineKeyboardButton] = []
    if include_kill:
        agent_buttons.append(
            InlineKeyboardButton(
                "🗡️ Kill",
                callback_data=encode("kill", agent_name, "go"),
            )
        )
    if retry_button is not None:
        agent_buttons.append(retry_button)
    if agent_buttons:
        rows.append(agent_buttons)
    return InlineKeyboardMarkup(rows)


def _concrete_directive_name(directives: Any | None) -> str | None:
    """Return an explicit agent name from *directives*, skipping templates."""
    if directives is None or getattr(directives, "name_template", None):
        return None
    name = getattr(directives, "name", None)
    return name if isinstance(name, str) and name else None


def _send_launch_notification(
    *,
    slot_prompt: str,
    original_prompt: str,
    result: Any,
    chat_id: str,
    single_directives: Any | None,
    resolved_agent_name: str | None,
    label: str,
) -> None:
    """Send one Telegram launch notification for a spawned agent."""
    from sase_telegram.macro_compat import extract_prompt_directives

    if single_directives is not None:
        agent_name = resolved_agent_name or _concrete_directive_name(single_directives)
    else:
        try:
            _, directives = extract_prompt_directives(slot_prompt)
        except Exception:
            log.warning(
                "Failed to extract per-slot directives, using fallbacks", exc_info=True
            )
            directives = None
        agent_name = resolved_agent_name or _concrete_directive_name(directives)

    display = slot_prompt[:200] + ("..." if len(slot_prompt) > 200 else "")
    display = display_cl_names_in_text(display)
    escaped_label = escape_markdown_v2(label)
    if agent_name:
        escaped_name = escape_markdown_v2(display_cl_name(agent_name))
        name_line = f"  _@{escaped_name}_"
    else:
        name_line = ""
    meta = escape_markdown_v2(f"workspace #{result.workspace_num}")
    escaped_display = escape_markdown_v2(display)
    keyboard: InlineKeyboardMarkup | None = None
    if agent_name:
        keyboard = _build_agent_action_keyboard(
            agent_name,
            prompt_for_vcs=slot_prompt,
            retry_source_prompt=original_prompt,
        )
    msg = telegram_client.send_message(
        chat_id,
        f"🚀 *{escaped_label} Launched*{name_line}\n{meta}\n\n{escaped_display}",
        parse_mode="MarkdownV2",
        reply_markup=keyboard,
    )
    if agent_name:
        pending_actions.add(
            f"kill-{agent_name}",
            {
                "action": "kill",
                "agent_name": agent_name,
                "prompt": original_prompt,
                "message_id": msg.message_id,
                "chat_id": chat_id,
            },
        )
