"""Inbound updates in the shared group, dispatched as each of its machines."""

from __future__ import annotations

from collections.abc import Iterator
import json
import logging
import threading
from unittest.mock import MagicMock, call, patch

import pytest
from telegram import Update

from group_machines import (
    CONFIG,
    GROUP,
    MACHINES,
    OWNER,
    STRANGER,
    Machine,
    message_update,
    others_are_silent,
    photo_update,
    send_all,
    tap_update,
)
from inbound_namespace import INBOUND as inbound
from sase_telegram.formatting import REPLY_REQUEST
from sase_telegram.inbound_handlers import group_messages


class TestText:
    @pytest.mark.parametrize(
        ("update", "machine", "prompt"),
        [
            (message_update("fix it"), "athena", "fix it"),
            (message_update("@apollo +sase fix it"), "apollo", "+sase fix it"),
            (message_update("@sase_mac_bot, fix it"), "mac", "fix it"),
            # A reply to a card that asks nothing starts work on its machine.
            (message_update("fix it", reply_to="mac"), "mac", "fix it"),
            (message_update("@apollo fix it", reply_to="apollo"), "apollo", "fix it"),
            (message_update("@mac fix it", reply_to="apollo"), "apollo", "@mac fix it"),
            # Replying to yourself is an ordinary message.
            (message_update("@apollo fix it", reply_to="owner"), "apollo", "fix it"),
        ],
    )
    def test_exactly_one_machine_launches(
        self,
        machines: dict[str, Machine],
        update: Update,
        machine: str,
        prompt: str,
    ) -> None:
        send_all(machines, update)
        assert machines[machine].prompts == [prompt]
        assert machines[machine].reacted == [500]
        assert others_are_silent(machines, machine)

    def test_hidden_original_is_left_to_the_bot_that_wrote_it(
        self, machines: dict[str, Machine]
    ) -> None:
        for name, machine in machines.items():
            hidden = name != "apollo"
            machine.receive(message_update("go on", reply_to="apollo", hidden=hidden))
        assert machines["apollo"].prompts == ["go on"]
        assert others_are_silent(machines, "apollo")

    def test_tag_is_removed_after_code_markers_are_rebuilt(
        self, machines: dict[str, Machine]
    ) -> None:
        # The offset of "foo()" counts the tag.
        code = {"type": "code", "offset": 12, "length": 5}
        send_all(machines, message_update("@apollo fix foo() now", entities=[code]))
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
        send_all(machines, message_update(text))
        for name in acting:
            machines[name].command.assert_called_once_with("all")
            assert machines[name].reacted == [500]
            assert machines[name].prompts == []
        assert others_are_silent(machines, *acting)

    @pytest.mark.parametrize(
        ("update", "acting"),
        [
            (message_update("/capacity"), ["athena"]),
            (message_update("@apollo /capacity"), ["apollo"]),
            (message_update("/capacity", reply_to="mac"), ["mac"]),
            (message_update("@all /capacity"), list(MACHINES)),
            (message_update("@all /capacity", sender=STRANGER), []),
        ],
    )
    def test_capacity_even_when_late(
        self, machines, update, acting, clock, capacity_scan
    ) -> None:
        clock[0] = update.message.date.timestamp() + 3600
        send_all(machines, update)
        assert capacity_scan.call_args_list == [call(force_rescan=True)] * len(acting)
        for name in acting:
            (card,) = machines[name].replies
            assert card.startswith(f"🔋 <b>Capacity</b> · {name}\n")
            assert "0 of 8 units in use" in card
            assert machines[name].prompts == []
        assert others_are_silent(machines, *acting)

    def test_only_default_bot_explains_unsupported_all_command(self, machines) -> None:
        send_all(machines, message_update("@all /kill work"))
        assert machines["athena"].replies == [
            "Nothing ran. Only <code>@all /capacity</code>, <code>@all /list</code> "
            "and <code>@all /usage</code> go to every machine."
        ]
        assert others_are_silent(machines, "athena")

    @pytest.mark.parametrize(
        "update",
        [
            message_update("/list@sase_athena2_bot", reply_to="apollo"),
            message_update("@apollo /list@sase_athena2_bot"),
            message_update("/list@some_other_bot", reply_to="apollo"),
        ],
    )
    def test_command_for_another_bot_never_runs_here(
        self, machines: dict[str, Machine], update: Update
    ) -> None:
        send_all(machines, update)
        machines["apollo"].command.assert_not_called()
        (reply,) = machines["apollo"].replies
        assert "names another bot" in reply
        assert "<code>/list</code>" in reply
        assert others_are_silent(machines, "apollo")

    def test_own_bot_name_on_a_reply_is_honoured(
        self, machines: dict[str, Machine]
    ) -> None:
        send_all(machines, message_update("/list@SASE_apollo_bot", reply_to="apollo"))
        machines["apollo"].command.assert_called_once_with("")
        assert others_are_silent(machines, "apollo")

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
        send_all(machines, message_update(text))
        (reply,) = machines[machine].replies
        assert "othing ran" in reply
        assert "\n" not in reply
        assert all(f"<code>{part}</code>" in reply for part in expected)
        assert machines[machine].prompts == []
        # 👀 means that work starts.
        assert machines[machine].reacted == []
        assert others_are_silent(machines, machine)


class TestPrompts:
    @pytest.mark.parametrize("text", ["@athena is wrong", "@apollo redo", "@apolo"])
    def test_feedback_that_starts_with_a_tag_stays_whole(
        self, machines: dict[str, Machine], text: str
    ) -> None:
        apollo = machines["apollo"]
        apollo.await_answer()
        with patch.object(inbound, "_resolve_response") as resolve:
            send_all(machines, message_update(text, reply_to="apollo"))
        resolve.assert_called_once()
        assert resolve.call_args.args[0].feedback == text
        assert apollo.prompts == []
        assert apollo.reacted == [500]
        assert others_are_silent(machines, "apollo")

    @pytest.mark.parametrize("text", ["looks good", "@apollo looks good", "@apollo"])
    def test_reply_to_a_finished_reply_box_launches_nothing(
        self, machines: dict[str, Machine], text: str
    ) -> None:
        box = f"✍️ {REPLY_REQUEST} with your feedback."
        send_all(machines, message_update(text, reply_to="apollo", reply_text=box))
        assert machines["apollo"].replies == ["This action has already been handled"]
        assert machines["apollo"].prompts == []
        assert others_are_silent(machines, "apollo")

    @pytest.mark.parametrize("prompts", [1, 2])
    def test_unreplied_text_never_answers_a_prompt(
        self, machines: dict[str, Machine], prompts: int
    ) -> None:
        for machine in machines.values():
            for number in range(prompts):
                machine.await_answer(40 + number)
        with patch.object(inbound, "_resolve_response") as resolve:
            send_all(machines, message_update("looks good"))
            send_all(machines, message_update("@apollo looks good"))
        resolve.assert_not_called()
        assert machines["athena"].prompts == ["looks good"]
        assert machines["apollo"].prompts == ["looks good"]
        assert others_are_silent(machines, "athena", "apollo")
        # The prompts still wait for their replies.
        for machine in machines.values():
            waiting = json.loads((machine.home / "awaiting.json").read_text())
            assert len(waiting) == prompts


class TestWhoMayTalk:
    @pytest.mark.parametrize(
        "update",
        [
            message_update("@apollo fix it", sender=STRANGER),
            message_update("fix it", sender=STRANGER),
            message_update("looks good", sender=STRANGER, reply_to="apollo"),
            message_update("fix it", chat=-1009999999999),
            message_update("fix it", chat=STRANGER, sender=STRANGER),
            photo_update("@apollo look", sender=STRANGER),
            photo_update("look", sender=STRANGER, media_group_id="album"),
            tap_update(sender=STRANGER),
            tap_update(chat=-1009999999999),
            tap_update(chat=STRANGER, sender=STRANGER),
        ],
    )
    def test_strangers_and_other_chats_are_ignored(
        self, machines: dict[str, Machine], update: Update, clock: list[float]
    ) -> None:
        send_all(machines, update)
        clock[0] += 60
        for machine in machines.values():
            assert machine.flush_albums() == 0
        assert others_are_silent(machines)

    @pytest.mark.parametrize("chat", [GROUP, OWNER])
    def test_owner_taps_work_in_the_group_and_on_old_cards(
        self, machines: dict[str, Machine], chat: int
    ) -> None:
        machines["apollo"].receive(tap_update(chat=chat))
        machines["apollo"].callback.assert_called_once()

    @pytest.mark.parametrize(
        ("machine", "start"), [("athena", None), ("apollo", "@apollo")]
    )
    @pytest.mark.parametrize(
        "update",
        [
            message_update("fix it", chat=OWNER),
            message_update("/list", chat=OWNER),
            message_update("looks good", chat=OWNER, reply_to="apollo"),
            photo_update("look", chat=OWNER),
            photo_update("look", chat=OWNER, media_group_id="album"),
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
        result = apollo.receive(message_update("@apollo fix it"), tap_update())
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
            update = photo_update(caption)
        else:
            document = {
                "file_id": "document-12345678",
                "file_unique_id": "d",
                "file_name": "x.png",
                "mime_type": "image/png",
            }
            fields = {} if caption is None else {"caption": caption}
            update = message_update(document=document, **fields)
        send_all(machines, update)
        (prompt,) = machines[machine].prompts
        assert in_prompt in prompt
        assert "@apollo" not in prompt
        machines[machine].telegram.download_file.assert_called_once()
        assert machines[machine].reacted == [500]
        assert others_are_silent(machines, machine)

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
            update = photo_update(
                caption if index == captioned else None,
                name=str(index),
                message_id=500 + index,
                media_group_id="album",
            )
            # Telegram can deliver the parts in separate polls.
            send_all(machines, update)
            assert [m.flush_albums() for m in machines.values()] == [0, 0, 0]
        assert others_are_silent(machines)

        clock[0] += 3
        launched = {name: m.flush_albums() for name, m in machines.items()}
        assert launched == {name: int(name == machine) for name in MACHINES}
        (prompt,) = machines[machine].prompts
        assert "\n\ncompare these\n\n" in prompt
        assert machines[machine].telegram.download_file.call_count == 3
        assert machines[machine].reacted == [500]
        assert others_are_silent(machines, machine)
        assert not any((m.home / "albums.json").exists() for m in machines.values())

    @pytest.mark.parametrize("hidden", [False, True])
    def test_album_that_replies_to_a_bot(
        self, machines: dict[str, Machine], clock: list[float], hidden: bool
    ) -> None:
        for name, machine in machines.items():
            for index in range(2):
                machine.receive(
                    photo_update(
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
        assert others_are_silent(machines, "apollo")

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
        send_all(machines, photo_update(caption, **fields))
        clock[0] += 3
        assert [m.flush_albums() for m in machines.values()] == [0, 0, 0]
        (reply,) = machines["athena"].replies
        assert expected in reply
        assert machines["athena"].prompts == []
        assert others_are_silent(machines, "athena")


class TestErrors:
    def test_only_the_acting_machine_reports_a_failure(
        self, machines: dict[str, Machine]
    ) -> None:
        for machine in machines.values():
            machine.launch.side_effect = RuntimeError("boom")
        send_all(machines, message_update("@apollo fix it"))
        (reply,) = machines["apollo"].replies
        assert "boom" in reply
        assert others_are_silent(machines, "apollo")

    def test_failure_before_the_decision_is_not_reported_by_everyone(
        self, machines: dict[str, Machine]
    ) -> None:
        with patch.object(inbound, "_route_message", side_effect=RuntimeError("bug")):
            send_all(machines, message_update("@apollo fix it"))
        with patch.object(
            inbound, "_stage_media_group_image", side_effect=RuntimeError("bug")
        ):
            send_all(machines, photo_update("look", media_group_id="album"))
        assert others_are_silent(machines)

    def test_unsupported_messages_are_skipped_silently(
        self, machines: dict[str, Machine]
    ) -> None:
        place = {"latitude": 1.0, "longitude": 1.0}
        send_all(machines, message_update(location=place))
        assert others_are_silent(machines)

    def test_a_failed_answer_is_only_logged(self, machines: dict[str, Machine]) -> None:
        athena = machines["athena"]
        athena.telegram.send_message.side_effect = RuntimeError("down")
        athena.receive(message_update("@apolo hi"))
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
            apollo.receive(message_update("@apollo fix it", chat=OWNER))
        # Without a group a tag means nothing.
        assert apollo.prompts == ["@apollo fix it"]
        assert apollo.reacted == []
        apollo.telegram.send_message.assert_not_called()
