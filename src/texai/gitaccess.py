"""The agent running git, when the author allows it.

The agent has no shell: the harness builds the document, and a shell would be
every program on the machine. But "what did my co-author change last week",
"commit this as two commits" or "undo that merge" are things an author asks,
and until now the answer was that it could not. So it is given git, and only
git, as a tool of its own, under the same three settings as the web (see
:mod:`texai.web`), kept for the project:

- ``ask`` (the default): a command that changes the repository waits for a
  yes in the conversation, which then holds for the rest of that reply.
- ``always``: those do not ask.
- ``never``: the agent is told it may not, and to say so.

Three kinds of command, told apart here and not by the agent:

- **Reading** (status, diff, log, show, blame…) is never asked for, short of
  ``never``: it tells the agent what the author can already see.
- **Changing** (add, commit, merge, pull, push, stash…) is asked for as above.
- **What cannot be taken back** (``reset --hard``, ``clean``, a forced push,
  deleting a branch, discarding changes to files) is asked for every time,
  whatever the setting, with the command in full.

It is git and nothing else: run without a shell, in the project, with
prompting off; only the commands named below, so that an alias in the
author's configuration is not a way to another program; and none of the
options by which git itself runs one (``--exec``, ``--upload-pack``).
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable

from .config import AppConfig
from .events import EventBus
from .fetch import ALLOW, ALLOW_ALWAYS, ALWAYS, ANSWERS, ASK, NEVER, Permissions
from .git import NON_INTERACTIVE

__all__ = ["GIT_DESCRIPTION", "MODES", "GitAccess", "classify"]

MODES = (ASK, ALWAYS, NEVER)
DEFAULT_MODE = ASK
SETTINGS_FILE = "settings.json"
TIMEOUT = 120
MAX_OUTPUT = 20000

READ = "read"
CHANGE = "change"
DESTROY = "destroy"

READS = {
    "status", "diff", "log", "show", "blame", "ls-files", "ls-tree", "rev-parse", "rev-list",
    "merge-base", "shortlog", "describe", "grep", "cat-file", "name-rev", "whatchanged",
    "count-objects", "check-ignore",
}  # fmt: skip
CHANGES = {
    "add", "commit", "restore", "checkout", "switch", "merge", "rebase", "pull", "fetch",
    "push", "stash", "cherry-pick", "revert", "mv", "rm", "branch", "tag", "reset", "clean",
    "remote", "reflog",
}  # fmt: skip
# Listing, under commands that also change things.
LISTS = {
    "branch": {"", "-a", "-r", "-v", "-vv", "--list", "--all", "--show-current", "--merged", "--no-merged"},
    "tag": {"", "-l", "--list", "-n"},
    "remote": {"", "-v", "show", "get-url"},
    "stash": {"list", "show"},
    "reflog": {"", "show"},
}
# Options by which git runs some other program, or writes outside its own
# repository. (The ones that go before the command, like -c, are refused by
# where they stand: the first word must be a command.)
FORBIDDEN = (
    "--exec", "--upload-pack", "--receive-pack", "--ext-diff", "--no-index", "--output",
    "--textconv", "--open-files-in-pager",
)  # fmt: skip
GONE_FOR_GOOD = {"--hard", "--force", "-f", "-D", "-d", "--delete", "--mirror", "--prune", "--discard-changes"}

GIT_DESCRIPTION = """
Run one git command in the project. `args` is the command as a list, without
the word git: ["status", "--short"], ["log", "--oneline", "-10"],
["diff", "HEAD~1", "--", "sections/model.tex"], ["commit", "-m", "A message"].
Reading the repository (status, diff, log, show, blame) is always allowed. A
command that changes it is put to the user first, unless they have allowed
git for this project; one that cannot be taken back (reset --hard, clean, a
forced push) is put to them every time. No shell: no pipes, no redirection,
one command per call. There is no editor: give a commit its message with -m.
Do not commit, push or pull unless the user asked for it; their own Commit,
Pull and Push buttons are beside the page.
""".strip()


def classify(args: list[str]) -> tuple[str | None, str]:
    """What kind of command this is, or ``None`` and why it is not run."""
    if not args or not all(isinstance(arg, str) and arg for arg in args):
        return None, "Give the command as a list of words, without the word git."
    command, rest = args[0], args[1:]
    if command == "git":
        return None, "Leave out the word git: the first word is the command, like status."
    if command.startswith("-"):
        return None, f"Options before the command ({command}) are not allowed here."
    for arg in rest:
        name = arg.split("=", 1)[0]
        if (
            name in FORBIDDEN
            or (command == "rebase" and name == "-x")
            or (command == "grep" and arg.startswith("-O"))
        ):
            return None, f"{name} is not allowed here: it has git run another program, or leave the project."
    if command in READS:
        return READ, ""
    if command not in CHANGES:
        return None, (
            f"git {command} is not one of the commands allowed here. For anything else, "
            "tell the user the command to run in a terminal."
        )
    if command in LISTS and (rest[0] if rest else "") in LISTS[command]:
        return READ, ""
    gone = (
        command in ("clean", "restore", "rm")
        or any(arg in GONE_FOR_GOOD or arg.startswith("--force") for arg in rest)
        or (command == "stash" and rest[:1] in (["drop"], ["clear"]))
        or (command == "checkout" and ("--" in rest or "." in rest))
        or (command == "reflog" and rest[:1] in (["expire"], ["delete"]))
        or (command == "push" and any(arg.startswith("+") for arg in rest))
    )
    return (DESTROY if gone else CHANGE), ""


class GitAccess:
    """Whether the agent may run git here, asking when it must be asked."""

    def __init__(
        self,
        config: AppConfig,
        bus: EventBus,
        permissions: Permissions | None = None,
        changed: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.bus = bus
        # The same book of questions as the web's, so one answer route serves both.
        self.permissions = permissions or Permissions()
        # Told after a command that may have changed the repository.
        self.changed = changed

    # ----------------------------------------------------------------- mode

    @property
    def _file(self) -> Path:
        return self.config.state_dir / SETTINGS_FILE

    def mode(self) -> str:
        try:
            value = json.loads(self._file.read_text(encoding="utf-8")).get("git")
        except (OSError, ValueError, AttributeError):
            value = None
        return value if value in MODES else DEFAULT_MODE

    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"git is one of: {', '.join(MODES)}")
        try:
            kept = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = {}
        if not isinstance(kept, dict):
            kept = {}
        kept["git"] = mode
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
        self.bus.publish("git_mode", mode=mode)
        return mode

    # ------------------------------------------------------------------ gate

    def allow(self, turn_id: str | None, kind: str, command: str) -> str | None:
        """Whether a turn may run this now. ``None``: it may; otherwise what
        the agent is told instead. May wait for the author's answer."""
        mode = self.mode()
        if mode == NEVER:
            return (
                "The user has turned git off for the agent in this project. Tell them so; "
                "they can allow it from the model menu under the chat box."
            )
        if kind == READ or (mode == ALWAYS and kind == CHANGE):
            return None
        if not turn_id:
            return "Git is run only during a request the user is there for."
        declined = (
            "The user declined. Do not try again, by this command or another that does the "
            "same, unless they ask; say what you did not do, and carry on with the rest."
        )
        # A change is asked once for a reply; what cannot be undone, each time.
        once = kind == CHANGE
        what = "git" if once else f"git:{command}"
        with self.permissions.asking(turn_id, what):
            settled = self.permissions.settled(turn_id, what)
            if settled is not None:
                return None if settled else declined
            if once and self.mode() == ALWAYS:  # said meanwhile, to another question
                return None
            request_id = self.permissions.open(turn_id, command)
            self.bus.publish(
                "permission_requested",
                requestId=request_id,
                turnId=turn_id,
                action="git",
                command=command,
                destructive=not once,
            )
            answer = self.permissions.wait(request_id)
            self.bus.publish("permission_settled", requestId=request_id, answer=answer)
            if answer == ALLOW_ALWAYS and once:
                self.set_mode(ALWAYS)
                return None
            allowed = answer in (ALLOW, ALLOW_ALWAYS)
            if answer in ANSWERS:
                self.permissions.settle(turn_id, what, allowed)
            if allowed:
                return None
            if answer in ANSWERS:
                return declined
            return "The user did not answer whether git may be run, so it was not."

    # ------------------------------------------------------------------ tool

    def run(self, turn_id: str | None, args: Any) -> str:
        """The body of the ``git`` tool."""
        if isinstance(args, str):
            try:
                args = shlex.split(args)
            except ValueError:
                args = None
        if not isinstance(args, list):
            return "Not run: give `args` as a list of words, like [\"status\", \"--short\"]."
        args = [str(arg) for arg in args]
        kind, why = classify(args)
        if kind is None:
            return f"Not run: {why}"
        command = "git " + " ".join(shlex.quote(arg) for arg in args)
        refusal = self.allow(turn_id, kind, command)
        if refusal is not None:
            return refusal
        env = {**os.environ, **NON_INTERACTIVE, "GIT_EDITOR": "true", "GIT_PAGER": "cat", "PAGER": "cat"}
        try:
            result = subprocess.run(  # noqa: S603 - argv list, shell=False
                ["git", "--no-pager", *args],
                cwd=self.config.root,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=TIMEOUT,
                env=env,
                shell=False,
            )
        except FileNotFoundError:
            return "Not run: git is not installed, or not on PATH."
        except subprocess.TimeoutExpired:
            return f"{command} did not finish within {TIMEOUT} seconds and was stopped."
        finally:
            if kind != READ and self.changed is not None:
                try:
                    self.changed()
                except Exception:  # noqa: BLE001 - the command's own answer matters more
                    pass
        out = "\n".join(part.strip("\n") for part in (result.stdout, result.stderr) if part.strip())
        if len(out) > MAX_OUTPUT:
            out = out[:MAX_OUTPUT] + "\n[The output is longer; this is its start. Narrow the command.]"
        head = f"$ {command}" + ("" if result.returncode == 0 else f"\n(exit status {result.returncode})")
        return f"{head}\n{out}" if out else f"{head}\n(no output)"
