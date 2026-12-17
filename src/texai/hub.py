"""``texai serve``: one server, one address, and a workspace for each document.

The application for a single document (texai.server) already holds everything
one piece of work needs: its agent, its event stream, its review of pending
changes. So a server for several is that application, once for each workspace,
behind a page that lists them:

* ``/`` is the list, where a workspace is opened, made, renamed or put away;
* ``/w/<id>/`` is a workspace: the same page ``texai main.tex`` serves at
  ``/``, asking for everything relative to where it is;
* ``/open?path=...`` is a link to a document, which asks before it makes a
  workspace of it, and ``/agent-skill`` tells an agent how to write one;
* the door is here, once, for all of them: the names answered to, the access
  token, and a page to give it on (texai.signin).

A workspace is started the first time it is asked for and then kept: its
agent holds a conversation that is expensive to rebuild, and its PDF is kept
fresh in the background as a single document's is. Each runs the lifespan of
its own application in a task of its own, because a mounted application's
lifespan is never run by the one it is mounted in.
"""

from __future__ import annotations

import asyncio
import html
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import parse_qs, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from . import __version__
from .access import MANIFEST_PATH, PUBLIC_PATHS, Access
from .agent import create_agent
from .agent_tools import TOOLS_MOUNT, TOOLS_PATH
from .config import AppConfig
from .events import EventBus
from .demo import DemoError, place_demo
from .models import WorkspaceChange, WorkspaceCreate, WorkspaceExample, WorkspaceFromOverleaf
from . import overleaf
from .paths import PathOutsideRootError
from .quick import QuickSession
from .server import MANIFEST, NO_STORE, STATIC_DIR, RevalidatingStatic, create_app
from .sessions import last_session
from .signin import (
    FAILURE_DELAY_SECONDS,
    SIGNIN_PATH,
    SIGNOUT_PATH,
    Attempts,
    safe_next,
    signin_address,
    signin_page,
)
from .update import Restart, UpdateCheck, UpdateRefused, apply_update
from .workspaces import Registry, Workspace, WorkspaceError

__all__ = ["OPEN_PATH", "SKILL_PATH", "WORKSPACE_PREFIX", "Hub", "Settings", "create_hub"]

WORKSPACE_PREFIX = "/w"
# A link to a document: asks, on the page of workspaces, whether to make a
# workspace of it or open the one it already is. What an agent hands over
# when it has written something to be looked at.
OPEN_PATH = "/open"
# How such a link is written, for an agent to read.
SKILL_PATH = "/agent-skill"
# Signed in once on a device is signed in: the token does not change, and a
# browser keeps no cookie much longer than this whatever it is told.
COOKIE_SECONDS = 365 * 86400


@dataclass(frozen=True)
class Settings:
    """What every workspace is opened with, unless its own entry says otherwise."""

    agent: str = "claude"
    model: str | None = None
    effort: str | None = None
    quick: bool = True
    synctex: str = "synctex"
    update_check: UpdateCheck | None = None
    # How the server is stopped for its launcher to start a newer version.
    restart: Restart | None = None
    # Rebuild a PDF that has fallen behind its sources, the first build included.
    keep_fresh: bool = True


class _Session:
    """One workspace, open: its application, and the task its lifespan runs in.

    The lifespan is entered and left by the same task, which is what the task
    groups inside it require; a request that happens to open the workspace
    cannot be that task, since it ends long before the workspace does.
    """

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._failed: BaseException | None = None

    async def _run(self) -> None:
        try:
            async with self.app.router.lifespan_context(self.app):
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # noqa: BLE001 - handed to whoever is waiting
            self._failed = exc
            self._ready.set()
            if not isinstance(exc, Exception):
                raise

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())
        await self._ready.wait()
        if self._failed is not None:
            raise self._failed

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await self._task
            except BaseException:  # noqa: BLE001 - it is being stopped either way
                pass

    @property
    def busy(self) -> bool:
        return bool(getattr(getattr(self.app.state, "turns", None), "busy", False))


class Hub:
    """The workspaces of a running server, and those of them that are open."""

    def __init__(
        self,
        registry: Registry,
        access: Access | None = None,
        settings: Settings | None = None,
        opener: Callable[[Workspace], FastAPI] | None = None,
    ) -> None:
        self.registry = registry
        self.access = access or Access()
        self.settings = settings or Settings()
        # Injectable so tests can open a workspace without an agent behind it.
        self._opener = opener or self.build
        self._sessions: dict[str, _Session] = {}
        self._opening = asyncio.Lock()

    # ----------------------------------------------------------------- open

    def told(self, workspace_id: str) -> dict[str, Any]:
        """What a workspace's page is told of itself."""
        try:
            name = self.registry.get(workspace_id).name
        except WorkspaceError:
            name = workspace_id  # forgotten while a window was still on it
        return {"id": workspace_id, "name": name, "home": "../../"}

    def build(self, workspace: Workspace) -> FastAPI:
        """The application for one workspace: what ``texai <document>`` builds
        for its one document, carrying on the conversation it had last."""
        settings, options = self.settings, workspace.options
        layout = workspace.layout()
        if layout.root != self.registry.base and self.registry.base not in layout.root.parents:
            raise WorkspaceError(
                "outside",
                f"{workspace.name} now belongs to {layout.root}, which is not under "
                f"{self.registry.base}.",
                status=403,
            )
        try:
            config = AppConfig.create(
                layout.root,
                layout.pdf,
                synctex_executable=settings.synctex,
                build_command=options.get("build_cmd"),
                build_dir=options.get("build_dir"),
                root_tex=layout.tex,
            )
        except (PathOutsideRootError, NotADirectoryError) as exc:
            raise WorkspaceError("outside", str(exc), status=409) from exc

        kind = options.get("agent", settings.agent)
        model = options.get("model", settings.model)
        effort = options.get("effort", settings.effort)
        try:
            agent = create_agent(
                kind,
                config,
                EventBus(),
                model=model,
                tools_url=self.access.url(f"{WORKSPACE_PREFIX}/{workspace.id}{TOOLS_PATH}"),
                effort=effort,
            )
        except ValueError as exc:
            raise WorkspaceError("bad_agent", str(exc), status=409) from exc
        # A workspace is come back to, from another browser or after a restart,
        # and is expected to be where it was left: the conversation too.
        resume = last_session(config.root, kind)
        if resume:
            agent.resume(resume)
        quick = None
        if kind == "claude" and settings.quick:
            quick = QuickSession(config, agent.bus, model=model, effort=effort)
        workspace_id = workspace.id
        return create_app(
            config,
            agent=agent,
            quick=quick,
            update_check=settings.update_check,
            restart=settings.restart,
            keep_fresh=settings.keep_fresh,
            access=self.access,
            guarded=False,
            workspace=lambda: self.told(workspace_id),
            # A folder to draw on is held to the server's directory, as a
            # workspace is: the page may be open on another machine.
            context_limit=self.registry.base,
        )

    async def app_for(self, workspace_id: str) -> FastAPI:
        """The running application of a workspace, started if it is not."""
        session = self._sessions.get(workspace_id)
        if session is not None:
            return session.app
        async with self._opening:
            session = self._sessions.get(workspace_id)
            if session is None:
                workspace = self.registry.get(workspace_id)
                # Reads the project to find its document: off the event loop.
                app = await asyncio.to_thread(self._opener, workspace)
                session = _Session(app)
                await session.start()
                self._sessions[workspace_id] = session
                root = getattr(getattr(app.state, "config", None), "root", None)
                if isinstance(root, Path) and root != workspace.root:
                    self.registry.touch(workspace_id, root=root)
        return session.app

    async def close(self, workspace_id: str) -> None:
        session = self._sessions.pop(workspace_id, None)
        if session is not None:
            await session.stop()

    async def close_all(self) -> None:
        for workspace_id in list(self._sessions):
            await self.close(workspace_id)

    # ----------------------------------------------------------------- tell

    def busy(self, workspace_id: str) -> bool:
        """Whether the agent is in the middle of a turn there."""
        session = self._sessions.get(workspace_id)
        return session is not None and session.busy

    def describe(self, workspace: Workspace) -> dict[str, Any]:
        """A workspace as the page of them shows it."""
        session = self._sessions.get(workspace.id)
        try:
            document = workspace.document.relative_to(workspace.root).as_posix()
        except ValueError:
            document = workspace.document.name
        return {
            "id": workspace.id,
            "name": workspace.name,
            # Where it is, from the server's directory down ("" is that directory).
            "path": self.registry.shown(workspace.root),
            "document": document,
            "putAway": workspace.put_away,
            "usedAt": int(workspace.used * 1000),
            "open": session is not None,
            "busy": session.busy if session is not None else False,
            # Moved or deleted since: said on its card before it is opened.
            "missing": not workspace.document.is_file(),
        }

    def pending(self) -> list[str]:
        """The workspaces the agent is at work in, by name."""
        return [self.told(wid)["name"] for wid, session in self._sessions.items() if session.busy]


def _secure(request: Request) -> bool:
    """Whether the browser reached this over HTTPS, here or at a proxy in front."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return forwarded == "https" or request.url.scheme == "https"


def _skill(address: str, base: Path | None) -> str:
    """How a link to a document is written, as a skill an agent can keep.

    ``address`` is the server as whoever asked reached it, so the links made
    from this are ones that same reader can follow. ``base`` is left out for
    a reader who has not shown the token: where the papers are on this
    machine is not a stranger's to know.
    """
    under = f"`{base}`" if base is not None else "the directory the server was started on"
    return f"""---
name: texai-open
description: Hand the user a link that opens a LaTeX document in texai, as a workspace with its PDF, its source and an agent. Use after writing or changing a LaTeX document the user will want to look at, or when asked to open one in texai.
---

# Opening a document in texai

texai is running at {address} and shows LaTeX documents that are under
{under}. To have the user open one, give them a link:

    {address}{OPEN_PATH}?path=<path>&document=<file.tex>&name=<name>

- `path` (required): the directory of the document, or the `.tex` itself.
  Absolute, or relative to the server's directory. It must be under that
  directory; anything else is refused.
- `document` (optional): the `.tex` to open, by file name alone, when `path`
  is a directory that holds several and none of them is `main.tex`.
- `name` (optional): what the workspace is called. Its directory's name
  when left out.

Percent-encode each value: a space is `%20`, a `/` inside a value may stay.

    {address}{OPEN_PATH}?path=papers/wages&name=Wage%20paper
    {address}{OPEN_PATH}?path=talks/2026&document=job-talk.tex

The link changes nothing by being followed. It shows the user what it would
open and asks first: make the workspace, open the one that directory already
is, or replace that one with the document and name of the link. So make the
link, give it to the user as it is, and do not fetch it yourself: fetching
it opens nothing.

One directory is one workspace. For two documents in the same directory, the
second link will offer to replace the first's workspace.
"""


def _problem_page(title: str, message: str, home: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>{html.escape(title)} — texai</title>
<link rel="icon" type="image/svg+xml" href="{html.escape(home, quote=True)}static/favicon.svg">
<style>
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem;
         background: #1f2226; color: #e7eaee;
         font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; }}
  main {{ max-width: 34rem; }}
  h1 {{ font-size: 1.2rem; margin: 0 0 0.5rem; }}
  p {{ color: #9aa4b2; margin: 0 0 1rem; overflow-wrap: anywhere; }}
  a {{ color: #4c8dff; }}
</style></head>
<body><main>
<h1>{html.escape(title)}</h1>
<p>{html.escape(message)}</p>
<a href="{html.escape(home, quote=True)}">All workspaces</a>
</main></body></html>
"""


def create_hub(hub: Hub) -> FastAPI:
    """The application ``texai serve`` runs."""
    access, registry = hub.access, hub.registry
    attempts = Attempts()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await hub.close_all()

    app = FastAPI(
        title="texai", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    app.state.hub = hub
    app.mount("/static", RevalidatingStatic(directory=str(STATIC_DIR)), name="static")

    def let_in(response: Response, request: Request) -> Response:
        assert access.token is not None
        response.set_cookie(
            access.cookie,
            access.token,
            httponly=True,
            samesite="lax",
            secure=_secure(request),
            max_age=COOKIE_SECONDS,
        )
        return response

    def carries_token(request: Request) -> bool:
        return access.authorised(
            request.query_params, request.headers.get("cookie"), request.headers.get("authorization")
        )

    @app.middleware("http")
    async def door(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Who may come in: asked once here, for the list and every workspace.

        The same two questions the application for one document asks (see
        texai.access), and one difference: a browser without the token is
        shown where to give it, not told to go and find a link.
        """
        host = request.headers.get("host")
        if not access.host_allowed(host):
            # Reached under a name it was not told of, which is what happens
            # the first time it is put behind `tailscale serve` or a proxy.
            return JSONResponse(
                status_code=403,
                content={
                    "detail": {
                        "error": "forbidden_host",
                        "message": (
                            f"texai does not answer to {host!r}. If that is a name of this "
                            "machine, start it with --allow-host and that name."
                        ),
                    }
                },
            )
        path = request.url.path
        if access.token is None or path == SIGNIN_PATH:
            return await call_next(request)
        if request.method == "GET" and (path in PUBLIC_PATHS or path == SKILL_PATH):
            # The icon and the manifest, which a phone asks for without the
            # cookie. Only the server's own: a workspace's copy is behind the
            # door, since asking for anything of a workspace starts it. And
            # how a link is written, which an agent asks for without it too.
            return await call_next(request)

        if not carries_token(request):
            wants_page = request.method == "GET" and "text/html" in request.headers.get("accept", "")
            if wants_page and "/api/" not in path and TOOLS_MOUNT not in path:
                # Back to where it was going, without the token that did not
                # work: an old link, from before the token was changed.
                rest = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
                return RedirectResponse(
                    signin_address(path, urlencode(rest)), status_code=303, headers=NO_STORE
                )
            return JSONResponse(
                status_code=401,
                content={
                    "detail": {
                        "error": "token_required",
                        "message": "Sign in again: this server asks for its access token.",
                    }
                },
            )

        if "token" in request.query_params and request.method == "GET" and TOOLS_MOUNT not in path:
            # The printed link: keep the token in a cookie and carry on without
            # it in the address, where it would be copied and shared.
            kept = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            target = path + (f"?{urlencode(kept)}" if kept else "")
            return let_in(RedirectResponse(target, status_code=303), request)
        return await call_next(request)

    @app.exception_handler(WorkspaceError)
    async def refused(_: Request, exc: WorkspaceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status,
            content={"detail": {"error": exc.code, "message": str(exc), **exc.extra}},
        )

    # -------------------------------------------------------------- signing in

    @app.get(SIGNIN_PATH, include_in_schema=False)
    async def signin_form(request: Request, next: str = "/") -> Response:  # noqa: A002
        if access.token is None or carries_token(request):
            return RedirectResponse(safe_next(next), status_code=303)
        return HTMLResponse(signin_page(next_path=safe_next(next)), headers=NO_STORE)

    @app.post(SIGNIN_PATH, include_in_schema=False)
    async def signin(request: Request) -> Response:
        # Read as the form it is: no parser to install for two short fields.
        fields = parse_qs((await request.body())[:4096].decode("utf-8", "replace"))
        offered = (fields.get("token") or [""])[0].strip()
        target = safe_next((fields.get("next") or ["/"])[0])
        if access.token is None:
            return RedirectResponse(target, status_code=303)
        if attempts.blocked():
            return HTMLResponse(
                signin_page(
                    next_path=target, problem="Too many wrong tokens. Wait a few minutes."
                ),
                status_code=429,
                headers=NO_STORE,
            )
        if not access.authorised({"token": offered}, None, None):
            attempts.failed()
            await asyncio.sleep(FAILURE_DELAY_SECONDS)
            return HTMLResponse(
                signin_page(next_path=target, problem="That is not the token."),
                status_code=401,
                headers=NO_STORE,
            )
        attempts.succeeded()
        return let_in(RedirectResponse(target, status_code=303), request)

    @app.post(SIGNOUT_PATH, include_in_schema=False)
    async def signout() -> Response:
        response = RedirectResponse(SIGNIN_PATH, status_code=303)
        response.delete_cookie(access.cookie)
        return response

    # ------------------------------------------------------------ the list

    @app.get("/", include_in_schema=False)
    async def home() -> FileResponse:
        return FileResponse(STATIC_DIR / "home.html", headers=NO_STORE)

    @app.get(OPEN_PATH, include_in_schema=False)
    async def open_link() -> FileResponse:
        """A link to a document. The same page, which reads what the link
        asks for from its address and asks before doing any of it: following
        a link is not yet meaning to, and a link can come from anywhere."""
        return FileResponse(STATIC_DIR / "home.html", headers=NO_STORE)

    @app.get(SKILL_PATH, include_in_schema=False)
    async def skill(request: Request) -> Response:
        scheme = "https" if _secure(request) else "http"
        host = request.headers.get("host") or access.url("", with_token=False).split("://", 1)[-1]
        known = access.token is None or carries_token(request)
        return Response(
            _skill(f"{scheme}://{host}", registry.base if known else None),
            media_type="text/markdown; charset=utf-8",
            headers=NO_STORE,
        )

    @app.get(MANIFEST_PATH, include_in_schema=False)
    async def manifest() -> JSONResponse:
        """The whole server is the application: the list, and every workspace."""
        return JSONResponse(MANIFEST, media_type="application/manifest+json")

    def listing() -> dict[str, Any]:
        return {
            "version": __version__,
            "base": str(registry.base),
            "baseName": registry.base.name or str(registry.base),
            # Whether there is a token to sign out of.
            "signedIn": access.token is not None,
            "workspaces": [hub.describe(workspace) for workspace in registry.list()],
            # Whether Overleaf's git token is kept, and need not be asked for.
            "overleafToken": overleaf.has_token(registry.path.parent),
        }

    @app.get("/api/update")
    async def update() -> dict[str, Any]:
        check = hub.settings.update_check
        if check is None:
            return {"current": __version__, "latest": None, "available": False, "command": ""}
        return await check.status()

    @app.post("/api/update/apply")
    async def apply_the_update() -> JSONResponse:
        """Have the launcher start the newest release in this one's place."""
        try:
            done = await apply_update(
                hub.settings.update_check,
                hub.settings.restart,
                lambda: any(session.busy for session in hub._sessions.values()),
            )
        except UpdateRefused as exc:
            return JSONResponse(
                status_code=exc.status,
                content={"detail": {"error": exc.code, "message": str(exc)}},
            )
        return JSONResponse(done)

    @app.get("/api/workspaces")
    async def list_workspaces() -> dict[str, Any]:
        return await asyncio.to_thread(listing)

    @app.get("/api/open")
    async def what_a_link_asks(
        path: str, document: str | None = None, name: str | None = None
    ) -> dict[str, Any]:
        """What a link to a document would come to, for the page to ask
        about. Nothing is made, and nothing is started."""

        def look() -> dict[str, Any]:
            layout, called, held = registry.find(path, name, document)
            assert layout.tex is not None
            try:
                found = layout.tex.relative_to(layout.root).as_posix()
            except ValueError:
                found = layout.tex.name
            return {
                "path": registry.shown(layout.root),
                "document": found,
                "name": called,
                "existing": hub.describe(held) if held is not None else None,
                # What replacing the one there would change. A name the link
                # does not give is not a name to change to.
                "differs": {
                    "document": held is not None and held.document != layout.tex,
                    "name": held is not None and bool((name or "").strip()) and held.name != called,
                },
            }

        return await asyncio.to_thread(look)

    @app.post("/api/workspaces", status_code=201)
    async def create_workspace(body: WorkspaceCreate) -> dict[str, Any]:
        if body.replace:
            # The one being replaced is stopped first: it has the old document open.
            _, _, held = await asyncio.to_thread(registry.find, body.path, body.name, body.document)
            if held is not None:
                if hub.busy(held.id):
                    raise WorkspaceError(
                        "busy", "The agent is at work in it. Wait for it, or stop it there.", 409
                    )
                await hub.close(held.id)
        workspace = await asyncio.to_thread(
            registry.create, body.path, body.name, body.document, body.replace
        )
        return {"workspace": hub.describe(workspace)}

    @app.post("/api/workspaces/example")
    async def example_workspace(body: WorkspaceExample) -> dict[str, Any]:
        """One of texai's own documents as a workspace, to try it on: copied
        under the server's directory the first time, and opened from there after."""

        def make() -> Workspace:
            try:
                tex = place_demo(body.name, registry.base)
            except DemoError as exc:
                raise WorkspaceError("no_example", str(exc), status=500) from exc
            try:
                return registry.create(str(tex), f"Example {body.name}")
            except WorkspaceError as exc:
                if exc.code == "exists" and exc.extra.get("workspace"):
                    return registry.get(exc.extra["workspace"])
                raise

        return {"workspace": hub.describe(await asyncio.to_thread(make))}

    @app.post("/api/workspaces/overleaf", status_code=201)
    async def overleaf_workspace(body: WorkspaceFromOverleaf) -> dict[str, Any]:
        """A project on Overleaf as a workspace: cloned into a directory of
        its own under the server's, and opened from there."""

        def make() -> Workspace:
            folder = overleaf.clone(
                registry.base, body.project, body.name, body.token, directory=registry.path.parent
            )
            where = registry.shown(folder)
            try:
                return registry.create(where, " ".join(body.name.split()) or None)
            except WorkspaceError as exc:
                # It is cloned all the same, and the page carries on from
                # there: which document, where there are several.
                exc.extra.setdefault("path", where)
                if exc.code == "no_document":
                    raise WorkspaceError(
                        "no_document",
                        f"The project is cloned into {where}, but no LaTeX document was "
                        "found in it to open.",
                        status=422,
                        path=where,
                    ) from exc
                raise

        return {"workspace": hub.describe(await asyncio.to_thread(make))}

    @app.patch("/api/workspaces/{workspace_id}")
    async def change_workspace(workspace_id: str, body: WorkspaceChange) -> dict[str, Any]:
        if body.name is None and body.putAway is None and body.document is None:
            raise WorkspaceError("nothing", "Give a name, a document, or say whether it is put away.")
        workspace = registry.get(workspace_id)
        if body.document is not None:
            if hub.busy(workspace_id):
                raise WorkspaceError(
                    "busy", "The agent is at work in it. Wait for it, or stop it there.", 409
                )
            # Stopped, to be started on the other document when next asked for.
            await hub.close(workspace_id)
            workspace = await asyncio.to_thread(registry.retarget, workspace_id, body.document)
        if body.name is not None:
            workspace = registry.rename(workspace_id, body.name)
        if body.putAway is not None:
            if body.putAway:
                if hub.busy(workspace_id):
                    raise WorkspaceError(
                        "busy", "The agent is at work in it. Wait for it, or stop it there.", 409
                    )
                # Put away is stopped: nothing of it goes on running out of sight.
                await hub.close(workspace_id)
            workspace = registry.put_away(workspace_id, body.putAway)
        return {"workspace": hub.describe(workspace)}

    @app.get("/api/workspaces/{workspace_id}/documents")
    async def workspace_documents(workspace_id: str) -> dict[str, Any]:
        """The documents of its project, to make it the workspace of another."""
        workspace = registry.get(workspace_id)
        return {
            "current": hub.describe(workspace)["document"],
            "documents": await asyncio.to_thread(registry.documents, workspace_id),
        }

    @app.delete("/api/workspaces/{workspace_id}")
    async def forget_workspace(workspace_id: str) -> dict[str, Any]:
        registry.get(workspace_id)
        if hub.busy(workspace_id):
            raise WorkspaceError(
                "busy", "The agent is at work in it. Wait for it, or stop it there.", 409
            )
        await hub.close(workspace_id)
        gone = registry.forget(workspace_id)
        return {"id": gone.id, "forgotten": True}

    @app.get("/api/browse")
    async def browse(path: str = "") -> dict[str, Any]:
        return await asyncio.to_thread(registry.browse, path)

    # -------------------------------------------------------- the workspaces

    async def workspace(scope: Any, receive: Any, send: Any) -> None:
        """Hand a request under ``/w/<id>/`` to that workspace's application,
        starting it if this is the first that has been asked of it."""
        workspace_id = scope["path_params"]["workspace_id"]
        inner = scope["path"][len(scope.get("root_path", "")) :] or "/"
        try:
            target = await hub.app_for(workspace_id)
        except WorkspaceError as exc:
            if scope["type"] != "http":
                return
            answer: Response
            if inner.startswith("/api/") or scope["method"] != "GET":
                answer = JSONResponse(
                    status_code=exc.status,
                    content={"detail": {"error": exc.code, "message": str(exc)}},
                )
            else:
                answer = HTMLResponse(
                    _problem_page(
                        "This workspace cannot be opened", str(exc),
                        scope.get("app_root_path", "") + "/",
                    ),
                    status_code=exc.status,
                    headers=NO_STORE,
                )
            await answer(scope, receive, send)
            return
        if inner == "/" and scope["type"] == "http" and scope["method"] == "GET":
            # Its page was opened: worked in just now, so first in the list.
            try:
                registry.touch(workspace_id)
            except WorkspaceError:
                pass
        await target(scope, receive, send)

    @app.get(WORKSPACE_PREFIX + "/{workspace_id}", include_in_schema=False)
    async def to_workspace(workspace_id: str) -> Response:
        """The address without its last slash. Sent on by path alone: behind a
        proxy that speaks HTTPS, a full address made here would say http."""
        return RedirectResponse(f"{WORKSPACE_PREFIX}/{workspace_id}/", status_code=307)

    app.mount(WORKSPACE_PREFIX + "/{workspace_id}", workspace)
    return app
