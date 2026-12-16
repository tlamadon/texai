"""A project on Overleaf, cloned to become a workspace."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai import overleaf
from texai.hub import Hub, Settings, create_hub
from texai.workspaces import Registry, WorkspaceError

PROJECT = "64f0c2a1b2c3d4e5f6a7b8c9"
DOC = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n"


def git(*args: str, cwd: Path) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env
    ).stdout


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    """What stands in for Overleaf: a repository with a paper in it."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "main.tex").write_text(DOC)
    git("add", ".", cwd=origin)
    git("commit", "-q", "-m", "a paper", cwd=origin)
    return origin


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    base = (tmp_path / "papers").resolve()
    base.mkdir()
    return base


@pytest.mark.parametrize(
    "given",
    [
        PROJECT,
        f"https://www.overleaf.com/project/{PROJECT}",
        f"https://www.overleaf.com/project/{PROJECT}/",
        f"www.overleaf.com/project/{PROJECT}?x=1",
        f"https://git.overleaf.com/{PROJECT}",
        f"https://git@git.overleaf.com/{PROJECT}",
        f"  git clone https://git.overleaf.com/{PROJECT} my-paper ",
    ],
)
def test_the_project_is_found_in_whatever_was_pasted(given: str):
    assert overleaf.project_id(given) == PROJECT


@pytest.mark.parametrize(
    "given",
    [
        "",
        "https://github.com/someone/paper",
        "https://evil.example/overleaf.com/project/" + PROJECT,
        "--upload-pack=touch /tmp/x",
        "ext::sh -c id",
        "https://www.overleaf.com/read/abcdefghijkl",
        "../../etc",
    ],
)
def test_nothing_but_an_overleaf_project_is_taken(given: str):
    with pytest.raises(WorkspaceError) as refused:
        overleaf.project_id(given)
    assert refused.value.code == "bad_project"


def test_the_folder_is_a_plain_name():
    assert overleaf.folder_name("  Wage  paper (v2) ", PROJECT) == "Wage paper -v2"
    assert overleaf.folder_name("../../x", PROJECT) == "x"
    assert overleaf.folder_name("..", PROJECT) == f"overleaf-{PROJECT[:8]}"
    assert overleaf.folder_name("", PROJECT) == f"overleaf-{PROJECT[:8]}"


def test_a_token_is_asked_for_when_none_is_kept(base: Path, tmp_path: Path, project: Path):
    with pytest.raises(WorkspaceError) as refused:
        overleaf.clone(base, PROJECT, "paper", directory=tmp_path / "config", address=str(project))
    assert refused.value.code == "token_needed"
    assert not (base / "paper").exists()


def test_cloning_keeps_the_token_out_of_the_project(base: Path, tmp_path: Path, project: Path):
    config = tmp_path / "con fig"
    token = "olp_notARealToken123"
    folder = overleaf.clone(base, PROJECT, "My paper", token, directory=config, address=str(project))
    assert folder == base / "My paper" and (folder / "main.tex").read_text() == DOC

    store = config / overleaf.CREDENTIALS_FILENAME
    assert token in store.read_text() and overleaf.GIT_HOST in store.read_text()
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert overleaf.has_token(config)

    # The clone knows where to look, and holds nothing of the token itself.
    assert token not in (folder / ".git" / "config").read_text()
    helpers = git(
        "config", "--local", "--get-all", f"credential.https://{overleaf.GIT_HOST}.helper", cwd=folder
    ).splitlines()
    assert helpers[0] == "" and str(store) in helpers[1]
    # And git, asked as a pull or a push would ask it, finds the token there.
    filled = subprocess.run(
        ["git", "credential", "fill"], cwd=folder, capture_output=True, text=True,
        input=f"protocol=https\nhost={overleaf.GIT_HOST}\n\n",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).stdout
    assert "username=git" in filled and f"password={token}" in filled

    # What building it here will write is left out of git, the PDF too, and
    # by nothing added to the project: Overleaf keeps neither.
    for name in ("main.aux", "main.log", "main.synctex.gz", "main.pdf"):
        (folder / name).write_text("x")
    (folder / "figure.pdf").write_text("x")
    assert git("status", "--porcelain", cwd=folder).split() == ["??", "figure.pdf"]
    assert not (folder / ".gitignore").exists()

    # The second project needs no token; the same name twice is refused.
    again = overleaf.clone(base, PROJECT, "Other", directory=config, address=str(project))
    assert again == base / "Other"
    with pytest.raises(WorkspaceError) as refused:
        overleaf.clone(base, PROJECT, "Other", directory=config, address=str(project))
    assert refused.value.code == "folder_exists" and (again / "main.tex").exists()


def test_a_clone_that_fails_leaves_nothing_behind(base: Path, tmp_path: Path):
    with pytest.raises(WorkspaceError) as refused:
        overleaf.clone(
            base, PROJECT, "paper", "a-token-of-some-kind", directory=tmp_path / "config",
            address=str(tmp_path / "nowhere"),
        )
    assert refused.value.code in {"clone_failed", "no_project"}
    assert list(base.iterdir()) == []


def test_what_overleaf_says_is_said_plainly():
    refused = overleaf._refusal("fatal: Authentication failed for 'https://…'", PROJECT, True)
    assert refused.code == "overleaf_refused" and "paid" in str(refused)
    assert overleaf._refusal("fatal: Authentication failed", PROJECT, False).code == "token_needed"
    assert overleaf._refusal("fatal: repository 'x' not found", PROJECT, True).code == "no_project"


# ---------------------------------------------------------------- the page


@pytest.fixture()
def client(base: Path, tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch):
    registry = Registry(base, tmp_path / "config" / "workspaces.json")
    real = overleaf.clone

    def local(*args, **kwargs):
        # No Overleaf here: the same clone, from the repository standing in for it.
        return real(*args, **kwargs, address=str(project))

    monkeypatch.setattr(overleaf, "clone", local)
    hub = Hub(registry, None, Settings(keep_fresh=False))
    with TestClient(create_hub(hub), base_url="http://127.0.0.1") as client:
        yield client


def test_a_project_becomes_a_workspace(client: TestClient, base: Path):
    assert client.get("/api/workspaces").json()["overleafToken"] is False
    made = client.post(
        "/api/workspaces/overleaf",
        json={"project": f"https://www.overleaf.com/project/{PROJECT}", "name": "Wage paper",
              "token": "olp_notARealToken123"},
    )
    assert made.status_code == 201, made.text
    workspace = made.json()["workspace"]
    assert workspace["name"] == "Wage paper" and workspace["path"] == "Wage paper"
    assert workspace["document"] == "main.tex"
    assert (base / "Wage paper" / ".git").is_dir()

    listing = client.get("/api/workspaces").json()
    assert listing["overleafToken"] is True
    assert [w["id"] for w in listing["workspaces"]] == [workspace["id"]]

    # Kept: the next one is cloned without it.
    second = client.post("/api/workspaces/overleaf", json={"project": PROJECT, "name": "Talk"})
    assert second.status_code == 201


def test_what_the_page_is_told_when_it_cannot(client: TestClient, base: Path, project: Path):
    missing = client.post("/api/workspaces/overleaf", json={"project": PROJECT, "name": "a"})
    assert missing.status_code == 403 and missing.json()["detail"]["error"] == "token_needed"
    bad = client.post("/api/workspaces/overleaf", json={"project": "github.com/a/b", "name": "a"})
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "bad_project"

    # Two documents and no main.tex: cloned, and the page is told where to choose.
    (project / "main.tex").rename(project / "paper.tex")
    (project / "slides.tex").write_text(DOC)
    git("add", "-A", cwd=project)
    git("commit", "-q", "-m", "two", cwd=project)
    two = client.post(
        "/api/workspaces/overleaf", json={"project": PROJECT, "name": "both", "token": "olp_abcdefgh"}
    )
    detail = two.json()["detail"]
    assert two.status_code == 409 and detail["error"] == "several_documents"
    assert detail["path"] == "both" and detail["documents"] == ["paper.tex", "slides.tex"]
    chosen = client.post("/api/workspaces", json={"path": "both", "document": "slides.tex"})
    assert chosen.status_code == 201
