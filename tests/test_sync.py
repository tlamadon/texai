"""A project kept in step with its remote: pulling by itself, and sending too."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai import git as G
from texai.config import AppConfig
from texai.proposals import proposals_in
from texai.server import create_app
from texai.sync import SyncSetting, settled

from test_git import config, init_bare, init_repo, peer, publish, run, with_remote, workspace  # noqa: F401


def aged(path: Path, seconds: float = 600) -> None:
    """As if it had been left alone for a while."""
    then = time.time() - seconds
    os.utime(path, (then, then))


@pytest.fixture()
def paper(workspace: Path, peer: Path) -> AppConfig:
    """An Overleaf clone as texai sees one: the repository is the project."""
    config = AppConfig.create(workspace, workspace / "paper" / "main.pdf")
    (peer / "paper" / "main.tex").write_text("one\n\ntwo\n\nthree\n")
    publish(peer)
    G.pull_rebase(config)
    return config


def test_the_setting_is_kept_with_the_project(paper: AppConfig):
    setting = SyncSetting(paper)
    assert setting.mode() == "off"
    assert setting.set_mode("pull") == "pull" and SyncSetting(paper).mode() == "pull"
    with pytest.raises(ValueError):
        setting.set_mode("sometimes")
    # Beside the other settings of the project, not over them.
    (paper.state_dir / "settings.json").write_text('{"web": "never", "sync": "both"}')
    setting.set_mode("off")
    assert '"web": "never"' in (paper.state_dir / "settings.json").read_text()


def test_work_is_sent_once_it_has_been_left_alone(paper: AppConfig):
    (paper.root / "paper" / "main.tex").write_text("still typing\n")
    assert not settled(paper, G.probe(paper))
    aged(paper.root / "paper" / "main.tex")
    assert settled(paper, G.probe(paper))
    (paper.root / "paper" / "main.tex").unlink()
    assert settled(paper, G.probe(paper))  # a file removed is not being written


def test_choosing_it_from_the_page(paper: AppConfig, workspace: Path):
    client = TestClient(create_app(paper), base_url="http://127.0.0.1")
    assert client.get("/api/git/status").json()["sync"] == "off"
    assert client.post("/api/git/sync", json={"mode": "sometimes"}).status_code == 422

    (workspace / "paper" / "main.aux").write_text("x")
    (workspace / "paper" / "main.pdf").unlink()
    run("git", "rm", "-q", "--cached", "paper/main.pdf", cwd=workspace)
    run("git", "commit", "-qm", "the PDF is not kept", cwd=workspace)
    (workspace / "paper" / "main.pdf").write_bytes(b"%PDF built here\n")
    done = client.post("/api/git/sync", json={"mode": "both"}).json()
    assert done["status"]["sync"] == "both"
    # Sending by itself never sends what a build made.
    assert [f["path"] for f in done["status"]["files"]] == []

    assert client.post("/api/git/sync", json={"mode": "off"}).json()["status"]["sync"] == "off"


def test_not_without_a_remote(config: AppConfig):
    client = TestClient(create_app(config), base_url="http://127.0.0.1")
    refused = client.post("/api/git/sync", json={"mode": "pull"})
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "no_upstream"
    assert client.post("/api/git/sync", json={"mode": "off"}).status_code == 200


def notes(app) -> list[tuple[str, bool]]:
    return [
        (event.data["note"], bool(event.data.get("failed")))
        for event in app.state.bus.since(0)
        if event.type == "git_changed" and event.data.get("note")
    ]


async def test_pulling_by_itself(paper: AppConfig, workspace: Path, peer: Path):
    app = create_app(paper)
    step = app.state.keep_in_step

    (peer / "paper" / "main.tex").write_text("one\n\ntwo, as they have it\n\nthree\n")
    publish(peer)
    G.fetch_remote(paper, force=True)
    await step()  # off: nothing is done unasked
    assert G.probe(paper).behind == 1 and notes(app) == []

    SyncSetting(paper).set_mode("pull")
    (workspace / "paper" / "main.tex").write_text("one, as I have it\n\ntwo\n\nthree\n")
    await step()
    assert G.probe(paper).behind == 0
    assert (workspace / "paper" / "main.tex").read_text() == "one, as I have it\n\ntwo, as they have it\n\nthree\n"
    assert notes(app) == [("Pulled 1 new commit from origin/main.", False)]
    # Pulling only: my line is still mine to commit.
    aged(workspace / "paper" / "main.tex")
    await step()
    assert G.probe(paper).dirty == 1 and G.probe(paper).ahead == 0


async def test_lines_both_changed_are_settled_as_for_the_button(paper: AppConfig, workspace: Path, peer: Path):
    app = create_app(paper)
    SyncSetting(paper).set_mode("pull")
    (peer / "paper" / "main.tex").write_text("one\n\ntwo, as they have it\n\nthree\n")
    publish(peer)
    G.fetch_remote(paper, force=True)
    (workspace / "paper" / "main.tex").write_text("one\n\ntwo, as I have it\n\nthree\n")

    await app.state.keep_in_step()

    text = (workspace / "paper" / "main.tex").read_text()
    (choice,) = proposals_in(text)
    assert choice.original == "two, as I have it" and choice.options[0]["text"] == "two, as they have it"
    ((note, failed),) = notes(app)
    assert "1 passage had been changed on both sides" in note and not failed


async def test_what_cannot_be_pulled_is_said_once(paper: AppConfig, workspace: Path, peer: Path):
    app = create_app(paper)
    SyncSetting(paper).set_mode("pull")
    (peer / "paper" / "main.pdf").write_bytes(b"%PDF\x00theirs\n")
    publish(peer)
    G.fetch_remote(paper, force=True)
    (workspace / "paper" / "main.pdf").write_bytes(b"%PDF\x00mine\n")

    await app.state.keep_in_step()
    await app.state.keep_in_step()

    ((note, failed),) = notes(app)
    assert failed and "Could not pull by itself" in note and "main.pdf" in note
    assert (workspace / "paper" / "main.pdf").read_bytes() == b"%PDF\x00mine\n"
    # Something new on the remote, and it is tried again.
    (peer / "paper" / "other.tex").write_text("x\n")
    publish(peer)
    G.fetch_remote(paper, force=True)
    await app.state.keep_in_step()
    assert len(notes(app)) == 2


async def test_sending_too(paper: AppConfig, workspace: Path, peer: Path, with_remote: Path):
    app = create_app(paper)
    step = app.state.keep_in_step
    SyncSetting(paper).set_mode("both")
    mine = workspace / "paper" / "main.tex"

    mine.write_text("one, as I have it\n\ntwo\n\nthree\n")
    await step()
    assert G.probe(paper).dirty == 1  # still being written: not sent

    aged(mine)
    await step()
    status = G.probe(paper)
    assert status.dirty == 0 and status.ahead == 0
    assert run("git", "log", "--format=%s", "-1", cwd=with_remote).stdout.strip() == "Update paper/main.tex"
    assert notes(app) == [("Pushed 1 commit to origin/main.", False)]

    # What they push meanwhile comes in first; then mine goes out on top of it.
    run("git", "pull", "-q", cwd=peer)
    (peer / "paper" / "main.tex").write_text("one, as I have it\n\ntwo\n\nthree, as they have it\n")
    publish(peer)
    G.fetch_remote(paper, force=True)
    mine.write_text("one, as I have it now\n\ntwo\n\nthree\n")
    aged(mine)
    await step()
    assert "three, as they have it" in mine.read_text() and G.probe(paper).dirty == 1
    aged(mine)
    await step()
    assert G.probe(paper).dirty == 0 and G.probe(paper).ahead == 0
    assert run("git", "show", "HEAD:paper/main.tex", cwd=with_remote).stdout == (
        "one, as I have it now\n\ntwo\n\nthree, as they have it\n"
    )
