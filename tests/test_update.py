"""The update check: versions compared, PyPI asked rarely, failures silent."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai import __version__
from texai.server import create_app
from texai.config import AppConfig
from texai.update import FRESH_FOR, RETRY_AFTER, UpdateCheck, is_newer, upgrade_command


@pytest.fixture()
def config(tmp_path: Path) -> AppConfig:
    root = (tmp_path / "project").resolve()
    root.mkdir()
    (root / "main.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}\n")
    (root / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    return AppConfig.create(root, root / "main.pdf")


def test_only_a_later_plain_release_is_newer():
    assert is_newer("0.2.19", "0.2.18")
    assert is_newer("0.10.0", "0.9.9")  # numbers, not strings
    assert is_newer("1.0", "0.9.9")
    assert not is_newer("0.2.18", "0.2.18")
    assert not is_newer("0.2.17", "0.2.18")
    assert not is_newer(None, "0.2.18")
    assert not is_newer("0.3.0rc1", "0.2.18")  # unsure means no
    assert not is_newer("0.3.0", "0.2.18.dev0")


def test_the_upgrade_command_follows_the_install():
    assert upgrade_command("/home/a/.local/share/uv/tools/texai") == "uv tool upgrade texai"
    assert upgrade_command("/home/a/.cache/uv/archive-v0/abc") == "uvx texai@latest"
    assert upgrade_command("/home/a/.local/pipx/venvs/texai") == "pipx upgrade texai"
    assert upgrade_command("/home/a/paper/.venv") == "pip install -U texai"


async def test_pypi_is_asked_once_until_the_answer_is_stale():
    asked, now = [], [0.0]

    def fetch():
        asked.append(now[0])
        return "9.0.0"

    check = UpdateCheck("0.2.18", fetch=fetch, clock=lambda: now[0])
    first = await check.status()
    assert (first["available"], first["latest"], first["current"]) == (True, "9.0.0", "0.2.18")
    await check.status()
    assert len(asked) == 1
    now[0] = FRESH_FOR + 1
    await check.status()
    assert len(asked) == 2


async def test_a_failed_check_says_nothing_and_tries_again_later():
    now, calls = [0.0], []

    def fetch():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("offline")
        return "9.0.0"

    check = UpdateCheck("0.2.18", fetch=fetch, clock=lambda: now[0])
    assert (await check.status())["available"] is False
    assert (await check.status())["available"] is False and len(calls) == 1
    now[0] = RETRY_AFTER + 1
    assert (await check.status())["available"] is True


def test_the_api_reports_it_and_asks_nothing_when_switched_off(config):
    off = TestClient(create_app(config), base_url="http://127.0.0.1")
    assert off.get("/api/update").json() == {
        "current": __version__, "latest": None, "available": False, "command": None,
    }
    check = UpdateCheck("0.2.18", fetch=lambda: "0.3.0")
    on = TestClient(create_app(config, update_check=check), base_url="http://127.0.0.1")
    answer = on.get("/api/update").json()
    assert (answer["available"], answer["latest"]) == (True, "0.3.0") and answer["command"]


# ------------------------------------------------- updating under a launcher


class _Server:
    should_exit = False


async def test_an_update_is_asked_of_the_launcher_and_the_server_stops(tmp_path, monkeypatch):
    from texai.update import LAUNCHER_ENV, RESTART_CODE, Restart, apply_update

    monkeypatch.setenv(LAUNCHER_ENV, str(tmp_path))
    check = UpdateCheck("0.3.0", fetch=lambda: "0.3.1")
    restart = Restart()
    restart.server = _Server()
    assert (await check.status())["canApply"] is True

    done = await apply_update(check, restart, busy=lambda: False)

    assert done == {"ok": True, "from": "0.3.0", "to": "0.3.1"}
    assert (tmp_path / "want").read_text().strip() == "0.3.1"
    # Once the answer has gone out: the launcher reads this status as "start it".
    await asyncio.sleep(0.8)
    assert restart.server.should_exit is True and restart.code() == RESTART_CODE


@pytest.mark.parametrize(
    ("latest", "busy", "launcher", "code"),
    [
        ("0.3.1", False, False, "no_launcher"),  # under uvx: the click says how instead
        ("0.3.0", False, True, "up_to_date"),
        ("0.3.1", True, True, "agent_busy"),
    ],
)
async def test_an_update_that_cannot_be_made_says_why(
    tmp_path, monkeypatch, latest, busy, launcher, code
):
    from texai.update import LAUNCHER_ENV, Restart, UpdateRefused, apply_update

    if launcher:
        monkeypatch.setenv(LAUNCHER_ENV, str(tmp_path))
    else:
        monkeypatch.delenv(LAUNCHER_ENV, raising=False)
    restart = Restart()
    with pytest.raises(UpdateRefused) as refused:
        await apply_update(UpdateCheck("0.3.0", fetch=lambda: latest), restart, busy=lambda: busy)
    assert refused.value.code == code
    assert not (tmp_path / "want").exists() and restart.code() == 0


def test_without_a_launcher_the_click_only_says_how(monkeypatch):
    from texai.update import LAUNCHER_ENV

    monkeypatch.delenv(LAUNCHER_ENV, raising=False)
    status = asyncio.run(UpdateCheck("0.3.0", fetch=lambda: "0.3.1").status())
    assert status["available"] is True and status["canApply"] is False
