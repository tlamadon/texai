"""Is there a newer texai on PyPI?

The one request texai makes that is not to the agent: a GET of the package's
public metadata, carrying nothing about the paper or the machine beyond what
any HTTP request does. It runs off the event loop, is asked for by the viewer
rather than at start-up, is remembered for half a day, and fails silent — a
laptop on a train should not hear about it. ``--no-update-check`` switches it
off altogether.

Under ``uvx`` or pip texai does not update itself: the arrow gives the command.
Started by a launcher (the Mac application is one) it can: the launcher says
where it keeps the version to run (``TEXAI_LAUNCHER_STATE``), texai writes the
version it wants there and stops with ``RESTART_CODE``, and the launcher starts
that version in its place, going back to the one before if it will not start.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import ssl
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

__all__ = [
    "LAUNCHER_ENV",
    "RESTART_CODE",
    "Restart",
    "UpdateCheck",
    "UpdateRefused",
    "apply_update",
    "is_newer",
    "latest_on_pypi",
    "launcher_state",
    "parse_version",
    "upgrade_command",
]

PYPI_URL = "https://pypi.org/pypi/texai/json"
# Somewhere else to ask, for a mirror or a test.
PYPI_ENV = "TEXAI_PYPI_URL"
# Set by a launcher that can start another version: the directory it keeps
# `version` (what to run) and `want` (what texai asks for next) in.
LAUNCHER_ENV = "TEXAI_LAUNCHER_STATE"
# What texai stops with to say "start the version I asked for" (EX_TEMPFAIL).
RESTART_CODE = 75
TIMEOUT = 4.0
FRESH_FOR = 12 * 3600  # an answer is good for half a day
RETRY_AFTER = 3600  # a failure is asked again after an hour


def parse_version(version: str) -> tuple[int, ...] | None:
    """``"0.2.18"`` as ``(0, 2, 18)``; None for anything that is not a plain release."""
    if not re.fullmatch(r"\d+(\.\d+)*", version.strip()):
        return None
    return tuple(int(part) for part in version.strip().split("."))


def is_newer(latest: str | None, current: str) -> bool:
    """Whether ``latest`` is a release after ``current``. Unsure means no."""
    theirs, ours = parse_version(latest or ""), parse_version(current)
    return theirs is not None and ours is not None and theirs > ours


def latest_on_pypi() -> str | None:
    """The newest release PyPI lists, or None when it cannot be asked."""
    request = urllib.request.Request(
        os.environ.get(PYPI_ENV, "").strip() or PYPI_URL, headers={"Accept": "application/json", "User-Agent": "texai-update-check"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT, context=_tls()) as response:  # noqa: S310
        return json.load(response)["info"]["version"]


def _tls() -> ssl.SSLContext:
    """Certificates to check PyPI against.

    A Python that uv or Nix installed often has no system bundle to find, and
    every request would fail its handshake. certifi comes with the agent SDKs'
    HTTP client, so it is there in practice; without it, the system's will do.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 - not installed, or its bundle is unreadable
        return ssl.create_default_context()


def upgrade_command(prefix: str | None = None) -> str:
    """How this install is brought up to date, guessed from where it lives."""
    where = (prefix if prefix is not None else sys.prefix).replace("\\", "/")
    if "/uv/tools/" in where:
        return "uv tool upgrade texai"
    if "/uv/" in where:  # uvx runs out of uv's cache
        return "uvx texai@latest"
    if "/pipx/" in where:
        return "pipx upgrade texai"
    return "pip install -U texai"


def launcher_state() -> Path | None:
    """Where the launcher that started texai keeps its state, if one did."""
    given = os.environ.get(LAUNCHER_ENV, "").strip()
    path = Path(given) if given else None
    return path if path is not None and path.is_dir() else None


class UpdateRefused(RuntimeError):
    """An update that cannot be made now, and why."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class Restart:
    """Stopping the server so its launcher can start another version.

    The server does not exist yet when the application that will ask for this
    is built, so it is handed over afterwards (``server``).
    """

    def __init__(self) -> None:
        self.server: Any = None
        self.asked = False

    def request(self, delay: float = 0.6) -> None:
        """Stop, once the answer that says so has gone out."""
        self.asked = True

        def stop() -> None:
            if self.server is not None:
                self.server.should_exit = True

        asyncio.get_running_loop().call_later(delay, stop)

    def code(self) -> int:
        """What the process should end with."""
        return RESTART_CODE if self.asked else 0


async def apply_update(
    update_check: "UpdateCheck | None", restart: Restart | None, busy: Callable[[], bool]
) -> dict[str, Any]:
    """Ask the launcher for the newest release, and stop to let it start."""
    state = launcher_state()
    if update_check is None or restart is None or state is None:
        raise UpdateRefused(
            "no_launcher", "This texai was not started by something that can update it.", 404
        )
    status = await update_check.status()
    if not status["available"]:
        raise UpdateRefused("up_to_date", f"texai {status['current']} is the newest there is.")
    if busy():
        raise UpdateRefused("agent_busy", "The agent is working; update once it has finished.")
    try:
        (state / "want").write_text(f"{status['latest']}\n", encoding="utf-8")
    except OSError as exc:
        raise UpdateRefused("not_writable", f"Could not ask for the update: {exc}", 500) from exc
    restart.request()
    return {"ok": True, "from": status["current"], "to": status["latest"]}


class UpdateCheck:
    """The newest release, asked for at most every half day."""

    def __init__(
        self,
        current: str,
        fetch: Callable[[], str | None] = latest_on_pypi,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.current = current
        self._fetch = fetch
        self._clock = clock
        self._latest: str | None = None
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def status(self) -> dict[str, Any]:
        async with self._lock:
            if self._clock() >= self._next:
                try:
                    self._latest = await asyncio.to_thread(self._fetch)
                    self._next = self._clock() + FRESH_FOR
                except Exception:  # noqa: BLE001 - offline, blocked, PyPI down: say nothing
                    self._next = self._clock() + RETRY_AFTER
        return {
            "current": self.current,
            "latest": self._latest,
            "available": is_newer(self._latest, self.current),
            "command": upgrade_command(),
            # Whether a click can do it (see apply_update), or only say how.
            "canApply": launcher_state() is not None,
        }
