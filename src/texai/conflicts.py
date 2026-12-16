"""Two versions of the same lines, when a pull meets work in the project.

Git stops where a co-author and the author changed the same lines, and leaves
the file holding both versions between ``<<<<<<<`` and ``>>>>>>>``. A document
in that state does not build, and getting out of it has meant a terminal.

Here neither version is lost and nothing is left broken. The author's text
stays in the file, as it was, and the other version is set above it as a
proposal (see :mod:`texai.proposals`): a choice that shows on the page, can be
picked or dismissed there, and that the agent is asked to settle by merging
the two where they can stand together. The file is whole LaTeX again the
moment this has run, so the document builds while that is decided.

A proposal is written with ``%`` comments, which is LaTeX. Any other text
file keeps both versions, the pulled lines first, as a union merge would: a
bibliography where each side added an entry at the same place is the usual
case, and there both are wanted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .proposals import insert_proposal

__all__ = ["ConflictError", "Region", "has_markers", "regions", "settle"]

START = "<<<<<<<"
BASE = "|||||||"
MIDDLE = "======="
END = ">>>>>>>"

# Files a proposal can be written in: a line starting with % is a comment.
LATEX_SUFFIXES = (".tex", ".ltx", ".sty", ".cls", ".tikz")


class ConflictError(ValueError):
    """A file's conflict markers cannot be read as two versions."""


@dataclass(frozen=True)
class Region:
    """One place where two versions meet, by line index into the file."""

    start: int  # the <<<<<<< line
    end: int  # the >>>>>>> line
    first: tuple[str, ...]  # what is above the =======
    second: tuple[str, ...]  # what is below it


def _is(line: str, marker: str) -> bool:
    return line == marker or line.startswith(marker + " ")


def has_markers(text: str) -> bool:
    lines = text.split("\n")
    return any(_is(line, START) for line in lines) and any(_is(line, END) for line in lines)


def regions(text: str) -> list[Region]:
    """Every conflict in a file, top to bottom. Raises when the markers do not
    pair up: better to leave such a file to a person than to guess."""
    found: list[Region] = []
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        if not _is(lines[index], START):
            index += 1
            continue
        start = index
        first: list[str] = []
        second: list[str] = []
        part = first
        index += 1
        while index < len(lines) and not _is(lines[index], END):
            line = lines[index]
            if _is(line, START):
                raise ConflictError("a conflict opens inside another")
            if _is(line, BASE) and part is first:
                part = []  # what both started from (diff3): read past it
            elif line == MIDDLE and part is not second:
                part = second
            else:
                part.append(line)
            index += 1
        if index >= len(lines) or part is not second:
            raise ConflictError("a conflict is not closed")
        found.append(Region(start, index, tuple(first), tuple(second)))
        index += 1
    return found


def settle(
    text: str,
    *,
    mine_first: bool,
    latex: bool,
    by: str = "co-author",
    label: str = "the pulled version",
) -> tuple[str, list[dict[str, Any]]]:
    """A file with its conflicts taken out, and what became of each.

    ``mine_first`` says which side of the markers is the author's: above the
    ``=======`` after a merge, below it when uncommitted work was put back.
    """
    found = regions(text)
    if not found:
        return text, []
    lines = text.split("\n")
    out: list[str] = []
    # Where each author's version now is, and the other version of it.
    kept: list[tuple[int, int, str]] = []
    unions: list[int] = []
    at = 0
    for region in found:
        out += lines[at : region.start]
        at = region.end + 1
        mine = list(region.first if mine_first else region.second)
        theirs = list(region.second if mine_first else region.first)
        if not latex:
            unions.append(len(out) + 1)
            out += theirs + mine
            continue
        if not mine or not theirs:
            # One side removed the lines, or added some where the other has
            # none. A choice replaces lines that are there, so both versions
            # take the next line along with them (or the one before, at the
            # end of the file).
            if at < len(lines) and not _is(lines[at], START):
                mine.append(lines[at])
                theirs.append(lines[at])
                at += 1
            elif out:
                before = out.pop()
                mine.insert(0, before)
                theirs.insert(0, before)
            else:
                mine, theirs = mine or [""], theirs or [""]
        kept.append((len(out) + 1, len(out) + len(mine), "\n".join(theirs)))
        out += mine
    out += lines[at:]
    result = "\n".join(out)

    settled: list[dict[str, Any]] = [{"kind": "both", "line": line} for line in unions]
    # From the bottom up, so that the lines counted above are still where
    # they were when each choice is written.
    for start, stop, theirs_text in reversed(kept):
        result, proposal_id, target = insert_proposal(
            result, start, stop, [{"label": label, "text": theirs_text}], by=by
        )
        added = target - start
        for entry in settled:
            if entry["line"] >= start:
                entry["line"] += added
        settled.append({"kind": "proposal", "line": start, "id": proposal_id})
    settled.sort(key=lambda entry: entry["line"])
    return result, settled
