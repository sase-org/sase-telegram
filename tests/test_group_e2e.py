"""The shared group from end to end: one chat, three machines, one owner.

Every message goes through the real dispatcher of all three machines, down to
the calls that leave them. Faked are Telegram, which is one stateful chat here,
Tailscale, the clock, and what starts or stops something: the launcher, the
kill, the updater and the runner of custom commands.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from telegram import InlineKeyboardMarkup, Update
from telegram.error import TimedOut

from group_machines import (
    BOTS,
    GROUP,
    MACHINES,
    OWNER,
    Machine,
    message_update,
    photo_update,
)
from inbound_namespace import INBOUND as inbound
from sase_telegram import machine_status, pending_actions
from sase_telegram.custom_commands import CommandResult, CustomCommand

NOON = 1_766_800_000
MINUTE = 60.0
HOUR = 60 * MINUTE
TASKS = CustomCommand("tasks", "List tasks", ("tasks",), "message", 60)


@dataclass
class Post:
    """One message that a bot sent to the group."""

    author: str
    text: str
    markup: Any = None
    reply_to: int | None = None

    @property
    def buttons(self) -> dict[str, str]:
        if not isinstance(self.markup, InlineKeyboardMarkup):
            return {}
        return {
            button.text: str(button.callback_data)
            for row in self.markup.inline_keyboard
            for button in row
        }


class Bot:
    """The part of ``telegram_client`` that the handlers of one machine use."""

    def __init__(self, name: str, chat: Chat) -> None:
        self._name = name
        self._chat = chat
        self.down = False

    def send_message(
        self,
        chat_id: str,
        text: str,
        reply_markup: Any = None,
        parse_mode: str | None = None,
        reply_to_message_id: int | None = None,
    ) -> SimpleNamespace:
        if self.down:
            raise TimedOut()
        assert chat_id == str(GROUP)
        number = self._chat.next_number()
        self._chat.posts[number] = Post(
            self._name, text, reply_markup, reply_to_message_id
        )
        return SimpleNamespace(message_id=number)

    def edit_message_text(
        self, chat_id: str, message_id: int, text: str, reply_markup: Any = None
    ) -> None:
        assert self._chat.posts[message_id].author == self._name
        self._chat.posts[message_id].text = text
        self._chat.posts[message_id].markup = reply_markup

    def edit_message_reply_markup(
        self, chat_id: str, message_id: int, reply_markup: Any = None
    ) -> None:
        assert self._chat.posts[message_id].author == self._name
        self._chat.posts[message_id].markup = reply_markup

    def answer_callback_query(self, _tap_id: str, text: str | None = None) -> None:
        self._chat.toasts.append(text)

    def set_message_reaction(self, chat_id: str, message_id: int, emoji: str) -> None:
        assert (chat_id, emoji) == (str(GROUP), "👀")
        self._chat.eyes.append((self._name, message_id))

    def download_file(self, file_id: str, destination: Path) -> Path:
        self._chat.downloads.append((self._name, file_id))
        destination.write_bytes(b"x")
        return destination


class LiveMachine(Machine):
    """A machine whose handlers all run, down to what leaves the machine."""

    def __init__(self, chat: Chat, *args: Any) -> None:
        super().__init__(*args)
        self.chat = chat
        self.bot = Bot(self.name, chat)
        self.awake = True
        self.waiting: list[Update] = []
        self.launched = MagicMock(side_effect=self._launch)
        self.killed = MagicMock(
            return_value=SimpleNamespace(success=False, message="no such agent")
        )
        self.updated = MagicMock(
            return_value=SimpleNamespace(status="already_running", message="")
        )
        self.ran = MagicMock(return_value=CommandResult("**done**", "", 0))

    def _launch(self, prompt: str, *, origin: str) -> list[SimpleNamespace]:
        assert origin == "typed"
        name = f"{self.name}{self.launched.call_count}"
        return [SimpleNamespace(pid=1, workspace_num=1, agent_name=name)]

    def _fakes(self) -> dict[str, Any]:
        return {
            "telegram_client": self.bot,
            "run_custom_command": self.ran,
            "start_chat_install_worker": self.updated,
            "load_custom_commands": lambda: {"tasks": TASKS},
            "_MEDIA_GROUPS_PATH": self.home / "albums.json",
            "_PROJECT_CONTEXT_PATH": self.home / "projects.json",
            "_GATE_KEYBOARD_CLEANUP_DIR": self.home / "cleanup",
            "IMAGES_DIR": self.home / "images",
            "time": SimpleNamespace(
                time=lambda: self._clock[0], monotonic=lambda: self._clock[0]
            ),
        }

    def run(self, action: Callable[[], Any]) -> Any:
        with (
            patch.object(
                pending_actions, "PENDING_ACTIONS_PATH", self.home / "actions.json"
            ),
            patch("sase.agent.launcher.launch_agents_from_cwd", self.launched),
            patch("sase.agent.running.kill_named_agent", self.killed),
            patch.object(machine_status.subprocess, "run", self.chat.tailscale),
        ):
            try:
                return super().run(action)
            finally:
                # The reaction has a thread of its own, which needs the fakes.
                for thread in threading.enumerate():
                    if thread.name == "telegram-seen-reaction":
                        thread.join(5)

    def receive(self, *updates: Update) -> Any:
        return self.run(
            lambda: inbound._dispatch_fetched_updates(
                list(updates), offset=None, custom_commands={"tasks": TASKS}
            )
        )

    @property
    def prompts(self) -> list[str]:
        return [call.args[0] for call in self.launched.call_args_list]


@dataclass
class Chat:
    """The group as Telegram keeps it."""

    clock: list[float]
    machines: dict[str, LiveMachine] = field(default_factory=dict)
    posts: dict[int, Post] = field(default_factory=dict)
    toasts: list[str | None] = field(default_factory=list)
    eyes: list[tuple[str, int]] = field(default_factory=list)
    downloads: list[tuple[str, str]] = field(default_factory=list)
    tailscale_error: Exception | None = None
    last_number: int = 0

    def next_number(self) -> int:
        self.last_number += 1
        return self.last_number

    # What the owner does.

    def say(self, text: str, *, reply_to: int | None = None) -> int:
        """Send a message to the group and return its number."""
        number = self.next_number()
        fields: dict[str, Any] = {}
        if reply_to is not None:
            post = self.posts[reply_to]
            fields = {
                "reply_to": post.author,
                "reply_id": reply_to,
                "reply_text": post.text,
            }
        self._deliver(
            message_update(text, message_id=number, date=int(self.clock[0]), **fields)
        )
        return number

    def show(self, caption: str | None, *, photos: int = 1) -> int:
        """Send one photo or an album; the caption is on the first photo."""
        numbers = [self.next_number() for _ in range(photos)]
        album = {"media_group_id": "album"} if photos > 1 else {}
        for index, number in enumerate(numbers):
            self._deliver(
                photo_update(
                    caption if index == 0 else None,
                    name=str(index),
                    message_id=number,
                    date=int(self.clock[0]),
                    **album,
                )
            )
        return numbers[0]

    def tap(self, number: int, button: str) -> None:
        """Tap a button; only the bot that sent it hears of that."""
        post = self.posts[number]
        self._tap(number, post.buttons[button])

    def _tap(self, number: int, data: str) -> None:
        author = self.posts[number].author
        bot_id, username = BOTS[author]
        update = Update.de_json(
            {
                "update_id": 9000 + self.next_number(),
                "callback_query": {
                    "id": "tap",
                    "from": {"id": OWNER, "is_bot": False, "first_name": "X"},
                    "chat_instance": "1",
                    "data": data,
                    "message": {
                        "message_id": number,
                        "date": NOON,
                        "chat": {"id": GROUP, "type": "supergroup"},
                        "from": {
                            "id": bot_id,
                            "is_bot": True,
                            "first_name": author,
                            "username": username,
                        },
                    },
                },
            },
            None,
        )
        assert update is not None
        self.machines[author].waiting.append(update)
        self.settle()

    def _deliver(self, update: Update) -> None:
        for machine in self.machines.values():
            machine.waiting.append(update)
        self.settle()

    # What the machines do.

    def settle(self) -> None:
        """Let every machine that is awake handle what waits for it."""
        for machine in self.machines.values():
            if machine.awake:
                waiting, machine.waiting = machine.waiting, []
                if waiting:
                    machine.receive(*waiting)

    def close_albums(self) -> None:
        """Let the quiet time of an album pass."""
        self.clock[0] += 3
        for machine in self.machines.values():
            if machine.awake:
                machine.flush_albums()

    def sleep(self, name: str) -> None:
        self.machines[name].awake = False

    def wake(self, name: str, *, after: float) -> None:
        self.clock[0] += after
        self.machines[name].awake = True
        self.settle()

    def tailscale(
        self, command: tuple[str, ...], **options: Any
    ) -> subprocess.CompletedProcess[bytes]:
        assert command == ("tailscale", "status", "--json")
        assert options["timeout"] == 3
        if self.tailscale_error is not None:
            raise self.tailscale_error
        peers = {
            name: {"DNSName": f"{name}.tail0.ts.net.", "Online": machine.awake}
            for name, machine in self.machines.items()
        }
        status = {
            "BackendState": "Running",
            "Self": {"Online": True},
            "Peer": peers,
        }
        return subprocess.CompletedProcess(command, 0, json.dumps(status).encode())

    # What came of it.

    @property
    def launches(self) -> dict[str, list[str]]:
        return {n: m.prompts for n, m in self.machines.items() if m.prompts}

    @property
    def replies(self) -> Counter[str]:
        """How many messages each machine sent."""
        return Counter(post.author for post in self.posts.values())

    @property
    def last_post(self) -> tuple[int, Post]:
        return max(self.posts.items())


@pytest.fixture
def chat(
    _no_telegram_group: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: list[float],
) -> Chat:
    clock[0] = float(NOON)
    chat = Chat(clock)
    for name in MACHINES:
        chat.machines[name] = LiveMachine(
            chat, name, tmp_path / name, monkeypatch, clock
        )
    return chat


class TestWhoActs:
    @pytest.mark.parametrize(
        ("text", "launches", "replies", "eyes"),
        [
            ("fix it", {"athena": ["fix it"]}, ["athena"], ["athena"]),
            ("@apollo fix it", {"apollo": ["fix it"]}, ["apollo"], ["apollo"]),
            ("@sase_mac_bot fix it", {"mac": ["fix it"]}, ["mac"], ["mac"]),
            ("/list", {}, ["athena"], ["athena"]),
            ("@mac /list", {}, ["mac"], ["mac"]),
            ("/list@sase_apollo_bot", {}, ["apollo"], ["apollo"]),
            ("@all /list", {}, MACHINES, MACHINES),
            ("@all fix it", {}, ["athena"], []),
            ("@apolo fix it", {}, ["athena"], []),
            ("@mac", {}, ["mac"], []),
            ("/tasks", {}, ["athena"], ["athena"]),
        ],
    )
    def test_one_message(
        self,
        chat: Chat,
        text: str,
        launches: dict[str, list[str]],
        replies: list[str],
        eyes: list[str],
    ) -> None:
        number = chat.say(text)
        assert chat.launches == launches
        assert chat.replies == Counter(replies)
        assert chat.eyes == [(name, number) for name in eyes]
        assert chat.downloads == []

    @pytest.mark.parametrize("photos", [1, 3])
    @pytest.mark.parametrize(
        ("caption", "machine"), [("look", "athena"), ("@apollo look", "apollo")]
    )
    def test_photos(self, chat: Chat, photos: int, caption: str, machine: str) -> None:
        number = chat.show(caption, photos=photos)
        chat.close_albums()
        assert list(chat.launches) == [machine]
        (prompt,) = chat.launches[machine]
        assert "\n\nlook\n\n" in prompt
        assert chat.replies == Counter([machine])
        assert chat.eyes == [(machine, number)]
        assert [name for name, _file in chat.downloads] == [machine] * photos

    def test_a_launch_message_is_answered_by_its_own_machine(self, chat: Chat) -> None:
        chat.say("@apollo fix it")
        number, post = chat.last_post
        assert "Launched" in post.text
        chat.say("@athena go on", reply_to=number)
        assert chat.launches == {"apollo": ["fix it", "@athena go on"]}

        chat.tap(number, "🗡️ Kill")
        chat.machines["apollo"].killed.assert_called_once_with("apollo1")
        chat.machines["athena"].killed.assert_not_called()


class TestLate:
    """The Mac slept while the owner wrote to it."""

    @pytest.fixture(autouse=True)
    def _asleep(self, chat: Chat) -> None:
        chat.sleep("mac")

    @staticmethod
    def _question(chat: Chat) -> int:
        """Return the number of the Mac's only message, which asks."""
        ((number, post),) = [p for p in chat.posts.items() if p[1].author == "mac"]
        assert list(post.buttons) == ["Launch now", "Discard"]
        return number

    def test_asks_and_launches_once(self, chat: Chat) -> None:
        sent = chat.say("@mac fix it")
        chat.wake("mac", after=2 * HOUR + 5 * MINUTE)
        question = self._question(chat)
        assert chat.posts[question].reply_to == sent
        assert "2h 05m old" in chat.posts[question].text
        assert chat.launches == {}
        assert chat.eyes == []

        data = chat.posts[question].buttons["Launch now"]
        chat.tap(question, "Launch now")
        assert chat.launches == {"mac": ["fix it"]}
        assert chat.eyes == [("mac", sent)]
        assert chat.posts[question].text == "▶️ Launching now."
        assert chat.posts[question].buttons == {}
        assert "Launched" in chat.last_post[1].text

        # A phone that is slow to redraw can still send the other tap.
        posts = len(chat.posts)
        for late_tap in (data, data.replace("launch", "discard")):
            chat._tap(question, late_tap)
        assert chat.launches == {"mac": ["fix it"]}
        assert chat.posts[question].text == "▶️ Launching now."
        assert len(chat.posts) == posts
        assert chat.toasts == ["Launching", *["Already handled or expired"] * 2]

    def test_discard_runs_nothing(self, chat: Chat) -> None:
        chat.say("@mac fix it")
        chat.wake("mac", after=HOUR)
        question = self._question(chat)
        data = chat.posts[question].buttons["Launch now"]
        chat.tap(question, "Discard")
        assert "Nothing ran" in chat.posts[question].text
        chat._tap(question, data)
        assert chat.launches == {}
        assert chat.eyes == []

    @pytest.mark.parametrize("minutes", [0, 14, 15])
    def test_a_short_delay_is_not_late(self, chat: Chat, minutes: int) -> None:
        sent = chat.say("@mac fix it")
        chat.wake("mac", after=minutes * MINUTE)
        assert chat.launches == {"mac": ["fix it"]}
        assert chat.eyes == [("mac", sent)]

    @pytest.mark.parametrize(
        ("command", "effect", "arguments"),
        [
            ("/kill reviewer", "killed", ("reviewer",)),
            ("/update", "updated", ()),
            ("/tasks today", "ran", (TASKS, "today")),
            ("/tasks@sase_mac_bot today", "ran", (TASKS, "today")),
        ],
    )
    def test_commands_that_change_something_ask(
        self, chat: Chat, command: str, effect: str, arguments: tuple[Any, ...]
    ) -> None:
        chat.say(f"@mac {command}")
        chat.wake("mac", after=HOUR)
        run = getattr(chat.machines["mac"], effect)
        run.assert_not_called()
        chat.tap(self._question(chat), "Launch now")
        run.assert_called_once_with(*arguments)
        assert chat.launches == {}

    @pytest.mark.parametrize("command", ["/list", "/update@sase_apollo_bot", "/start"])
    def test_other_commands_do_not_ask(self, chat: Chat, command: str) -> None:
        chat.say(f"@mac {command}")
        chat.wake("mac", after=HOUR)
        assert not any("Launch now" in post.buttons for post in chat.posts.values())
        chat.machines["mac"].updated.assert_not_called()

    def test_an_answer_to_a_prompt_is_never_late(self, chat: Chat) -> None:
        mac = chat.machines["mac"]
        card = mac.bot.send_message(str(GROUP), "A card").message_id
        mac.await_answer(card)
        mac.run(lambda: pending_actions.add("abcd1234", {"action": "CustomGate"}))
        chat.say("@athena is wrong", reply_to=card)
        with patch.object(inbound, "_resolve_response") as resolve:
            chat.wake("mac", after=20 * HOUR)
        assert resolve.call_args.args[0].feedback == "@athena is wrong"
        assert chat.launches == {}

    @pytest.mark.parametrize("photos", [1, 3])
    def test_photos_are_downloaded_only_when_they_launch(
        self, chat: Chat, photos: int
    ) -> None:
        sent = chat.show("@mac look", photos=photos)
        # Athena decides about an album once it is complete.
        chat.close_albums()
        chat.wake("mac", after=HOUR)
        chat.close_albums()
        question = self._question(chat)
        assert chat.posts[question].reply_to == sent
        assert chat.downloads == []
        assert not (chat.machines["mac"].home / "albums.json").exists()

        chat.tap(question, "Launch now")
        assert len(chat.downloads) == photos
        (prompt,) = chat.launches["mac"]
        assert "\n\nlook\n\n" in prompt
        assert prompt.count(str(chat.machines["mac"].home / "images")) == photos

    def test_a_message_delivered_twice_runs_once(self, chat: Chat) -> None:
        chat.say("@mac fix it")
        # The receiver was killed after it asked, before it saved its position.
        chat.machines["mac"].waiting *= 2
        chat.wake("mac", after=HOUR)
        questions = [n for n, post in chat.posts.items() if post.author == "mac"]
        assert len(questions) == 2
        for question in questions:
            chat.tap(question, "Launch now")
        assert chat.launches == {"mac": ["fix it"]}
        assert not any(chat.posts[question].buttons for question in questions)

    def test_each_late_message_has_its_own_question(self, chat: Chat) -> None:
        chat.say("@mac one")
        chat.say("@mac two")
        chat.wake("mac", after=HOUR)
        first, second = [n for n, p in chat.posts.items() if p.author == "mac"]
        chat.tap(first, "Launch now")
        chat.tap(second, "Discard")
        assert chat.launches == {"mac": ["one"]}

    def test_a_failed_run_is_reported(self, chat: Chat) -> None:
        chat.say("@mac /tasks")
        chat.wake("mac", after=HOUR)
        chat.machines["mac"].ran.side_effect = RuntimeError("boom")
        chat.tap(self._question(chat), "Launch now")
        assert "boom" in chat.last_post[1].text
        assert "resend" in chat.last_post[1].text

    def test_an_unsent_question_launches_nothing(self, chat: Chat) -> None:
        chat.say("@mac fix it")
        chat.machines["mac"].bot.down = True
        chat.wake("mac", after=HOUR)
        assert chat.launches == {}
        assert chat.replies["mac"] == 0

    def test_nothing_to_ask_when_launches_are_off(
        self, chat: Chat, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SASE_TELEGRAM_LAUNCH_AGENTS_DISABLED", "1")
        chat.say("@mac fix it")
        chat.show("@mac look")
        chat.wake("mac", after=HOUR)
        assert chat.replies["mac"] == 0
        assert chat.launches == {}


class TestAsleep:
    def _notices(self, chat: Chat) -> list[tuple[str, int | None]]:
        return [
            (post.author, post.reply_to)
            for post in chat.posts.values()
            if post.text
            == "Mac is asleep. It will get this when it wakes, unless that takes "
            "more than 24 hours."
        ]

    @pytest.mark.parametrize("text", ["@mac fix it", "@mac", "/list@sase_mac_bot"])
    def test_athena_speaks_for_a_sleeping_machine(self, chat: Chat, text: str) -> None:
        chat.sleep("mac")
        sent = chat.say(text)
        assert self._notices(chat) == [("athena", sent)]
        assert chat.replies == Counter(["athena"])
        assert chat.launches == {}
        assert chat.eyes == []

    @pytest.mark.parametrize("photos", [1, 3])
    def test_photos_get_one_notice(self, chat: Chat, photos: int) -> None:
        chat.sleep("mac")
        sent = chat.show("@mac look", photos=photos)
        chat.close_albums()
        assert self._notices(chat) == [("athena", sent)]
        assert chat.replies == Counter(["athena"])
        assert chat.downloads == []

    def test_only_a_tag_for_that_machine_counts(self, chat: Chat) -> None:
        card = chat.machines["mac"].bot.send_message(str(GROUP), "A card").message_id
        chat.sleep("mac")
        chat.say("@apollo fix it")
        chat.say("fix it")
        chat.say("go on", reply_to=card)
        chat.say("@all /list")
        assert self._notices(chat) == []

    def test_a_machine_that_is_awake_answers_for_itself(self, chat: Chat) -> None:
        chat.say("@mac fix it")
        assert self._notices(chat) == []
        assert chat.launches == {"mac": ["fix it"]}

    @pytest.mark.parametrize(
        "error",
        [
            FileNotFoundError("tailscale"),
            subprocess.TimeoutExpired("tailscale", 3),
            subprocess.CalledProcessError(1, "tailscale"),
        ],
    )
    def test_a_failed_check_says_nothing(self, chat: Chat, error: Exception) -> None:
        chat.sleep("mac")
        chat.tailscale_error = error
        chat.say("@mac fix it")
        assert chat.posts == {}
        assert chat.launches == {}
