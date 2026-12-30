"""The shared Telegram group: its config and the rules for who acts.

Every machine runs its own bot, and all the bots sit in one private group with
the owner. Every bot sees every message, so each machine applies the same
rules to it and exactly one of them acts (all of them for ``@all``):

1. A tap on a button reaches only the bot that sent the button. Telegram
   guarantees this, so :func:`route` handles messages only.
2. A reply to a bot's message belongs to that bot's machine.
3. A message that starts with ``@<machine>`` belongs to that machine.
4. ``@all /capacity``, ``@all /list`` and ``@all /usage`` belong to every machine.
5. An unknown bare name is answered by the default machine, which runs nothing.
6. Everything else belongs to the default machine.

The group comes from ``telegram.group`` in SASE's config. Without that section,
or on a machine it does not list, Telegram stays a private chat with one bot.
A section that is present but broken raises instead: falling back to the
private chat would hide the mistake and could run a message on two machines.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from sase.config import get_machine_name, load_merged_config
from sase.config.core import set_include_local_config

from sase_telegram.credentials import TelegramCredentialError

#: The tag that addresses every machine. It can't name one of them.
ALL_TAG = "all"

#: The only commands ``@all`` accepts. Each machine answers for itself.
ALL_COMMANDS = frozenset({"/capacity", "/list", "/usage"})

_GROUP_FIELDS = frozenset({"chat_id", "owner_id", "default", "machines"})
_MACHINE_FIELDS = frozenset({"bot", "machine_name", "host"})

_GROUP_CHAT_ID_RE = re.compile(r"-\d+", re.ASCII)
_USER_ID_RE = re.compile(r"\d+", re.ASCII)
_MACHINE_KEY_RE = re.compile(r"[a-z0-9_]+")
_BOT_USERNAME_RE = re.compile(r"\w{5,32}", re.ASCII)

# A tag is the bare first word: "@apollo", "@apollo," or "@apollo:". Anything
# longer, such as "@plan:x", "@src/a.py" or "@README.md", is prompt text.
_TAG_RE = re.compile(r"\s*@([\w-]+)[,:]?(?:\s+|$)")
# Telegram completes a command as "/list@sase_apollo_bot".
_ADDRESSED_COMMAND_RE = re.compile(r"\s*(/\w+)@(\w+)(?=\s|$)")


class TelegramGroupConfigError(TelegramCredentialError):
    """Raised when ``telegram.group`` is present but can't be used."""


@dataclass(frozen=True)
class GroupMachine:
    """One machine in the group."""

    name: str
    """The key in ``telegram.group.machines``, used as the ``@<name>`` tag."""
    bot: str
    """The username of this machine's bot, without the ``@``."""
    machine_name: str
    """The name SASE uses for this machine."""
    host: str
    """The name Tailscale uses for this machine."""


@dataclass(frozen=True)
class Group:
    """The group as seen from one of its machines."""

    chat_id: str
    owner_id: str
    """The only Telegram account whose messages count."""
    default: str
    machines: tuple[GroupMachine, ...]
    me: GroupMachine

    @property
    def is_default(self) -> bool:
        """Return whether this machine takes messages that name nobody."""
        return self.me.name == self.default

    def machine_for_bot(self, username: str | None) -> GroupMachine | None:
        """Return the machine whose bot is *username*, if it is one of ours."""
        if not username:
            return None
        wanted = username.casefold()
        return next((m for m in self.machines if m.bot.casefold() == wanted), None)

    def machine_for_tag(self, tag: str) -> GroupMachine | None:
        """Return the machine that *tag* names, by key or by bot username."""
        wanted = tag.casefold()
        named = next((m for m in self.machines if m.name == wanted), None)
        return named or self.machine_for_bot(tag)


def load_group() -> Group | None:
    """Return this machine's view of the group, or ``None`` without one.

    ``None`` means today's private chat: there is no ``telegram.group``
    section, or it doesn't list this machine. Raises
    :class:`TelegramGroupConfigError` when the section can't be used.

    Project-local config is excluded, so a repository can't redirect the chat.
    """
    telegram = _load_telegram_config()
    if telegram is None:
        return None
    if not isinstance(telegram, Mapping):
        raise TelegramGroupConfigError("telegram config is not a map")
    if "group" not in telegram:
        return None
    return _parse_group(telegram["group"], get_machine_name())


def copied_prompt_tag() -> str:
    """Return what a prompt copied from this machine's messages starts with.

    An untagged prompt runs on the default machine, so every other machine
    puts its own ``@<machine> `` in front of the prompts it offers to copy.
    """
    group = load_group()
    if group is None or group.is_default:
        return ""
    return f"@{group.me.name} "


def _load_telegram_config() -> Any:
    """Return the ``telegram`` section of the merged config."""
    try:
        set_include_local_config(False)
        return load_merged_config().get("telegram")
    except Exception as exc:
        # Without the config there is no telling whether a group is set up.
        raise TelegramGroupConfigError(
            f"SASE config could not be loaded, so telegram.group is unknown: {exc}"
        ) from exc


def _parse_group(value: Any, local_machine: str | None) -> Group | None:
    section = _fields(value, "telegram.group", _GROUP_FIELDS)
    chat_id = _matching(
        section,
        "chat_id",
        "telegram.group",
        _GROUP_CHAT_ID_RE,
        "a quoted group chat ID such as '-1001234567890'",
    )
    owner_id = _matching(
        section,
        "owner_id",
        "telegram.group",
        _USER_ID_RE,
        "a quoted Telegram user ID such as '123456789'",
    )
    machines = _parse_machines(section.get("machines"))
    default = section.get("default")
    if default not in [machine.name for machine in machines]:
        raise TelegramGroupConfigError(
            f"telegram.group.default is {default!r}, which is not one of the "
            f"listed machines: {', '.join(m.name for m in machines)}"
        )
    if not local_machine:
        raise TelegramGroupConfigError(
            "telegram.group is set, but SASE doesn't know this machine's name; "
            "run `sase config init`"
        )
    me = next(
        (m for m in machines if m.machine_name.casefold() == local_machine.casefold()),
        None,
    )
    if me is None:
        return None
    return Group(
        chat_id=chat_id,
        owner_id=owner_id,
        default=default,
        machines=machines,
        me=me,
    )


def _parse_machines(value: Any) -> tuple[GroupMachine, ...]:
    path = "telegram.group.machines"
    if not isinstance(value, Mapping) or not value:
        raise TelegramGroupConfigError(f"{path} must list at least one machine")
    machines = tuple(_parse_machine(key, entry) for key, entry in value.items())

    owners: dict[str, str] = {}
    for machine in machines:
        for name in {
            machine.name,
            machine.bot.casefold(),
            machine.machine_name.casefold(),
        }:
            if name == ALL_TAG:
                raise TelegramGroupConfigError(
                    f"{path}.{machine.name} uses the reserved name {ALL_TAG!r}"
                )
            other = owners.setdefault(name, machine.name)
            if other != machine.name:
                raise TelegramGroupConfigError(
                    f"{path}: {other} and {machine.name} both use the name {name!r}"
                )
    return machines


def _parse_machine(key: Any, value: Any) -> GroupMachine:
    if not isinstance(key, str) or not _MACHINE_KEY_RE.fullmatch(key):
        raise TelegramGroupConfigError(
            f"telegram.group.machines has the invalid name {key!r}; use lowercase "
            "letters, digits and underscores"
        )
    path = f"telegram.group.machines.{key}"
    entry = _fields(value, path, _MACHINE_FIELDS)
    for field in ("machine_name", "host"):
        name = entry.get(field, key)
        if not isinstance(name, str) or not name or name != name.strip():
            raise TelegramGroupConfigError(f"{path}.{field} must be a name")
    return GroupMachine(
        name=key,
        bot=_matching(
            entry,
            "bot",
            path,
            _BOT_USERNAME_RE,
            "a bot username without the @, such as 'sase_apollo_bot'",
        ),
        machine_name=entry.get("machine_name", key),
        host=entry.get("host", key),
    )


def _fields(value: Any, path: str, known: frozenset[str]) -> Mapping[Any, Any]:
    if not isinstance(value, Mapping):
        raise TelegramGroupConfigError(f"{path} is not a map")
    unknown = sorted(str(field) for field in value if field not in known)
    if unknown:
        raise TelegramGroupConfigError(f"{path} has unknown keys: {', '.join(unknown)}")
    return value


def _matching(
    section: Mapping[Any, Any],
    field: str,
    path: str,
    pattern: re.Pattern[str],
    expected: str,
) -> str:
    value = section.get(field)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise TelegramGroupConfigError(f"{path}.{field} must be {expected}")
    return value


@dataclass(frozen=True)
class MessageFacts:
    """What :func:`route` needs to know about one Telegram message."""

    text: str = ""
    """The message text, or the caption of a photo or document."""
    is_reply: bool = False
    """Whether Telegram showed this bot the message being replied to."""
    replied_to_username: str | None = None
    """Who wrote the message being replied to, if they have a username."""
    has_thread_id: bool = False
    """Whether the message carries a ``message_thread_id``."""
    has_media: bool = False
    """Whether the text is a caption, which never runs as a command."""


class Verdict(Enum):
    """What one machine does with a message."""

    MINE = "mine"
    """Handle the message."""
    NOT_MINE = "not_mine"
    """Stay silent; another machine has it."""
    UNKNOWN_NAME = "unknown_name"
    """Say that :attr:`Route.tag` is no machine, and run nothing."""
    REFUSED_ALL = "refused_all"
    """Say what ``@all`` accepts, and run nothing."""


@dataclass(frozen=True)
class Route:
    """The outcome of :func:`route` for one machine."""

    verdict: Verdict
    text: str
    """The message text without the tag that addressed a machine.

    Empty text with a :attr:`tag` is a tag with nothing after it.
    """
    tag: str | None = None
    """The machine the message named, ``"all"``, or an unknown name as typed."""

    @property
    def acts(self) -> bool:
        """Return whether this machine reacts to the message at all."""
        return self.verdict is not Verdict.NOT_MINE


def route(facts: MessageFacts, group: Group) -> Route:
    """Decide what ``group.me`` does with one message in the group.

    Pure: it reads only its arguments and never calls Telegram. Run on every
    machine with the facts that machine's bot was shown, exactly one result
    acts, or all of them do for an accepted ``@all``.
    """
    if facts.is_reply:
        author = group.machine_for_bot(facts.replied_to_username)
        if author is not None:
            # The whole text is the answer, even if it starts with a tag.
            return _for_machine(author, group, facts.text)
        # A reply to the owner's own message is an ordinary message.
    elif facts.has_thread_id:
        # A reply whose original is hidden from this bot. The bot that was
        # replied to always sees its own message, so it is another bot's.
        return Route(Verdict.NOT_MINE, facts.text)

    tag, text = _split_tag(facts.text)
    if tag is None:
        return _for_default(Verdict.MINE, group, text)
    if tag.casefold() == ALL_TAG:
        command = text.split(maxsplit=1)[0].lower() if text else ""
        if command in ALL_COMMANDS and not facts.has_media:
            return Route(Verdict.MINE, text, ALL_TAG)
        return _for_default(Verdict.REFUSED_ALL, group, text, ALL_TAG)
    machine = group.machine_for_tag(tag)
    if machine is None:
        return _for_default(Verdict.UNKNOWN_NAME, group, text, tag)
    return _for_machine(machine, group, text, machine.name)


def _split_tag(text: str) -> tuple[str | None, str]:
    """Return the name *text* is addressed to and the text without it."""
    if match := _TAG_RE.match(text):
        return match[1], text[match.end() :]
    if match := _ADDRESSED_COMMAND_RE.match(text):
        return match[2], match[1] + text[match.end() :]
    return None, text


def _for_machine(
    machine: GroupMachine, group: Group, text: str, tag: str | None = None
) -> Route:
    mine = machine == group.me
    return Route(Verdict.MINE if mine else Verdict.NOT_MINE, text, tag)


def _for_default(
    verdict: Verdict, group: Group, text: str, tag: str | None = None
) -> Route:
    return Route(verdict if group.is_default else Verdict.NOT_MINE, text, tag)


__all__ = [
    "ALL_COMMANDS",
    "ALL_TAG",
    "Group",
    "GroupMachine",
    "MessageFacts",
    "Route",
    "TelegramGroupConfigError",
    "Verdict",
    "copied_prompt_tag",
    "load_group",
    "route",
]
