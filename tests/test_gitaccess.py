"""The agent running git: what is read freely, what is asked for, what is refused."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from texai.config import AppConfig
from texai.events import EventBus
from texai.gitaccess import CHANGE, DESTROY, READ, GitAccess, classify

from test_git import config, init_repo, run, workspace  # noqa: F401


@pytest.mark.parametrize(
    "args, kind",
    [
        (["status", "--short"], READ),
        (["log", "--oneline", "-5"], READ),
        (["diff", "HEAD~1", "--", "main.tex"], READ),
        (["blame", "main.tex"], READ),
        (["branch"], READ),
        (["branch", "-a"], READ),
        (["stash", "list"], READ),
        (["remote", "-v"], READ),
        (["add", "main.tex"], CHANGE),
        (["commit", "-m", "A message"], CHANGE),
        (["switch", "-c", "draft"], CHANGE),
        (["branch", "draft"], CHANGE),
        (["stash"], CHANGE),
        (["pull", "--rebase"], CHANGE),
        (["push"], CHANGE),
        (["reset", "HEAD~1"], CHANGE),
        (["reset", "--hard", "HEAD~1"], DESTROY),
        (["clean", "-n"], DESTROY),
        (["push", "--force-with-lease"], DESTROY),
        (["push", "origin", "+main"], DESTROY),
        (["branch", "-D", "draft"], DESTROY),
        (["stash", "drop"], DESTROY),
        (["checkout", "--", "main.tex"], DESTROY),
        (["restore", "main.tex"], DESTROY),
    ],
)
def test_what_kind_of_command_it_is(args: list[str], kind: str):
    assert classify(args) == (kind, "")


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["git", "status"],
        ["-c", "core.pager=sh", "log"],
        ["-C", "/", "status"],
        ["config", "alias.x", "!sh"],
        ["clone", "https://example.org/x"],
        ["submodule", "foreach", "sh"],
        ["rebase", "--exec", "sh", "main"],
        ["rebase", "-x", "sh", "main"],
        ["fetch", "--upload-pack=sh", "origin"],
        ["diff", "--no-index", "/etc/passwd", "main.tex"],
        ["log", "--output=/tmp/x"],
        ["grep", "-Osh", "x"],
        ["status", ""],
        ["lg"],
    ],
)
def test_what_is_never_run(args: list[str]):
    kind, why = classify(args)
    assert kind is None and why


class Asked:
    """Someone at the page: answers the next question the way it was told to."""

    def __init__(self, access: GitAccess, bus: EventBus) -> None:
        self.access, self.seen = access, []
        self.queue = bus.subscribe()

    def answer(self, with_: str) -> threading.Thread:
        def wait() -> None:
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    event = self.queue.get_nowait()
                except Exception:  # noqa: BLE001 - nothing asked yet
                    time.sleep(0.01)
                    continue
                if event.type == "permission_requested":
                    self.seen.append(event.data)
                    self.access.permissions.answer(event.data["requestId"], with_)
                    return

        thread = threading.Thread(target=wait)
        thread.start()
        return thread


@pytest.fixture()
def access(config: AppConfig) -> GitAccess:
    return GitAccess(config, EventBus())


def test_reading_is_not_asked_for(access: GitAccess, config: AppConfig):
    out = access.run("t1", ["log", "--oneline", "-1"])
    assert out.startswith("$ git log --oneline -1\n") and "initial" in out
    # Given as one string, by an agent that did not read the schema.
    assert "initial" in access.run("t1", "log --oneline -1")
    assert access.run("t1", ["nonsense"]).startswith("Not run:")
    assert "exit status" in access.run("t1", ["show", "no-such-commit"])


def test_a_change_is_asked_for_once_for_a_reply(access: GitAccess, config: AppConfig, workspace: Path):
    (config.root / "new.tex").write_text("x\n")
    asked = Asked(access, access.bus)
    waiting = asked.answer("allow")
    out = access.run("t1", ["add", "new.tex"])
    waiting.join()

    assert asked.seen == [
        {"requestId": asked.seen[0]["requestId"], "turnId": "t1", "action": "git",
         "command": "git add new.tex", "destructive": False}
    ]
    assert "paper/new.tex" in run("git", "diff", "--cached", "--name-only", cwd=workspace).stdout
    assert out.startswith("$ git add new.tex")
    # The rest of that reply does not ask again; another reply does, and is told no.
    assert access.run("t1", ["commit", "-m", "New file"]).startswith("$ git commit -m 'New file'")
    waiting = asked.answer("deny")
    assert "declined" in access.run("t2", ["commit", "--allow-empty", "-m", "x"])
    waiting.join()
    assert run("git", "log", "--format=%s", "-1", cwd=workspace).stdout.strip() == "New file"


def test_always_and_never(access: GitAccess, config: AppConfig, workspace: Path):
    assert access.mode() == "ask"
    asked = Asked(access, access.bus)
    waiting = asked.answer("always")
    access.run("t1", ["commit", "--allow-empty", "-m", "one"])
    waiting.join()
    assert access.mode() == "always"
    # No one is there to answer, and no one is asked.
    assert access.run("t9", ["commit", "--allow-empty", "-m", "two"]).startswith("$ git commit")

    # What cannot be undone is asked for all the same, each time, and "always" is not on offer.
    waiting = asked.answer("allow")
    assert access.run("t9", ["reset", "--hard", "HEAD~1"]).startswith("$ git reset --hard")
    waiting.join()
    assert asked.seen[-1]["destructive"] is True and asked.seen[-1]["command"] == "git reset --hard 'HEAD~1'"
    waiting = asked.answer("deny")
    assert "declined" in access.run("t9", ["clean", "-fd"])
    waiting.join()
    assert access.mode() == "always"

    access.set_mode("never")
    assert "turned git off" in access.run("t9", ["status"])
    assert run("git", "log", "--format=%s", "-1", cwd=workspace).stdout.strip() == "one"


def test_the_page_is_told_when_the_repository_may_have_changed(config: AppConfig):
    told = []
    access = GitAccess(config, EventBus(), changed=lambda: told.append(1))
    access.set_mode("always")
    access.run("t1", ["status"])
    assert told == []
    access.run("t1", ["commit", "--allow-empty", "-m", "x"])
    assert told == [1]
