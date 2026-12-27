"""Pure logic for inbound Telegram message handling.

Decodes callback queries and text messages, builds response dicts,
and manages offset/feedback state. No Telegram API calls.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Sequence
from typing import Any

from sase.notification_gates.registry import (
    PRIVILEGED_GATE_ACTIONS,
    adapter_for_action,
)
from sase_telegram.executables import resolve_console_script


_LAUNCH_MACRO_AT_WORKFLOWS = ("gh", "git", "hg", "jj", "p4", "cd")
_LAUNCH_MACRO_AT_REF_RE = re.compile(
    rf"(?P<context>^|(?<=[\s([{{\"']))"
    rf"#(?P<workflow>{'|'.join(_LAUNCH_MACRO_AT_WORKFLOWS)})"
    r"(?P<marker>!!|\?\?)?"
    r"@(?P<ref>[A-Za-z0-9][A-Za-z0-9_.~/-]*)"
    r"(?=$|[\s)\]},.!?;:\"'])",
    re.IGNORECASE,
)


def _code_span_ranges(text: str) -> list[tuple[int, int]]:
    """Return Markdown inline/fenced code ranges in *text*."""
    ranges: list[tuple[int, int]] = []
    i = 0
    while i < len(text):
        if text.startswith("```", i):
            start = i
            close = text.find("```", i + 3)
            if close == -1:
                ranges.append((start, len(text)))
                break
            ranges.append((start, close + 3))
            i = close + 3
            continue

        if text[i] == "`":
            start = i
            close = text.find("`", i + 1)
            if close == -1:
                i += 1
                continue
            ranges.append((start, close + 1))
            i = close + 1
            continue

        i += 1
    return ranges


def _is_inside_ranges(index: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(start <= index < end for start, end in ranges)


def normalize_launch_macro_at_refs(text: str) -> str:
    """Normalize Telegram ``#workflow@ref`` launch shorthand to ``#workflow:ref``.

    The rewrite is intentionally scoped to known workspace/VCS workflows and
    skips Markdown code spans, which Telegram message entities reconstruct
    before launch handling.
    """
    if "@" not in text or "#" not in text:
        return text

    code_ranges = _code_span_ranges(text)

    def replace(match: re.Match[str]) -> str:
        if _is_inside_ranges(match.start(), code_ranges):
            return match.group(0)
        marker = match.group("marker") or ""
        return f"#{match.group('workflow')}{marker}:{match.group('ref')}"

    return _LAUNCH_MACRO_AT_REF_RE.sub(replace, text)


def reconstruct_code_markers(text: str, entities: Sequence[Any] | None) -> str:
    """Re-insert backtick markers around ``code`` and ``pre`` entities.

    Telegram strips backticks and delivers them as MessageEntity objects.
    This function reconstructs the original markdown so downstream handlers
    (e.g. macro expansion) can honour backtick-protected text.
    """
    if not entities:
        return text

    # Process in reverse offset order so earlier positions stay valid.
    for entity in sorted(entities, key=lambda e: e.offset, reverse=True):
        start = entity.offset
        end = start + entity.length
        content = text[start:end]

        if entity.type == "code":
            text = text[:start] + f"`{content}`" + text[end:]
        elif entity.type == "pre":
            lang = getattr(entity, "language", None) or ""
            text = text[:start] + f"```{lang}\n{content}\n```" + text[end:]

    return text


UPDATE_OFFSET_PATH = Path.home() / ".sase" / "telegram" / "update_offset.txt"
AWAITING_FEEDBACK_PATH = Path.home() / ".sase" / "telegram" / "awaiting_feedback.json"
IMAGES_DIR = Path.home() / ".sase" / "telegram" / "images"

#: Durable record of one gate answer submitted to the shared supervised
#: proc, keyed by proc id, read back by
#: ``inbound_handlers.gate_completions._send_ready_gate_completions`` once execution finishes.
#: A Telegram callback popup can already have expired by the time slow
#: option commands, archive publication, or successor launch complete, so
#: the real outcome is delivered as a follow-up message instead.
GATE_COMPLETION_PENDING_DIR = Path.home() / ".sase" / "telegram" / "gate_completions"

#: Origin tag recorded on the proc Telegram submits through the shared
#: durable-submission API, mirroring ``sase gate answer``'s own
#: ``GATE_ANSWER_DETACH_ORIGIN``.
GATE_ANSWER_TELEGRAM_ORIGIN = "telegram-gate-detach"
_SASE_CLI = "sase"


@dataclass
class ResponseAction:
    """A response to write based on a user's Telegram interaction."""

    action_type: str  # "gate" or the specialized "question" flow
    notif_id_prefix: str  # 8-char prefix
    response_path: Path  # Where to write response JSON
    response_data: dict[str, Any]  # JSON content
    answer_text: str | None  # Text for answer_callback_query popup
    selected_option_ids: tuple[str, ...] = ()
    feedback: str | None = None
    input_data: object | None = None
    option_inputs: dict[str, Any] | None = None
    review_revision: int | None = None


# ---------------------------------------------------------------------------
# Offset persistence
# ---------------------------------------------------------------------------


def get_last_offset() -> int | None:
    """Load the last processed Telegram update offset."""
    if not UPDATE_OFFSET_PATH.exists():
        return None
    try:
        return int(UPDATE_OFFSET_PATH.read_text().strip())
    except (ValueError, OSError):
        return None


def save_offset(offset: int) -> None:
    """Persist the Telegram update offset."""
    UPDATE_OFFSET_PATH.parent.mkdir(parents=True, exist_ok=True)
    UPDATE_OFFSET_PATH.write_text(str(offset))


# ---------------------------------------------------------------------------
# Awaiting-feedback state (two-step flow), keyed by Telegram message_id
# ---------------------------------------------------------------------------

_LEGACY_AWAITING_KEY = "_legacy"


def _load_awaiting_map() -> dict[str, Any]:
    """Read the awaiting-feedback map, normalizing the legacy single-entry shape.

    The on-disk file used to be ``{"prefix": "...", "action_info": {...}}``.
    Such files are surfaced as a single ``_LEGACY_AWAITING_KEY`` entry so callers
    can still look up the only pending flow when no explicit key is known.
    """
    if not AWAITING_FEEDBACK_PATH.exists():
        return {}
    try:
        data = json.loads(AWAITING_FEEDBACK_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    if "prefix" in data and "action_info" in data:
        return {
            _LEGACY_AWAITING_KEY: {
                "prefix": data["prefix"],
                "action_info": data["action_info"],
            }
        }
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _save_awaiting_map(data: dict[str, Any]) -> None:
    AWAITING_FEEDBACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    AWAITING_FEEDBACK_PATH.write_text(json.dumps(data, indent=2))


def save_awaiting_feedback(key: str, prefix: str, action_info: dict[str, Any]) -> None:
    """Record an awaiting-feedback entry under ``key``.

    ``key`` is typically the originating Telegram ``message_id`` (the message
    hosting the feedback button). Existing entries under other keys are kept,
    so concurrent two-step flows do not overwrite each other.
    """
    data = _load_awaiting_map()
    data[str(key)] = {"prefix": prefix, "action_info": action_info}
    _save_awaiting_map(data)


def load_awaiting_feedback(key: str | None = None) -> dict[str, Any] | None:
    """Return one awaiting-feedback entry.

    If ``key`` is provided, return the entry under that key, or ``None``.
    If ``key`` is ``None``, return the only entry when exactly one exists,
    or ``None`` otherwise (legacy / single-flow fallback).
    """
    data = _load_awaiting_map()
    if not data:
        return None
    if key is not None:
        return data.get(str(key))
    if len(data) == 1:
        return next(iter(data.values()))
    return None


def load_all_awaiting_feedback() -> dict[str, Any]:
    """Return the full awaiting-feedback map (key -> entry)."""
    return _load_awaiting_map()


def clear_awaiting_feedback(key: str | None = None) -> None:
    """Clear awaiting-feedback entries.

    With ``key``, drop only that entry. With ``key=None``, clear everything
    (used by tests and as a hard-reset path).
    """
    if key is None:
        AWAITING_FEEDBACK_PATH.unlink(missing_ok=True)
        return
    data = _load_awaiting_map()
    skey = str(key)
    if skey not in data:
        return
    del data[skey]
    if data:
        _save_awaiting_map(data)
    else:
        AWAITING_FEEDBACK_PATH.unlink(missing_ok=True)


def clear_awaiting_feedback_by_prefix(prefix: str) -> None:
    """Drop every awaiting-feedback entry whose ``prefix`` matches.

    One answer can be awaited under two messages, its card and the reply box
    opened for it, and finishing it settles both.
    """
    data = _load_awaiting_map()
    kept = {key: entry for key, entry in data.items() if entry.get("prefix") != prefix}
    if len(kept) == len(data):
        return
    if kept:
        _save_awaiting_map(kept)
    else:
        AWAITING_FEEDBACK_PATH.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Callback processing
# ---------------------------------------------------------------------------


def _get_question_info(response_dir: str, idx: int) -> tuple[str, str]:
    """Return (question_text, option_label) from question_request.json."""
    from sase_telegram.question_flow import load_question_request

    request_data = load_question_request(response_dir)
    questions = request_data.get("questions", [])
    question_text = questions[0].get("question", "") if questions else ""
    options = questions[0].get("options", []) if questions else []
    if idx < len(options):
        label = options[idx].get("label", f"Option {idx + 1}")
    else:
        label = f"Option {idx + 1}"
    return question_text, label


def _get_question_text(response_dir: str) -> str:
    """Return the first question's text from question_request.json."""
    from sase_telegram.question_flow import load_question_request

    try:
        request_data = load_question_request(response_dir)
        questions = request_data.get("questions", [])
        return questions[0].get("question", "") if questions else ""
    except (OSError, json.JSONDecodeError):
        return ""


# ---------------------------------------------------------------------------
# Text message processing (two-step completion)
# ---------------------------------------------------------------------------


def process_text_message(text: str, key: str | None = None) -> ResponseAction | None:
    """Complete a two-step feedback flow using the user's text message.

    ``key`` selects the matching awaiting-feedback entry (typically the
    Telegram ``message_id`` the user replied to). When omitted, falls back to
    the unique pending entry — preserves single-flow behavior and legacy
    state files.
    """
    awaiting = load_awaiting_feedback(key)
    if not awaiting:
        return None

    prefix: str = awaiting["prefix"]
    info: dict[str, Any] = awaiting["action_info"]

    if info["action_type"] == "question":
        return None

    if info["action_type"] == "gate":
        raw_option_ids = info.get("selected_option_ids", [])
        option_ids = (
            tuple(str(item) for item in raw_option_ids)
            if isinstance(raw_option_ids, list)
            and all(isinstance(item, str) for item in raw_option_ids)
            else ()
        )
        if not option_ids:
            return None
        raw_input = info.get("input_data", {})
        input_data = dict(raw_input) if isinstance(raw_input, dict) else {}
        raw_option_inputs = info.get("option_inputs")
        option_inputs = (
            {str(key): value for key, value in raw_option_inputs.items()}
            if isinstance(raw_option_inputs, dict)
            else None
        )
        raw_revision = info.get("review_revision")
        review_revision: int | None = None
        if isinstance(raw_revision, int) and not isinstance(raw_revision, bool):
            review_revision = raw_revision
        else:
            try:
                review_revision = (
                    int(raw_revision) if raw_revision is not None else None
                )
            except (TypeError, ValueError):
                review_revision = None
        return ResponseAction(
            action_type="gate",
            notif_id_prefix=prefix,
            response_path=Path(info["bundle_path"]) / "response.json",
            response_data={},
            answer_text=None,
            selected_option_ids=option_ids,
            feedback=text,
            input_data=input_data,
            option_inputs=option_inputs,
            review_revision=review_revision,
        )

    return None


@dataclass(frozen=True)
class GateSubmission:
    """One gate decision durably submitted to the shared supervised proc."""

    proc_id: str
    request_id: str
    kind: str
    bundle_path: Path
    response_path: Path


def submit_gate_response(
    response: ResponseAction,
    action: dict[str, Any] | None,
) -> GateSubmission:
    """Durably submit one gate decision to the shared supervised proc, fast.

    Mirrors ``sase gate answer --detach``: re-invokes ``sase gate answer
    --no-detach`` as a background proc instead of calling
    ``execute_gate_selection`` in this poll process, so slow option
    commands, archive publication, and successor launch never block
    Telegram's inbound handler or delay processing later updates in the
    same batch. The re-invoked proc runs the identical fast
    decision-acceptance boundary (which durably records the decision and
    dismisses the notification independent of how long execution takes)
    and, for a turn-backed gate, the same
    ``bind_gate_turn_execution_callbacks`` -> ``settle_gate_turn``
    sequence ``sase gate answer`` already runs -- so Telegram no longer
    needs its own gate-turn settlement glue.

    Only shallow (option-id, adapter, bundle, already-answered/cancelled)
    validation happens here, so a malformed or stale callback fails fast
    instead of spawning a doomed proc. This existence check is a best-effort
    optimization, not the authoritative one -- the proc's own
    ``accept_gate_decision`` re-checks the same files under its bounded
    per-gate lock before doing anything durable, so a race with this
    unlocked check is harmless. Anything deeper -- schema validation, a
    conflicting resubmission, a partial AND-branch attempt -- is discovered
    inside the proc and reported later through the completion-delivery
    record (see ``inbound_handlers.gate_completions._send_ready_gate_completions``), since a
    Telegram callback popup can already have expired by the time it is
    known.
    """
    from sase.notification_gates.models import GateError
    from sase.notification_gates.paths import (
        CANCELLATION_FILENAME,
        RESPONSE_FILENAME,
        resolve_action_bundle,
    )
    from sase.ops.names import GATE_ANSWER
    from sase.procs.request import ProcSubmitRequest
    from sase.procs.service import submit_proc_request

    if action is None:
        raise GateError(
            "not_found", response.notif_id_prefix, "pending gate action is missing"
        )
    action_data = action.get("action_data")
    if not isinstance(action_data, dict):
        raise GateError("invalid_request", "action_data", "gate action data is missing")
    action_name = action.get("action")
    adapter = adapter_for_action(action_name if isinstance(action_name, str) else None)
    if adapter is None or not adapter.branch_actionable:
        raise GateError("invalid_request", "action", "unsupported gate action")
    bundle = resolve_action_bundle(adapter.action, action_data)
    if bundle is None or bundle.legacy or not bundle.request.is_file():
        raise GateError("invalid_request", "bundle_path", "v2 gate bundle is missing")
    if not response.selected_option_ids:
        raise GateError(
            "invalid_request", "selected_option_ids", "gate selection is missing"
        )
    if (bundle.root / RESPONSE_FILENAME).exists():
        raise GateError(
            "already_answered", response.notif_id_prefix, "gate is already answered"
        )
    if (bundle.root / CANCELLATION_FILENAME).exists():
        raise GateError(
            "gate_cancelled", response.notif_id_prefix, "gate is already cancelled"
        )

    request_id = str(action_data.get("request_id") or bundle.root.name)
    kind = str(action_data.get("request_kind") or adapter.kind)
    payload: dict[str, Any] = {
        "option_ids": list(response.selected_option_ids),
        "source": "telegram",
    }
    if response.option_inputs is not None:
        payload["option_inputs"] = dict(response.option_inputs)
    elif response.input_data is not None:
        payload["input_data"] = response.input_data
    if response.feedback is not None:
        payload["feedback"] = response.feedback
    if response.review_revision is not None:
        # Operation metadata, never an undeclared option input.
        payload["review_revision"] = int(response.review_revision)

    try:
        proc = submit_proc_request(
            ProcSubmitRequest(
                argv=[
                    resolve_console_script(_SASE_CLI),
                    "gate",
                    "answer",
                    "--id",
                    request_id,
                    "--kind",
                    kind,
                    "--no-detach",
                    "--json",
                ],
                label=f"Telegram gate answer: {kind}/{request_id}",
                cwd=str(Path.home()),
                origin=GATE_ANSWER_TELEGRAM_ORIGIN,
                operation=GATE_ANSWER,
                operation_payload=payload,
            )
        )
    except GateError:
        raise
    except Exception as exc:
        raise GateError("submission_failed", request_id, str(exc)) from exc

    return GateSubmission(
        proc_id=proc.proc_id,
        request_id=request_id,
        kind=kind,
        bundle_path=bundle.root,
        response_path=bundle.root / RESPONSE_FILENAME,
    )


def persist_gate_completion_pending(
    submission: GateSubmission,
    *,
    notif_id_prefix: str,
    action: dict[str, Any] | None,
) -> None:
    """Durably record a submitted gate answer for later completion delivery.

    A no-op when *action* carries no chat id (nothing to deliver a
    completion message to). Written under :data:`GATE_COMPLETION_PENDING_DIR`,
    keyed by proc id, mirroring the existing ``/update`` completion-delivery
    record (``inbound_handlers.update_command._persist_update_completion_pending``).
    """
    chat_id = action.get("chat_id") if action is not None else None
    if chat_id is None:
        return
    record = {
        "prefix": notif_id_prefix,
        "proc_id": submission.proc_id,
        "request_id": submission.request_id,
        "kind": submission.kind,
        "bundle_path": str(submission.bundle_path),
        "response_path": str(submission.response_path),
        "chat_id": str(chat_id),
        "created_at": time.time(),
    }
    path = GATE_COMPLETION_PENDING_DIR / f"{submission.proc_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def resolve_gate_response(
    response: ResponseAction,
    action: dict[str, Any] | None,
) -> str:
    """Submit one gate decision and return its submission acknowledgement.

    See :func:`submit_gate_response`. The returned text is only a bounded
    "received" acknowledgement for the immediate Telegram popup/reply -- not
    a completion report, which the shared supervised proc delivers later.
    """
    submission = submit_gate_response(response, action)
    persist_gate_completion_pending(
        submission, notif_id_prefix=response.notif_id_prefix, action=action
    )
    return f"Gate answer submitted ({', '.join(response.selected_option_ids)})"


def resolve_user_question_response(
    response: ResponseAction,
    action: dict[str, Any] | None,
) -> str:
    """Resolve a complete UserQuestion form through the shared host executor."""
    from sase.user_question_actions import (
        UserQuestionActionContext,
        UserQuestionActionError,
        execute_user_question_response,
    )

    if action is None:
        raise UserQuestionActionError(
            "not_found",
            response.notif_id_prefix,
            "pending question action is missing",
        )
    action_data = action.get("action_data")
    if not isinstance(action_data, dict):
        raise UserQuestionActionError(
            "invalid_request",
            "action_data",
            "question action data is missing",
        )
    result = execute_user_question_response(
        UserQuestionActionContext(
            notification_id=str(
                action.get("notification_id") or response.notif_id_prefix
            ),
            host_action_data={
                str(key): str(value) for key, value in action_data.items()
            },
        ),
        response.response_data,
        source="telegram",
    )
    return result.message


# ---------------------------------------------------------------------------
# Confirmation text for two-step completions
# ---------------------------------------------------------------------------


def confirmation_text(response: ResponseAction) -> str:
    """Return a human-readable confirmation string for a two-step response."""
    if response.action_type == "question":
        return "\u2705 Answer received"
    if response.action_type == "gate":
        return "\u2705 Gate response received"
    return "\u2705 Response received"


# ---------------------------------------------------------------------------
# Photo / image helpers
# ---------------------------------------------------------------------------


def make_image_filename(file_id: str) -> str:
    """Generate a unique filename for a downloaded Telegram photo.

    Format: ``{UTC_timestamp}_{file_id_prefix}.jpg``
    """
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    return f"{ts}_{file_id[:12]}.jpg"


def _gate_handled(action_data: dict[str, Any]) -> bool:
    response_value = action_data.get("response_path")
    if isinstance(response_value, str) and response_value:
        if Path(response_value).exists():
            return True
    bundle_value = action_data.get("bundle_path")
    if isinstance(bundle_value, str) and bundle_value:
        if (Path(bundle_value) / "cancellation.json").exists():
            return True
    request_value = action_data.get("request_path")
    return (
        isinstance(request_value, str)
        and bool(request_value)
        and not Path(request_value).exists()
    )


def _question_handled(action_data: dict[str, Any]) -> bool:
    response_dir = action_data.get("response_dir")
    if not isinstance(response_dir, str) or not response_dir:
        return False
    root = Path(response_dir)
    return (root / "question_response.json").exists() or not (
        root / "question_request.json"
    ).exists()


def find_externally_handled(
    pending: dict[str, Any],
) -> list[tuple[str, int, str]]:
    """Find pending actions whose notifications were handled externally (e.g. TUI).

    Returns list of (notif_id_prefix, message_id, chat_id) for actions that
    should have their Telegram buttons removed.
    """
    handled: list[tuple[str, int, str]] = []
    for prefix, entry in pending.items():
        action = entry.get("action")
        if action not in PRIVILEGED_GATE_ACTIONS:
            continue
        action_data = entry.get("action_data", {})
        if not isinstance(action_data, dict):
            continue

        if (
            _question_handled(action_data)
            if action == "UserQuestion"
            else _gate_handled(action_data)
        ):
            handled.append((prefix, entry["message_id"], entry["chat_id"]))

    return handled


_TELEGRAM_TRANSPORTS = ("telegram", "telegram_legacy")
_RESOLVED_SHARED_STATES = {"already_handled", "stale"}


def _telegram_transport_record(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Return the Telegram transport record (chat_id + message_id) for *entry*."""
    transports = entry.get("transports")
    if not isinstance(transports, list):
        return None
    for item in transports:
        if (
            not isinstance(item, dict)
            or item.get("transport") not in _TELEGRAM_TRANSPORTS
        ):
            continue
        record = item.get("record")
        if not isinstance(record, dict):
            continue
        if record.get("chat_id") is not None and record.get("message_id") is not None:
            return record
    return None


def _shared_action_resolved(entry: dict[str, Any], now: float) -> bool:
    """Return True when a shared pending-action entry is no longer actionable."""
    if entry.get("state") in _RESOLVED_SHARED_STATES:
        return True
    deadline = entry.get("stale_deadline_unix")
    return isinstance(deadline, (int, float)) and deadline <= now


def find_shared_handled_transports(
    store: dict[str, Any], *, now: float
) -> list[tuple[str, int, str]]:
    """Find Telegram messages whose shared pending action is already resolved.

    Reads the shared host pending-action store (with legacy Telegram records
    merged in) and returns ``(prefix, message_id, chat_id)`` for entries that
    were handled, went stale, or expired and still carry a Telegram transport
    record. The inbound chop removes those inline keyboards.
    """
    results: list[tuple[str, int, str]] = []
    actions = store.get("actions")
    if not isinstance(actions, dict):
        return results
    for prefix, entry in actions.items():
        if not isinstance(entry, dict):
            continue
        record = _telegram_transport_record(entry)
        if record is None or not _shared_action_resolved(entry, now):
            continue
        try:
            message_id = int(record["message_id"])
        except (TypeError, ValueError):
            continue
        results.append((str(prefix), message_id, str(record["chat_id"])))
    return results


def _normalized_caption(caption: str | None) -> str | None:
    if not caption:
        return None
    normalized = normalize_launch_macro_at_refs(caption)
    return normalized if normalized.strip() else None


def build_image_prompt(image_paths: Sequence[Path], caption: str | None) -> str:
    """Build an agent prompt that references one or more downloaded images."""
    paths = list(image_paths)
    if not paths:
        raise ValueError("at least one image path is required")

    normalized_caption = _normalized_caption(caption)
    if len(paths) == 1:
        return build_photo_prompt(paths[0], normalized_caption)

    image_list = "\n".join(f"{idx}. {path}" for idx, path in enumerate(paths, 1))
    if normalized_caption:
        return (
            f"The user sent {len(paths)} images via Telegram with the following "
            f"caption:\n\n"
            f"{normalized_caption}\n\n"
            f"The images have been saved to:\n{image_list}\n"
            f"Please read the image files and respond to the user's request."
        )
    return (
        f"The user sent {len(paths)} images via Telegram.\n\n"
        f"The images have been saved to:\n{image_list}\n"
        f"Please read the image files and describe what you see."
    )


def build_photo_prompt(image_path: Path, caption: str | None) -> str:
    """Build an agent prompt that references one downloaded image."""
    normalized_caption = _normalized_caption(caption)
    if normalized_caption:
        return (
            f"The user sent an image via Telegram with the following caption:\n\n"
            f"{normalized_caption}\n\n"
            f"The image has been saved to: {image_path}\n"
            f"Please read the image file and respond to the user's request."
        )
    return (
        f"The user sent an image via Telegram.\n\n"
        f"The image has been saved to: {image_path}\n"
        f"Please read the image file and describe what you see."
    )
