"""A project on Overleaf, cloned to become a workspace.

Overleaf serves every project as a git repository, at
``https://git.overleaf.com/<id>`` for the project whose page is
``https://www.overleaf.com/project/<id>``. Git signs in there as the user
``git``, with a token made in Overleaf's account settings as the password. It
is a paid feature of Overleaf: the project's owner must have a plan with git
integration, or Overleaf refuses.

Two things are held to here:

* Only Overleaf is cloned from. The page gives a project's address or its id,
  and the address git is run on is made here from the id alone; nothing the
  page sends reaches git as an address or an option.
* The token is never on a command line, in an address, or in the project's
  ``.git/config``. It is kept once for the machine, in a file of git's own
  credential store under texai's configuration directory (mode 600), and the
  clone is told to look there for Overleaf and nowhere else. So pulling and
  pushing from the workspace afterwards, or from a terminal in it, works
  without it being asked for again; and one token serves every project of the
  account, as Overleaf means it to.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from .discover import documents_in
from .git import NON_INTERACTIVE, GitError, ignore_byproducts
from .workspaces import WorkspaceError, config_dir

__all__ = ["GIT_HOST", "clone", "has_token", "project_id", "folder_name"]

GIT_HOST = "git.overleaf.com"
CREDENTIALS_FILENAME = "overleaf-credentials"
CLONE_TIMEOUT = 300
MAX_TOKEN = 400

# An id as Overleaf writes them: letters and digits, nothing git or a
# filesystem could read as anything else.
_ID = re.compile(r"[0-9A-Za-z]{6,64}")
_ADDRESS = re.compile(
    r"(?:https?://)?(?:git@)?(?:www\.|git\.)?overleaf\.com/(?:project/|read/)?([0-9A-Za-z]+)(?:[/?#].*)?",
    re.IGNORECASE,
)
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def project_id(given: str) -> str:
    """The id of the project a page address, a git address or a bare id names."""
    text = given.strip()
    # Pasted as the whole command Overleaf shows: `git clone https://…`.
    text = next((word for word in text.split() if "overleaf.com" in word.lower()), text)
    match = _ADDRESS.fullmatch(text)
    found = match.group(1) if match else text
    if "/read/" in text.lower() or not _ID.fullmatch(found):
        raise WorkspaceError(
            "bad_project",
            "That is not an Overleaf project. Paste the address of its page, which looks like "
            "https://www.overleaf.com/project/64f0c2…",
        )
    return found


def folder_name(name: str, project: str) -> str:
    """The directory a clone goes in, under the server's: its name, made safe."""
    cleaned = _UNSAFE.sub("-", " ".join(name.split())).strip(" .-")[:60].strip(" .-")
    return cleaned or f"overleaf-{project[:8]}"


def _credentials(directory: Path | None = None) -> Path:
    return (directory or config_dir()) / CREDENTIALS_FILENAME


def has_token(directory: Path | None = None) -> bool:
    """Whether a token for Overleaf is kept on this machine."""
    try:
        return GIT_HOST in _credentials(directory).read_text(encoding="utf-8")
    except OSError:
        return False


def _helper(store: Path) -> str:
    # Run by git through a shell: quoted, since the directory may hold a space.
    return f"store --file {shlex.quote(str(store))}"


def _git(args: list[str], *, cwd: Path, timeout: int, stdin: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(  # noqa: S603 - argv list, shell=False
            ["git", *args],
            cwd=cwd,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, **NON_INTERACTIVE},
            shell=False,
        )
    except FileNotFoundError as exc:
        raise WorkspaceError("no_git", "git is not installed, or not on PATH.", status=500) from exc
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceError(
            "overleaf_slow", f"Overleaf did not answer within {timeout} seconds. Try again.", status=504
        ) from exc


def _keep_token(token: str, store: Path) -> None:
    if len(token) > MAX_TOKEN or any(ch.isspace() or ord(ch) < 32 for ch in token):
        raise WorkspaceError("bad_token", "That is not a token: it is one word, with no spaces.")
    store.parent.mkdir(parents=True, exist_ok=True)
    # Created closed, not closed afterwards.
    os.close(os.open(store, os.O_WRONLY | os.O_CREAT, 0o600))
    os.chmod(store, 0o600)
    result = _git(
        ["credential-store", "--file", str(store), "store"],
        cwd=store.parent,
        timeout=20,
        stdin=f"protocol=https\nhost={GIT_HOST}\nusername=git\npassword={token}\n\n",
    )
    if result.returncode != 0:
        raise WorkspaceError("no_git", "git could not keep the token.", status=500)


def _refusal(stderr: str, project: str, had_token: bool) -> WorkspaceError:
    text = stderr.lower()
    if "authentication failed" in text or "could not read" in text or "403" in text or "401" in text:
        if not had_token:
            return WorkspaceError(
                "token_needed",
                "Overleaf asks for a git token. Make one in Overleaf under Account settings, "
                "Git integration, and paste it here.",
                status=403,
            )
        return WorkspaceError(
            "overleaf_refused",
            "Overleaf refused. Either the token is wrong or has expired (they last a year), or "
            "the project's owner has no Overleaf plan with git integration, which is a paid "
            "feature there.",
            status=403,
        )
    if "not found" in text or "404" in text:
        return WorkspaceError(
            "no_project",
            f"Overleaf has no project {project} that this token can see.",
            status=404,
        )
    last = next((line for line in reversed(stderr.strip().splitlines()) if line.strip()), "")
    return WorkspaceError(
        "clone_failed", f"The project could not be cloned. git said: {last or 'nothing'}", status=502
    )


def _keep_builds_out(folder: Path) -> None:
    """What building it here writes stays here. Overleaf builds for itself and
    keeps neither the by-products nor the PDF in the project; without this the
    first commit made here would push a dozen of them to every co-author."""
    pdfs: list[str] = []
    for directory in {folder, *(tex.parent for tex in folder.rglob("*.tex") if ".git" not in tex.parts)}:
        for document in documents_in(directory):
            pdfs.append(document.with_suffix(".pdf").relative_to(folder).as_posix())
    try:
        ignore_byproducts(folder, also=tuple(sorted(pdfs)))
    except GitError:
        pass  # the clone is good all the same


def clone(
    base: Path,
    given: str,
    name: str = "",
    token: str = "",
    *,
    directory: Path | None = None,
    address: str | None = None,
) -> Path:
    """Clone a project into a new directory under ``base``, and return it.

    ``token`` is kept for the next time when given; without one, the one kept
    is used. ``directory`` is where it is kept, and ``address`` what is cloned
    from: both are for the tests, which have no Overleaf to ask.
    """
    project = project_id(given)
    token = token.strip()
    store = _credentials(directory)
    if token:
        _keep_token(token, store)
    elif not has_token(directory):
        raise WorkspaceError(
            "token_needed",
            "Overleaf asks for a git token. Make one in Overleaf under Account settings, "
            "Git integration, and paste it here.",
            status=403,
        )

    target = base / folder_name(name, project)
    if target.parent != base:
        raise WorkspaceError("bad_name", "Give it a plain name, not a path.")
    if target.exists():
        raise WorkspaceError(
            "folder_exists",
            f"There is already a {target.name} under {base}. Give this one another name.",
            status=409,
        )

    url = address or f"https://{GIT_HOST}/{project}"
    scope = f"credential.https://{GIT_HOST}"
    # Overleaf's credentials come from texai's own file and no other helper:
    # a token just typed is the one used, and it lands in no keychain.
    helpers = ["-c", f"{scope}.helper=", "-c", f"{scope}.helper={_helper(store)}",
               "-c", f"{scope}.username=git"]
    try:
        result = _git([*helpers, "clone", "--", url, str(target)], cwd=base, timeout=CLONE_TIMEOUT)
        if result.returncode != 0:
            raise _refusal(result.stderr or "", project, bool(token))
    except WorkspaceError:
        # git removes what it began; what a timeout left is removed here, and
        # only ever the directory this call made.
        shutil.rmtree(target, ignore_errors=True)
        raise

    # The same for every pull and push from the clone, here or in a terminal.
    for value in ("", _helper(store)):
        _git(["config", "--add", f"{scope}.helper", value], cwd=target, timeout=20)
    _git(["config", f"{scope}.username", "git"], cwd=target, timeout=20)
    _keep_builds_out(target)
    return target
