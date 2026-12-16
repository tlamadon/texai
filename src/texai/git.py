"""Git for the project under review.

Status and commits are scoped to ``--root`` with an explicit pathspec, because
the project root is often a subdirectory of a larger repository. A commit made
here cannot pick up your unrelated staged work elsewhere in the tree. Pulls
update the whole branch, but refuse to autostash changes outside the root.

Nothing runs through a shell, and network operations run with prompting turned
off so a missing credential fails in seconds instead of hanging on a password
prompt no one can see.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import AppConfig

__all__ = [
    "GitError",
    "GitFile",
    "GitStatus",
    "probe",
    "fetch_remote",
    "RemoteWatch",
    "BYPRODUCTS",
    "ignore_byproducts",
    "scoped_diff",
    "commit",
    "pull_rebase",
    "pull_settling",
    "summarize",
    "tip",
    "push",
]

LOCAL_TIMEOUT = 20
NETWORK_TIMEOUT = 120
FETCH_TIMEOUT = 30
# How often a background fetch may go to the network, per project.
FETCH_INTERVAL = 60.0
MAX_MESSAGE_CHARS = 4000
MAX_LISTED_FILES = 200

# Prompting off: without this a push to a repo needing credentials blocks on a
# terminal prompt that the browser user will never see.
NON_INTERACTIVE = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "SSH_ASKPASS_REQUIRE": "never",
    "GIT_SSH_COMMAND": "ssh -oBatchMode=yes",
}

# Two-letter status codes from porcelain v2, in the order git reports them.
_STATE_NAMES = {
    "M": "modified",
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "typechange",
}


# What a LaTeX build leaves beside the source, by name: never wanted in a
# commit, and with latexmk at work a dozen of them for every document. Only
# what TeX and its helpers write; a PDF is not here, since a figure is one.
BYPRODUCTS = (
    "*.aux", "*.bbl", "*.bcf", "*.blg", "*.fdb_latexmk", "*.fls", "*.log", "*.out",
    "*.synctex.gz", "*.synctex(busy)", "*.synctex", "*.toc", "*.lof", "*.lot",
    "*.nav", "*.snm", "*.vrb", "*.run.xml", "*-blx.bib", "*.idx", "*.ind", "*.ilg",
    "*.glo", "*.gls", "*.glg", "*.acn", "*.acr", "*.alg", "*.brf", "*.dvi", "*.xdv",
    "*.loa", "*.lol", "*.thm", "*.tdo", "*.auxlock",
)  # fmt: skip
EXCLUDE_HEADING = "# LaTeX by-products (texai)"


def _is_byproduct(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in BYPRODUCTS)


class GitError(RuntimeError):
    """A git command failed; the message is meant to be shown to the user."""


@dataclass
class GitFile:
    path: str
    state: str
    staged: bool

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "state": self.state, "staged": self.staged}


@dataclass
class GitStatus:
    """What git knows about the project root, as far as the root is concerned."""

    repo: bool = False
    reason: str | None = None
    toplevel: str | None = None
    scoped: bool = False  # the root is a subdirectory of the repository
    branch: str | None = None
    detached: bool = False
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    files: list[GitFile] = field(default_factory=list)
    truncated: bool = False

    @property
    def dirty(self) -> int:
        return len(self.files)

    @property
    def byproducts(self) -> int:
        """Untracked files that a LaTeX build left: offered to be ignored."""
        return sum(1 for f in self.files if f.state == "untracked" and _is_byproduct(f.path))

    @property
    def conflicted(self) -> bool:
        return any(f.state == "conflicted" for f in self.files)

    def as_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "reason": self.reason,
            "toplevel": self.toplevel,
            "scoped": self.scoped,
            "branch": self.branch,
            "detached": self.detached,
            "upstream": self.upstream,
            "ahead": self.ahead,
            "behind": self.behind,
            "dirty": self.dirty,
            "conflicted": self.conflicted,
            "byproducts": self.byproducts,
            "truncated": self.truncated,
            "files": [f.as_dict() for f in self.files[:MAX_LISTED_FILES]],
        }


def _run(
    config: AppConfig,
    args: list[str],
    *,
    timeout: int = LOCAL_TIMEOUT,
    network: bool = False,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """Run one git command in the project root. Never through a shell."""
    env = dict(os.environ)
    if network:
        env.update(NON_INTERACTIVE)

    try:
        result = subprocess.run(  # noqa: S603 - argv list, shell=False
            ["git", *args],
            cwd=config.root,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            shell=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git is not installed, or not on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(
            f"git {args[0]} timed out after {timeout}s. If it needs a password, "
            "run it once in a terminal so the credential is cached."
        ) from exc

    if check and result.returncode != 0:
        raise GitError(_message(result))
    return result


def _message(result: subprocess.CompletedProcess) -> str:
    """The most useful line git produced, for showing in the UI."""
    text = (result.stderr or "").strip() or (result.stdout or "").strip()
    return text or f"git exited with status {result.returncode}."


# ------------------------------------------------------------------ reading


def probe(config: AppConfig) -> GitStatus:
    """Where the project root stands: branch, upstream, and what is uncommitted.

    Never raises for the ordinary "not a repository" case — that is a state the
    UI shows, not an error.
    """
    try:
        top = _run(config, ["rev-parse", "--show-toplevel"])
    except GitError as exc:
        return GitStatus(repo=False, reason=str(exc))

    if top.returncode != 0:
        return GitStatus(repo=False, reason="This project is not inside a git repository.")

    toplevel = Path(top.stdout.strip())
    status = GitStatus(
        repo=True,
        toplevel=str(toplevel),
        scoped=toplevel.resolve() != config.root.resolve(),
    )

    # relativePaths=false pins paths to the repository root regardless of the
    # user's config, so the offset below is the only place paths are rebased.
    result = _run(
        config,
        [
            "-c",
            "status.relativePaths=false",
            "status",
            "--porcelain=v2",
            "--branch",
            # "all", not "normal": a new directory should count as the files
            # in it, which is what the number in the UI claims to be.
            "--untracked-files=all",
            "--",
            ".",
        ],
    )
    if result.returncode != 0:
        status.reason = _message(result)
        return status

    _parse_status(result.stdout, toplevel, config.root, status)
    return status


def _parse_status(text: str, toplevel: Path, root: Path, status: GitStatus) -> None:
    for line in text.splitlines():
        if line.startswith("# branch.head "):
            head = line[len("# branch.head ") :].strip()
            status.detached = head == "(detached)"
            status.branch = None if status.detached else head
        elif line.startswith("# branch.upstream "):
            status.upstream = line[len("# branch.upstream ") :].strip()
        elif line.startswith("# branch.ab "):
            for part in line[len("# branch.ab ") :].split():
                if part.startswith("+"):
                    status.ahead = int(part[1:])
                elif part.startswith("-"):
                    status.behind = int(part[1:])
        elif line.startswith(("1 ", "2 ", "u ", "? ")):
            entry = _parse_entry(line, toplevel, root)
            if entry is not None:
                status.files.append(entry)

    status.truncated = len(status.files) > MAX_LISTED_FILES


def _parse_entry(line: str, toplevel: Path, root: Path) -> GitFile | None:
    kind, _, rest = line.partition(" ")

    if kind == "?":
        return _make_file(rest.strip(), "untracked", staged=False, toplevel=toplevel, root=root)

    # Porcelain v2 field counts, path last:
    #   1 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <path>
    #   2 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <score> <path>\t<origPath>
    # Unmerged entries have three index modes and hashes before the path.
    fields = rest.split(" ", {"1": 7, "2": 8, "u": 9}[kind])
    if len(fields) < 2:
        return None
    xy = fields[0]

    if kind == "u":
        return _make_file(fields[-1], "conflicted", staged=False, toplevel=toplevel, root=root)

    # A rename carries "<path>\t<original>"; the new name is what matters here.
    path = fields[-1].split("\t")[0]
    staged = xy[0] != "."
    code = xy[0] if staged else xy[1]
    return _make_file(
        path, _STATE_NAMES.get(code, "modified"), staged=staged, toplevel=toplevel, root=root
    )


def _make_file(path: str, state: str, *, staged: bool, toplevel: Path, root: Path) -> GitFile | None:
    """Rebase a repository-relative path onto the project root, dropping outsiders."""
    absolute = (toplevel / path).resolve()
    try:
        relative = absolute.relative_to(root.resolve())
    except ValueError:
        return None  # outside --root; not ours to report or commit
    return GitFile(path=relative.as_posix(), state=state, staged=staged)


# Last background fetch per project root, so opening the panel repeatedly does
# not hammer the remote.
_LAST_FETCH: dict[str, float] = {}


def fetch_remote(config: AppConfig, *, force: bool = False) -> bool:
    """Refresh remote-tracking refs so "behind" means something.

    Nothing else updates them, so without this the panel would report 0 behind
    forever and the Pull button would never show a count. Best-effort by design:
    being offline is not an error worth showing anyone.
    """
    key = str(config.root)
    now = time.monotonic()
    if not force and now - _LAST_FETCH.get(key, -FETCH_INTERVAL) < FETCH_INTERVAL:
        return False

    remotes = _run(config, ["remote"])
    if remotes.returncode != 0 or not remotes.stdout.strip():
        _LAST_FETCH[key] = now
        return False

    _LAST_FETCH[key] = now
    result = _run(
        config, ["fetch", "--quiet"], timeout=FETCH_TIMEOUT, network=True
    )
    return result.returncode == 0


def ignore_byproducts(root: Path, also: tuple[str, ...] = ()) -> dict[str, Any]:
    """Have git leave LaTeX's by-products under ``root`` alone, in this clone.

    Written to the clone's own ``.git/info/exclude`` and not to a
    ``.gitignore``: that would be a file added to the project, pushed to every
    co-author and, with Overleaf, shown in their file list. This changes what
    git offers here and nothing anyone else sees. Files already tracked stay
    tracked, whatever their name. ``also`` is more patterns, from the root.
    """
    root = root.resolve()

    def ask(*args: str) -> str:
        try:
            result = subprocess.run(  # noqa: S603 - argv list, shell=False
                ["git", *args], cwd=root, capture_output=True, text=True,
                timeout=LOCAL_TIMEOUT, shell=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise GitError("git is not installed, or did not answer.") from exc
        if result.returncode != 0:
            raise GitError(_message(result))
        return result.stdout.strip()

    toplevel = Path(ask("rev-parse", "--show-toplevel")).resolve()
    exclude = Path(ask("rev-parse", "--git-path", "info/exclude"))
    exclude = exclude if exclude.is_absolute() else root / exclude
    # A project that is part of a bigger repository: only what is under it.
    inside = root.relative_to(toplevel).as_posix() if root != toplevel else ""
    under = f"/{inside}/**/" if inside else ""
    wanted = [f"{under}{pattern}" for pattern in BYPRODUCTS]
    wanted += [f"/{inside}/{extra.lstrip('/')}" if inside else f"/{extra.lstrip('/')}" for extra in also]

    try:
        text = exclude.read_text(encoding="utf-8")
    except OSError:
        text = ""
    present = {line.strip() for line in text.splitlines()}
    new = [pattern for pattern in wanted if pattern not in present]
    if new:
        lines = [] if EXCLUDE_HEADING in present else [EXCLUDE_HEADING]
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            if text and not text.endswith("\n"):
                handle.write("\n")
            handle.write("\n".join([*lines, *new]) + "\n")
    return {"added": len(new), "output": "LaTeX by-products are left out of git here."}


class RemoteWatch:
    """Notices when the remote has moved: a co-author pushed, or someone
    typed in Overleaf, and the branch here is now further behind (or, after a
    pull elsewhere, less far).

    Nothing tells a clone that its remote changed; it has to ask. So this is
    asked on a timer by whoever holds it (see texai.server), and answers only
    when the number of commits to pull is not what it was the last time.
    """

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.behind = 0

    def check(self) -> GitStatus | None:
        """Fetch, and the status if what there is to pull has changed."""
        try:
            if not fetch_remote(self.config, force=True):
                return None  # no remote, or it could not be reached this time
            status = probe(self.config)
        except GitError:
            return None
        if not status.repo or status.behind == self.behind:
            return None
        self.behind = status.behind
        return status

    def seen(self, behind: int) -> None:
        """What a pull or a push here left: not news the next time."""
        self.behind = behind


def scoped_diff(config: AppConfig, max_chars: int = 12000) -> str:
    """Everything uncommitted under the root, as a diff, for writing a message.

    Untracked files appear as a name-only listing: their whole contents would
    swamp the diff, and their names carry most of the signal.
    """
    parts: list[str] = []

    tracked = _run(config, ["diff", "HEAD", "--", "."])
    if tracked.returncode != 0:  # no commits yet, so HEAD does not resolve
        tracked = _run(config, ["diff", "--", "."])
    if tracked.stdout.strip():
        parts.append(tracked.stdout)

    untracked = _run(config, ["ls-files", "--others", "--exclude-standard", "--", "."])
    names = [n for n in untracked.stdout.splitlines() if n.strip()]
    if names:
        listing = "\n".join(f"  {n}" for n in names[:50])
        parts.append(f"New files (contents not shown):\n{listing}")

    diff = "\n\n".join(parts)
    if len(diff) > max_chars:
        diff = diff[:max_chars] + "\n\n[diff truncated]"
    return diff


def summarize(status: GitStatus) -> str:
    """A plain fallback commit message, used when the agent cannot write one."""
    if not status.files:
        return "Update project files"
    names = [f.path for f in status.files]
    if len(names) == 1:
        return f"Update {names[0]}"
    head = ", ".join(names[:3])
    if len(names) > 3:
        head += f" and {len(names) - 3} more"
    return f"Update {head}"


# ------------------------------------------------------------------ writing


def commit(config: AppConfig, message: str) -> dict[str, Any]:
    """Stage and commit everything under the project root.

    The pathspec is what keeps this honest: work staged elsewhere in a larger
    repository stays staged and uncommitted.
    """
    text = message.strip()
    if not text:
        raise GitError("A commit needs a message.")
    if len(text) > MAX_MESSAGE_CHARS:
        raise GitError(f"That commit message is too long ({len(text)} characters).")

    before = probe(config)
    if not before.repo:
        raise GitError(before.reason or "This project is not inside a git repository.")
    if before.conflicted:
        raise GitError("Resolve the merge conflicts first — some files are still conflicted.")
    if not before.files:
        raise GitError("Nothing to commit.")

    _run(config, ["add", "-A", "--", "."], check=True)
    result = _run(config, ["commit", "-m", text, "--", "."])
    if result.returncode != 0:
        raise GitError(_message(result))

    sha = _run(config, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return {
        "commit": sha,
        "subject": text.splitlines()[0],
        "files": [f.path for f in before.files],
        "output": (result.stdout or "").strip(),
    }


def pull_rebase(config: AppConfig) -> dict[str, Any]:
    """Replay local commits on upstream, temporarily stashing tracked edits.

    Git keeps the autostash if restoring it fails. That can happen even when
    pull exits successfully, so check the index and stash before claiming
    success. Untracked files stay in place, protected by git's usual checks.
    """
    status = probe(config)
    if not status.repo:
        raise GitError(status.reason or "This project is not inside a git repository.")
    if _rebase_in_progress(config):
        raise GitError(
            "A rebase is already in progress. Finish it in a terminal "
            "(git rebase --continue) or abort it (git rebase --abort)."
        )
    if _has_conflicts(config):
        raise GitError("Resolve the merge conflicts first — some files are still conflicted.")
    if not status.upstream:
        raise GitError(
            f"The branch {status.branch or 'HEAD'} has no upstream to pull from. "
            "Set one with: git push -u origin <branch>"
        )
    if status.scoped:
        # Autostash is repository-wide, unlike our status and commit pathspecs.
        # In particular, it must not unstage someone's work outside --root.
        outside = _run(
            config,
            ["status", "--porcelain=v1", "--untracked-files=no", "--", ":/", ":(exclude)."],
            check=True,
        )
        if outside.stdout.strip():
            raise GitError(
                "There are uncommitted changes outside the project root. "
                "Commit or stash those in a terminal before pulling here."
            )

    stash_before = _stash_head(config)
    result = _run(config, ["pull", "--rebase", "--autostash"], timeout=NETWORK_TIMEOUT, network=True)
    if result.returncode != 0:
        # A conflicted rebase leaves the tree mid-operation; say so plainly.
        text = _message(result)
        if _rebase_in_progress(config):
            text += (
                "\n\nThe rebase stopped on a conflict and is still in progress. "
                "Finish it in a terminal (git rebase --continue) or abort it "
                "(git rebase --abort)."
            )
        raise GitError(text)

    conflicted = _has_conflicts(config)
    if conflicted or _stash_head(config) != stash_before:
        text = (
            "Upstream changes were pulled, but your uncommitted work could not "
            "be restored cleanly. Git kept a copy in the stash (git stash list). "
        )
        if conflicted:
            text += "Resolve the conflicts and stage the resolved files before continuing."
        else:
            text += "Review the saved changes in a terminal before continuing."
        raise GitError(text)

    # Stash restoration is reported on stderr, even when pull prints to stdout.
    return {"output": "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())}


def pull_settling(config: AppConfig) -> dict[str, Any]:
    """Pull, and where the pulled work and the author's meet on the same
    lines, settle it here: nothing is left for a terminal.

    ``pull_rebase`` stops in one of two states, and both end the same way
    (see :mod:`texai.conflicts`): the author's text in the file, the pulled
    version above it as a proposal, and git told the matter is closed.

    - Commits made here and commits pulled changed the same lines. The rebase
      is called off, which puts everything back, and the pull is made as a
      merge instead: one meeting of the two histories, not one for each
      commit replayed.
    - Uncommitted work would not go back on top of what was pulled. Git has
      kept it in the stash, which is dropped once the files hold both.

    What cannot be read as two versions of some lines (a PDF built on both
    sides, a file one side deleted) undoes the pull altogether and says why.
    """
    stash_before = _stash_head(config)
    head_before = _run(config, ["rev-parse", "HEAD"], check=True).stdout.strip()
    # Asked now: in the middle of a rebase the branch has no upstream to name.
    upstream = probe(config).upstream or ""
    try:
        return {**pull_rebase(config), "conflicts": []}
    except GitError as exc:
        refused = exc
    if not upstream:
        raise refused
    settled: list[dict[str, Any]] = []

    if _rebase_in_progress(config):
        # Back to before the pull, uncommitted work included.
        _run(config, ["rebase", "--abort"], check=True)
        merged = _run(config, ["merge", "--no-edit", "--autostash", upstream], timeout=NETWORK_TIMEOUT)
        if _merge_in_progress(config):
            try:
                settled += _settle_unmerged(config, mine_first=True, since=head_before, upstream=upstream)
            except GitError:
                _run(config, ["merge", "--abort"])
                raise
            # Concludes the merge, and puts the uncommitted work back.
            _run(config, ["commit", "--no-edit", "--no-verify"], check=True)
        elif merged.returncode != 0:
            raise GitError(_message(merged))

    if _has_conflicts(config):
        if _rebase_in_progress(config) or _merge_in_progress(config):
            raise refused
        kept = _stash_head(config)
        if kept == stash_before:
            raise refused  # not a state made by this pull: left as it is
        try:
            settled += _settle_unmerged(config, mine_first=False, since=head_before, upstream=upstream)
        except GitError:
            # The work is whole in the stash: back to before the pull, and
            # onto that it goes without a hitch.
            _run(config, ["reset", "--hard", "--quiet", head_before], check=True)
            _run(config, ["stash", "pop", "--quiet"], check=True)
            raise
        # The index still says "unmerged"; the files say what is wanted.
        _run(config, ["reset", "--quiet"], check=True)
        _run(config, ["stash", "drop", "--quiet"], check=True)
    elif not settled:
        raise refused

    return {
        "output": "Pulled. Where the pulled lines met yours, your text is kept and the "
        "pulled version is a proposal above it.",
        "conflicts": settled,
    }


def _settle_unmerged(
    config: AppConfig, *, mine_first: bool, since: str, upstream: str
) -> list[dict[str, Any]]:
    """Write every conflicted file without its conflicts. All of them or none:
    a file that cannot be settled raises before any is touched."""
    from .conflicts import LATEX_SUFFIXES, ConflictError, settle

    toplevel = Path(_run(config, ["rev-parse", "--show-toplevel"], check=True).stdout.strip())
    names = _run(
        config, ["diff", "--name-only", "--diff-filter=U", "-z", "--", ":/"], check=True
    ).stdout.split("\0")
    names = [name for name in dict.fromkeys(names) if name]
    source = _pulled_from(config, upstream)
    written: list[tuple[Path, str]] = []
    settled: list[dict[str, Any]] = []
    for name in names:
        path = toplevel / name
        try:
            text = path.read_text(encoding="utf-8")
            authors = _run(
                config, ["log", "--format=%an", f"{since}..{upstream}", "--", f":/{name}"]
            ).stdout.split("\n")
            by = next((author.strip() for author in authors if author.strip()), "co-author")
            new, entries = settle(
                text,
                mine_first=mine_first,
                latex=path.suffix.lower() in LATEX_SUFFIXES,
                by=by,
                label=f"pulled from {source}",
            )
        except (OSError, UnicodeDecodeError, ConflictError) as exc:
            raise GitError(
                f"{name} was changed on both sides in a way that cannot be merged line by "
                "line (a built PDF, or a file one side removed), so the pull was undone and "
                "everything is as it was. Commit your version of it, or remove it from git, "
                "and pull again."
            ) from exc
        if not entries:
            raise GitError(
                f"{name} is in conflict in a way that cannot be merged line by line, so the "
                "pull was undone and everything is as it was."
            )
        try:
            shown = path.resolve().relative_to(config.root.resolve()).as_posix()
        except ValueError:
            shown = name  # outside the project, in the repository it is part of
        written.append((path, new))
        settled += [{"file": shown, **entry} for entry in entries]
    for path, new in written:
        path.write_text(new, encoding="utf-8")
    if written:
        _run(config, ["add", "--", *[str(path) for path, _ in written]], check=True)
    return settled


def _pulled_from(config: AppConfig, upstream: str) -> str:
    """What to call the other side: Overleaf where that is what it is."""
    remote = upstream.split("/", 1)[0] if "/" in upstream else ""
    if remote:
        url = _run(config, ["remote", "get-url", remote]).stdout.strip().lower()
        if "overleaf.com" in url:
            return "Overleaf"
    return remote or "the remote"


def tip(config: AppConfig, name: str) -> str:
    """The commit a name stands for now (``HEAD``, ``@{upstream}``), or ""."""
    return _run(config, ["rev-parse", "--verify", "--quiet", name]).stdout.strip()


def _merge_in_progress(config: AppConfig) -> bool:
    return _run(config, ["rev-parse", "--verify", "--quiet", "MERGE_HEAD"]).returncode == 0


def push(config: AppConfig) -> dict[str, Any]:
    """Publish local commits.

    With no upstream configured this sets one, but only when the choice is
    unambiguous — a single remote.
    """
    status = probe(config)
    if not status.repo:
        raise GitError(status.reason or "This project is not inside a git repository.")
    if status.detached:
        raise GitError("HEAD is detached, so there is no branch to push.")

    args = ["push"]
    if not status.upstream:
        remotes = [
            r for r in _run(config, ["remote"]).stdout.split() if r
        ]
        if not remotes:
            raise GitError("This repository has no remote to push to.")
        if len(remotes) > 1:
            raise GitError(
                f"The branch {status.branch} has no upstream and this repository has "
                f"several remotes ({', '.join(remotes)}). Set one with: "
                f"git push -u <remote> {status.branch}"
            )
        args += ["--set-upstream", remotes[0], status.branch or "HEAD"]

    result = _run(config, args, timeout=NETWORK_TIMEOUT, network=True)
    if result.returncode != 0:
        raise GitError(_message(result))

    # git reports a push on stderr even when it works.
    return {"output": (result.stderr or result.stdout or "").strip() or "Pushed."}


def _rebase_in_progress(config: AppConfig) -> bool:
    git_dir = _run(config, ["rev-parse", "--git-dir"]).stdout.strip()
    if not git_dir:
        return False
    base = (config.root / git_dir).resolve()
    return (base / "rebase-merge").exists() or (base / "rebase-apply").exists()


def _has_conflicts(config: AppConfig) -> bool:
    # Include the whole repository, even when the project is a subdirectory.
    return bool(_run(config, ["ls-files", "--unmerged", "--", ":/"], check=True).stdout)


def _stash_head(config: AppConfig) -> str:
    # A missing stash ref is ordinary, hence no check=True.
    return _run(config, ["rev-parse", "--verify", "--quiet", "refs/stash"]).stdout.strip()
