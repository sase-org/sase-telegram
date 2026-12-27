"""The ``sase telegram`` command, mounted through ``sase_commands``.

SASE imports this module to list its commands, so it stays cheap: everything
else is imported when a command runs.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

SASE_COMMAND_API = 1
SUMMARY = "Check the Telegram bot of this machine"

_DOCTOR_DESCRIPTION = """\
Check the Telegram setup of this machine and print:

  - which bot the token belongs to, and which machine that bot stands for
  - whether the bot is in the shared group and can read its messages
  - when this machine last handled an update and last sent a notification

It asks Telegram about the bot, but sends nothing and changes nothing. The
exit code is 0 when all is well and 1 when something needs fixing."""


def build_parser(prog: str = "sase telegram") -> argparse.ArgumentParser:
    """Return the parser of ``sase telegram``."""
    parser = argparse.ArgumentParser(prog=prog, description=f"{SUMMARY}.")
    commands = parser.add_subparsers(
        dest="command", metavar="<command>", title="commands"
    )
    commands.add_parser(
        "doctor",
        help="show which bot this machine is and whether it works",
        description=_DOCTOR_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    return parser


def main(argv: Sequence[str] | None = None, *, prog: str = "sase telegram") -> int:
    """Run ``sase telegram`` and return its exit code."""
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if args.command == "doctor":
        from sase_telegram.doctor import run_doctor

        return run_doctor()
    parser.print_help()
    return 0


__all__ = ["SASE_COMMAND_API", "SUMMARY", "build_parser", "main"]
