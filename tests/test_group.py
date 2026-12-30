"""Tests for the shared group's config and the rules for who acts."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import MagicMock

import pytest

from sase_telegram import group as group_module
from sase_telegram.credentials import TelegramCredentialError
from sase_telegram.group import (
    Group,
    MessageFacts,
    Route,
    TelegramGroupConfigError,
    Verdict,
    load_group,
    route,
)

# Captured at import, before the autouse conftest fixture hides the config.
_REAL_LOAD_TELEGRAM_CONFIG = group_module._load_telegram_config

MACHINES = ("athena", "apollo", "mac")
CONFIG: dict[str, Any] = {
    "chat_id": "-1001234567890",
    "owner_id": "111222333",
    "default": "athena",
    "machines": {
        "athena": {"bot": "sase_athena2_bot"},
        "apollo": {"bot": "sase_apollo_bot"},
        "mac": {
            "bot": "sase_mac_bot",
            "machine_name": "kellys_mbp",
            "host": "kellys-macbook-pro",
        },
    },
}
SASE_NAMES = {"athena": "athena", "apollo": "apollo", "mac": "kellys_mbp"}


def _load(
    monkeypatch: pytest.MonkeyPatch, telegram: object, machine: str | None = "apollo"
) -> Group | None:
    monkeypatch.setattr(group_module, "_load_telegram_config", lambda: telegram)
    monkeypatch.setattr(group_module, "get_machine_name", lambda: machine)
    return load_group()


def _config(**changes: object) -> dict[str, Any]:
    return {**copy.deepcopy(CONFIG), **changes}


@pytest.fixture
def groups(monkeypatch: pytest.MonkeyPatch) -> dict[str, Group]:
    """The group as each of the three machines sees it."""
    loaded = {
        name: _load(monkeypatch, {"group": CONFIG}, SASE_NAMES[name])
        for name in MACHINES
    }
    return {name: group for name, group in loaded.items() if group is not None}


class TestLoadGroup:
    def test_each_machine_gets_its_own_view(self, groups: dict[str, Group]) -> None:
        assert set(groups) == set(MACHINES)
        assert {name: g.me.name for name, g in groups.items()} == {
            name: name for name in MACHINES
        }
        assert [name for name, g in groups.items() if g.is_default] == ["athena"]
        apollo = groups["apollo"]
        assert apollo.chat_id == "-1001234567890"
        assert apollo.owner_id == "111222333"
        # Both names default to the key.
        assert (apollo.me.machine_name, apollo.me.host) == ("apollo", "apollo")
        mac = groups["mac"].me
        assert (mac.machine_name, mac.host) == ("kellys_mbp", "kellys-macbook-pro")

    @pytest.mark.parametrize("telegram", [None, {}, {"commands": {}}])
    def test_no_section_means_no_group(
        self, monkeypatch: pytest.MonkeyPatch, telegram: object
    ) -> None:
        assert _load(monkeypatch, telegram) is None
        # An unnamed machine without a group keeps working as well.
        assert _load(monkeypatch, telegram, None) is None

    def test_unlisted_machine_has_no_group(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _load(monkeypatch, {"group": CONFIG}, "zeus") is None
        # The tag isn't the SASE name when the entry sets machine_name.
        assert _load(monkeypatch, {"group": CONFIG}, "mac") is None

    def test_unnamed_machine_with_a_group_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(TelegramGroupConfigError, match="sase config init"):
            _load(monkeypatch, {"group": CONFIG}, None)

    @pytest.mark.parametrize(
        ("section", "message"),
        [
            (None, "telegram.group is not a map"),
            ([], "telegram.group is not a map"),
            ({}, "chat_id must be"),
            (_config(chat_id=-1001234567890), "chat_id must be a quoted"),
            (_config(chat_id="8990449281"), "chat_id must be a quoted group"),
            (_config(owner_id=111222333), "owner_id must be a quoted"),
            (_config(owner_id="-111"), "owner_id must be"),
            (_config(topic="x"), "telegram.group has unknown keys: topic"),
            (_config(machines={}), "must list at least one machine"),
            (_config(machines=["apollo"]), "must list at least one machine"),
            (_config(default="zeus"), "default is 'zeus'"),
            (_config(default=None), "default is None"),
            (_config(default=["athena"]), "default is"),
            (_config(machines={"athena": None}), "machines.athena is not a map"),
            (_config(machines={"athena": {}}), "athena.bot must be"),
            (_config(machines={"athena": {"bot": "@sase_bot"}}), "without the @"),
            (_config(machines={"athena": {"bot": "abcde", "x": 1}}), "unknown keys: x"),
            (_config(machines={"Athena": {"bot": "abcde"}}), "invalid name 'Athena'"),
            (_config(machines={7: {"bot": "abcde"}}), "invalid name 7"),
            (_config(machines={"all": {"bot": "abcde"}}), "reserved name 'all'"),
            (
                _config(machines={"athena": {"bot": "abcde", "host": None}}),
                "athena.host must be a name",
            ),
            (
                _config(machines={"athena": {"bot": "abcde", "machine_name": " a "}}),
                "athena.machine_name must be a name",
            ),
        ],
    )
    def test_broken_section_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, section: object, message: str
    ) -> None:
        with pytest.raises(TelegramGroupConfigError, match=message) as exc:
            _load(monkeypatch, {"group": section})
        # The one-notice handling for credential errors applies.
        assert isinstance(exc.value, TelegramCredentialError)
        # A machine the section doesn't list must not start a private chat.
        with pytest.raises(TelegramGroupConfigError):
            _load(monkeypatch, {"group": section}, "zeus")

    @pytest.mark.parametrize(
        ("apollo", "name"),
        [
            ({"bot": "SASE_ATHENA2_BOT"}, "sase_athena2_bot"),
            ({"bot": "sase_apollo_bot", "machine_name": "Athena"}, "athena"),
            ({"bot": "sase_apollo_bot", "machine_name": "sase_athena2_bot"}, None),
            ({"bot": "mercury"}, "mercury"),
        ],
    )
    def test_names_must_not_collide(
        self,
        monkeypatch: pytest.MonkeyPatch,
        apollo: dict[str, str],
        name: str | None,
    ) -> None:
        machines = {
            "athena": {"bot": "sase_athena2_bot"},
            "apollo": apollo,
            "mercury": {"bot": "sase_mercury_bot"},
        }
        with pytest.raises(TelegramGroupConfigError, match="both use the name") as exc:
            _load(monkeypatch, {"group": _config(machines=machines)})
        assert name is None or repr(name) in str(exc.value)

    def test_a_telegram_section_that_is_not_a_map_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(TelegramGroupConfigError, match="not a map"):
            _load(monkeypatch, ["group"])

    def test_config_is_read_without_project_local_layers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        include_local = MagicMock()
        monkeypatch.setattr(group_module, "set_include_local_config", include_local)
        monkeypatch.setattr(
            group_module,
            "load_merged_config",
            lambda: {"telegram": {"commands": {}}},
        )
        assert _REAL_LOAD_TELEGRAM_CONFIG() == {"commands": {}}
        include_local.assert_called_once_with(False)

    def test_unreadable_config_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(group_module, "set_include_local_config", MagicMock())
        monkeypatch.setattr(
            group_module, "load_merged_config", MagicMock(side_effect=OSError("disk"))
        )
        with pytest.raises(TelegramGroupConfigError, match="disk"):
            _REAL_LOAD_TELEGRAM_CONFIG()


BOTS = {
    "athena": "sase_athena2_bot",
    "apollo": "sase_apollo_bot",
    "mac": "sase_mac_bot",
}


def _route_all(groups: dict[str, Group], facts: MessageFacts) -> dict[str, Route]:
    return {name: route(facts, group) for name, group in groups.items()}


def _acting(routes: dict[str, Route]) -> list[str]:
    return [name for name, result in routes.items() if result.acts]


class TestRoute:
    @pytest.mark.parametrize("hidden", [False, True])
    @pytest.mark.parametrize("machine", MACHINES)
    @pytest.mark.parametrize(
        "text",
        [
            "looks good",
            "@athena please redo this",
            "@apollo please redo this",
            "@all /list",
            "@apolo hi",
            "/list",
            "",
        ],
    )
    def test_reply_to_a_bot_belongs_to_that_bots_machine(
        self, groups: dict[str, Group], machine: str, text: str, hidden: bool
    ) -> None:
        shown = MessageFacts(
            text=text,
            is_reply=True,
            replied_to_username=BOTS[machine].upper(),
            has_thread_id=True,
        )
        # Telegram may hide the original from the other bots.
        elsewhere = MessageFacts(text=text, has_thread_id=True) if hidden else shown
        routes = {
            name: route(shown if name == machine else elsewhere, group)
            for name, group in groups.items()
        }
        assert _acting(routes) == [machine]
        # The answer keeps its text, even one that starts with a tag.
        assert routes[machine] == Route(Verdict.MINE, text)

    @pytest.mark.parametrize("text", ["hello", "@apollo hi", "@all /list", "@apolo hi"])
    def test_hidden_original_never_acts(
        self, groups: dict[str, Group], text: str
    ) -> None:
        facts = MessageFacts(text=text, has_thread_id=True)
        assert _acting(_route_all(groups, facts)) == []

    @pytest.mark.parametrize("has_thread_id", [False, True])
    @pytest.mark.parametrize("username", [None, "", "bryan", "some_other_bot"])
    @pytest.mark.parametrize(
        ("text", "machine", "rest"),
        [("fix it", "athena", "fix it"), ("@apollo fix it", "apollo", "fix it")],
    )
    def test_reply_to_anyone_else_is_an_ordinary_message(
        self,
        groups: dict[str, Group],
        text: str,
        machine: str,
        rest: str,
        username: str | None,
        has_thread_id: bool,
    ) -> None:
        facts = MessageFacts(
            text=text,
            is_reply=True,
            replied_to_username=username,
            has_thread_id=has_thread_id,
        )
        routes = _route_all(groups, facts)
        assert _acting(routes) == [machine]
        assert routes[machine].verdict is Verdict.MINE
        assert routes[machine].text == rest

    @pytest.mark.parametrize("machine", MACHINES)
    @pytest.mark.parametrize(
        ("template", "rest"),
        [
            ("@{} +sase fix the flaky test", "+sase fix the flaky test"),
            ("@{}, fix it", "fix it"),
            ("@{}: fix it", "fix it"),
            ("@{}\n+sase fix it\nand this", "+sase fix it\nand this"),
            ("  @{}  fix it", "fix it"),
            ("@{} /list all", "/list all"),
            ("@{} read @plan:202612/x and @apollo", "read @plan:202612/x and @apollo"),
            ("@{} @mac hi", "@mac hi"),
            # A tag with nothing after it: the machine answers with an example.
            ("@{}", ""),
            ("@{}: ", ""),
        ],
    )
    def test_tag_picks_the_machine_and_is_removed(
        self, groups: dict[str, Group], machine: str, template: str, rest: str
    ) -> None:
        for tag in (machine, machine.upper(), BOTS[machine], BOTS[machine].title()):
            routes = _route_all(groups, MessageFacts(text=template.format(tag)))
            assert _acting(routes) == [machine]
            assert routes[machine] == Route(Verdict.MINE, rest, machine)

    @pytest.mark.parametrize("machine", MACHINES)
    def test_command_addressed_to_a_bot(
        self, groups: dict[str, Group], machine: str
    ) -> None:
        facts = MessageFacts(text=f"/list@{BOTS[machine]} all")
        routes = _route_all(groups, facts)
        assert _acting(routes) == [machine]
        assert routes[machine] == Route(Verdict.MINE, "/list all", machine)

    @pytest.mark.parametrize(
        ("text", "rest"),
        [
            ("@all /capacity", "/capacity"),
            ("@all /list", "/list"),
            ("@ALL: /usage claude", "/usage claude"),
            ("@all /LIST all", "/LIST all"),
        ],
    )
    def test_all_reaches_every_machine(
        self, groups: dict[str, Group], text: str, rest: str
    ) -> None:
        routes = _route_all(groups, MessageFacts(text=text))
        assert set(routes.values()) == {Route(Verdict.MINE, rest, "all")}

    @pytest.mark.parametrize(
        "text",
        ["@all", "@all +sase fix it", "@all /kill x", "@all /listing", "@all list"],
    )
    def test_all_refuses_everything_else_once(
        self, groups: dict[str, Group], text: str
    ) -> None:
        routes = _route_all(groups, MessageFacts(text=text))
        assert _acting(routes) == ["athena"]
        assert routes["athena"].verdict is Verdict.REFUSED_ALL

    def test_all_refuses_a_caption(self, groups: dict[str, Group]) -> None:
        facts = MessageFacts(text="@all /list", has_media=True)
        routes = _route_all(groups, facts)
        assert _acting(routes) == ["athena"]
        assert routes["athena"].verdict is Verdict.REFUSED_ALL

    @pytest.mark.parametrize(
        ("text", "tag"),
        [
            ("@apolo hi", "apolo"),
            ("@Apolo", "Apolo"),
            ("@apolo: hi", "apolo"),
            # Neither the SASE name nor the Tailscale name is a tag.
            ("@kellys_mbp hi", "kellys_mbp"),
            ("@kellys-macbook-pro hi", "kellys-macbook-pro"),
            ("/list@some_other_bot", "some_other_bot"),
        ],
    )
    def test_unknown_name_is_answered_by_the_default_only(
        self, groups: dict[str, Group], text: str, tag: str
    ) -> None:
        routes = _route_all(groups, MessageFacts(text=text))
        assert _acting(routes) == ["athena"]
        assert routes["athena"].verdict is Verdict.UNKNOWN_NAME
        assert routes["athena"].tag == tag

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "+sase fix the flaky test",
            "/list",
            "/show @tribe",
            "please ask @apollo",
            "@plan:202612/x.md do it",
            "@src/sase/main.py explain",
            "@README.md explain",
            "@apollo/notes.md explain",
            "@apollo's plan is wrong",
            "@apollo,mac hi",
            "@apollo:: hi",
            "@ apollo hi",
            "@@apollo hi",
            "`@apollo` hi",
            "bryan@apollo hi",
        ],
    )
    def test_anything_else_goes_to_the_default_unchanged(
        self, groups: dict[str, Group], text: str
    ) -> None:
        routes = _route_all(groups, MessageFacts(text=text))
        assert _acting(routes) == ["athena"]
        assert routes["athena"] == Route(Verdict.MINE, text)
