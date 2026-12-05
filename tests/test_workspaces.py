"""The list of workspaces `texai serve` keeps: what can be made one, and what
is remembered of it."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from texai.workspaces import Registry, WorkspaceError, config_dir, stored_token

DOCUMENT = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n"


def paper(directory: Path, name: str = "main.tex") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(DOCUMENT)
    return directory


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    base = (tmp_path / "papers").resolve()
    paper(base / "alpha")
    paper(base / "beta", "beta.tex")
    paper(base / "drafts" / "note", "note.tex")
    (base / "empty").mkdir()
    (base / ".git").mkdir()
    return base


@pytest.fixture()
def registry(base: Path, tmp_path: Path) -> Registry:
    return Registry(base, tmp_path / "config" / "workspaces.json")


# ---------------------------------------------------------------- making one


def test_a_directory_with_one_document_becomes_a_workspace(registry: Registry, base: Path):
    workspace = registry.create("alpha")
    assert (workspace.id, workspace.name) == ("alpha", "alpha")
    assert workspace.root == base / "alpha" and workspace.document == base / "alpha" / "main.tex"
    assert [w.id for w in registry.list()] == ["alpha"]
    # And it is on disk, for the next start.
    assert [w.id for w in Registry(base, registry.path).list()] == ["alpha"]


def test_a_tex_file_can_be_named_itself(registry: Registry, base: Path):
    workspace = registry.create("drafts/note/note.tex", name="  The   note ")
    assert workspace.name == "The note" and workspace.id == "the-note"
    assert workspace.root == base / "drafts" / "note"


def test_nothing_outside_the_servers_directory_can_be_made_one(
    registry: Registry, base: Path, tmp_path: Path
):
    outside = paper(tmp_path / "elsewhere")
    for path in ("..", "../elsewhere", str(outside), "/etc"):
        with pytest.raises(WorkspaceError) as refused:
            registry.create(path)
        assert refused.value.code == "outside" and refused.value.status == 403
    # A link that leads out is out, whatever it is called inside.
    (base / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(WorkspaceError) as refused:
        registry.create("linked")
    assert refused.value.code == "outside"
    assert registry.list() == []


def test_a_directory_with_no_document_says_so(registry: Registry):
    with pytest.raises(WorkspaceError) as refused:
        registry.create("empty")
    assert refused.value.code == "no_document" and "no LaTeX document" in str(refused.value)
    with pytest.raises(WorkspaceError) as refused:
        registry.create("nowhere")
    assert refused.value.code == "no_such_path"


def test_several_documents_are_offered_to_choose_from(registry: Registry, base: Path):
    paper(base / "both", "paper.tex")
    paper(base / "both", "slides.tex")
    with pytest.raises(WorkspaceError) as refused:
        registry.create("both")
    assert refused.value.code == "several_documents"
    assert refused.value.extra["documents"] == ["paper.tex", "slides.tex"]

    workspace = registry.create("both", document="slides.tex")
    assert workspace.document == base / "both" / "slides.tex"
    # The name given has to be a document of that directory, and nothing else.
    with pytest.raises(WorkspaceError):
        registry.create("alpha", document="../beta/beta.tex")


def test_main_tex_is_the_document_where_there_are_several(registry: Registry, base: Path):
    paper(base / "alpha", "appendix.tex")
    assert registry.create("alpha").document.name == "main.tex"


def test_one_directory_is_one_workspace(registry: Registry):
    first = registry.create("alpha")
    with pytest.raises(WorkspaceError) as refused:
        registry.create("alpha/main.tex")
    assert refused.value.code == "exists" and refused.value.extra["workspace"] == first.id


def test_two_of_a_name_get_addresses_of_their_own(registry: Registry):
    registry.create("alpha", name="Paper")
    assert registry.create("beta", name="Paper").id == "paper-2"
    assert registry.create("drafts/note", name="  ").id == "note"
    # A name with nothing an address can use still gets one.
    registry.forget("note")
    assert registry.create("drafts/note", name="…").id == "workspace"


# ---------------------------------------------------------------- keeping them


def test_rename_keeps_the_address(registry: Registry):
    registry.create("alpha")
    renamed = registry.rename("alpha", "  Wage   dispersion ")
    assert (renamed.id, renamed.name) == ("alpha", "Wage dispersion")
    with pytest.raises(WorkspaceError) as refused:
        registry.rename("alpha", "   ")
    assert refused.value.code == "no_name"


def test_the_one_worked_in_latest_comes_first(registry: Registry, monkeypatch):
    clock = iter(range(100, 200))
    monkeypatch.setattr("texai.workspaces.time.time", lambda: float(next(clock)))
    registry.create("alpha")
    registry.create("beta")
    assert [w.id for w in registry.list()] == ["beta", "alpha"]
    registry.touch("alpha")
    assert [w.id for w in registry.list()] == ["alpha", "beta"]


def test_put_away_is_kept_and_going_to_it_brings_it_back(registry: Registry):
    registry.create("alpha")
    assert registry.put_away("alpha", True).put_away is True
    assert registry.get("alpha").put_away is True
    assert registry.touch("alpha").put_away is False


def test_forgetting_deletes_no_file(registry: Registry, base: Path):
    registry.create("alpha")
    (base / "alpha" / ".texai").mkdir()
    (base / "alpha" / ".texai" / "sessions.json").write_text("{}")
    registry.forget("alpha")
    assert registry.list() == []
    assert (base / "alpha" / "main.tex").is_file()
    assert (base / "alpha" / ".texai" / "sessions.json").is_file()
    with pytest.raises(WorkspaceError) as refused:
        registry.get("alpha")
    assert refused.value.code == "unknown_workspace" and refused.value.status == 404


def test_a_server_sees_only_what_is_under_its_own_directory(
    registry: Registry, base: Path, tmp_path: Path
):
    registry.create("alpha")
    other_base = paper(tmp_path / "other" / "gamma").parent
    other = Registry(other_base, registry.path)
    other.create("gamma")

    assert [w.id for w in registry.list()] == ["alpha"]
    assert [w.id for w in other.list()] == ["gamma"]
    with pytest.raises(WorkspaceError):
        registry.get("gamma")
    with pytest.raises(WorkspaceError):
        registry.forget("gamma")
    # One file for the machine: a change by one server keeps the other's.
    registry.rename("alpha", "A")
    assert [w.id for w in other.list()] == ["gamma"]


def test_options_written_by_hand_survive_a_change(registry: Registry):
    registry.create("alpha")
    data = json.loads(registry.path.read_text())
    data["workspaces"][0].update({"build_cmd": "make pdf", "model": "opus", "nonsense": 3})
    registry.path.write_text(json.dumps(data))

    assert registry.get("alpha").options == {"build_cmd": "make pdf", "model": "opus"}
    registry.rename("alpha", "Alpha")
    assert registry.get("alpha").options == {"build_cmd": "make pdf", "model": "opus"}


def test_a_broken_file_is_an_empty_list_not_a_crash(registry: Registry):
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text("{ not json")
    assert registry.list() == []
    registry.path.write_text(json.dumps({"workspaces": [3, {"id": "x"}, {"id": "../up",
        "document": "/a/b.tex", "root": "/a"}, {"id": "ok", "document": "rel.tex", "root": "/a"}]}))
    assert registry.list() == []
    assert registry.create("alpha").id == "alpha"


def test_a_document_that_has_gone_is_said_when_it_is_opened(registry: Registry, base: Path):
    workspace = registry.create("alpha")
    (base / "alpha" / "main.tex").unlink()
    with pytest.raises(WorkspaceError) as refused:
        workspace.layout()
    assert refused.value.code == "document_gone"


# ---------------------------------------------------------------- browsing


def test_browsing_lists_directories_and_the_documents_in_them(registry: Registry, base: Path):
    registry.create("alpha")
    top = registry.browse("")
    assert top["path"] == "" and top["parent"] is None and top["documents"] == []
    listed = {d["name"]: d for d in top["dirs"]}
    # Hidden directories are no place for a paper.
    assert list(listed) == ["alpha", "beta", "drafts", "empty"]
    assert listed["alpha"] == {
        "name": "alpha", "path": "alpha", "documents": ["main.tex"], "workspace": "alpha"
    }
    assert listed["beta"]["documents"] == ["beta.tex"] and listed["beta"]["workspace"] is None
    assert listed["drafts"]["documents"] == []

    deeper = registry.browse("drafts/note")
    assert deeper["documents"] == ["note.tex"] and deeper["parent"] == "drafts"
    assert registry.browse("drafts")["parent"] == ""


def test_browsing_stays_under_the_servers_directory(registry: Registry, base: Path, tmp_path: Path):
    with pytest.raises(WorkspaceError) as refused:
        registry.browse("..")
    assert refused.value.code == "outside"
    paper(tmp_path / "elsewhere")
    (base / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    assert "linked" not in [d["name"] for d in registry.browse("")["dirs"]]
    with pytest.raises(WorkspaceError):
        registry.browse("alpha/main.tex")


# ---------------------------------------------------------------- the token


def test_the_token_is_made_once_and_kept_closed(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TEXAI_TOKEN", raising=False)
    first = stored_token(tmp_path / "config")
    assert len(first) >= 20
    assert stored_token(tmp_path / "config") == first
    mode = stat.S_IMODE((tmp_path / "config" / "token").stat().st_mode)
    assert mode == 0o600


def test_a_token_in_the_environment_is_the_token(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEXAI_TOKEN", "correct horse battery")
    assert stored_token(tmp_path / "config") == "correct horse battery"
    assert not (tmp_path / "config" / "token").exists()
    monkeypatch.setenv("TEXAI_TOKEN", "short")
    with pytest.raises(WorkspaceError) as refused:
        stored_token(tmp_path / "config")
    assert refused.value.code == "weak_token"


def test_where_the_machines_own_things_are_kept(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEXAI_CONFIG_DIR", str(tmp_path / "mine"))
    assert config_dir() == tmp_path / "mine"
    monkeypatch.delenv("TEXAI_CONFIG_DIR")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config_dir() == tmp_path / "xdg" / "texai"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config_dir() == Path.home() / ".config" / "texai"
