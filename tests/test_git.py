"""Git integration, against real repositories.

Mocking git here would test the mock. These build actual repositories in
``tmp_path`` — including the case texai is usually in, where the project root is
a subdirectory of a larger repository.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from texai import git as G
from texai.config import AppConfig

pytestmark = pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git is not installed",
)


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=False)


def init_bare(path: Path, cwd: Path) -> None:
    """A bare remote whose HEAD is on main, whatever git defaults to here.

    Without this the remote's HEAD names init.defaultBranch — "master" on a
    stock git, "main" on many developers' machines — and cloning a repo whose
    HEAD points at a branch that was never pushed checks out nothing at all.
    """
    run("git", "init", "-q", "--bare", str(path), cwd=cwd)
    run("git", "symbolic-ref", "HEAD", "refs/heads/main", cwd=path)


def init_repo(path: Path) -> None:
    run("git", "init", "-q", "-b", "main", ".", cwd=path)
    run("git", "config", "user.email", "test@example.com", cwd=path)
    run("git", "config", "user.name", "Test", cwd=path)
    run("git", "config", "commit.gpgsign", "false", cwd=path)


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A repository whose root holds both the paper and unrelated files."""
    repo = tmp_path / "repo"
    (repo / "paper" / "sections").mkdir(parents=True)
    (repo / "elsewhere").mkdir()
    init_repo(repo)

    (repo / "paper" / "main.tex").write_text("\\documentclass{article}\n")
    (repo / "paper" / "main.pdf").write_bytes(b"%PDF-1.4\n")
    (repo / "elsewhere" / "notes.txt").write_text("not part of the paper\n")
    run("git", "add", "-A", cwd=repo)
    run("git", "commit", "-qm", "initial", cwd=repo)
    return repo


@pytest.fixture()
def config(workspace: Path) -> AppConfig:
    paper = workspace / "paper"
    return AppConfig.create(paper, paper / "main.pdf")


# ---------------------------------------------------------------- reading


def test_reports_a_clean_repository(config: AppConfig):
    status = G.probe(config)
    assert status.repo is True
    assert status.branch == "main"
    assert status.dirty == 0
    assert status.scoped is True  # the root is a subdirectory here
    assert status.upstream is None


def test_reports_no_repository(tmp_path: Path):
    solo = tmp_path / "solo"
    solo.mkdir()
    (solo / "main.pdf").write_bytes(b"%PDF")
    status = G.probe(AppConfig.create(solo, solo / "main.pdf"))

    assert status.repo is False
    assert "not inside a git repository" in (status.reason or "")
    assert status.dirty == 0


def test_counts_only_changes_under_the_root(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("\\documentclass{book}\n")
    (workspace / "paper" / "sections" / "model.tex").write_text("\\section{Model}\n")
    (workspace / "elsewhere" / "notes.txt").write_text("edited, but not mine to report\n")

    status = G.probe(config)

    assert status.dirty == 2
    assert sorted(f.path for f in status.files) == ["main.tex", "sections/model.tex"]
    assert all(not f.path.startswith("..") for f in status.files)


def test_untracked_directories_count_as_their_files(config: AppConfig, workspace: Path):
    new = workspace / "paper" / "appendix"
    new.mkdir()
    (new / "a.tex").write_text("a\n")
    (new / "b.tex").write_text("b\n")

    status = G.probe(config)

    assert status.dirty == 2
    assert sorted(f.path for f in status.files) == ["appendix/a.tex", "appendix/b.tex"]


def test_recognises_the_kinds_of_change(config: AppConfig, workspace: Path):
    paper = workspace / "paper"
    (paper / "keep.tex").write_text("keep\n")
    (paper / "gone.tex").write_text("gone\n")
    run("git", "add", "-A", cwd=workspace)
    run("git", "commit", "-qm", "add files", cwd=workspace)

    (paper / "keep.tex").write_text("changed\n")
    (paper / "gone.tex").unlink()
    (paper / "fresh.tex").write_text("fresh\n")

    states = {f.path: f.state for f in G.probe(config).files}
    assert states == {"keep.tex": "modified", "gone.tex": "deleted", "fresh.tex": "untracked"}


def test_a_rename_is_reported_under_its_new_name(config: AppConfig, workspace: Path):
    run("git", "mv", "paper/main.tex", "paper/renamed.tex", cwd=workspace)
    files = {f.path: f.state for f in G.probe(config).files}
    assert files == {"renamed.tex": "renamed"}


def test_the_root_being_the_repository_is_not_scoped(tmp_path: Path):
    repo = tmp_path / "flat"
    repo.mkdir()
    init_repo(repo)
    (repo / "main.tex").write_text("doc\n")
    (repo / "main.pdf").write_bytes(b"%PDF")
    run("git", "add", "-A", cwd=repo)
    run("git", "commit", "-qm", "initial", cwd=repo)

    status = G.probe(AppConfig.create(repo, repo / "main.pdf"))
    assert status.scoped is False


def test_the_diff_stays_inside_the_root(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("\\documentclass{book}\n")
    (workspace / "elsewhere" / "notes.txt").write_text("a secret change\n")
    (workspace / "paper" / "new.tex").write_text("new\n")

    diff = G.scoped_diff(config)

    assert "documentclass{book}" in diff
    assert "a secret change" not in diff
    assert "notes.txt" not in diff
    assert "new.tex" in diff  # untracked files appear by name


def test_the_diff_is_capped(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("x\n" * 20000)
    diff = G.scoped_diff(config, max_chars=500)
    assert len(diff) < 600
    assert "truncated" in diff


# ---------------------------------------------------------------- committing


def test_commit_takes_only_what_is_under_the_root(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("\\documentclass{book}\n")
    (workspace / "paper" / "sections" / "model.tex").write_text("\\section{Model}\n")
    # Staged, deliberately, outside the project root.
    (workspace / "elsewhere" / "notes.txt").write_text("mine, not yours\n")
    run("git", "add", "elsewhere/notes.txt", cwd=workspace)

    result = G.commit(config, "Rework the model")

    assert result["subject"] == "Rework the model"
    assert sorted(result["files"]) == ["main.tex", "sections/model.tex"]

    shown = run("git", "show", "--stat", "--name-only", "HEAD", cwd=workspace).stdout
    assert "paper/main.tex" in shown
    assert "paper/sections/model.tex" in shown
    assert "elsewhere/notes.txt" not in shown

    # And the outside work is still staged, exactly as it was left.
    assert "M  elsewhere/notes.txt" in run("git", "status", "--porcelain", cwd=workspace).stdout
    assert G.probe(config).dirty == 0


def test_commit_keeps_a_multi_line_message(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("changed\n")
    G.commit(config, "Tighten the argument\n\nDrop the hedging in the intro.")

    body = run("git", "log", "-1", "--pretty=%B", cwd=workspace).stdout
    assert "Tighten the argument" in body
    assert "Drop the hedging in the intro." in body


def test_commit_refuses_an_empty_message(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("changed\n")
    with pytest.raises(G.GitError, match="needs a message"):
        G.commit(config, "   ")


def test_commit_refuses_when_there_is_nothing_to_do(config: AppConfig):
    with pytest.raises(G.GitError, match="Nothing to commit"):
        G.commit(config, "empty")


def test_commit_refuses_an_absurd_message(config: AppConfig, workspace: Path):
    (workspace / "paper" / "main.tex").write_text("changed\n")
    with pytest.raises(G.GitError, match="too long"):
        G.commit(config, "x" * (G.MAX_MESSAGE_CHARS + 1))


def test_a_message_is_never_interpreted_as_a_shell_command(config: AppConfig, workspace: Path):
    """Messages go through argv, so shell metacharacters are just text."""
    (workspace / "paper" / "main.tex").write_text("changed\n")
    canary = workspace / "pwned.txt"

    G.commit(config, f"Fix $(touch {canary}) and `touch {canary}` and ; rm -rf /")

    assert not canary.exists()
    assert "rm -rf /" in run("git", "log", "-1", "--pretty=%B", cwd=workspace).stdout


def test_commit_refuses_while_conflicted(config: AppConfig, workspace: Path, monkeypatch):
    status = G.GitStatus(repo=True, files=[G.GitFile("main.tex", "conflicted", False)])
    monkeypatch.setattr(G, "probe", lambda _config: status)

    with pytest.raises(G.GitError, match="conflicts"):
        G.commit(config, "anything")


# ---------------------------------------------------------------- remotes


@pytest.fixture()
def with_remote(config: AppConfig, workspace: Path, tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    init_bare(remote, tmp_path)
    run("git", "remote", "add", "origin", str(remote), cwd=workspace)
    run("git", "push", "-q", "-u", "origin", "main", cwd=workspace)
    return remote


@pytest.fixture()
def peer(with_remote: Path, tmp_path: Path) -> Path:
    other = tmp_path / "peer"
    assert run("git", "clone", "-q", str(with_remote), str(other), cwd=tmp_path).returncode == 0
    run("git", "config", "user.email", "other@example.com", cwd=other)
    run("git", "config", "user.name", "Other", cwd=other)
    run("git", "config", "commit.gpgsign", "false", cwd=other)
    return other


def publish(other: Path) -> None:
    assert run("git", "add", "-A", cwd=other).returncode == 0
    assert run("git", "commit", "-qm", "upstream work", cwd=other).returncode == 0
    assert run("git", "push", "-q", "origin", "main", cwd=other).returncode == 0


def test_push_publishes_and_clears_the_ahead_count(config: AppConfig, workspace: Path, with_remote):
    (workspace / "paper" / "main.tex").write_text("changed\n")
    G.commit(config, "A change worth pushing")
    assert G.probe(config).ahead == 1

    G.push(config)

    assert G.probe(config).ahead == 0


def test_push_sets_an_upstream_when_there_is_one_remote(config: AppConfig, workspace: Path, tmp_path: Path):
    remote = tmp_path / "solo.git"
    init_bare(remote, tmp_path)
    run("git", "remote", "add", "origin", str(remote), cwd=workspace)
    assert G.probe(config).upstream is None

    G.push(config)

    assert G.probe(config).upstream == "origin/main"


def test_push_will_not_guess_between_remotes(config: AppConfig, workspace: Path, tmp_path: Path):
    for name in ("origin", "backup"):
        target = tmp_path / f"{name}.git"
        init_bare(target, tmp_path)
        run("git", "remote", "add", name, str(target), cwd=workspace)

    with pytest.raises(G.GitError, match="several remotes"):
        G.push(config)


def test_push_without_a_remote_says_so(config: AppConfig):
    with pytest.raises(G.GitError, match="no remote"):
        G.push(config)


def test_pull_rebase_brings_in_upstream_work(config: AppConfig, workspace: Path, with_remote, tmp_path: Path):
    # A second clone publishes a commit.
    other = tmp_path / "other"
    run("git", "clone", "-q", str(with_remote), str(other), cwd=tmp_path)
    run("git", "config", "user.email", "other@example.com", cwd=other)
    run("git", "config", "user.name", "Other", cwd=other)
    (other / "paper" / "theirs.tex").write_text("theirs\n")
    run("git", "add", "-A", cwd=other)
    run("git", "commit", "-qm", "their work", cwd=other)
    run("git", "push", "-q", "origin", "main", cwd=other)

    # Meanwhile, a local commit.
    (workspace / "paper" / "mine.tex").write_text("mine\n")
    G.commit(config, "my work")

    # Nothing updates remote-tracking refs on its own, so until a fetch the
    # panel would honestly report 0 behind.
    assert G.probe(config).behind == 0
    assert G.fetch_remote(config, force=True) is True
    assert G.probe(config).behind == 1

    G.pull_rebase(config)

    status = G.probe(config)
    assert status.behind == 0
    assert status.ahead == 1  # mine, replayed on top
    assert (workspace / "paper" / "theirs.tex").exists()
    assert (workspace / "paper" / "mine.tex").exists()


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("local_commit", [False, True])
def test_pull_autostashes_tracked_work(config: AppConfig, workspace: Path, peer: Path, staged, local_commit):
    (peer / "paper" / "theirs.tex").write_text("theirs\n")
    publish(peer)

    if local_commit:
        (config.root / "mine.tex").write_text("mine\n")
        G.commit(config, "my work")

    # An older stash must survive unchanged, too.
    (config.root / "main.tex").write_text("older stashed work\n")
    assert run("git", "stash", "push", "-qm", "older work", cwd=workspace).returncode == 0
    stashes = run("git", "stash", "list", "--format=%H", cwd=workspace).stdout

    (config.root / "main.tex").write_text("work in progress\n")
    pdf = b"%PDF-1.4\n\x00local build\n"
    (config.root / "main.pdf").write_bytes(pdf)
    if staged:
        run("git", "add", "paper/main.tex", "paper/main.pdf", cwd=workspace)
    (config.root / "draft.tex").write_text("untracked draft\n")

    G.pull_rebase(config)

    assert (config.root / "main.tex").read_text() == "work in progress\n"
    assert (config.root / "main.pdf").read_bytes() == pdf
    assert (config.root / "draft.tex").read_text() == "untracked draft\n"
    assert (config.root / "theirs.tex").read_text() == "theirs\n"
    assert run("git", "show", "HEAD:paper/main.tex", cwd=workspace).stdout == "\\documentclass{article}\n"
    assert run("git", "stash", "list", "--format=%H", cwd=workspace).stdout == stashes
    status = G.probe(config)
    assert status.behind == 0 and status.ahead == int(local_commit)
    assert not status.conflicted
    assert {f.path for f in status.files} == {"main.tex", "main.pdf", "draft.tex"}


def test_pull_merges_separate_edits_in_the_same_file(config: AppConfig, workspace: Path, peer: Path):
    lines = [f"Paragraph {i}.\n" for i in range(20)]
    (peer / "paper" / "main.tex").write_text("".join(lines))
    publish(peer)
    G.pull_rebase(config)

    theirs = lines.copy()
    theirs[1] = "Upstream edit.\n"
    (peer / "paper" / "main.tex").write_text("".join(theirs))
    publish(peer)

    mine = lines.copy()
    mine[18] = "Local edit.\n"
    (config.root / "main.tex").write_text("".join(mine))

    G.pull_rebase(config)

    theirs[18] = mine[18]
    assert (config.root / "main.tex").read_text() == "".join(theirs)
    assert G.probe(config).dirty == 1
    assert not run("git", "stash", "list", cwd=workspace).stdout


@pytest.mark.parametrize("binary", [False, True])
def test_pull_reports_autostash_conflicts_and_keeps_the_stash(config: AppConfig, workspace: Path, peer: Path, binary):
    name = "main.pdf" if binary else "main.tex"
    mine = b"%PDF\x00local build\n" if binary else b"local edit\n"
    theirs = b"%PDF\x00upstream build\n" if binary else b"upstream edit\n"
    (peer / "paper" / name).write_bytes(theirs)
    publish(peer)
    (config.root / name).write_bytes(mine)

    # Git exits zero here even though the final stash application conflicts.
    with pytest.raises(G.GitError, match="could not be restored cleanly.*git stash list"):
        G.pull_rebase(config)

    status = G.probe(config)
    assert status.behind == 0
    assert status.conflicted
    assert [(f.path, f.state) for f in status.files] == [(name, "conflicted")]
    assert not G._rebase_in_progress(config)
    saved = subprocess.run(
        ["git", "show", f"stash@{{0}}:paper/{name}"], cwd=workspace, capture_output=True, check=True
    )
    assert saved.stdout == mine
    if not binary:
        text = (config.root / name).read_text()
        assert "local edit" in text and "upstream edit" in text
    with pytest.raises(G.GitError, match="Resolve the merge conflicts first"):
        G.pull_rebase(config)


def test_pull_rebase_conflict_can_be_aborted_with_local_edits_restored(config: AppConfig, workspace: Path, peer: Path):
    (peer / "paper" / "main.tex").write_text("upstream edit\n")
    publish(peer)
    (config.root / "main.tex").write_text("committed local edit\n")
    G.commit(config, "conflicting work")
    head = run("git", "rev-parse", "HEAD", cwd=workspace).stdout
    pdf = b"%PDF\x00work in progress\n"
    (config.root / "main.pdf").write_bytes(pdf)

    with pytest.raises(G.GitError, match="rebase stopped on a conflict"):
        G.pull_rebase(config)

    assert G._rebase_in_progress(config)
    assert G.probe(config).conflicted
    with pytest.raises(G.GitError, match="rebase is already in progress"):
        G.pull_rebase(config)
    assert run("git", "rebase", "--abort", cwd=workspace).returncode == 0
    assert run("git", "rev-parse", "HEAD", cwd=workspace).stdout == head
    assert (config.root / "main.tex").read_text() == "committed local edit\n"
    assert (config.root / "main.pdf").read_bytes() == pdf


def test_pull_protects_untracked_files_that_upstream_would_overwrite(config: AppConfig, workspace: Path, peer: Path):
    (peer / "paper" / "new.tex").write_text("upstream file\n")
    publish(peer)
    (config.root / "new.tex").write_text("untracked local file\n")
    (config.root / "main.tex").write_text("work in progress\n")
    head = run("git", "rev-parse", "HEAD", cwd=workspace).stdout

    with pytest.raises(G.GitError, match="untracked working tree files would be overwritten"):
        G.pull_rebase(config)

    assert (config.root / "new.tex").read_text() == "untracked local file\n"
    assert (workspace / "paper" / "main.tex").read_text() == "work in progress\n"
    assert run("git", "rev-parse", "HEAD", cwd=workspace).stdout == head


@pytest.mark.parametrize("staged", [False, True])
def test_pull_does_not_autostash_work_outside_the_root(config: AppConfig, workspace: Path, peer: Path, staged):
    (peer / "paper" / "theirs.tex").write_text("theirs\n")
    publish(peer)
    (workspace / "elsewhere" / "notes.txt").write_text("outside edit\n")
    if staged:
        run("git", "add", "elsewhere/notes.txt", cwd=workspace)
    (config.root / "main.tex").write_text("inside edit\n")
    before = run("git", "status", "--porcelain", cwd=workspace).stdout
    head = run("git", "rev-parse", "HEAD", cwd=workspace).stdout

    with pytest.raises(G.GitError, match="outside the project root"):
        G.pull_rebase(config)

    assert run("git", "status", "--porcelain", cwd=workspace).stdout == before
    assert run("git", "rev-parse", "HEAD", cwd=workspace).stdout == head
    assert (workspace / "elsewhere" / "notes.txt").read_text() == "outside edit\n"
    assert (config.root / "main.tex").read_text() == "inside edit\n"
    assert not run("git", "stash", "list", cwd=workspace).stdout


def test_pull_fetch_failure_preserves_local_edits(config: AppConfig, workspace: Path, with_remote: Path, tmp_path: Path):
    run("git", "remote", "set-url", "origin", str(tmp_path / "missing.git"), cwd=workspace)
    (config.root / "main.tex").write_text("work in progress\n")

    with pytest.raises(G.GitError):
        G.pull_rebase(config)

    assert (config.root / "main.tex").read_text() == "work in progress\n"
    assert not run("git", "stash", "list", cwd=workspace).stdout


@pytest.mark.parametrize("conflict", [False, True])
def test_pull_api_settles_what_both_sides_changed(workspace: Path, peer: Path, conflict):
    from fastapi.testclient import TestClient

    from texai.server import create_app

    # An Overleaf clone normally uses the repository itself as the project root.
    config = AppConfig.create(workspace, workspace / "paper" / "main.pdf")
    name = "main.tex" if conflict else "theirs.tex"
    (peer / "paper" / name).write_text("upstream edit\n")
    publish(peer)
    (workspace / "paper" / "main.tex").write_text("local edit\n")
    client = TestClient(create_app(config), base_url="http://127.0.0.1")

    response = client.post("/api/git/pull", json={})

    assert response.status_code == 200
    done = response.json()
    assert done["ok"] is True
    mine = (workspace / "paper" / "main.tex").read_text()
    if conflict:
        # Settled here (see test_conflicts.py): my line in the file, theirs a
        # proposal above it, and no agent asked for in a test.
        assert [(c["file"], c["kind"]) for c in done["conflicts"]] == [("paper/main.tex", "proposal")]
        assert done["merging"]["turn"] is None
        assert "1 passage had been changed on both sides" in done["output"]
        assert mine.endswith("%> upstream edit\nlocal edit\n") and "<<<<<<<" not in mine
    else:
        assert done["conflicts"] == []
        assert mine == "local edit\n"
    status = client.get("/api/git/status").json()
    assert status["behind"] == 0
    assert status["conflicted"] is False
    assert not run("git", "stash", "list", cwd=workspace).stdout
    assert "paper/main.tex" in {f["path"] for f in status["files"]}


def test_pull_without_an_upstream_says_so(config: AppConfig):
    with pytest.raises(G.GitError, match="no upstream"):
        G.pull_rebase(config)


def test_network_operations_never_wait_on_a_prompt(config: AppConfig, workspace: Path):
    """A remote needing credentials must fail fast, not hang on an invisible prompt."""
    run("git", "remote", "add", "origin", "https://example.invalid/nope.git", cwd=workspace)
    (workspace / "paper" / "main.tex").write_text("changed\n")
    G.commit(config, "something to push")

    with pytest.raises(G.GitError):
        G.push(config)


# ---------------------------------------------------------------- summary


def test_the_fallback_message_names_the_files():
    status = G.GitStatus(repo=True, files=[G.GitFile("sections/model.tex", "modified", False)])
    assert G.summarize(status) == "Update sections/model.tex"


def test_the_fallback_message_stays_short():
    files = [G.GitFile(f"f{i}.tex", "modified", False) for i in range(9)]
    message = G.summarize(G.GitStatus(repo=True, files=files))
    assert "and 6 more" in message
    assert len(message) < 80


# ---------------------------------------------------------------- fetching


def test_fetch_is_rate_limited(config: AppConfig, with_remote):
    """Opening the panel repeatedly must not hammer the remote."""
    assert G.fetch_remote(config, force=True) is True
    assert G.fetch_remote(config) is False  # too soon


def test_fetch_without_a_remote_does_nothing(config: AppConfig):
    assert G.fetch_remote(config, force=True) is False


def test_fetch_survives_an_unreachable_remote(config: AppConfig, workspace: Path):
    run("git", "remote", "add", "origin", "https://example.invalid/nope.git", cwd=workspace)
    assert G.fetch_remote(config, force=True) is False  # reported, never raised


# ------------------------------------------------- the remote getting ahead


def test_a_push_to_the_remote_is_noticed_once(tmp_path: Path):
    """A co-author pushes (or someone types in Overleaf): the watch says so,
    with how far behind that leaves this clone, and does not say it twice."""
    remote = tmp_path / "remote.git"
    init_bare(remote, tmp_path)
    mine, theirs = tmp_path / "mine", tmp_path / "theirs"
    for clone in (mine, theirs):
        run("git", "clone", "-q", str(remote), str(clone), cwd=tmp_path)
        init_repo(clone)
    (mine / "main.tex").write_text("\\documentclass{article}\n")
    (mine / "main.pdf").write_bytes(b"%PDF-1.4\n")
    run("git", "add", "-A", cwd=mine)
    run("git", "commit", "-qm", "initial", cwd=mine)
    run("git", "push", "-q", "-u", "origin", "main", cwd=mine)
    run("git", "pull", "-q", "origin", "main", cwd=theirs)

    watch = G.RemoteWatch(AppConfig.create(mine, mine / "main.pdf"))
    assert watch.check() is None  # nothing has moved

    for n in (1, 2):
        (theirs / "main.tex").write_text(f"\\documentclass{{article}}\n% {n}\n")
        run("git", "commit", "-qam", f"theirs {n}", cwd=theirs)
    run("git", "push", "-q", "origin", "main", cwd=theirs)

    moved = watch.check()
    assert moved is not None and moved.behind == 2 and moved.upstream == "origin/main"
    assert watch.check() is None  # said once

    # Pulled here: where that left it is known, and is not news either.
    G.pull_rebase(watch.config)
    watch.seen(0)
    assert watch.check() is None
    # And a clone with no remote at all is simply never behind.
    alone = tmp_path / "alone"
    alone.mkdir()
    init_repo(alone)
    (alone / "main.pdf").write_bytes(b"%PDF-1.4\n")
    assert G.RemoteWatch(AppConfig.create(alone, alone / "main.pdf")).check() is None


# ------------------------------------------------- what a build leaves behind


def test_by_products_are_counted_and_then_left_out(workspace: Path, config: AppConfig):
    paper = workspace / "paper"
    for name in ("main.aux", "main.log", "main.synctex.gz", "main.fdb_latexmk", "sections/a.aux"):
        (paper / name).write_text("x")
    (paper / "figure.pdf").write_bytes(b"%PDF-1.4\n")  # a figure: not a by-product
    (paper / "notes.tex").write_text("new\n")
    (workspace / "elsewhere" / "run.log").write_text("not the paper's\n")

    before = G.probe(config)
    assert before.byproducts == 5 and before.dirty == 7

    done = G.ignore_byproducts(config.root)
    assert done["added"] == len(G.BYPRODUCTS)
    after = G.probe(config)
    assert after.byproducts == 0
    assert sorted(f.path for f in after.files) == ["figure.pdf", "notes.tex"]

    # In this clone only: no file added to the project, and only under the
    # paper, which is a part of a bigger repository.
    assert not (paper / ".gitignore").exists() and not (workspace / ".gitignore").exists()
    exclude = (workspace / ".git" / "info" / "exclude").read_text()
    assert "/paper/**/*.aux" in exclude and G.EXCLUDE_HEADING in exclude
    status = run("git", "status", "--porcelain", "--untracked-files=all", cwd=workspace).stdout
    assert "elsewhere/run.log" in status and ".aux" not in status
    # Asked twice, written once.
    assert G.ignore_byproducts(config.root)["added"] == 0
    assert (workspace / ".git" / "info" / "exclude").read_text() == exclude


def test_a_tracked_file_stays_tracked_whatever_its_name(workspace: Path, config: AppConfig):
    paper = workspace / "paper"
    (paper / "main.bbl").write_text("for the journal\n")
    run("git", "add", "paper/main.bbl", cwd=workspace)
    run("git", "commit", "-qm", "the bbl, on purpose", cwd=workspace)
    G.ignore_byproducts(config.root)
    (paper / "main.bbl").write_text("changed\n")
    assert [f.path for f in G.probe(config).files if f.path == "main.bbl"] == ["main.bbl"]
