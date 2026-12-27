"""Whether another machine of the group is offline, according to Tailscale."""

from __future__ import annotations

import json
import logging
import subprocess
from typing import Any

log = logging.getLogger(__name__)

_STATUS_COMMAND = ("tailscale", "status", "--json")

#: The receiver waits for the answer, so a hung Tailscale must not hold it up.
_STATUS_TIMEOUT_SECONDS = 3.0


def is_offline(host: str) -> bool:
    """Return whether Tailscale says that *host* is offline.

    False means "online or unknown": without Tailscale, or when it doesn't
    answer in time, there is nothing to report.
    """
    try:
        completed = subprocess.run(
            _STATUS_COMMAND,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_STATUS_TIMEOUT_SECONDS,
            check=True,
        )
        return _is_offline(json.loads(completed.stdout), host)
    except Exception as exc:
        log.warning("Could not ask Tailscale about %s: %s", host, exc)
        return False


def _is_offline(status: dict[str, Any], host: str) -> bool:
    """Return whether *status* lists *host*, and only as offline."""
    # A machine that is cut off itself sees every other one as offline.
    if status["BackendState"] != "Running" or not status["Self"]["Online"]:
        return False
    # HostName is free text such as "Kelly’s MacBook Pro", so the first part of
    # the DNS name is what identifies a machine.
    peers = [
        peer
        for peer in (status["Peer"] or {}).values()
        if peer["DNSName"].partition(".")[0].casefold() == host.casefold()
    ]
    return bool(peers) and not any(peer["Online"] for peer in peers)


__all__ = ["is_offline"]
