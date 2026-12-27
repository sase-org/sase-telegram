"""Inbound updates in the shared group, dispatched as each of its machines.

The updates are real Telegram objects with the fields that the reply test of
the group recorded: a reply carries ``message_thread_id`` even though topics
are off, and the original is either shown or left out.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from telegram import Update

from inbound_namespace import INBOUND as inbound, inbound_modules
from sase_telegram import inbound as inbound_state
from sase_telegram import group as group_module
from sase_telegram.formatting import REPLY_REQUEST
from sase_telegram.inbound_handlers import group_messages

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


def _message(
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


def _tap(*, chat: int = GROUP, sender: int = OWNER) -> Update:
    card = {
        "message_id": 40,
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
        "data": "list:refresh:all",
    }
    return _update({"callback_query": tap}, 40)


def _photo(caption: str | None = None, *, name: str = "one", **kw: Any) -> Update:
    size = {
        "file_id": f"photo-{name}-12345678",
        "file_unique_id": name,
        "width": 9,
        "height": 9,
    }
    if caption is not None:
        kw["caption"] = caption
    return _message(photo=[size], **kw)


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

    def _run(self, action: Callable[[], Any]) -> Any:
        """Run *action* as this machine."""
        self.home.mkdir(exist_ok=True)
        fakes = {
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
        return self._run(
            lambda: inbound._dispatch_fetched_updates(
                list(updates), offset=None, custom_commands={}
            )
        )

    def flush_albums(self) -> int:
        return self._run(inbound._flush_ready_media_groups)

    def await_answer(self, reply_id: int = 40) -> None:
        self._run(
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


@pytest.fixture
def clock() -> list[float]:
    return [100.0]


@pytest.fixture
def machines(
    _no_telegram_group: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: list[float],
) -> dict[str, Machine]:
    return {
        name: Machine(name, tmp_path / name, monkeypatch, clock) for name in MACHINES
    }


def _send_all(machines: dict[str, Machine], *updates: Update) -> None:
    for machine in machines.values():
        machine.receive(*updates)


def _others_are_silent(machines: dict[str, Machine], *acting: str) -> bool:
    return all(m.silent for name, m in machines.items() if name not in acting)


class TestText:
    @pytest.mark.parametrize(
        ("update", "machine", "prompt"),
        [
            (_message("fix it"), "athena", "fix it"),
            (_message("@apollo +sase fix it"), "apollo", "+sase fix it"),
            (_message("@sase_mac_bot, fix it"), "mac", "fix it"),
            # A reply to a card that asks nothing starts work on its machine.
            (_message("fix it", reply_to="mac"), "mac", "fix it"),
            (_message("@apollo fix it", reply_to="apollo"), "apollo", "fix it"),
            (_message("@mac fix it", reply_to="apollo"), "apollo", "@mac fix it"),
            # Replying to yourself is an ordinary message.
            (_message("@apollo fix it", reply_to="owner"), "apollo", "fix it"),
        ],
    )
    def test_exactly_one_machine_launches(
        self,
        machines: dict[str, Machine],
        update: Update,
        machine: str,
        prompt: str,
    ) -> None:
        _send_all(machines, update)
        assert machines[machine].prompts == [prompt]
        assert machines[machine].reacted == [500]
        assert _others_are_silent(machines, machine)

    def test_hidden_original_is_left_to_the_bot_that_wrote_it(
        self, machines: dict[str, Machine]
    ) -> None:
        for name, machine in machines.items():
            hidden = name != "apollo"
            machine.receive(_message("go on", reply_to="apollo", hidden=hidden))
        assert machines["apollo"].prompts == ["go on"]
        assert _others_are_silent(machines, "apollo")

    def test_tag_is_removed_after_code_markers_are_rebuilt(
        self, machines: dict[str, Machine]
    ) -> None:
        # The offset of "foo()" counts the tag.
        code = {"type": "code", "offset": 12, "length": 5}
        _send_all(machines, _message("@apollo fix foo() now", entities=[code]))
        assert machines["apollo"].prompts == ["fix `foo()` now"]

    @pytest.mark.parametrize(
        ("text", "acting"),
        [
            ("/list all", ["athena"]),
            ("@apollo /list all", ["apollo"]),
            ("/list@sase_apollo_bot all", ["apollo"]),
            ("@all /list all", list(MACHINES)),
        ],
    )
    def test_commands(
        self, machines: dict[str, Machine], text: str, acting: list[str]
    ) -> None:
        _send_all(machines, _message(text))
        for name in acting:
            machines[name].command.assert_called_once_with("all")
            assert machines[name].reacted == [500]
            assert machines[name].prompts == []
        assert _others_are_silent(machines, *acting)

    @pytest.mark.parametrize(
        "update",
        [
            _message("/list@sase_athena2_bot", reply_to="apollo"),
            _message("@apollo /list@sase_athena2_bot"),
            _message("/list@some_other_bot", reply_to="apollo"),
        ],
    )
    def test_command_for_another_bot_never_runs_here(
        self, machines: dict[str, Machine], update: Update
    ) -> None:
        _send_all(machines, update)
        machines["apollo"].command.assert_not_called()
        (reply,) = machines["apollo"].replies
        assert "names another bot" in reply
        assert "<code>/list</code>" in reply
        assert _others_are_silent(machines, "apollo")

    def test_own_bot_name_on_a_reply_is_honoured(
        self, machines: dict[str, Machine]
    ) -> None:
        _send_all(machines, _message("/list@SASE_apollo_bot", reply_to="apollo"))
        machines["apollo"].command.assert_called_once_with("")
        assert _others_are_silent(machines, "apollo")

    @pytest.mark.parametrize(
        ("text", "machine", "expected"),
        [
            ("@apolo hi", "athena", ["@apolo", "@athena", "@apollo", "@mac"]),
            ("@all fix it", "athena", ["@all /list", "@all /usage"]),
            ("@all", "athena", ["@all /list"]),
            ("@apollo", "apollo", ["@apollo fix the flaky test"]),
        ],
    )
    def test_messages_without_work_get_one_line(
        self,
        machines: dict[str, Machine],
        text: str,
        machine: str,
        expected: list[str],
    ) -> None:
        _send_all(machines, _message(text))
        (reply,) = machines[machine].replies
        assert "othing ran" in reply
        assert "\n" not in reply
        assert all(f"<code>{part}</code>" in reply for part in expected)
        assert machines[machine].prompts == []
        # 👀 means that work starts.
        assert machines[machine].reacted == []
        assert _others_are_silent(machines, machine)


class TestPrompts:
    @pytest.mark.parametrize("text", ["@athena is wrong", "@apollo redo", "@apolo"])
    def test_feedback_that_starts_with_a_tag_stays_whole(
        self, machines: dict[str, Machine], text: str
    ) -> None:
        apollo = machines["apollo"]
        apollo.await_answer()
        with patch.object(inbound, "_resolve_response") as resolve:
            _send_all(machines, _message(text, reply_to="apollo"))
        resolve.assert_called_once()
        assert resolve.call_args.args[0].feedback == text
        assert apollo.prompts == []
        assert apollo.reacted == [500]
        assert _others_are_silent(machines, "apollo")

    @pytest.mark.parametrize("text", ["looks good", "@apollo looks good", "@apollo"])
    def test_reply_to_a_finished_reply_box_launches_nothing(
        self, machines: dict[str, Machine], text: str
    ) -> None:
        box = f"✍️ {REPLY_REQUEST} with your feedback."
        _send_all(machines, _message(text, reply_to="apollo", reply_text=box))
        assert machines["apollo"].replies == ["This action has already been handled"]
        assert machines["apollo"].prompts == []
        assert _others_are_silent(machines, "apollo")

    @pytest.mark.parametrize("prompts", [1, 2])
    def test_unreplied_text_never_answers_a_prompt(
        self, machines: dict[str, Machine], prompts: int
    ) -> None:
        for machine in machines.values():
            for number in range(prompts):
                machine.await_answer(40 + number)
        with patch.object(inbound, "_resolve_response") as resolve:
            _send_all(machines, _message("looks good"))
            _send_all(machines, _message("@apollo looks good"))
        resolve.assert_not_called()
        assert machines["athena"].prompts == ["looks good"]
        assert machines["apollo"].prompts == ["looks good"]
        assert _others_are_silent(machines, "athena", "apollo")
        # The prompts still wait for their replies.
        for machine in machines.values():
            waiting = json.loads((machine.home / "awaiting.json").read_text())
            assert len(waiting) == prompts


class TestWhoMayTalk:
    @pytest.mark.parametrize(
        "update",
        [
            _message("@apollo fix it", sender=STRANGER),
            _message("fix it", sender=STRANGER),
            _message("looks good", sender=STRANGER, reply_to="apollo"),
            _message("fix it", chat=-1009999999999),
            _message("fix it", chat=STRANGER, sender=STRANGER),
            _photo("@apollo look", sender=STRANGER),
            _photo("look", sender=STRANGER, media_group_id="album"),
            _tap(sender=STRANGER),
            _tap(chat=-1009999999999),
            _tap(chat=STRANGER, sender=STRANGER),
        ],
    )
    def test_strangers_and_other_chats_are_ignored(
        self, machines: dict[str, Machine], update: Update, clock: list[float]
    ) -> None:
        _send_all(machines, update)
        clock[0] += 60
        for machine in machines.values():
            assert machine.flush_albums() == 0
        assert _others_are_silent(machines)

    @pytest.mark.parametrize("chat", [GROUP, OWNER])
    def test_owner_taps_work_in_the_group_and_on_old_cards(
        self, machines: dict[str, Machine], chat: int
    ) -> None:
        machines["apollo"].receive(_tap(chat=chat))
        machines["apollo"].callback.assert_called_once()

    @pytest.mark.parametrize(
        ("machine", "start"), [("athena", None), ("apollo", "@apollo")]
    )
    @pytest.mark.parametrize(
        "update",
        [
            _message("fix it", chat=OWNER),
            _message("/list", chat=OWNER),
            _message("looks good", chat=OWNER, reply_to="apollo"),
            _photo("look", chat=OWNER),
            _photo("look", chat=OWNER, media_group_id="album"),
        ],
    )
    def test_messages_in_the_old_private_chat_point_to_the_group(
        self,
        machines: dict[str, Machine],
        clock: list[float],
        update: Update,
        machine: str,
        start: str | None,
    ) -> None:
        receiver = machines[machine]
        receiver.await_answer()
        receiver.receive(update)
        clock[0] += 60
        assert receiver.flush_albums() == 0
        (reply,) = receiver.replies
        assert "shared group" in reply
        assert "\n" not in reply
        assert ("starting with" in reply) is (start is not None)
        assert start is None or f"<code>{start}</code>" in reply
        assert receiver.telegram.send_message.call_args.args[0] == str(OWNER)
        assert receiver.prompts == []
        receiver.command.assert_not_called()
        receiver.telegram.download_file.assert_not_called()

    def test_broken_group_rejects_everything(
        self, machines: dict[str, Machine], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apollo = machines["apollo"]
        monkeypatch.setitem(CONFIG, "group", {})
        result = apollo.receive(_message("@apollo fix it"), _tap())
        assert apollo.silent
        assert set(result.counts.values()) == {0}


class TestMedia:
    @pytest.mark.parametrize(
        ("caption", "machine", "in_prompt"),
        [
            (None, "athena", "describe what you see"),
            ("compare these", "athena", "compare these"),
            ("@apollo compare these", "apollo", "\n\ncompare these\n\n"),
            # A tag is enough for a photo.
            ("@apollo", "apollo", "describe what you see"),
        ],
    )
    @pytest.mark.parametrize("kind", ["photo", "document"])
    def test_one_machine_downloads_and_launches(
        self,
        machines: dict[str, Machine],
        kind: str,
        caption: str | None,
        machine: str,
        in_prompt: str,
    ) -> None:
        if kind == "photo":
            update = _photo(caption)
        else:
            document = {
                "file_id": "document-12345678",
                "file_unique_id": "d",
                "file_name": "x.png",
                "mime_type": "image/png",
            }
            fields = {} if caption is None else {"caption": caption}
            update = _message(document=document, **fields)
        _send_all(machines, update)
        (prompt,) = machines[machine].prompts
        assert in_prompt in prompt
        assert "@apollo" not in prompt
        machines[machine].telegram.download_file.assert_called_once()
        assert machines[machine].reacted == [500]
        assert _others_are_silent(machines, machine)

    @pytest.mark.parametrize("captioned", [0, 1, 2])
    @pytest.mark.parametrize(
        ("caption", "machine"),
        [("compare these", "athena"), ("@apollo compare these", "apollo")],
    )
    def test_album_goes_to_one_machine_whichever_photo_has_the_caption(
        self,
        machines: dict[str, Machine],
        clock: list[float],
        captioned: int,
        caption: str,
        machine: str,
    ) -> None:
        for index in range(3):
            update = _photo(
                caption if index == captioned else None,
                name=str(index),
                message_id=500 + index,
                media_group_id="album",
            )
            # Telegram can deliver the parts in separate polls.
            _send_all(machines, update)
            assert [m.flush_albums() for m in machines.values()] == [0, 0, 0]
        assert _others_are_silent(machines)

        clock[0] += 3
        launched = {name: m.flush_albums() for name, m in machines.items()}
        assert launched == {name: int(name == machine) for name in MACHINES}
        (prompt,) = machines[machine].prompts
        assert "\n\ncompare these\n\n" in prompt
        assert machines[machine].telegram.download_file.call_count == 3
        assert machines[machine].reacted == [500]
        assert _others_are_silent(machines, machine)
        assert not any((m.home / "albums.json").exists() for m in machines.values())

    @pytest.mark.parametrize("hidden", [False, True])
    def test_album_that_replies_to_a_bot(
        self, machines: dict[str, Machine], clock: list[float], hidden: bool
    ) -> None:
        for name, machine in machines.items():
            for index in range(2):
                machine.receive(
                    _photo(
                        "@mac look" if index else None,
                        name=str(index),
                        message_id=500 + index,
                        media_group_id="album",
                        reply_to="apollo",
                        hidden=hidden and name != "apollo",
                    )
                )
        clock[0] += 3
        assert [m.flush_albums() for m in machines.values()] == [0, 1, 0]
        assert "@mac look" in machines["apollo"].prompts[0]
        assert _others_are_silent(machines, "apollo")

    @pytest.mark.parametrize("album", [None, "album"])
    @pytest.mark.parametrize(
        ("caption", "expected"),
        [
            ("@apolo look", "No machine is called"),
            # A caption is not a command, so this would launch everywhere.
            ("@all /list", "go to every machine"),
        ],
    )
    def test_refused_caption_is_explained_once(
        self,
        machines: dict[str, Machine],
        clock: list[float],
        caption: str,
        expected: str,
        album: str | None,
    ) -> None:
        fields = {} if album is None else {"media_group_id": album}
        _send_all(machines, _photo(caption, **fields))
        clock[0] += 3
        assert [m.flush_albums() for m in machines.values()] == [0, 0, 0]
        (reply,) = machines["athena"].replies
        assert expected in reply
        assert machines["athena"].prompts == []
        assert _others_are_silent(machines, "athena")


class TestErrors:
    def test_only_the_acting_machine_reports_a_failure(
        self, machines: dict[str, Machine]
    ) -> None:
        for machine in machines.values():
            machine.launch.side_effect = RuntimeError("boom")
        _send_all(machines, _message("@apollo fix it"))
        (reply,) = machines["apollo"].replies
        assert "boom" in reply
        assert _others_are_silent(machines, "apollo")

    def test_failure_before_the_decision_is_not_reported_by_everyone(
        self, machines: dict[str, Machine]
    ) -> None:
        with patch.object(inbound, "_route_message", side_effect=RuntimeError("bug")):
            _send_all(machines, _message("@apollo fix it"))
        with patch.object(
            inbound, "_stage_media_group_image", side_effect=RuntimeError("bug")
        ):
            _send_all(machines, _photo("look", media_group_id="album"))
        assert _others_are_silent(machines)

    def test_unsupported_messages_are_skipped_silently(
        self, machines: dict[str, Machine]
    ) -> None:
        place = {"latitude": 1.0, "longitude": 1.0}
        _send_all(machines, _message(location=place))
        assert _others_are_silent(machines)

    def test_a_failed_answer_is_only_logged(self, machines: dict[str, Machine]) -> None:
        athena = machines["athena"]
        athena.telegram.send_message.side_effect = RuntimeError("down")
        athena.receive(_message("@apolo hi"))
        athena.telegram.send_message.assert_called_once()


class TestSeenReaction:
    @pytest.fixture
    def client(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
        client = MagicMock()
        monkeypatch.setattr(group_messages, "telegram_client", client)
        yield client

    @staticmethod
    def _join() -> None:
        for thread in threading.enumerate():
            if thread.name == "telegram-seen-reaction":
                thread.join(5)

    def test_reacts_with_eyes(self, client: MagicMock) -> None:
        group_messages._show_seen(str(GROUP), 500)
        self._join()
        client.set_message_reaction.assert_called_once_with(str(GROUP), 500, "👀")

    def test_slow_reaction_does_not_hold_up_the_message(
        self, client: MagicMock
    ) -> None:
        release = threading.Event()
        client.set_message_reaction.side_effect = lambda *_args: release.wait(5)
        # Returns while Telegram is still working on the reaction.
        group_messages._show_seen(str(GROUP), 500)
        assert not release.is_set()
        release.set()
        self._join()

    def test_failure_is_logged_once(
        self, client: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        client.set_message_reaction.side_effect = RuntimeError("no reactions here")
        with caplog.at_level(logging.WARNING):
            group_messages._show_seen(str(GROUP), 500)
            self._join()
        client.set_message_reaction.assert_called_once()
        assert "no reactions here" in caplog.text

    def test_no_thread_left_is_not_fatal(
        self, client: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            group_messages.threading,
            "Thread",
            MagicMock(side_effect=RuntimeError("can't start new thread")),
        )
        group_messages._show_seen(str(GROUP), 500)
        client.set_message_reaction.assert_not_called()

    def test_private_chat_never_reacts(self, machines: dict[str, Machine]) -> None:
        apollo = machines["apollo"]
        with (
            patch.dict(CONFIG, {}, clear=True),
            patch.object(inbound, "_configured_chat_id", return_value=str(OWNER)),
        ):
            apollo.receive(_message("@apollo fix it", chat=OWNER))
        # Without a group a tag means nothing.
        assert apollo.prompts == ["@apollo fix it"]
        assert apollo.reacted == []
        apollo.telegram.send_message.assert_not_called()
