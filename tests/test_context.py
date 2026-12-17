"""Context folders: what a project draws on that is outside it."""

from __future__ import annotations

from pathlib import Path

import claude_agent_sdk
import pytest
from fastapi.testclient import TestClient

from texai import agent as agent_module
from texai import context
from texai.agent import AgentSession, keep_to_project
from texai.config import AppConfig
from texai.events import EventBus
from texai.papers import read_paper
from texai.provenance import resolve_source
from texai.server import create_app

from test_papers import PAGES, make_pdf


@pytest.fixture()
def world(tmp_path: Path) -> Path:
    world = tmp_path.resolve()
    project = world / "project"
    project.mkdir()
    (project / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nhi\n\\end{document}\n")
    (project / "main.pdf").write_bytes(make_pdf(["main"]))
    (world / "library").mkdir()
    (world / "library" / "smith2019.pdf").write_bytes(make_pdf(PAGES))
    (world / "Replication Code" / "src").mkdir(parents=True)
    (world / "Replication Code" / "src" / "estimate.py").write_text("a = 1\nb = 2\nc = 3\n")
    (world / "Replication Code" / ".env").write_text("SECRET=1\n")
    return world


@pytest.fixture()
def config(world: Path) -> AppConfig:
    return AppConfig.create(world / "project", world / "project" / "main.pdf")


def test_a_folder_is_added_under_a_name_and_taken_away(world: Path, config: AppConfig):
    root = config.root
    assert context.folders(root) == []
    library = context.add(root, str(world / "library"))
    code = context.add(root, str(world / "Replication Code"))
    assert (library.name, code.name) == ("library", "replication-code")
    assert [f.path for f in context.folders(root)] == [world / "library", world / "Replication Code"]
    # Kept with texai's own state, which git is told to leave alone.
    assert (root / ".texai" / "context.json").is_file()

    with pytest.raises(context.ContextError) as twice:
        context.add(root, str(world / "library"))
    assert twice.value.code == "exists"
    assert context.add(root, str(world / "library" / ".."), name="everything").name == "everything"

    context.remove(root, "library")
    assert [f.name for f in context.folders(root)] == ["replication-code", "everything"]
    assert (world / "library" / "smith2019.pdf").is_file()
    with pytest.raises(context.ContextError):
        context.remove(root, "library")


def test_what_cannot_be_a_context_folder(world: Path, config: AppConfig):
    root = config.root
    (root / "sections").mkdir()
    for path, limit, code in [
        (str(world / "nowhere"), None, "no_such_folder"),
        (str(root / "sections"), None, "in_project"),
        (str(root), None, "in_project"),
        # As far as a server reaches, and no further.
        (str(world / "library"), world / "Replication Code", "outside"),
        ("  ", None, "no_path"),
    ]:
        with pytest.raises(context.ContextError) as refused:
            context.add(root, path, limit=limit)
        assert refused.value.code == code, path
    # Named from the limit down, where there is one.
    assert context.add(root, "library", limit=world).path == world / "library"


def test_a_file_in_one_is_named_by_the_folder_and_stays_in_it(world: Path, config: AppConfig):
    root = config.root
    context.add(root, str(world / "Replication Code"), name="code")
    found = context.resolve(root, "~code/src/estimate.py")
    assert found == world / "Replication Code" / "src" / "estimate.py"
    assert context.display(root, found) == "~code/src/estimate.py"
    assert context.display(root, world / "library" / "smith2019.pdf") is None
    for target in ("~code/../library/smith2019.pdf", "~code/.env", "~nothing/x.py"):
        with pytest.raises(context.ContextError):
            context.resolve(root, target)


def test_a_source_can_name_a_file_in_a_context_folder(world: Path, config: AppConfig):
    context.add(config.root, str(world / "Replication Code"), name="code")
    context.add(config.root, str(world / "library"))

    code = resolve_source(config, "~code/src/estimate.py:2-3")
    assert code["view"] == "text" and code["path"] == "~code/src/estimate.py"
    assert "b = 2" in code["text"]

    # A paper by its key: not in the project's papers/, so looked for there.
    paper = resolve_source(config, "@smith2019 p.2")
    assert paper["view"] == "pdf" and paper["path"] == "~library/smith2019.pdf"

    assert resolve_source(config, "~code/.env")["view"] == "missing"
    assert resolve_source(config, "~gone/x.py")["view"] == "missing"

    # And the page is given the file itself, by the same name.
    client = TestClient(create_app(config), base_url="http://127.0.0.1")
    served = client.get("/api/project-file", params={"path": "~library/smith2019.pdf"})
    assert served.status_code == 200 and served.content.startswith(b"%PDF")
    assert client.get("/api/project-file", params={"path": "~code/.env"}).status_code == 403
    assert client.get("/api/project-file", params={"path": "~code/../../x"}).status_code == 403


def test_read_paper_reads_from_a_context_folder(world: Path, config: AppConfig):
    context.add(config.root, str(world / "library"))
    by_key = read_paper(config, "@smith2019", find="the capital share is remarkably stable")
    assert "page 2" in by_key
    by_path = read_paper(config, "~library/smith2019.pdf", pages="1")
    assert "Introduction" in by_path and "~library/smith2019.pdf" in by_path


async def test_the_agent_can_read_them_and_is_told_of_them(world: Path, config: AppConfig, monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, options):
            seen["options"] = options

        async def connect(self):
            pass

    monkeypatch.setattr(claude_agent_sdk, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(agent_module, "sdk_status", lambda: (True, None))

    await AgentSession(config, EventBus()).start()
    bare = seen["options"]
    assert bare.add_dirs == [] and not bare.hooks
    assert "Context folders" not in bare.system_prompt["append"]

    context.add(config.root, str(world / "library"))
    await AgentSession(config, EventBus()).start()
    options = seen["options"]
    assert options.add_dirs == [str(world / "library")]
    said = options.system_prompt["append"]
    assert f"~library = {world / 'library'}" in said and "read-only" in said
    [gate] = options.hooks["PreToolUse"]
    assert gate.matcher == "Write|Edit|NotebookEdit"


async def test_nothing_outside_the_project_is_written_to(world: Path, config: AppConfig):
    gate = keep_to_project(config.root)

    async def asked(**tool_input):
        answer = await gate({"tool_input": tool_input}, None, None)
        return answer.get("hookSpecificOutput", {}).get("permissionDecision")

    assert await asked(file_path=str(config.root / "main.tex")) is None
    assert await asked(file_path="sections/new.tex") is None
    assert await asked(file_path=str(world / "library" / "notes.md")) == "deny"
    assert await asked(file_path=str(config.root / ".." / "library" / "x")) == "deny"
    assert await asked(notebook_path=str(world / "Replication Code" / "a.ipynb")) == "deny"
    assert await asked() == "deny"


def test_the_page_lists_adds_and_removes_them(world: Path, config: AppConfig):
    client = TestClient(create_app(config, context_limit=world), base_url="http://127.0.0.1")
    assert client.get("/api/context").json() == {"folders": [], "limit": str(world)}

    added = client.post("/api/context", json={"path": "library"})
    assert added.status_code == 200
    assert added.json()["folders"] == [
        {"name": "library", "path": str(world / "library"), "missing": False}
    ]
    refused = client.post("/api/context", json={"path": str(world.parent)})
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "outside"
    assert client.post("/api/context", json={"path": "library"}).status_code == 409

    assert client.delete("/api/context/library").json()["folders"] == []
    assert client.delete("/api/context/library").status_code == 404
