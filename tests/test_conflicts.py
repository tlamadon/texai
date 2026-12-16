"""A pull that meets the author's work on the same lines, settled without a terminal."""

from __future__ import annotations

from pathlib import Path

import pytest

from texai import conflicts as C
from texai import git as G
from texai.config import AppConfig
from texai.proposals import apply_proposal, find_proposal, proposals_in

from test_git import config, init_bare, init_repo, peer, publish, run, with_remote, workspace  # noqa: F401

PAPER = [
    "\\documentclass{article}",
    "\\begin{document}",
    "We study wages.",
    "",
    "The elasticity is about 0.3.",
    "",
    "Section three follows.",
    "\\end{document}",
    "",
]


def text(*changes: tuple[int, str]) -> str:
    lines = PAPER.copy()
    for index, new in changes:
        lines[index] = new
    return "\n".join(lines)


# ---------------------------------------------------------------- the text


def test_my_text_stays_and_theirs_is_a_proposal():
    marked = text((4, "<<<<<<< Updated upstream\nThe elasticity is 0.31.\n=======\n"
                      "The elasticity is roughly a third.\n>>>>>>> Stashed changes"))
    new, settled = C.settle(marked, mine_first=False, latex=True, by="Ana", label="pulled from Overleaf")

    assert not C.has_markers(new)
    assert settled == [{"kind": "proposal", "line": 5, "id": "p1"}]
    (choice,) = proposals_in(new)
    assert choice.original == "The elasticity is roughly a third."
    assert choice.options == ({"label": "pulled from Overleaf", "by": "Ana", "text": "The elasticity is 0.31."},)
    # Picking it is the other version of the file, exactly; leaving it is mine.
    assert apply_proposal(new, choice, 0) == text((4, "The elasticity is 0.31."))
    assert "The elasticity is roughly a third." in new.split("\n")


def test_several_conflicts_and_the_base_of_a_three_way_one():
    marked = text(
        (2, "<<<<<<< HEAD\nWe study wages in France.\n||||||| base\nWe study wages.\n=======\n"
            "We study wages and hours.\n>>>>>>> origin/main"),
        (6, "<<<<<<< HEAD\nSection three follows,\nin two lines.\n=======\nSection 3 follows.\n>>>>>>> origin/main"),
    )
    new, settled = C.settle(marked, mine_first=True, latex=True)

    assert [entry["kind"] for entry in settled] == ["proposal", "proposal"]
    first, second = proposals_in(new)
    assert [entry["line"] for entry in settled] == [first.line, second.line]
    assert first.original == "We study wages in France." and "wages." not in first.options[0]["text"]
    assert second.original == "Section three follows,\nin two lines."
    assert second.options[0]["text"] == "Section 3 follows."
    picked = apply_proposal(new, find_proposal(new, second.id), 0)
    assert "Section 3 follows." in picked and "in two lines." not in picked


@pytest.mark.parametrize("mine_first", [True, False])
def test_lines_one_side_removed_or_added(mine_first: bool):
    # One side has nothing where the other has a sentence.
    marked = text((4, "<<<<<<< a\n=======\nThe elasticity is about 0.3, as before.\n>>>>>>> b"))
    new, _ = C.settle(marked, mine_first=mine_first, latex=True)

    assert not C.has_markers(new)
    (choice,) = proposals_in(new)
    with_it = text((4, "The elasticity is about 0.3, as before."))
    without = "\n".join(PAPER[:4] + PAPER[5:])
    mine, theirs = (without, with_it) if mine_first else (with_it, without)
    assert dismissed(new) == mine
    assert apply_proposal(new, choice, 0) == theirs


def dismissed(new: str) -> str:
    from texai.proposals import dismiss_proposal

    for choice in reversed(proposals_in(new)):
        new = dismiss_proposal(new, choice)
    return new


def test_a_file_that_is_not_latex_keeps_both():
    marked = "@book{a}\n<<<<<<< Updated upstream\n@article{theirs}\n=======\n@article{mine}\n>>>>>>> Stashed changes\n"
    new, settled = C.settle(marked, mine_first=False, latex=False)
    assert new == "@book{a}\n@article{theirs}\n@article{mine}\n"
    assert settled == [{"kind": "both", "line": 2}]


def test_markers_that_do_not_pair_are_left_to_a_person():
    with pytest.raises(C.ConflictError):
        C.regions("<<<<<<< a\nx\n=======\ny\n")
    with pytest.raises(C.ConflictError):
        C.regions("<<<<<<< a\nx\n>>>>>>> b\n")
    assert C.regions("no conflict\n=======\nan underline in a text file\n") == []


# ---------------------------------------------------------------- with git


@pytest.fixture()
def shared(config: AppConfig, workspace: Path, peer: Path) -> Path:
    """A paper both sides have, before either changes it."""
    (peer / "paper" / "main.tex").write_text(text())
    publish(peer)
    G.pull_rebase(config)
    return peer


def state(config: AppConfig, workspace: Path) -> dict:
    status = G.probe(config)
    return {
        "conflicted": status.conflicted,
        "behind": status.behind,
        "rebase": G._rebase_in_progress(config),
        "merge": G._merge_in_progress(config),
        "stash": run("git", "stash", "list", cwd=workspace).stdout,
    }


CLEAN = {"conflicted": False, "behind": 0, "rebase": False, "merge": False, "stash": ""}


def test_uncommitted_work_meets_a_pulled_change(config: AppConfig, workspace: Path, shared: Path):
    (shared / "paper" / "main.tex").write_text(text((4, "The elasticity is 0.31."), (0, "\\documentclass[12pt]{article}")))
    publish(shared)
    (config.root / "main.tex").write_text(text((4, "The elasticity is roughly a third."), (6, "Section 3 follows.")))

    done = G.pull_settling(config)

    assert state(config, workspace) == CLEAN
    new = (config.root / "main.tex").read_text()
    (choice,) = proposals_in(new)
    assert done["conflicts"] == [{"file": "main.tex", "kind": "proposal", "line": choice.line, "id": choice.id}]
    assert choice.options[0] == {"label": "pulled from origin", "by": "Other", "text": "The elasticity is 0.31."}
    # Mine where we met, theirs and mine where we did not; all of it uncommitted.
    assert dismissed(new) == text(
        (0, "\\documentclass[12pt]{article}"), (4, "The elasticity is roughly a third."), (6, "Section 3 follows.")
    )
    status = G.probe(config)
    assert [(f.path, f.state, f.staged) for f in status.files] == [("main.tex", "modified", False)]
    assert status.ahead == 0
    # And the next pull is an ordinary one.
    assert G.pull_settling(config)["conflicts"] == []


def test_a_commit_made_here_meets_a_pulled_one(config: AppConfig, workspace: Path, shared: Path):
    (shared / "paper" / "main.tex").write_text(text((4, "The elasticity is 0.31.")))
    publish(shared)
    (config.root / "main.tex").write_text(text((4, "The elasticity is roughly a third.")))
    G.commit(config, "mine")
    (config.root / "main.tex").write_text(text((4, "The elasticity is roughly a third."), (6, "Section 3 follows.")))
    (config.root / "notes.tex").write_text("untracked\n")

    done = G.pull_settling(config)

    assert state(config, workspace) == CLEAN
    new = (config.root / "main.tex").read_text()
    (choice,) = proposals_in(new)
    assert [entry["id"] for entry in done["conflicts"]] == [choice.id]
    assert choice.original == "The elasticity is roughly a third."
    assert choice.options[0]["text"] == "The elasticity is 0.31."
    # The uncommitted line came back on top, and is still uncommitted.
    assert "Section 3 follows." in new
    committed = run("git", "show", "HEAD:paper/main.tex", cwd=workspace).stdout
    assert "%@propose" in committed and "Section 3 follows." not in committed
    assert (config.root / "notes.tex").read_text() == "untracked\n"
    # What is here can be pushed: the pulled commit is part of it.
    G.push(config)
    assert G.probe(config).ahead == 0


def test_both_at_once(config: AppConfig, workspace: Path, shared: Path):
    (shared / "paper" / "main.tex").write_text(text((2, "We study wages and hours."), (6, "Section 3 follows.")))
    publish(shared)
    (config.root / "main.tex").write_text(text((2, "We study wages in France.")))
    G.commit(config, "mine")
    (config.root / "main.tex").write_text(text((2, "We study wages in France."), (6, "Section three, at last.")))

    done = G.pull_settling(config)

    assert state(config, workspace) == CLEAN
    new = (config.root / "main.tex").read_text()
    assert len(done["conflicts"]) == 2 == len(proposals_in(new))
    assert dismissed(new) == text((2, "We study wages in France."), (6, "Section three, at last."))


def test_a_bibliography_keeps_both_entries(config: AppConfig, workspace: Path, shared: Path):
    (shared / "paper" / "refs.bib").write_text("@book{a}\n")
    publish(shared)
    G.pull_rebase(config)
    (shared / "paper" / "refs.bib").write_text("@book{a}\n@article{theirs}\n")
    publish(shared)
    (config.root / "refs.bib").write_text("@book{a}\n@article{mine}\n")

    done = G.pull_settling(config)

    assert state(config, workspace) == CLEAN
    assert (config.root / "refs.bib").read_text() == "@book{a}\n@article{theirs}\n@article{mine}\n"
    assert done["conflicts"] == [{"file": "refs.bib", "kind": "both", "line": 2}]


@pytest.mark.parametrize("committed", [False, True])
def test_what_cannot_be_merged_undoes_the_pull(config: AppConfig, workspace: Path, shared: Path, committed: bool):
    (shared / "paper" / "main.pdf").write_bytes(b"%PDF\x00their build\n")
    (shared / "paper" / "main.tex").write_text(text((4, "The elasticity is 0.31.")))
    publish(shared)
    mine = text((4, "The elasticity is roughly a third."))
    (config.root / "main.tex").write_text(mine)
    (config.root / "main.pdf").write_bytes(b"%PDF\x00my build\n")
    if committed:
        G.commit(config, "mine, with the PDF")
    head = run("git", "rev-parse", "HEAD", cwd=workspace).stdout

    with pytest.raises(G.GitError, match="main.pdf.*the pull was undone"):
        G.pull_settling(config)

    assert run("git", "rev-parse", "HEAD", cwd=workspace).stdout == head
    assert (config.root / "main.tex").read_text() == mine
    assert (config.root / "main.pdf").read_bytes() == b"%PDF\x00my build\n"
    assert {**state(config, workspace), "behind": 0} == CLEAN
    assert G.probe(config).behind == 1
