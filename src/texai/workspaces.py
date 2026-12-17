"""Workspaces: the documents one texai serves, each at an address of its own.

``texai main.tex`` is one document, one conversation with the agent, and one
port. ``texai serve`` is a server that stays up and holds several: each is a
workspace, which is exactly what one launch was (a directory, its document,
how it is built, and its own conversation), opened from a page that lists them
and reached at ``/w/<id>/`` (see texai.hub). So a second paper is a second
card, not a second terminal and a second port.

They are kept in one small file for the machine, ``workspaces.json`` under
texai's configuration directory, because a workspace is a pointer and nothing
more: everything of the work itself stays where it always was, in the project
and its ``.texai`` directory. Forgetting a workspace deletes no file.

A server is started on a directory, and only what is under it can be made a
workspace. The page that makes one is reached from a browser, perhaps from
another machine; without that limit, whoever can reach it could point the
agent at any directory the user can read.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .discover import DiscoveryError, Layout, discover, documents_in
from .paths import PathOutsideRootError
from .selection import atomic_write_json

__all__ = [
    "CONFIG_ENV",
    "TOKEN_ENV",
    "Registry",
    "Workspace",
    "WorkspaceError",
    "config_dir",
    "stored_token",
]

CONFIG_ENV = "TEXAI_CONFIG_DIR"
TOKEN_ENV = "TEXAI_TOKEN"
WORKSPACES_FILENAME = "workspaces.json"
TOKEN_FILENAME = "token"

MAX_NAME = 80
# Where a project's other documents are looked for, and how many are listed.
DOCUMENT_DEPTH = 3
MAX_DOCUMENTS = 60
_NOT_SOURCES = frozenset({"node_modules", "__pycache__", "build", "out", "_minted"})
# A directory with more subdirectories than this is not one to pick from by eye.
MAX_LISTED = 400
# Shorter than this keeps no one out.
MIN_TOKEN = 8

# What an entry may say about how its document is opened, besides which one it
# is: the same things the command line takes for a single document. There is
# no page for them yet; they are for the file, edited by hand.
OPTIONS = ("pdf", "build_cmd", "build_dir", "agent", "model", "effort")


def config_dir() -> Path:
    """Where texai keeps what belongs to the machine and not to one project."""
    explicit = os.environ.get(CONFIG_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return (Path(base).expanduser() if base else Path.home() / ".config") / "texai"


def stored_token(directory: Path | None = None) -> str:
    """The access token of this machine's server: the same one at every start.

    A token made anew each time (as ``texai main.tex --host`` makes it) signs
    every device out whenever the server restarts. This one is made once and
    kept, readable by its owner only; ``TEXAI_TOKEN`` in the environment is
    used instead when set, for a container or a passphrase of one's own.
    """
    explicit = os.environ.get(TOKEN_ENV, "").strip()
    if explicit:
        if len(explicit) < MIN_TOKEN:
            raise WorkspaceError(
                "weak_token", f"{TOKEN_ENV} is too short to keep anyone out: give it "
                f"{MIN_TOKEN} characters or more."
            )
        return explicit
    path = (directory or config_dir()) / TOKEN_FILENAME
    try:
        kept = path.read_text(encoding="utf-8").strip()
    except OSError:
        kept = ""
    if len(kept) >= MIN_TOKEN:
        return kept
    token = secrets.token_urlsafe(18)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Created closed, not closed afterwards: there is no moment it can be read in.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return token


class WorkspaceError(ValueError):
    """Something asked of the workspaces cannot be done, and why.

    ``code`` is for the page to tell cases apart without reading the prose;
    ``extra`` is what it needs to carry on from there (the documents to choose
    between, the workspace that is already there).
    """

    def __init__(self, code: str, message: str, status: int = 400, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.extra = extra


@dataclass
class Workspace:
    id: str  # in the address, and never changed: a bookmark goes on working
    name: str
    document: Path  # the .tex, as it would be named to `texai`
    root: Path  # the project it was found to belong to
    put_away: bool = False
    created: float = 0.0
    used: float = 0.0
    options: dict[str, str] = field(default_factory=dict)

    def as_entry(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "document": str(self.document),
            "root": str(self.root),
            "put_away": self.put_away,
            "created": self.created,
            "used": self.used,
            **self.options,
        }

    @classmethod
    def from_entry(cls, entry: Any) -> "Workspace | None":
        """A workspace from the file, or nothing where an entry cannot be one."""
        if not isinstance(entry, dict):
            return None
        try:
            workspace_id = str(entry["id"])
            document = Path(str(entry["document"]))
            root = Path(str(entry["root"]))
        except KeyError:
            return None
        if not _ID.fullmatch(workspace_id) or not document.is_absolute() or not root.is_absolute():
            return None
        return cls(
            id=workspace_id,
            name=str(entry.get("name") or workspace_id),
            document=document,
            root=root,
            put_away=bool(entry.get("put_away")),
            created=_number(entry.get("created")),
            used=_number(entry.get("used")),
            options={
                key: str(entry[key]) for key in OPTIONS if isinstance(entry.get(key), str) and entry[key]
            },
        )

    def layout(self) -> Layout:
        """The project as it stands now: found again each time it is opened,
        since a ``latexmkrc`` may have moved the PDF since."""
        pdf = self.options.get("pdf")
        try:
            # A PDF named by hand is named from the project, as --pdf is.
            found = discover(self.document, pdf=self.root / pdf if pdf else None)
            if found.root != self.root and self.root in found.root.parents:
                # A document further down in the project (see Registry.retarget):
                # the project is still the workspace's, and so is everything
                # kept with it.
                found = discover(self.document, root=self.root, pdf=found.pdf)
            return found
        except (DiscoveryError, PathOutsideRootError) as exc:
            raise WorkspaceError("document_gone", str(exc), status=409) from exc


_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return slug or "workspace"


def _clean_name(name: str) -> str:
    return " ".join(name.split())[:MAX_NAME]


def _inside(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


class Registry:
    """The workspaces of one server: those in the file that are under its directory."""

    def __init__(self, base: str | Path, path: Path | None = None) -> None:
        self.base = Path(base).expanduser().resolve()
        if not self.base.is_dir():
            raise NotADirectoryError(f"not a directory: {self.base}")
        self.path = path or config_dir() / WORKSPACES_FILENAME

    # ----------------------------------------------------------------- file

    def _load(self) -> list[Workspace]:
        """Everything in the file, under this server's directory or not. Read
        each time: it is small, and may have been edited by hand, or by
        another server started on another directory."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        entries = data.get("workspaces") if isinstance(data, dict) else None
        found: list[Workspace] = []
        seen: set[str] = set()
        for entry in entries if isinstance(entries, list) else []:
            workspace = Workspace.from_entry(entry)
            if workspace is not None and workspace.id not in seen:
                seen.add(workspace.id)
                found.append(workspace)
        return found

    def _save(self, workspaces: list[Workspace]) -> None:
        atomic_write_json(self.path, {"workspaces": [w.as_entry() for w in workspaces]})

    def _mine(self, workspace: Workspace) -> bool:
        return _inside(workspace.root, self.base) and _inside(workspace.document, self.base)

    # ----------------------------------------------------------------- read

    def list(self) -> list[Workspace]:
        """The workspaces under this server's directory, the one used latest first."""
        mine = [workspace for workspace in self._load() if self._mine(workspace)]
        return sorted(mine, key=lambda w: (w.used, w.created), reverse=True)

    def get(self, workspace_id: str) -> Workspace:
        for workspace in self._load():
            if workspace.id == workspace_id and self._mine(workspace):
                return workspace
        raise WorkspaceError("unknown_workspace", f"No workspace {workspace_id!r}.", status=404)

    def shown(self, path: Path) -> str:
        """A path as the page shows it: from the server's directory down."""
        try:
            relative = path.relative_to(self.base).as_posix()
        except ValueError:
            return str(path)
        return "" if relative == "." else relative

    # ---------------------------------------------------------------- write

    def _resolve(self, path: str) -> Path:
        """A path the page named, held to the server's directory. Resolved
        first, so a link that leads out of it is out of it."""
        given = Path(path.strip() or ".").expanduser()
        target = (given if given.is_absolute() else self.base / given).resolve()
        if not _inside(target, self.base):
            raise WorkspaceError(
                "outside", f"{target} is not under {self.base}, the directory this server "
                "was started on.", status=403,
            )
        return target

    def _locate(self, path: str, document: str | None = None) -> Layout:
        """The document at ``path``, a directory or a .tex under the server's
        directory, and the project it belongs to. ``document`` names the .tex
        in a directory that holds several."""
        target = self._resolve(path)
        if document:
            if not target.is_dir() or Path(document).name != document:
                raise WorkspaceError("bad_document", "Name a document in that directory.")
            target = target / document
        if not target.exists():
            raise WorkspaceError("no_such_path", f"No such file or directory: {target}", status=404)

        if target.is_dir():
            found = documents_in(target)
            if len(found) > 1 and not any(tex.name == "main.tex" for tex in found):
                # Which of them is not known, but whether the directory is a
                # workspace already is: said with the question.
                held = next((w for w in self._load() if w.root == target and self._mine(w)), None)
                raise WorkspaceError(
                    "several_documents",
                    f"Several documents in {self.shown(target) or target.name}: which one?",
                    status=409,
                    documents=[tex.name for tex in found],
                    path=self.shown(target),
                    **({"workspace": held.id} if held is not None else {}),
                )
        try:
            layout = discover(target)
        except DiscoveryError as exc:
            raise WorkspaceError("no_document", str(exc), status=422) from exc
        except PathOutsideRootError as exc:
            raise WorkspaceError("outside", str(exc), status=403) from exc
        if layout.tex is None:
            raise WorkspaceError(
                "no_document", f"No .tex found for {target.name}: name the .tex itself.", status=422
            )
        if not _inside(layout.root, self.base):
            # A PDF built into a directory beside the project, above the base.
            raise WorkspaceError(
                "outside",
                f"That document's project is {layout.root}, which is not under {self.base}.",
                status=403,
            )
        return layout

    def find(
        self, path: str, name: str | None = None, document: str | None = None
    ) -> tuple[Layout, str, Workspace | None]:
        """What making a workspace of ``path`` would come to, without making
        it: the document found, what it would be called, and the workspace
        its directory already is, if it is one."""
        layout = self._locate(path, document)
        assert layout.tex is not None
        held = next((w for w in self._load() if w.root == layout.root), None)
        return layout, _clean_name(name or "") or layout.root.name or layout.tex.stem, held

    def create(
        self,
        path: str,
        name: str | None = None,
        document: str | None = None,
        replace: bool = False,
    ) -> Workspace:
        """Make a workspace of the document at ``path``, a directory or a .tex
        under the server's directory. ``document`` names the .tex in a
        directory that holds several.

        One directory is one workspace. ``replace`` makes this one in the
        place of the one its directory already is: the same address, so a
        bookmark goes on working, with this document and this name."""
        layout, name, held = self.find(path, name, document)
        assert layout.tex is not None
        everything = self._load()
        now = time.time()
        if held is not None:
            if not replace or not self._mine(held):
                raise WorkspaceError(
                    "exists",
                    f"{self.shown(layout.root) or layout.root.name} is already the workspace "
                    f"“{held.name}”. One directory is one workspace.",
                    status=409,
                    workspace=held.id,
                )
            # How the old document was built went with the old document.
            workspace = Workspace(
                id=held.id, name=name, document=layout.tex, root=layout.root,
                created=held.created, used=now,
            )
            self._save([workspace if other.id == held.id else other for other in everything])
            return workspace

        taken = {other.id for other in everything}
        base_id = _slug(name)
        workspace_id = base_id
        for n in range(2, len(taken) + 3):
            if workspace_id not in taken:
                break
            workspace_id = f"{base_id}-{n}"
        workspace = Workspace(
            id=workspace_id, name=name, document=layout.tex, root=layout.root, created=now, used=now
        )
        self._save([*everything, workspace])
        return workspace

    def _change(self, workspace_id: str, **changes: Any) -> Workspace:
        self.get(workspace_id)  # refused if it is not one of this server's
        everything = self._load()
        changed: Workspace | None = None
        for workspace in everything:
            if workspace.id == workspace_id:
                for key, value in changes.items():
                    setattr(workspace, key, value)
                changed = workspace
        assert changed is not None
        self._save(everything)
        return changed

    def rename(self, workspace_id: str, name: str) -> Workspace:
        """Call it something else. Its address stays what it was."""
        name = _clean_name(name)
        if not name:
            raise WorkspaceError("no_name", "A workspace needs a name.")
        return self._change(workspace_id, name=name)

    def documents(self, workspace_id: str) -> list[str]:
        """The documents of a workspace's project, any of which it could be
        the workspace of: each .tex with a ``\\documentclass``, in its
        directory and a few below, named from the directory down."""
        root = self.get(workspace_id).root
        found: list[str] = []
        for directory, names, _ in os.walk(root):
            where = Path(directory)
            depth = len(where.relative_to(root).parts)
            names[:] = sorted(
                name for name in names
                if depth < DOCUMENT_DEPTH and not name.startswith(".") and name not in _NOT_SOURCES
            )
            found.extend(tex.relative_to(root).as_posix() for tex in documents_in(where))
            if len(found) >= MAX_DOCUMENTS:
                break
        return found[:MAX_DOCUMENTS]

    def retarget(self, workspace_id: str, document: str) -> Workspace:
        """Make a workspace the workspace of another document in its project.

        The project stays what it was, so its conversation, its context
        folders and its address do. How the old document was built went with
        the old document."""
        workspace = self.get(workspace_id)
        target = (workspace.root / document).resolve()
        if not _inside(target, workspace.root) or target.suffix.lower() != ".tex":
            raise WorkspaceError("bad_document", "Name a .tex in this workspace's project.")
        if not target.is_file():
            raise WorkspaceError("no_such_path", f"No such document: {document}", status=404)
        options = {
            key: value for key, value in workspace.options.items()
            if key not in ("pdf", "build_cmd", "build_dir")
        }
        changed = self._change(workspace_id, document=target, options=options, used=time.time())
        try:
            changed.layout()
        except WorkspaceError:
            self._change(workspace_id, document=workspace.document, options=workspace.options)
            raise
        return changed

    def put_away(self, workspace_id: str, away: bool) -> Workspace:
        """Take a workspace off the page, or bring it back. Nothing is deleted."""
        return self._change(workspace_id, put_away=away)

    def touch(self, workspace_id: str, root: Path | None = None) -> Workspace:
        """It was worked in just now, which brings it to the head of the list.
        ``root`` is where its project was found this time, should it have moved."""
        changes: dict[str, Any] = {"used": time.time(), "put_away": False}
        if root is not None:
            changes["root"] = root
        return self._change(workspace_id, **changes)

    def forget(self, workspace_id: str) -> Workspace:
        """Take a workspace out of the list for good. Its files, and the
        conversations kept beside them, are left exactly as they are."""
        gone = self.get(workspace_id)
        self._save([workspace for workspace in self._load() if workspace.id != workspace_id])
        return gone

    # --------------------------------------------------------------- browse

    def browse(self, path: str = "") -> dict[str, Any]:
        """What is in a directory under the server's, for picking one to make
        a workspace of: its subdirectories, and the documents in each."""
        directory = self._resolve(path)
        if not directory.is_dir():
            raise WorkspaceError("no_such_path", f"Not a directory: {directory}", status=404)
        by_root = {workspace.root: workspace for workspace in self._load()}

        def describe(where: Path) -> dict[str, Any]:
            existing = by_root.get(where)
            return {
                "name": where.name,
                "path": self.shown(where),
                "documents": [tex.name for tex in documents_in(where)],
                "workspace": existing.id if existing is not None and self._mine(existing) else None,
            }

        try:
            children = sorted(
                (
                    child
                    for child in directory.iterdir()
                    if not child.name.startswith(".") and child.is_dir()
                    # A link out of the server's directory is not offered: it
                    # would be refused the moment it was picked.
                    and _inside(child.resolve(), self.base)
                ),
                key=lambda child: child.name.lower(),
            )
        except OSError as exc:
            raise WorkspaceError("unreadable", f"Cannot read {directory}: {exc}", status=403) from exc

        here = describe(directory)
        return {
            "base": str(self.base),
            **here,
            "name": directory.name,
            "parent": None if directory == self.base else self.shown(directory.parent),
            "dirs": [describe(child) for child in children[:MAX_LISTED]],
            "more": max(0, len(children) - MAX_LISTED),
        }
