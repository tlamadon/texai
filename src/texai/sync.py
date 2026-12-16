"""Keeping a project in step with its remote, without being asked each time.

texai already asks the remote, once a minute while a page is open, whether
anything is new (see ``RemoteWatch`` in :mod:`texai.git`), and says so. With
this on, it acts on the answer. Two settings, kept for the project:

- ``pull``: what a co-author pushed, or typed in Overleaf, is pulled as soon
  as it is seen. Sending the author's own work stays a Commit and a Push.
- ``both``: that, and the author's work is committed and pushed by itself
  once it has settled.

A pull made this way is the pull the button makes: uncommitted work is
carried across, and lines both sides changed are settled without stopping
(see :mod:`texai.conflicts`). So it cannot leave the project half way.

Sending is held back by three things, because it puts work in front of other
people. The agent is not in the middle of a turn. None of its changes are
waiting to be accepted: what goes out has been seen. And the files have been
left alone for a little while, so a sentence is not sent half typed.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .config import AppConfig
from .git import GitStatus

__all__ = ["BOTH", "MODES", "OFF", "PULL", "QUIET_SECONDS", "SYNC_INTERVAL", "SyncSetting", "settled"]

OFF = "off"
PULL = "pull"
BOTH = "both"
MODES = (OFF, PULL, BOTH)
SETTINGS_FILE = "settings.json"

# How often the remote is asked while in step with it. There is nothing that
# tells a clone its remote has moved, Overleaf's least of all.
SYNC_INTERVAL = 30.0
# How long the uncommitted files must have been left alone before they are sent.
QUIET_SECONDS = 45.0


class SyncSetting:
    """Which way, if any, this project is kept in step. Kept with its state."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @property
    def _file(self) -> Path:
        return self.config.state_dir / SETTINGS_FILE

    def mode(self) -> str:
        try:
            value = json.loads(self._file.read_text(encoding="utf-8")).get("sync")
        except (OSError, ValueError, AttributeError):
            value = None
        return value if value in MODES else OFF

    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"sync is one of: {', '.join(MODES)}")
        try:
            kept = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = {}
        if not isinstance(kept, dict):
            kept = {}
        kept["sync"] = mode
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
        return mode


def settled(config: AppConfig, status: GitStatus, quiet: float = QUIET_SECONDS, now: float | None = None) -> bool:
    """Whether what is uncommitted has been left alone long enough to send."""
    now = time.time() if now is None else now
    for entry in status.files:
        try:
            if now - (config.root / entry.path).stat().st_mtime < quiet:
                return False
        except OSError:
            continue  # deleted: there is nothing of it still being written
    return True
