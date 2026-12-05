"""`texai serve` from the command line: what it listens on, and what it asks for."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from texai import cli
from texai.cli import build_serve_parser, main

NAME = "box.tail.ts.net"


@pytest.fixture()
def papers(tmp_path: Path, monkeypatch) -> Path:
    # The machine's own list and token are not this test's to touch.
    monkeypatch.setenv("TEXAI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("TEXAI_TOKEN", raising=False)
    monkeypatch.setattr(cli, "agent_status", lambda kind: (True, None))
    monkeypatch.setattr(cli, "doctor_checks", lambda *args: [])
    base = tmp_path / "papers"
    (base / "alpha").mkdir(parents=True)
    (base / "alpha" / "main.tex").write_text("\\documentclass{article}\n")
    return base.resolve()


@pytest.fixture()
def served(monkeypatch) -> list:
    """Stands in for the server running: what would have been served, and where."""
    import uvicorn

    servers: list = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self: servers.append(self.config))
    return servers


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_serve_starts_the_page_of_workspaces(papers: Path, served: list, capsys, tmp_path: Path):
    port = free_port()
    assert main(["serve", str(papers), "--port", str(port), "--no-update-check"]) == 0
    config = served[0]
    assert (config.host, config.port) == ("127.0.0.1", port)
    hub = config.app.state.hub
    assert hub.registry.base == papers
    assert hub.registry.path == tmp_path / "config" / "workspaces.json"

    out = capsys.readouterr().out
    assert f"under:      {papers}" in out
    assert f"address:    http://127.0.0.1:{port}/\n" in out
    # On this machine alone there is no token, and none is made.
    assert hub.access.token is None and "token:" not in out
    assert not (tmp_path / "config" / "token").exists()


def test_the_directory_defaults_to_where_it_is_run(papers: Path, served: list, monkeypatch):
    monkeypatch.chdir(papers)
    assert main(["serve", "--port", str(free_port()), "--no-update-check"]) == 0
    assert served[0].app.state.hub.registry.base == papers


def test_a_name_it_is_reached_by_brings_a_token_that_lasts(
    papers: Path, served: list, capsys, tmp_path: Path
):
    args = ["serve", str(papers), "--port", str(free_port()), "--allow-host", NAME,
            "--no-update-check"]
    assert main(args) == 0
    first = served[0].app.state.hub.access
    assert first.token and first.loopback and NAME in first.names
    out = capsys.readouterr().out
    assert f"?token={first.token}" in out and f"also at:    {NAME}" in out

    # Started again, it is the same token: a device that signed in stays in.
    assert main(args) == 0
    assert served[1].app.state.hub.access.token == first.token
    assert (tmp_path / "config" / "token").read_text().strip() == first.token


def test_a_token_of_ones_own_is_taken_from_the_environment(papers: Path, served: list, monkeypatch, capsys):
    monkeypatch.setenv("TEXAI_TOKEN", "correct horse battery staple")
    assert main(["serve", str(papers), "--port", str(free_port()), "--allow-host", NAME]) == 0
    assert served[0].app.state.hub.access.token == "correct horse battery staple"

    monkeypatch.setenv("TEXAI_TOKEN", "short")
    assert main(["serve", str(papers), "--port", str(free_port()), "--allow-host", NAME]) == 2
    assert "too short" in capsys.readouterr().err


def test_no_token_is_said_out_loud(papers: Path, served: list, capsys):
    assert main(["serve", str(papers), "--port", str(free_port()), "--allow-host", NAME,
                 "--no-token", "--no-update-check"]) == 0
    assert served[0].app.state.hub.access.token is None
    assert "no access token" in capsys.readouterr().err


def test_the_port_asked_for_or_none(papers: Path, served: list):
    """A bookmarked server must not come up one port along."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        with pytest.raises(SystemExit) as stopped:
            main(["serve", str(papers), "--port", str(port)])
        assert f"port {port} on 127.0.0.1 is taken" in str(stopped.value)
    assert served == []


def test_what_is_given_to_every_workspace(papers: Path, served: list):
    assert main(["serve", str(papers), "--port", str(free_port()), "--model", "opus",
                 "--effort", "low", "--no-quick", "--no-update-check"]) == 0
    settings = served[0].app.state.hub.settings
    assert (settings.agent, settings.model, settings.effort) == ("claude", "opus", "low")
    assert settings.quick is False and settings.update_check is None

    with pytest.raises(SystemExit):
        build_serve_parser().parse_args(["--agent", "gemini"])
    with pytest.raises(SystemExit):
        main(["serve", str(papers), "--effort", "enormous"])


def test_a_directory_that_is_not_there_is_refused(papers: Path, served: list, capsys):
    assert main(["serve", str(papers / "nowhere")]) == 2
    assert "not a directory" in capsys.readouterr().err
    assert served == []


def test_a_file_called_serve_is_still_a_document(tmp_path: Path, monkeypatch, capsys):
    """`texai serve` is the server only where there is nothing of that name to open."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "serve").mkdir()
    assert main(["serve"]) == 2
    assert "no LaTeX document" in capsys.readouterr().err
