"""Context folders: what a document draws on that is not in its project.

The papers it cites kept in one library for every project, the code that made
its tables in a repository of its own. A context folder is such a directory,
given to one project under a short name: the agent may search and read it, a
``%@src`` may name a file in it, and nothing in it is ever written to.

A file in one is named ``~name/path/in/it``: ``~code/estimate.py:120-145`` as
the target of a ``%@src``, ``~library/card2018.pdf`` to ``read_paper``. The
``~`` keeps it apart from a path in the project, so a folder called ``code``
and a directory called ``code`` are not confused. A paper named by its bib
key, ``@card2018``, is looked for in ``papers/`` of the project first and then
at the top of each context folder, and in its ``papers/``.

They are kept in ``.texai/context.json``, with the rest of what texai knows
of a project and git does not: where a folder is differs from one machine to
the next. Read each time it is asked for; it is small, and may be edited by
hand.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .selection import SELECTION_DIRNAME, atomic_write_json

__all__ = [
    "SIGIL",
    "ContextError",
    "Folder",
    "add",
    "display",
    "folders",
    "paper_file",
    "prompt_note",
    "remove",
    "resolve",
]

CONTEXT_FILENAME = "context.json"
SIGIL = "~"
PAPERS = "papers"
MAX_FOLDERS = 12
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


class ContextError(ValueError):
    """A context folder that cannot be added, or a path that is not in one."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class Folder:
    name: str
    path: Path

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "path": str(self.path), "missing": not self.path.is_dir()}


def _file(root: Path) -> Path:
    return root / SELECTION_DIRNAME / CONTEXT_FILENAME


def _inside(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


def folders(root: Path) -> list[Folder]:
    """The context folders of the project at ``root``, as they were added."""
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = data.get("folders") if isinstance(data, dict) else None
    found: list[Folder] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        name, path = str(entry.get("name") or ""), Path(str(entry.get("path") or ""))
        if _NAME.fullmatch(name) and path.is_absolute() and all(f.name != name for f in found):
            found.append(Folder(name, path))
    return found[:MAX_FOLDERS]


def _save(root: Path, found: list[Folder]) -> None:
    atomic_write_json(
        _file(root), {"folders": [{"name": f.name, "path": str(f.path)} for f in found]}
    )


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")[:32].strip("-_")


def add(root: Path, path: str, name: str | None = None, limit: Path | None = None) -> Folder:
    """Give the project at ``root`` a directory to draw on.

    ``limit`` is as far as whoever is asking may reach: the directory a server
    was started on, for a page that may be open on another machine. A path
    that is not absolute is read from there.
    """
    given = Path(path.strip()).expanduser() if path.strip() else None
    if given is None:
        raise ContextError("no_path", "Name a folder.")
    if not given.is_absolute():
        given = (limit or root) / given
    target = given.resolve()
    if limit is not None and not _inside(target, limit.resolve()):
        raise ContextError(
            "outside", f"{target} is not under {limit}, as far as this server reaches.", 403
        )
    if not target.is_dir():
        raise ContextError("no_such_folder", f"No such folder: {target}", 404)
    if _inside(target, root):
        raise ContextError("in_project", "That is part of the project already.", 409)
    found = folders(root)
    if len(found) >= MAX_FOLDERS:
        raise ContextError("too_many", f"{MAX_FOLDERS} context folders is as many as there can be.", 409)
    for other in found:
        if other.path == target:
            raise ContextError("exists", f"That folder is already here, as {SIGIL}{other.name}.", 409)

    base = _slug(name or "") or _slug(target.name) or "folder"
    if name and not _NAME.fullmatch(base):
        raise ContextError("bad_name", "A name is letters, digits, - and _.")
    taken = {other.name for other in found}
    chosen = base
    for n in range(2, len(taken) + 3):
        if chosen not in taken:
            break
        chosen = f"{base[:28]}-{n}"
    folder = Folder(chosen, target)
    _save(root, [*found, folder])
    return folder


def remove(root: Path, name: str) -> Folder:
    """Take a folder away from the project. The folder itself is not touched."""
    found = folders(root)
    for folder in found:
        if folder.name == name:
            _save(root, [other for other in found if other.name != name])
            return folder
    raise ContextError("unknown_folder", f"No context folder {SIGIL}{name}.", 404)


def resolve(root: Path, target: str) -> Path:
    """The file ``~name/path`` names: inside its folder, and not hidden."""
    name, _, rest = target[len(SIGIL):].partition("/")
    folder = next((f for f in folders(root) if f.name == name), None)
    if not target.startswith(SIGIL) or folder is None:
        known = ", ".join(f"{SIGIL}{f.name}" for f in folders(root)) or "none"
        raise ContextError("unknown_folder", f"No context folder {SIGIL}{name} (there is: {known}).", 404)
    base = folder.path.resolve()
    resolved = (base / rest).resolve()
    if not _inside(resolved, base):
        raise ContextError("outside", f"{target} leads out of {SIGIL}{name}.", 403)
    if any(part.startswith(".") for part in resolved.relative_to(base).parts):
        raise ContextError("hidden", f"{target} is hidden.", 403)
    return resolved


def display(root: Path, path: Path) -> str | None:
    """A file in a context folder as it is named, ``~name/path``; None for
    one that is in none of them."""
    for folder in folders(root):
        base = folder.path.resolve()
        if _inside(path, base):
            rest = path.relative_to(base).as_posix()
            return f"{SIGIL}{folder.name}" + ("" if rest == "." else f"/{rest}")
    return None


def paper_file(root: Path, key: str) -> Path | None:
    """``<key>.pdf`` in a context folder: at its top, or in its ``papers/``."""
    for folder in folders(root):
        for candidate in (folder.path / f"{key}.pdf", folder.path / PAPERS / f"{key}.pdf"):
            if candidate.is_file():
                return candidate
    return None


def prompt_note(root: Path) -> str:
    """What the agent is told of the folders there are; empty with none."""
    found = [folder for folder in folders(root) if folder.path.is_dir()]
    if not found:
        return ""
    listed = "\n".join(f"  {SIGIL}{f.name} = {f.path}" for f in found)
    return f"""

Context folders. The user has given this project folders to draw on, outside
it: papers, or the code and data behind its results.
{listed}
Search and read them with your file tools, by the absolute path (Glob and
Grep take a `path`). They are read-only: never create, edit or delete anything
in them. Name a file in one as `{SIGIL}name/path/in/it`: that is how `read_paper`
takes a PDF there (`read_paper("{SIGIL}{found[0].name}/some.pdf")`), and how a
source names one (`%@src {SIGIL}{found[0].name}/estimate.py:120-145`, or the
same as the target of `add_source`). A paper asked for by its bib key
(`@key`) is also looked for in them, as `<key>.pdf`. Look there before saying
that something the user refers to cannot be found."""
