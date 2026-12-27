"""Photo and album staging and flushing."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import time
from pathlib import Path
from typing import Any
from sase_telegram import credentials, telegram_client
from sase_telegram.group import Group, MessageFacts, Route, load_group
from sase_telegram.inbound import (
    IMAGES_DIR,
    build_image_prompt,
    build_photo_prompt,
    make_image_filename,
    normalize_launch_macro_at_refs,
    reconstruct_code_markers,
)
from sase_telegram.inbound_handlers.common import (
    _telegram_agent_launches_disabled,
    _context_chat_id,
    _message_id,
)
from sase_telegram.inbound_handlers.group_messages import (
    _explain_asleep,
    _explain_nothing_ran,
    _message_facts,
    _point_to_group,
    _route_message,
    _show_seen,
)
from sase_telegram.inbound_handlers.late_messages import (
    _ask_about_late_message,
    _is_late,
    _sent_at,
)
from sase_telegram.inbound_handlers.project_context import _record_project_context
from sase_telegram.inbound_handlers.agent_launch import _launch_agent

import logging

log = logging.getLogger(__name__)


_MEDIA_GROUPS_PATH = Path.home() / ".sase" / "telegram" / "media_groups.json"


_MEDIA_GROUP_QUIET_SECONDS = 2.0


@dataclass(frozen=True)
class _MediaGroupMessageContext:
    chat_id: str


def _media_group_id(message: Any) -> str | None:
    media_group_id = getattr(message, "media_group_id", None)
    if media_group_id is None:
        return None
    media_group_id = str(media_group_id)
    return media_group_id if media_group_id else None


def _media_group_key(chat_id: str, media_group_id: str) -> str:
    return f"{chat_id}:{media_group_id}"


def _load_media_groups() -> dict[str, Any]:
    try:
        data = json.loads(_MEDIA_GROUPS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        log.warning("Failed to load Telegram media groups", exc_info=True)
        return {}

    if not isinstance(data, dict):
        return {}

    groups = data.get("groups")
    if isinstance(groups, dict):
        data = groups

    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _save_media_groups(groups: dict[str, Any]) -> None:
    try:
        if not groups:
            _MEDIA_GROUPS_PATH.unlink(missing_ok=True)
            return
        _MEDIA_GROUPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _MEDIA_GROUPS_PATH.write_text(
            json.dumps(groups, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    except OSError:
        log.warning("Failed to save Telegram media groups", exc_info=True)


def _message_caption(message: Any, routed: Route | None = None) -> str | None:
    """Return the caption for a launch, without a tag that *routed* removed."""
    if routed is not None:
        caption = routed.text
    else:
        caption = reconstruct_code_markers(
            getattr(message, "caption", None) or "",
            getattr(message, "caption_entities", None),
        )
    caption = normalize_launch_macro_at_refs(caption)
    return caption if caption.strip() else None


def _safe_document_filename(file_name: str | None) -> str:
    candidate = Path(file_name or "image.jpg").name.strip()
    candidate = candidate.replace("\x00", "")
    candidate = re.sub(r"[^A-Za-z0-9._ -]+", "_", candidate).strip(" .")
    return candidate[:160] or "image.jpg"


def _make_document_image_filename(file_id: str, file_name: str | None) -> str:
    base = make_image_filename(file_id).removesuffix(".jpg")
    return f"{base}_{_safe_document_filename(file_name)}"


def _media_group_item_from_message(message: Any, kind: str) -> dict[str, Any] | None:
    if kind == "photo":
        photos = getattr(message, "photo", None) or []
        if not photos:
            return None
        file_id = getattr(photos[-1], "file_id", None)
        file_name = None
    elif kind == "document":
        document = getattr(message, "document", None)
        if document is None:
            return None
        file_id = getattr(document, "file_id", None)
        raw_name = getattr(document, "file_name", None)
        file_name = raw_name if isinstance(raw_name, str) else None
    else:
        return None

    if not isinstance(file_id, str) or not file_id:
        return None

    return {
        "message_id": _message_id(message),
        "kind": kind,
        "file_id": file_id,
        "file_name": file_name,
    }


def _media_group_items(group: dict[str, Any]) -> list[dict[str, Any]]:
    items = group.get("items")
    if not isinstance(items, list):
        return []

    valid_items: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        file_id = item.get("file_id")
        if kind not in {"photo", "document"}:
            continue
        if not isinstance(file_id, str) or not file_id:
            continue
        valid_items.append(item)

    return sorted(
        valid_items,
        key=lambda item: (
            item.get("message_id", 0) if isinstance(item.get("message_id"), int) else 0,
            str(item.get("file_id", "")),
        ),
    )


def _stage_media_group_image(message: Any, kind: str) -> bool:
    """Persist one photo/document image that belongs to a Telegram album."""
    if _telegram_agent_launches_disabled():
        log.info("Ignoring Telegram media group because agent launches are disabled")
        return False

    media_group_id = _media_group_id(message)
    chat_id = _context_chat_id(message)
    item = _media_group_item_from_message(message, kind)
    if media_group_id is None or chat_id is None or item is None:
        log.warning("Skipping malformed Telegram media group message")
        return False

    now = time.time()
    groups = _load_media_groups()
    key = _media_group_key(chat_id, media_group_id)
    group = groups.get(key)
    if not isinstance(group, dict):
        group = {
            "chat_id": chat_id,
            "media_group_id": media_group_id,
            "caption": None,
            "first_seen_at": now,
            "last_seen_at": now,
            "items": [],
        }

    group["chat_id"] = chat_id
    group["media_group_id"] = media_group_id
    group["last_seen_at"] = now
    # Telegram's time for the message, which can be hours before first_seen_at.
    group.setdefault("sent_at", _sent_at(message))
    caption = _message_caption(message)
    if caption and not group.get("caption"):
        group["caption"] = caption
    # The caption sits on one photo, so who acts is decided on the whole album.
    facts = _message_facts(message)
    group["is_reply"] = bool(group.get("is_reply")) or facts.is_reply
    group["has_thread_id"] = bool(group.get("has_thread_id")) or facts.has_thread_id
    if facts.replied_to_username and not group.get("replied_to_username"):
        group["replied_to_username"] = facts.replied_to_username

    items = group.get("items")
    if not isinstance(items, list):
        items = []
    if not any(
        isinstance(existing, dict) and existing.get("file_id") == item["file_id"]
        for existing in items
    ):
        items.append(item)
    group["items"] = _media_group_items({"items": items})

    groups[key] = group
    _save_media_groups(groups)
    return True


def _claim_media_group(staged: dict[str, Any], group: Group | None) -> bool:
    """Return whether this machine launches a complete album.

    In a group every machine staged it. The rules pick one, which takes the
    tag out of the caption; the others drop the album without downloading it.
    A late album is stored with a question instead of being launched.
    """
    items = _media_group_items(staged)
    if group is None or not items:
        return True
    chat_id = str(staged.get("chat_id"))
    message_id: int = items[0]["message_id"]
    if chat_id != group.chat_id:
        _point_to_group(group, chat_id=chat_id, message_id=message_id)
        return False

    caption = staged.get("caption")
    username = staged.get("replied_to_username")
    facts = MessageFacts(
        text=caption if isinstance(caption, str) else "",
        is_reply=bool(staged.get("is_reply")),
        replied_to_username=username if isinstance(username, str) else None,
        has_thread_id=bool(staged.get("has_thread_id")),
        has_media=True,
    )
    routed = _route_message(facts, group)
    if not routed.acts:
        log.info("Leaving a Telegram album to another machine")
        _explain_asleep(routed, group, chat_id=chat_id, message_id=message_id)
        return False
    if _explain_nothing_ran(
        routed, facts, group, chat_id=chat_id, message_id=message_id
    ):
        return False
    sent_at = staged.get("sent_at")
    if _is_late(sent_at):
        _ask_about_late_message(
            chat_id, message_id, sent_at=sent_at, text=routed.text, items=items
        )
        return False
    _show_seen(chat_id, message_id)
    staged["caption"] = routed.text
    return True


def _download_media_group_item(item: dict[str, Any]) -> Path:
    file_id = str(item["file_id"])
    if item["kind"] == "document":
        file_name = item.get("file_name")
        filename = _make_document_image_filename(
            file_id,
            file_name if isinstance(file_name, str) else None,
        )
    else:
        filename = make_image_filename(file_id)

    dest = IMAGES_DIR / filename
    telegram_client.download_file(file_id, dest)
    return dest


def _launch_media_group(group: dict[str, Any]) -> None:
    items = _media_group_items(group)
    if not items:
        return

    raw_chat_id = group.get("chat_id")
    chat_id = str(raw_chat_id) if raw_chat_id is not None else credentials.get_chat_id()
    downloaded_paths: list[Path] = []
    try:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        for item in items:
            dest = _download_media_group_item(item)
            downloaded_paths.append(dest)
            log.info("Downloaded media group image to %s", dest)
    except Exception as e:
        log.error("Failed to download Telegram media group: %s", e, exc_info=True)
        for path in downloaded_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning("Failed to clean up %s", path, exc_info=True)
        try:
            telegram_client.send_message(
                chat_id,
                f"Failed to download image{' album' if len(items) > 1 else ''}: {e}",
            )
        except Exception:
            log.error("Failed to send media group error to Telegram", exc_info=True)
        return

    caption = group.get("caption")
    prompt = build_image_prompt(
        downloaded_paths,
        caption if isinstance(caption, str) else None,
    )
    _record_project_context(prompt, _MediaGroupMessageContext(chat_id=chat_id))
    _launch_agent(prompt)


def _flush_ready_media_groups() -> int:
    """Launch staged media groups whose quiet window has elapsed.

    Returns how many this machine launched.
    """
    if _telegram_agent_launches_disabled():
        return 0

    groups = _load_media_groups()
    if not groups:
        return 0

    now = time.time()
    ready_keys: list[str] = []
    for key, group in groups.items():
        try:
            last_seen_at = float(group.get("last_seen_at", 0))
        except (TypeError, ValueError):
            last_seen_at = 0.0
        if now - last_seen_at >= _MEDIA_GROUP_QUIET_SECONDS:
            ready_keys.append(key)
    if not ready_keys:
        return 0

    shared_group = load_group()
    flushed = 0
    for key in ready_keys:
        group = groups.get(key)
        if isinstance(group, dict) and _claim_media_group(group, shared_group):
            _launch_media_group(group)
            flushed += 1
        groups.pop(key, None)
        _save_media_groups(groups)

    return flushed


def _handle_photo_message(message: Any, routed: Route | None = None) -> None:
    """Handle a photo message: download and launch agent."""
    if _telegram_agent_launches_disabled():
        log.info("Ignoring Telegram photo launch because agent launches are disabled")
        return

    photo = message.photo[-1]  # highest resolution
    file_id: str = photo.file_id
    filename = make_image_filename(file_id)
    dest = IMAGES_DIR / filename

    chat_id = credentials.get_chat_id()
    try:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        telegram_client.download_file(file_id, dest)
        log.info("Downloaded photo to %s", dest)
    except Exception as e:
        log.error("Failed to download photo: %s", e, exc_info=True)
        telegram_client.send_message(chat_id, f"Failed to download photo: {e}")
        return

    prompt = build_photo_prompt(dest, _message_caption(message, routed))
    _record_project_context(prompt, message)
    _launch_agent(prompt)


def _handle_document_image(message: Any, routed: Route | None = None) -> None:
    """Handle an image sent as a document: download and launch agent."""
    if _telegram_agent_launches_disabled():
        log.info(
            "Ignoring Telegram document image launch because agent launches are disabled"
        )
        return

    doc = message.document
    file_id: str = doc.file_id
    original_name = doc.file_name or "image.jpg"
    ts = make_image_filename(file_id).split("_", 2)  # extract timestamp parts
    filename = f"{ts[0]}_{ts[1]}_{original_name}"
    dest = IMAGES_DIR / filename

    chat_id = credentials.get_chat_id()
    try:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        telegram_client.download_file(file_id, dest)
    except Exception as e:
        telegram_client.send_message(chat_id, f"Failed to download image: {e}")
        return

    prompt = build_photo_prompt(dest, _message_caption(message, routed))
    _record_project_context(prompt, message)
    _launch_agent(prompt)
