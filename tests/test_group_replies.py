"""Tests for typed answers and copied prompts in the shared group."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from telegram import ForceReply, InlineKeyboardMarkup

from sase.notification_gates.service import create_gate
from sase_telegram import inbound, pending_actions
from sase_telegram.formatting import _copy_button_rows, build_fork_copy_text
from sase_telegram.group import (
    MessageFacts,
    Verdict,
    copied_prompt_tag,
    load_group,
    route,
)
from sase_telegram.inbound_handlers.agent_actions import (
    _handle_fork_command,
    _handle_retry_from_callback,
    _send_kill_result,
)
from sase_telegram.inbound_handlers.agent_launch import _build_agent_action_keyboard
from sase_telegram.inbound_handlers.agent_show import _show_button
from sase_telegram.inbound_handlers.callbacks import _handle_callback
from sase_telegram.inbound_handlers.keyboard_cleanup import _dismiss_resolved_button
from sase_telegram.inbound_handlers.macro_commands import _handle_changes_command
from sase_telegram.inbound_handlers.text_messages import _handle_text_message
from sase_telegram.show_format import ShowButtonSpec

JoinGroup = Callable[[str], None]

GROUP_CHAT = "-1001234567890"
PRIVATE_CHAT = "111222333"
CARD = 42
PREFIX = "abcd1234"


class FakeTelegram:
    """Records what the bot sends and edits."""

    def __init__(self) -> None:
        self.sent: list[SimpleNamespace] = []
        self.toasts: list[str | None] = []
        self.markup_edits: list[tuple[str, int]] = []
        self.text_edits: list[tuple[str, int]] = []
        self.fail_sends = False

    def send_message(self, chat_id: str, text: str, **kwargs: Any) -> SimpleNamespace:
        if self.fail_sends:
            raise RuntimeError("Telegram is down")
        message = SimpleNamespace(
            message_id=200 + len(self.sent),
            chat_id=chat_id,
            text=text,
            reply_markup=kwargs.get("reply_markup"),
            reply_to=kwargs.get("reply_to_message_id"),
        )
        self.sent.append(message)
        return message

    def answer_callback_query(self, _callback_id: str, text: str | None = None) -> None:
        self.toasts.append(text)

    def edit_message_reply_markup(
        self, chat_id: str, message_id: int, **_kwargs: Any
    ) -> None:
        self.markup_edits.append((chat_id, message_id))

    def edit_message_text(
        self, chat_id: str, message_id: int, _text: str, **_kwargs: Any
    ) -> None:
        self.text_edits.append((chat_id, message_id))


@pytest.fixture
def telegram(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeTelegram:
    fake = FakeTelegram()
    monkeypatch.setattr("inbound_namespace.INBOUND.telegram_client", fake)
    monkeypatch.setattr(inbound, "AWAITING_FEEDBACK_PATH", tmp_path / "awaiting.json")
    monkeypatch.setattr(pending_actions, "PENDING_ACTIONS_PATH", tmp_path / "core.json")
    monkeypatch.setattr(
        "inbound_namespace.INBOUND._GATE_KEYBOARD_CLEANUP_DIR", tmp_path / "cleanup"
    )
    monkeypatch.setenv("SASE_TELEGRAM_BOT_CHAT_ID", PRIVATE_CHAT)
    return fake


@pytest.fixture
def launch() -> Iterator[MagicMock]:
    with patch("inbound_namespace.INBOUND._launch_agent") as launch_agent:
        yield launch_agent


@pytest.fixture
def answers() -> Iterator[list[Any]]:
    """Collect submitted answers instead of running them."""
    submitted: list[Any] = []
    with patch(
        "inbound_namespace.INBOUND._resolve_response",
        side_effect=lambda response, _action: submitted.append(response),
    ):
        yield submitted


def _tap(choice: str, *, kind: str = "gate", message_id: int = CARD, chat: str) -> None:
    query = SimpleNamespace(
        id="tap",
        data=f"{kind}:{PREFIX}:{choice}",
        message=SimpleNamespace(message_id=message_id, chat_id=chat),
    )
    _handle_callback(query, pending_actions.list_all())


def _reply(text: str, to: SimpleNamespace | int) -> None:
    """Send *text* in the group as a reply to one of the bot's messages."""
    message_id = to if isinstance(to, int) else to.message_id
    original_text = "🛡️ A card" if isinstance(to, int) else to.text
    _handle_text_message(
        SimpleNamespace(
            text=text,
            entities=[],
            message_id=900,
            chat_id=GROUP_CHAT,
            reply_to_message=SimpleNamespace(
                message_id=message_id,
                text=original_text,
                from_user=SimpleNamespace(is_bot=True),
            ),
        ),
        {},
    )


def _card(action: str, action_data: dict[str, Any], *, chat: str) -> None:
    pending_actions.add(
        PREFIX,
        {
            "notification_id": f"{PREFIX}-0000",
            "action": action,
            "action_data": action_data,
            "message_id": CARD,
            "chat_id": chat,
        },
    )


def _gate_card(
    *, chat: str = GROUP_CHAT, inputs: tuple[dict[str, object], ...] = ()
) -> None:
    """Put the card of a gate that asks for *inputs*, then for feedback, in *chat*."""
    result = create_gate(
        {
            "schema_version": 3,
            "request_id": "group-replies",
            "kind": "custom",
            "producer": {"agent": "telegram-test"},
            "payload": {},
            "presentation": {
                "title": "Restart?",
                "icon": "🛡️",
                "sender": "test",
                "notes": ["Restart?"],
            },
            "query": "proceed",
            "primary_branch": ["proceed"],
            "options": [
                {
                    "id": "proceed",
                    "label": "Proceed",
                    "icon": "✅",
                    "feedback": "required",
                    "command": {"argv": ["commands/proceed"]},
                    "inputs": list(inputs),
                    "result_schema": {"type": "object"},
                }
            ],
            "resources": [
                {
                    "path": "commands/proceed",
                    "role": "command",
                    "content": "#!/bin/sh\necho '{}'\n",
                }
            ],
            "auto": False,
        }
    )
    _card(
        "CustomGate",
        {
            "bundle_path": str(result.bundle_path),
            "request_id": "group-replies",
            "request_kind": "custom",
        },
        chat=chat,
    )


def _question_card(tmp_path: Path, *, chat: str = GROUP_CHAT) -> Path:
    request = {
        "session_id": "s1",
        "questions": [
            {"question": "Any notes?", "options": []},
            {"question": "Proceed?", "options": [{"label": "Yes"}]},
        ],
    }
    (tmp_path / "question_request.json").write_text(json.dumps(request))
    _card("UserQuestion", {"response_dir": str(tmp_path)}, chat=chat)
    return tmp_path / "question_progress.json"


_NOTE = {"id": "note", "label": "Note", "type": "line", "required": True}
_COLOR = {
    "id": "color",
    "label": "Color",
    "type": "enum",
    "required": True,
    "choices": ["red", "green"],
}


class TestReplyBox:
    @pytest.fixture(autouse=True)
    def _on_apollo(self, join_group: JoinGroup) -> None:
        join_group("apollo")

    def test_feedback_opens_a_reply_box_under_the_card(
        self, telegram: FakeTelegram
    ) -> None:
        _gate_card()

        _tap("c0", chat=GROUP_CHAT)

        [box] = telegram.sent
        assert (box.chat_id, box.reply_to) == (GROUP_CHAT, CARD)
        assert isinstance(box.reply_markup, ForceReply)
        # Without a mention, a selective box would open for nobody.
        assert not box.reply_markup.selective
        assert telegram.toasts == ["Reply with your feedback"]
        assert telegram.markup_edits == [(GROUP_CHAT, CARD)]

    @pytest.mark.parametrize("answer_to", ["box", "card"])
    def test_a_reply_to_either_message_answers_and_settles_both(
        self,
        answer_to: str,
        telegram: FakeTelegram,
        answers: list[Any],
        launch: MagicMock,
    ) -> None:
        _gate_card()
        _tap("c0", chat=GROUP_CHAT)
        [box] = telegram.sent

        _reply("After midnight", CARD if answer_to == "card" else box)

        assert [a.feedback for a in answers] == ["After midnight"]
        assert inbound.load_all_awaiting_feedback() == {}

        # The box can still be open on another device.
        _reply("Too late", box)

        assert len(answers) == 1
        launch.assert_not_called()
        assert telegram.sent[-1].text == "This action has already been handled"

    def test_an_answer_given_elsewhere_settles_both(
        self, telegram: FakeTelegram, launch: MagicMock
    ) -> None:
        _gate_card()
        _tap("c0", chat=GROUP_CHAT)
        inbound.save_awaiting_feedback("77", "other000", {"action_type": "gate"})

        _dismiss_resolved_button(PREFIX, CARD, GROUP_CHAT)

        assert list(inbound.load_all_awaiting_feedback()) == ["77"]
        _reply("Too late", telegram.sent[0])
        launch.assert_not_called()

    def test_a_failed_box_leaves_the_buttons_and_the_card(
        self, telegram: FakeTelegram, answers: list[Any]
    ) -> None:
        _gate_card()
        telegram.fail_sends = True

        _tap("c0", chat=GROUP_CHAT)

        assert telegram.markup_edits == []
        telegram.fail_sends = False
        _reply("After midnight", CARD)
        assert [a.feedback for a in answers] == ["After midnight"]

    def test_an_old_private_card_is_answered_in_the_group(
        self, telegram: FakeTelegram, answers: list[Any], launch: MagicMock
    ) -> None:
        _gate_card(chat=PRIVATE_CHAT)

        _tap("c0", chat=PRIVATE_CHAT)

        [box] = telegram.sent
        assert (box.chat_id, box.reply_to) == (GROUP_CHAT, None)
        assert telegram.toasts == ["Reply in the group with your feedback"]
        assert telegram.markup_edits == [(PRIVATE_CHAT, CARD)]

        # The group has its own message with the card's number.
        _reply("Fix the flaky test", CARD)
        assert answers == []
        launch.assert_called_once_with("Fix the flaky test")

        _reply("After midnight", box)
        assert [a.feedback for a in answers] == ["After midnight"]

    def test_input_prompts_keep_their_buttons_and_ask_for_a_reply(
        self, telegram: FakeTelegram, answers: list[Any], launch: MagicMock
    ) -> None:
        _gate_card(inputs=(_NOTE, _COLOR))

        _tap("c0", chat=GROUP_CHAT)
        [note] = telegram.sent
        assert isinstance(note.reply_markup, InlineKeyboardMarkup)
        assert "Reply to this message" in note.text

        _reply("restart it", note)
        color = telegram.sent[-1]
        # Only its buttons can answer a choice.
        assert "Reply to this message" not in color.text
        # The answered prompt doesn't take a second reply.
        _reply("too late", note)
        launch.assert_not_called()

        _tap("i1v0", message_id=color.message_id, chat=GROUP_CHAT)
        box = telegram.sent[-1]
        assert isinstance(box.reply_markup, ForceReply)
        _reply("After midnight", box)

        [answer] = answers
        assert answer.option_inputs == {
            "proceed": {"note": "restart it", "color": "red"}
        }
        assert answer.feedback == "After midnight"

    def test_input_prompts_of_an_old_private_card_go_to_the_group(
        self, telegram: FakeTelegram, answers: list[Any]
    ) -> None:
        _gate_card(chat=PRIVATE_CHAT, inputs=(_COLOR,))

        _tap("c0", chat=PRIVATE_CHAT)

        [color] = telegram.sent
        assert color.chat_id == GROUP_CHAT
        assert telegram.toasts == ["Answer the input prompt in the group"]

        _tap("i0v0", message_id=color.message_id, chat=GROUP_CHAT)

        # The prompt is in the group, but the card is still in the private chat.
        assert telegram.markup_edits == [
            (GROUP_CHAT, color.message_id),
            (PRIVATE_CHAT, CARD),
        ]
        _reply("After midnight", telegram.sent[-1])
        assert [a.feedback for a in answers] == ["After midnight"]

    @pytest.mark.parametrize("card_chat", [GROUP_CHAT, PRIVATE_CHAT])
    def test_custom_answer_to_a_question(
        self,
        card_chat: str,
        tmp_path: Path,
        telegram: FakeTelegram,
        launch: MagicMock,
    ) -> None:
        progress = _question_card(tmp_path, chat=card_chat)

        _tap("custom", kind="question", chat=card_chat)

        [box] = telegram.sent
        assert box.chat_id == GROUP_CHAT
        assert box.text == "✍️ Reply to this message with your answer."
        assert box.reply_to == (CARD if card_chat == GROUP_CHAT else None)

        _reply("Use the new tool", box)

        [answer] = json.loads(progress.read_text())["answers"]
        assert answer["custom_feedback"] == "Use the new tool"
        assert telegram.text_edits == [(card_chat, CARD)]
        assert telegram.sent[-1].chat_id == GROUP_CHAT
        assert "Proceed?" in telegram.sent[-1].text
        assert inbound.load_all_awaiting_feedback() == {}
        launch.assert_not_called()


def test_the_private_chat_gets_no_reply_box(telegram: FakeTelegram) -> None:
    _gate_card(chat=PRIVATE_CHAT)

    _tap("c0", chat=PRIVATE_CHAT)

    assert telegram.sent == []
    assert telegram.toasts == ["Send the required feedback as a text message"]
    assert list(inbound.load_all_awaiting_feedback()) == [str(CARD)]


def test_private_input_prompts_do_not_ask_for_a_reply(telegram: FakeTelegram) -> None:
    _gate_card(chat=PRIVATE_CHAT, inputs=(_NOTE,))

    _tap("c0", chat=PRIVATE_CHAT)

    [note] = telegram.sent
    assert note.chat_id == PRIVATE_CHAT
    assert "Reply to this message" not in note.text


def _copied(keyboard: InlineKeyboardMarkup) -> dict[str, str]:
    return {
        button.text: button.copy_text.text
        for row in keyboard.inline_keyboard
        for button in row
        if button.copy_text is not None
    }


class TestCopiedPrompts:
    """``athena`` is the default machine, so only ``apollo`` needs its tag."""

    @pytest.fixture(params=["athena", "apollo", None])
    def tag(self, request: pytest.FixtureRequest, join_group: JoinGroup) -> str:
        if request.param is not None:
            join_group(request.param)
        return "@apollo " if request.param == "apollo" else ""

    @pytest.fixture(autouse=True)
    def _retry_name(self) -> Iterator[None]:
        with patch("sase.agent.names.allocate_retry_name", return_value="c.r1"):
            yield

    def test_a_copied_prompt_comes_back_to_the_same_machine(
        self, join_group: JoinGroup
    ) -> None:
        copied = {}
        for name in ("athena", "apollo"):
            join_group(name)
            copied[name] = f"{copied_prompt_tag()}#fork:c "
        for source, text in copied.items():
            for name in ("athena", "apollo"):
                join_group(name)
                group = load_group()
                assert group is not None
                decision = route(MessageFacts(text=text), group)
                assert (decision.verdict is Verdict.MINE) == (name == source)
                assert decision.text == "#fork:c "

    def test_launch_buttons(self, tag: str) -> None:
        keyboard = _build_agent_action_keyboard(
            "c", prompt_for_vcs=None, retry_source_prompt="Fix it"
        )
        assert _copied(keyboard) == {
            "🍴 Fork": f"{tag}#fork:c ",
            "⏳ Wait": f"{tag}%w:c ",
            "🔄 Retry": f"{tag}%i:c.r1\nFix it",
        }

    def test_completion_fork(self, tag: str) -> None:
        assert build_fork_copy_text("c") == f"{tag}#fork:c "

    def test_the_tag_counts_toward_the_button_limit(
        self, tag: str, telegram: FakeTelegram
    ) -> None:
        def labels(length: int) -> dict[str, str]:
            prompt = "x" * length
            _send_kill_result("c", SimpleNamespace(success=True), {"prompt": prompt})
            redo = telegram.sent[-1].reply_markup
            retry = _build_agent_action_keyboard(
                "c",
                prompt_for_vcs=None,
                retry_source_prompt="x" * (length - len("%i:c.r1\n")),
            )
            return _copied(redo) | _copied(retry)

        fits = 256 - len(tag)
        copied = labels(fits)
        assert len(copied["🔄 Redo"]) == len(copied["🔄 Retry"]) == 256
        assert copied["🔄 Redo"].startswith(f"{tag}x")
        too_long = labels(fits + 1)
        assert "🔄 Redo" not in too_long
        assert "🔄 Retry" not in too_long

    def test_a_stored_prompt_is_tagged_when_sent(
        self, tag: str, telegram: FakeTelegram
    ) -> None:
        prompt = "x" * 500
        _send_kill_result("c", SimpleNamespace(success=True), {"prompt": prompt})

        _handle_retry_from_callback(SimpleNamespace(id="tap"), "c")

        assert telegram.sent[-1].text == f"{tag}{prompt}"

    def test_fork_command(self, tag: str, telegram: FakeTelegram) -> None:
        agent = SimpleNamespace(name="c", model="m", duration="1m", prompt=None)
        with patch("sase.agent.running.list_running_agents", return_value=[agent]):
            _handle_fork_command()
        assert _copied(telegram.sent[-1].reply_markup) == {"🍴 c": f"{tag}#fork:c "}

    def test_changes_command(self, tag: str, telegram: FakeTelegram) -> None:
        listing = SimpleNamespace(
            entries=[SimpleNamespace(project="sase", name="foo", tag="#hg:foo")],
            skipped=[],
        )
        with patch(
            "inbound_namespace.INBOUND._list_patch_macro_tags", return_value=listing
        ):
            _handle_changes_command("")
        assert _copied(telegram.sent[-1].reply_markup) == {"sase/foo": f"{tag}#hg:foo"}

    def test_show_fork(self, tag: str) -> None:
        button = _show_button(ShowButtonSpec("🍴 Fork clan", "copy", "#fork:review "))
        assert button is not None and button.copy_text is not None
        assert button.copy_text.text == f"{tag}#fork:review "

    def test_question_and_gate_snippets_stay_as_they_are(self, tag: str) -> None:
        del tag
        [[button]] = _copy_button_rows([SimpleNamespace(text="/tmp/a", label=None)])
        assert button.copy_text is not None
        assert button.copy_text.text == "/tmp/a"
