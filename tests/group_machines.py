"""The machines of the shared group, each with its own faked surroundings.

The updates are real Telegram objects with the fields that the reply test of
the group recorded: a reply carries ``message_thread_id`` even though topics
are off, and the original is either shown or left out.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from telegram import Update

from inbound_namespace import INBOUND as inbound, inbound_modules
from sase_telegram import inbound as inbound_state
from sase_telegram import group as group_module

GROUP = -1001234567890
OWNER = 111222333
STRANGER = 444555666
MACHINES = ("athena", "apollo", "mac")
BOTS = {
    "athena": (1001, "sase_athena2_bot"),
    "apollo": (1002, "sase_apollo_bot"),
    "mac": (1003, "sase_mac_bot"),
}
CONFIG = {
    "group": {
        "chat_id": str(GROUP),
        "owner_id": str(OWNER),
        "default": "athena",
        "machines": {name: {"bot": bot} for name, (_id, bot) in BOTS.items()},
    }
}


def _user(user_id: int = OWNER, bot: str | None = None) -> dict[str, Any]:
    user: dict[str, Any] = {"id": user_id, "is_bot": bot is not None, "first_name": "X"}
    return user if bot is None else {**user, "username": bot}


def _chat(chat_id: int = GROUP) -> dict[str, Any]:
    kind = "supergroup" if chat_id < 0 else "private"
    return {"id": chat_id, "type": kind}


def message_update(
    text: str | None = None,
    *,
    message_id: int = 500,
    chat: int = GROUP,
    sender: int = OWNER,
    reply_to: str | None = None,
    reply_id: int = 40,
    reply_text: str = "card",
    hidden: bool = False,
    **fields: Any,
) -> Update:
    """Return a message update; *reply_to* is a machine, or "owner"."""
    message: dict[str, Any] = {
        "message_id": message_id,
        "from": _user(sender),
        "chat": _chat(chat),
        "date": 1_766_800_000,
        **fields,
    }
    if text is not None:
        message["text"] = text
    if reply_to is not None:
        message["message_thread_id"] = reply_id
        if not hidden:
            author = _user() if reply_to == "owner" else _user(*BOTS[reply_to])
            message["reply_to_message"] = {
                "message_id": reply_id,
                "from": author,
                "chat": _chat(chat),
                "date": 1_766_799_000,
                "text": reply_text,
            }
    return _update({"message": message}, message_id)


def tap_update(
    *,
    chat: int = GROUP,
    sender: int = OWNER,
    message_id: int = 40,
    data: str = "list:refresh:all",
) -> Update:
    card = {
        "message_id": message_id,
        "from": _user(*BOTS["apollo"]),
        "chat": _chat(chat),
        "date": 1_766_799_000,
        "text": "card",
    }
    tap = {
        "id": "tap-1",
        "from": _user(sender),
        "message": card,
        "chat_instance": "1",
        "data": data,
    }
    return _update({"callback_query": tap}, message_id)


def photo_update(caption: str | None = None, *, name: str = "one", **kw: Any) -> Update:
    size = {
        "file_id": f"photo-{name}-12345678",
        "file_unique_id": name,
        "width": 9,
        "height": 9,
    }
    if caption is not None:
        kw["caption"] = caption
    return message_update(photo=[size], **kw)


def _update(body: dict[str, Any], number: int) -> Update:
    update = Update.de_json({"update_id": 9000 + number, **body}, None)
    assert update is not None
    return update


class Machine:
    """One machine's receiver, with Telegram and the launcher faked."""

    def __init__(
        self, name: str, home: Path, monkeypatch: pytest.MonkeyPatch, clock: list[float]
    ) -> None:
        self.name = name
        self.home = home
        self.telegram = MagicMock()
        self.telegram.download_file.side_effect = lambda _id, dest: dest.write_bytes(
            b"x"
        )
        self.launch = MagicMock()
        self.command = MagicMock()
        self.callback = MagicMock()
        self.reacted: list[int] = []
        self._monkeypatch = monkeypatch
        self._clock = clock

    def _fakes(self) -> dict[str, Any]:
        """Return what replaces the names of the inbound modules."""
        return {
            "telegram_client": self.telegram,
            "_launch_agent": self.launch,
            "_handle_list_command": self.command,
            "_handle_callback": self.callback,
            "_record_project_context": MagicMock(),
            "_MEDIA_GROUPS_PATH": self.home / "albums.json",
            "IMAGES_DIR": self.home / "images",
            "time": SimpleNamespace(time=lambda: self._clock[0]),
            "_show_seen": lambda _chat, number: self.reacted.append(number),
            "pending_actions": MagicMock(),
        }

    def run(self, action: Callable[[], Any]) -> Any:
        """Run *action* as this machine."""
        self.home.mkdir(exist_ok=True)
        fakes = self._fakes()
        with self._monkeypatch.context() as patches:
            patches.setattr(group_module, "_load_telegram_config", lambda: CONFIG)
            patches.setattr(group_module, "get_machine_name", lambda: self.name)
            for name, path in (
                ("UPDATE_OFFSET_PATH", self.home / "offset"),
                ("AWAITING_FEEDBACK_PATH", self.home / "awaiting.json"),
            ):
                patches.setattr(inbound_state, name, path)
            # Patching through INBOUND would rebuild its namespace every time.
            for module in inbound_modules():
                for name in fakes.keys() & vars(module).keys():
                    patches.setattr(module, name, fakes[name])
            return action()

    def receive(self, *updates: Update) -> Any:
        return self.run(
            lambda: inbound._dispatch_fetched_updates(
                list(updates), offset=None, custom_commands={}
            )
        )

    def flush_albums(self) -> int:
        return self.run(inbound._flush_ready_media_groups)

    def await_answer(self, reply_id: int = 40) -> None:
        self.run(
            lambda: inbound_state.save_awaiting_feedback(
                str(reply_id),
                "abcd1234",
                {
                    "action_type": "gate",
                    "selected_option_ids": ["feedback"],
                    "bundle_path": str(self.home / "gate"),
                },
            )
        )

    @property
    def prompts(self) -> list[str]:
        return [call.args[0] for call in self.launch.call_args_list]

    @property
    def replies(self) -> list[str]:
        return [call.args[1] for call in self.telegram.send_message.call_args_list]

    @property
    def silent(self) -> bool:
        return not (
            self.telegram.mock_calls
            or self.reacted
            or self.launch.called
            or self.command.called
            or self.callback.called
        )


def send_all(machines: dict[str, Machine], *updates: Update) -> None:
    for machine in machines.values():
        machine.receive(*updates)


def others_are_silent(machines: dict[str, Machine], *acting: str) -> bool:
    return all(m.silent for name, m in machines.items() if name not in acting)
