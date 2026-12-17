"""FastAPI application: serves the viewer and turns clicks into source locations."""

from __future__ import annotations

import asyncio
import logging
import json
import mimetypes
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from . import __version__, context
from .agent import AgentSession, AgentUnavailable, default_model
from .access import MANIFEST_PATH, PUBLIC_PATHS, Access
from .account import InvalidCode, SignInFailed, described, remember_made_here, the_account
from .agent_tools import TOOLS_MOUNT, build_tools_server
from .records import (
    RecordError,
    apply_comment,
    externalize,
    load_records,
    records_path,
    save_records,
)
from .snapshots import iter_source_files
from .comments import (
    CommentError,
    add_comment,
    comment_author,
    delete_annotation,
    reply_to,
    set_status,
)
from .commitmsg import propose_message
from .complete import MODEL as COMPLETION_MODEL
from .complete import CompletionUnavailable, complete_text, completion_status
from .config import AppConfig
from .console import note, warn
from .build import running_builds
from .events import EventBus, sse_stream
from .freshness import POLL_SECONDS, Freshness
from .git import GitError
from .git import summarize as git_summarize
from .git import tip as git_tip
from .git import commit as git_commit
from .git import ignore_byproducts as git_ignore_byproducts
from .gitaccess import GitAccess
from .sync import BOTH, OFF, SYNC_INTERVAL, SyncSetting, settled as work_settled
from .git import FETCH_INTERVAL, RemoteWatch, fetch_remote
from .git import probe as git_probe
from .git import pull_settling as git_pull_settling
from .git import push as git_push
from .git import scoped_diff
from .merge import merge3, normalize_newlines
from .models import (
    SyncMode,
    AgentSettings,
    ChatRequest,
    ContextAdd,
    CommentRequest,
    CommitRequest,
    CompleteRequest,
    ParagraphWrite,
    KeepRequest,
    PickRequest,
    ProposalRequest,
    PermissionAnswer,
    RetryRequest,
    WebMode,
    SignInCode,
    ProvenanceRequest,
    SelectRequest,
    SelectResponse,
    SessionSwitch,
    SourceMerge,
    SourceWrite,
)
from .macros import document_macros
from .navigate import LocateError, locate, locate_forward, locate_range
from .paragraphs import block_at, paragraph_bars
from .slides import frame_for_page, slide_map
from .frames import frame_at
from .paths import PathOutsideRootError, resolve_source_path, to_project_relative
from .provenance import ProvenanceError, resolve_source, serve_path, source_from_dict
from .selection import atomic_write_json, atomic_write_text, build_selection
from .sessions import catalogue, conversation
from .source import (
    NoParagraph,
    SourceConflict,
    SourceError,
    list_sources,
    read_lines,
    read_paragraph,
    read_source,
    write_paragraph,
    write_source,
)
from .timing import record as record_timing
from .synctex import (
    SyncTexDataMissing,
    SyncTexError,
    SyncTexExecutableMissing,
    SyncTexLocation,
    SyncTexNoResult,
    run_synctex_edit,
)
from .quick import QuickSession
from .update import Restart, UpdateCheck, UpdateRefused, apply_update
from .web import WebAccess
from .turns import OfferError, TurnBusy, TurnController
from .words import locate as locate_word_detail

__all__ = [
    "MANIFEST",
    "NO_STORE",
    "STATIC_DIR",
    "RevalidatingStatic",
    "create_app",
    "normalize_selected_text",
    "pdf_version_tag",
]

# Browsers refuse ES modules served with a non-JavaScript MIME type, and .mjs is
# not in every platform's mime database.
mimetypes.add_type("text/javascript", ".mjs")

STATIC_DIR = Path(__file__).parent / "static"
NO_STORE = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}

# What texai is, for a phone that keeps it on its home screen. Every address in
# it is relative to its own, so it is right wherever the application is served:
# the whole of the site under it is the application, and it opens at its top.
MANIFEST = {
    "name": "texai",
    "short_name": "texai",
    "start_url": "./",
    "scope": "./",
    "display": "standalone",
    "background_color": "#1f2226",
    "theme_color": "#2b2f36",
    "icons": [
        {"src": "static/favicon.svg", "sizes": "any", "type": "image/svg+xml"},
        {"src": "static/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "static/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}

SyncTexRunner = Callable[..., SyncTexLocation]


def normalize_selected_text(text: str | None) -> str | None:
    """Collapse the whitespace PDF.js text layers sprinkle into selections."""
    if text is None:
        return None
    collapsed = " ".join(text.split())
    return collapsed or None


def pdf_version_tag(pdf_path: Path) -> str | None:
    """A cheap change token for the PDF: mtime + size, or ``None`` if absent."""
    try:
        stat = pdf_path.stat()
    except OSError:
        return None
    return f"{int(stat.st_mtime_ns)}-{stat.st_size}"


class RevalidatingStatic(StaticFiles):
    """Static files the browser must check before reusing.

    Without an explicit Cache-Control, browsers fall back to heuristic
    caching and can serve a stale script without asking. That produces the
    worst possible failure for a tool that updates in place: half the page
    running new code and half running old, with errors like
    "viewer.wordAtClientPoint is not a function". `no-cache` still lets the
    browser keep a copy — it just has to revalidate, and the ETag makes that
    a 304 costing nothing.
    """

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


log = logging.getLogger(__name__)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def create_app(
    config: AppConfig,
    synctex_runner: SyncTexRunner = run_synctex_edit,
    agent: AgentSession | None = None,
    message_writer: Callable[..., Any] = propose_message,
    quick: QuickSession | None = None,
    update_check: UpdateCheck | None = None,
    restart: Restart | None = None,
    keep_fresh: bool = False,
    access: Access | None = None,
    guarded: bool = True,
    workspace: Callable[[], dict[str, Any]] | None = None,
    context_limit: Path | None = None,
) -> FastAPI:
    """Build the application for one review session.

    ``synctex_runner``, ``agent`` and ``message_writer`` are injectable so tests
    can exercise the API without a real TeX installation or a live agent.
    ``quick`` is the quick editor for one-passage requests; without one, every
    request goes to the agent. ``update_check`` asks PyPI for a newer texai;
    without one nothing is asked, which is what tests and ``--no-update-check`` get.

    ``guarded`` is false when something in front of this application already
    decides who may reach it: ``texai serve`` mounts one of these for each
    workspace and holds the door itself (see texai.hub). ``workspace`` is then
    what the page is told of the workspace it is: its name, and the way back
    to the list. Asked each time, since a workspace can be renamed while open.
    ``context_limit`` is the directory a context folder must be under to be
    added from the page (see texai.context): the one ``texai serve`` was
    started on. Without one, any folder of the machine may be.
    """
    # texai's own state is not the project's: git is told to leave it alone,
    # by the directory itself, so that no Commit (and no project kept in step
    # with Overleaf) ever sends conversations and snapshots to a co-author.
    try:
        config.state_dir.mkdir(parents=True, exist_ok=True)
        keep_out = config.state_dir / ".gitignore"
        if not keep_out.exists():
            keep_out.write_text("# texai's working state: not part of the project.\n*\n", encoding="utf-8")
    except OSError:
        pass  # a project that cannot be written to is still one to read

    # An injected agent brings its own bus; everything must publish to the same one.
    bus = agent.bus if agent is not None else EventBus()
    agent_session = agent if agent is not None else AgentSession(config, bus)
    controller = TurnController(config, bus, agent_session, quick=quick)
    # Looking at the web, when the author allows it: the Claude session is
    # given someone to ask. Codex keeps to the project.
    web = WebAccess(config, bus)
    if isinstance(agent_session, AgentSession):
        agent_session.web = web
    # Running git, on the same terms (see texai.gitaccess), and with the same
    # book of questions: one route answers what either asks.
    git_access = GitAccess(
        config,
        bus,
        permissions=web.permissions,
        changed=lambda: bus.publish("git_changed", action="agent"),
    )
    if isinstance(agent_session, AgentSession):
        agent_session.git = git_access
    # Which agent is behind the panel; injected test doubles count as Claude.
    agent_kind = getattr(agent_session, "kind", "claude")
    # Codex runs out of process, so texai's own tools reach it over MCP, on
    # this server. Claude takes them in-process and needs no endpoint.
    access = access or Access()
    tools_server = build_tools_server(config, bus, access) if agent_kind == "codex" else None

    fresh = Freshness(config)

    async def stay_fresh() -> None:
        """Rebuild when the PDF falls behind: a source changed behind texai's
        back (an outside editor, a pull, a co-author's commit), or the PDF was
        rebuilt elsewhere without its SyncTeX data (see texai.freshness). Never
        while a turn or another build is running; those rebuild for themselves."""
        while True:
            await asyncio.sleep(POLL_SECONDS)
            if controller.busy or running_builds(config.build_dir):
                continue
            which = await asyncio.to_thread(fresh.stale)
            unsynced = None if which else await asyncio.to_thread(fresh.unsynced)
            if which is None and unsynced is None:
                continue
            fresh.handled()
            if which is not None:
                bus.publish("source_saved", file=which)
            result = await controller.rebuild(
                reason=f"{which} changed on disk" if which else unsynced,
                force=which is None,
            )
            bus.publish(
                "build_finished",
                turnId=None,
                attempt=1,
                ok=bool(result and result.ok),
                errors=list(result.errors) if result else [],
                summary=result.summary() if result else "No build command configured.",
            )

    remote = RemoteWatch(config)

    sync = SyncSetting(config)
    nudge = asyncio.Event()

    async def watch_remote() -> None:
        """Tell the open pages when the remote gets ahead: a co-author's push,
        or an edit made in Overleaf. Asked of the remote once a minute, and
        only while a page is open to be told; never across a git operation
        started here, which says where things stand for itself.

        Where the project is kept in step with its remote (see texai.sync),
        it is asked twice as often, and what is found is acted on."""
        while True:
            # Until the next look; or at once, when the setting has just been changed.
            try:
                await asyncio.wait_for(
                    nudge.wait(), FETCH_INTERVAL if sync.mode() == OFF else SYNC_INTERVAL
                )
            except asyncio.TimeoutError:
                pass
            nudge.clear()
            if bus.subscriber_count == 0 or git_lock.locked():
                continue
            status = await asyncio.to_thread(remote.check)
            if status is not None:
                bus.publish(
                    "git_changed",
                    action="remote",
                    **{k: v for k, v in status.as_dict().items() if k != "files"},
                )
            try:
                await keep_in_step()
            except Exception:  # noqa: BLE001 - the next look at the remote tries again
                log.exception("Keeping in step with the remote failed")

    # Where a pull or a push made unasked last failed: not tried again until
    # there is something new to try it on.
    stuck: dict[str, str] = {}

    def said(action: str, note: str, failed: bool = False) -> None:
        """Something done unasked is said on the page, once."""
        bus.publish("git_changed", action=action, note=note, failed=failed)

    async def keep_in_step() -> None:
        """One step of keeping in step: pull what is new; then, where work is
        sent too, commit what has settled and push it. Each is held back
        while the agent is at work, and each is the same thing its button does."""
        mode = sync.mode()
        if mode == OFF or controller.busy or git_lock.locked():
            return
        status = await asyncio.to_thread(git_probe, config)
        if not status.repo or not status.upstream or status.detached or status.conflicted:
            return

        if status.behind:
            tip = await asyncio.to_thread(git_tip, config, "@{upstream}")
            if stuck.get("pull") == tip:
                return
            try:
                result = await pull_now()
            except HTTPException as exc:
                stuck["pull"] = tip
                said("sync", f"Could not pull by itself: {_reason(exc)}", failed=True)
                return
            stuck.pop("pull", None)
            n = status.behind
            said("sync", result["output"] if result.get("conflicts")
                 else f"Pulled {n} new commit{'' if n == 1 else 's'} from {status.upstream}.")
            return  # sending waits for the next look: a merge may be under way

        if mode != BOTH:
            return
        if status.dirty:
            # What goes out has been seen, and is not still being written.
            unseen = await asyncio.to_thread(controller.session_changes)
            if any(change.get("turnId") for change in unseen):
                return
            if not work_settled(config, status):
                return
            try:
                await _git_action(lambda: git_commit(config, git_summarize(status)), "commit")
            except HTTPException:
                return
            status = await asyncio.to_thread(git_probe, config)
        if status.ahead:
            head = await asyncio.to_thread(git_tip, config, "HEAD")
            if stuck.get("push") == head:
                return
            try:
                await _git_action(lambda: git_push(config), "push")
            except HTTPException as exc:
                stuck["push"] = head
                said("sync", f"Could not push by itself: {_reason(exc)}", failed=True)
                return
            stuck.pop("push", None)
            n = status.ahead
            said("sync", f"Pushed {n} commit{'' if n == 1 else 's'} to {status.upstream}.")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            if tools_server is not None:
                # A mounted app's own lifespan never runs; its sessions need this.
                await stack.enter_async_context(tools_server.session_manager.run())
            watcher = asyncio.create_task(stay_fresh()) if keep_fresh else None
            # Only for a server someone is using: tests start no runtime.
            learner = asyncio.create_task(learn_models()) if keep_fresh else None
            remote_watcher = asyncio.create_task(watch_remote()) if keep_fresh else None
            yield
            if remote_watcher is not None:
                remote_watcher.cancel()
            if watcher is not None:
                watcher.cancel()
            if learner is not None:
                learner.cancel()
            await controller.shutdown()
            await agent_session.stop()
            if quick is not None:
                await quick.stop()

    app = FastAPI(
        title="texai",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.config = config
    # One step of keeping in step with the remote, for the tests to take.
    app.state.keep_in_step = keep_in_step
    app.state.bus = bus
    app.state.agent = agent_session
    app.state.turns = controller
    if tools_server is not None:
        app.mount(TOOLS_MOUNT, tools_server.streamable_http_app())

    app.mount("/static", RevalidatingStatic(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def allowed_only(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Answer only under the server's own names (which blunts DNS
        rebinding), and, when it listens beyond loopback, only to requests
        that carry the access token (see texai.access)."""
        if not guarded:
            return await call_next(request)
        if not access.host_allowed(request.headers.get("host")):
            message = "loopback only" if access.loopback else "not a name this server answers to"
            return JSONResponse(
                status_code=403,
                content={"detail": {"error": "forbidden_host", "message": message}},
            )
        if access.token is None:
            return await call_next(request)
        if request.method == "GET" and request.url.path in PUBLIC_PATHS:
            return await call_next(request)  # the icon, for a phone's home screen
        if not access.authorised(
            request.query_params, request.headers.get("cookie"), request.headers.get("authorization")
        ):
            message = "Open the link texai printed when it started: it carries the access token."
            if request.url.path.startswith("/api/") or request.method != "GET":
                return JSONResponse(
                    status_code=401,
                    content={"detail": {"error": "token_required", "message": message}},
                )
            return Response(message + "\n", status_code=401, media_type="text/plain")
        if "token" in request.query_params and request.method == "GET":
            # The link that was printed: keep the token in a cookie and carry on
            # without it in the address, where it would be copied and shared.
            kept = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            target = request.url.path + (f"?{urlencode(kept)}" if kept else "")
            if not request.url.path.startswith(TOOLS_MOUNT):
                response: Response = RedirectResponse(target, status_code=303)
                response.set_cookie(
                    access.cookie, access.token, httponly=True, samesite="lax", max_age=30 * 86400
                )
                return response
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Report validation failures without echoing the raw input.

        The default handler includes the offending value, which cannot always be
        serialised back to JSON (``NaN`` and ``Infinity`` parse in but do not
        encode out), turning a 422 into a 500.
        """
        errors = [
            {
                "loc": [str(part) for part in error.get("loc", ())],
                "msg": str(error.get("msg", "")),
                "type": str(error.get("type", "")),
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers=NO_STORE)

    @app.get(MANIFEST_PATH, include_in_schema=False)
    async def manifest() -> JSONResponse:
        return JSONResponse(MANIFEST, media_type="application/manifest+json")

    def agent_settings() -> dict[str, Any]:
        """The model and effort in use (None: the agent's default), and the choices."""
        return {
            "model": getattr(agent_session, "model", None),
            "effort": getattr(agent_session, "effort", None),
            "models": list(getattr(agent_session, "models", ())),
            "efforts": list(getattr(agent_session, "efforts", ())),
            # Each model with its name and a line on it, and what "default"
            # is today, once the runtime has said (see AgentSession.load_catalog).
            # Whether the agent may look at the web here: ask, always or never;
            # None for an agent that cannot.
            "web": web.mode() if getattr(agent_session, "web", None) is web else None,
            # And whether it may run git, the same three ways.
            "git": git_access.mode() if getattr(agent_session, "git", None) is git_access else None,
            "catalog": list(getattr(agent_session, "catalog", [])),
            "defaultModel": default_model() if agent_kind == "claude" else "",
        }

    async def learn_models() -> None:
        """Ask the runtime which models there are, and tell the open pages."""
        load = getattr(agent_session, "load_catalog", None)
        if load is None or not agent_session.status()[0]:
            return
        try:
            if await load():
                bus.publish("agent_settings", **agent_settings())
        except Exception:  # noqa: BLE001 - the menu keeps its short list
            pass

    @app.get("/api/info")
    async def info() -> dict[str, Any]:
        available, reason = agent_session.status()
        complete_available, complete_reason = completion_status()
        return {
            "version": __version__,
            "pdf": config.pdf_rel,
            "root": str(config.root),
            "selectionFile": to_project_relative(config.selection_file, config.root),
            "pdfVersion": pdf_version_tag(config.pdf_path),
            "rootTex": (
                to_project_relative(config.root_tex, config.root) if config.root_tex else None
            ),
            "buildCommand": config.build_description,
            "agent": {
                "kind": agent_kind,
                "name": getattr(agent_session, "name", "Claude"),
                "available": available,
                "reason": reason,
                "running": agent_session.running,
                "busy": controller.busy,
                "sessionId": agent_session.session_id,
                # Lets you attach a real terminal to the very same conversation.
                "resumeCommand": agent_session.resume_command(),
                # How full its context was when the last reply ended, if known.
                "context": getattr(agent_session, "context", None),
                **agent_settings(),
            },
            "completion": {
                "available": complete_available,
                "reason": complete_reason,
            },
            # Who comments written on the page are signed by.
            "author": comment_author(config.root),
            # One of several on this server, and the way back to the others.
            "workspace": workspace() if workspace is not None else None,
        }

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        tag = pdf_version_tag(config.pdf_path)
        return {"exists": tag is not None, "pdfVersion": tag}

    @app.get("/api/pdf")
    async def pdf() -> Response:
        if not config.pdf_path.is_file():
            raise _error(404, "pdf_missing", f"PDF not found: {config.pdf_rel}")
        return FileResponse(
            config.pdf_path,
            media_type="application/pdf",
            headers=NO_STORE,
        )

    @app.get("/api/selection")
    async def get_selection() -> dict[str, Any]:
        path = config.selection_file
        if not path.is_file():
            raise _error(404, "no_selection", "No selection recorded yet.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise _error(500, "selection_unreadable", f"Cannot read {path}: {exc}") from exc

    def _pinpoint(
        payload: SelectRequest, source_path: Path, line: int, relative: str
    ) -> tuple[int, int, str | None, str]:
        """Sharpen SyncTeX's line to a column, when the clicked word can be found.

        SyncTeX reports Column:-1 for every engine in practice, so the precision
        comes from the browser: it knows which word was under the cursor. If the
        word cannot be found in the source with confidence, the line stands on
        its own exactly as before.
        """
        phrase = normalize_selected_text(payload.selectedText) or payload.word
        if not phrase:
            return line, 1, None, "the click was not on any text"
        # A long selection is a poor needle; its opening words are enough.
        phrase = " ".join(phrase.split()[:6])

        try:
            text = source_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return line, 1, None, f"could not read {relative}: {exc}"

        found = locate_word_detail(
            text.splitlines(),
            line,
            phrase,
            payload.contextBefore or [],
            payload.contextAfter or [],
        )
        if found.hit is None:
            return line, 1, None, found.explain(phrase, relative, line)
        return found.hit.line, found.hit.column, found.hit.text, ""

    def _slide_source(payload: SelectRequest, location: Any) -> dict[str, Any] | None:
        """The slide a click landed on, when it landed on one.

        Beamer records a whole frame against its ``\\end{frame}`` line (and a
        fragile frame's body against a scratch ``.vrb`` file), so the line
        SyncTeX gives says which slide and nothing more. The honest answer is
        the frame; the page's own icons name the block (see texai.slides).
        """
        frame: dict[str, Any] | None = None
        if str(location.input).lower().endswith(".vrb"):
            frame = frame_for_page(config, payload.page)
        else:
            try:
                path = resolve_source_path(location.input, config.root, config.search_dirs)
                relative = to_project_relative(path, config.root)
                text = path.read_text(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                return None
            if "frame" in text:
                found = frame_at(text.split("\n"), location.line)
                if found is not None:
                    frame = {"file": relative, **found.as_dict()}
        if frame is None:
            return None
        return {
            "file": frame["file"],
            "line": frame["start"],
            "endLine": frame["end"],
            "column": 1,
            "word": None,
            "why": "slides are selected by block",
            "frame": {"start": frame["start"], "end": frame["end"], "title": frame["title"]},
        }

    def _synctex_source(payload: SelectRequest) -> dict[str, Any]:
        """Map a click to a source location, with no side effects."""
        if not config.pdf_path.is_file():
            raise _error(404, "pdf_missing", f"PDF not found: {config.pdf_rel}")
        try:
            location = synctex_runner(
                config.pdf_path,
                payload.page,
                payload.x,
                payload.y,
                executable=config.synctex_executable,
            )
        except SyncTexExecutableMissing as exc:
            raise _error(503, "synctex_missing", str(exc)) from exc
        except SyncTexDataMissing as exc:
            raise _error(409, "synctex_data_missing", str(exc)) from exc
        except SyncTexNoResult as exc:
            raise _error(404, "synctex_no_result", str(exc)) from exc
        except SyncTexError as exc:
            raise _error(500, "synctex_failed", str(exc)) from exc

        slide = _slide_source(payload, location)
        if slide is not None:
            return slide

        try:
            source_path = resolve_source_path(location.input, config.root, config.search_dirs)
            source_rel = to_project_relative(source_path, config.root)
        except PathOutsideRootError as exc:
            raise _error(
                422,
                "source_outside_root",
                f"SyncTeX resolved to {exc.path}, which is outside the project root "
                f"{config.root}.",
            ) from exc
        except ValueError as exc:
            raise _error(422, "source_unresolvable", str(exc)) from exc

        line, column, word, why = _pinpoint(payload, source_path, location.line, source_rel)
        # `why` is empty on success; it exists so a fallback to the line can say
        # what stopped it, instead of looking like the feature is not running.
        return {"file": source_rel, "line": line, "column": column, "word": word, "why": why}

    @app.post("/api/resolve")
    async def resolve(payload: SelectRequest) -> dict[str, Any]:
        """Where in the source a point on the page came from.

        The same lookup as /api/select but without recording anything — used to
        open the editor at a spot without disturbing the selection file.
        """
        return _synctex_source(payload)

    @app.post("/api/select", response_model=SelectResponse)
    async def select(payload: SelectRequest) -> SelectResponse:
        where = _synctex_source(payload)

        selection = build_selection(
            pdf=config.pdf_rel,
            page=payload.page,
            x=payload.x,
            y=payload.y,
            source_file=where["file"],
            line=where["line"],
            column=where["column"],
            word=where["word"],
            selected_text=normalize_selected_text(payload.selectedText),
        )
        try:
            atomic_write_json(config.selection_file, selection)
        except OSError as exc:
            raise _error(
                500,
                "selection_write_failed",
                f"Could not write {config.selection_file}: {exc}",
            ) from exc

        where_text = f"{where['file']}:{where['line']}"
        if where["word"]:
            where_text += f":{where['column']}"
        return SelectResponse(
            ok=True,
            message=f"Selected {where_text}",
            source=selection["source"],
            selection=selection,
            why=where["why"],
        )

    @app.get("/api/events")
    async def events(since: int = 0) -> StreamingResponse:
        """Server-Sent Events for agent and build activity.

        SSE has no replay, so a reconnecting client passes the last id it saw
        and gets the backlog before the live tail.
        """
        return StreamingResponse(
            sse_stream(bus, since),
            media_type="text/event-stream",
            headers={**NO_STORE, "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    @app.post("/api/chat")
    async def chat(payload: ChatRequest) -> dict[str, Any]:
        # Re-resolve every referenced path against the root; the client is not
        # trusted just because it is local.
        for selection in payload.selections:
            try:
                resolved = config.root / selection.file
                to_project_relative(resolved, config.root)
            except PathOutsideRootError as exc:
                raise _error(
                    422,
                    "selection_outside_root",
                    f"Selection {selection.file} is outside the project root.",
                ) from exc

        try:
            turn = await controller.submit(payload.message, payload.selections)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except AgentUnavailable as exc:
            raise _error(503, "agent_unavailable", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/compact")
    async def compact() -> dict[str, Any]:
        """Have the agent compact the conversation it holds."""
        try:
            turn = await controller.compact()
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except AgentUnavailable as exc:
            raise _error(503, "agent_unavailable", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    # ------------------------------------------------- the agent's sign-in
    #
    # Claude's runtime keeps its own sign-in, and it ends. These ask the
    # runtime where it stands and make a new one from the page: a link to open,
    # a code to bring back (see texai.account). One per server, whichever
    # document asks.

    def account():  # type: ignore[no-untyped-def]
        if agent_kind != "claude":
            raise _error(404, "no_account", "This agent has no sign-in to make from here.")
        return the_account()

    @app.get("/api/agent/account")
    async def agent_account() -> dict[str, Any]:
        """Where the sign-in stands, asked of the runtime now."""
        one = account()
        return described(one, await asyncio.to_thread(one.status))

    @app.post("/api/agent/sign-in")
    async def begin_sign_in() -> dict[str, Any]:
        """Begin a sign-in: the address of the page to sign in at."""
        try:
            return await asyncio.to_thread(account().begin)
        except SignInFailed as exc:
            raise _error(409, "sign_in_failed", str(exc)) from exc

    @app.post("/api/agent/sign-in/code")
    async def finish_sign_in(payload: SignInCode) -> dict[str, Any]:
        """Hand over the code the page gave; answers with where the sign-in then stands."""
        one = account()
        try:
            status = await asyncio.to_thread(one.finish, payload.code)
        except InvalidCode as exc:
            raise _error(422, "code_not_taken", str(exc)) from exc
        except SignInFailed as exc:
            raise _error(409, "sign_in_failed", str(exc)) from exc
        remember_made_here(True)
        return described(one, status)

    @app.delete("/api/agent/sign-in")
    async def cancel_sign_in() -> dict[str, Any]:
        await asyncio.to_thread(account().cancel)
        return {"ok": True}

    @app.post("/api/agent/sign-out")
    async def sign_out() -> dict[str, Any]:
        """End a sign-in made here, and go back to what the server was started with."""
        one = account()
        try:
            status = await asyncio.to_thread(one.sign_out)
        except SignInFailed as exc:
            raise _error(409, "sign_in_failed", str(exc)) from exc
        remember_made_here(False)
        return described(one, status)

    @app.post("/api/web")
    async def set_web(payload: WebMode) -> dict[str, Any]:
        """Whether the agent may search the web, read pages and download papers."""
        web.set_mode(payload.mode)
        bus.publish("agent_settings", **agent_settings())
        return {"ok": True, **agent_settings()}

    @app.post("/api/git/access")
    async def set_git_access(payload: WebMode) -> dict[str, Any]:
        """Whether the agent may run git commands that change the repository."""
        git_access.set_mode(payload.mode)
        bus.publish("agent_settings", **agent_settings())
        return {"ok": True, **agent_settings()}

    @app.post("/api/permissions/{request_id}")
    async def answer_permission(request_id: str, payload: PermissionAnswer) -> dict[str, Any]:
        """The author's answer to what the agent asked leave for."""
        if not web.answer(request_id, payload.answer):
            raise _error(410, "not_waiting", "That question is no longer waiting for an answer.")
        return {"ok": True}

    @app.post("/api/interrupt")
    async def interrupt() -> dict[str, Any]:
        # A turn waiting for a yes is not waiting once it is stopped.
        waiting = getattr(agent_session, "turn_id", None)
        if waiting:
            web.stop(waiting)
        try:
            await agent_session.interrupt()
            if quick is not None:
                await quick.interrupt()
        except AgentUnavailable as exc:
            raise _error(503, "agent_unavailable", str(exc)) from exc
        return {"ok": True}

    async def known_sessions() -> list[dict[str, Any]]:
        """Every conversation the panel could talk to, the current one marked."""
        lister = getattr(agent_session, "saved_sessions", None)
        saved = await lister() if lister is not None else None
        return catalogue(config.root, agent_kind, saved, agent_session.session_id)

    @app.get("/api/sessions")
    async def list_sessions() -> dict[str, Any]:
        return {
            "agent": agent_kind,
            "name": getattr(agent_session, "name", "Claude"),
            "current": agent_session.session_id,
            "resumeCommand": agent_session.resume_command(),
            "busy": controller.busy,
            "sessions": await known_sessions(),
        }

    @app.get("/api/update")
    async def update() -> dict[str, Any]:
        if update_check is None:
            return {"current": __version__, "latest": None, "available": False, "command": None}
        return await update_check.status()

    @app.post("/api/update/apply")
    async def apply_the_update() -> dict[str, Any]:
        """Have the launcher start the newest release in this one's place."""
        try:
            return await apply_update(update_check, restart, lambda: controller.busy)
        except UpdateRefused as exc:
            raise _error(exc.status, exc.code, str(exc)) from exc

    # ------------------------------------------------------ context folders

    def context_listing() -> dict[str, Any]:
        return {
            "folders": [folder.as_dict() for folder in context.folders(config.root)],
            "limit": str(context_limit) if context_limit is not None else None,
        }

    async def context_changed() -> dict[str, Any]:
        # What the agent may read is fixed when its session opens.
        await controller.reopen_agent()
        listing = context_listing()
        bus.publish("context_folders", **listing)
        return listing

    @app.get("/api/context")
    async def list_context() -> dict[str, Any]:
        return context_listing()

    @app.post("/api/context")
    async def add_context(request: ContextAdd) -> dict[str, Any]:
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is at work. Add the folder when it is done.")
        try:
            await asyncio.to_thread(
                context.add, config.root, request.path, request.name, context_limit
            )
        except context.ContextError as exc:
            raise _error(exc.status, exc.code, str(exc)) from exc
        return await context_changed()

    @app.delete("/api/context/{name}")
    async def remove_context(name: str) -> dict[str, Any]:
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is at work. Remove the folder when it is done.")
        try:
            context.remove(config.root, name)
        except context.ContextError as exc:
            raise _error(exc.status, exc.code, str(exc)) from exc
        return await context_changed()

    @app.post("/api/agent/settings")
    async def set_agent_settings(request: AgentSettings) -> dict[str, Any]:
        efforts = getattr(agent_session, "efforts", ())
        if request.effort is not None and request.effort not in efforts:
            raise _error(
                422,
                "unknown_effort",
                f"{getattr(agent_session, 'name', 'The agent')} takes effort: {', '.join(efforts)}.",
            )
        try:
            await controller.configure_agent(request.model, request.effort)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        return {"ok": True, **agent_settings()}

    @app.post("/api/sessions/switch")
    async def switch_session(request: SessionSwitch) -> dict[str, Any]:
        target = request.session_id
        if target is not None and target == agent_session.session_id:
            return {"ok": True, "sessionId": target}
        if target is not None and not any(s["id"] == target for s in await known_sessions()):
            raise _error(404, "session_not_found", f"No saved conversation {target} here.")
        try:
            await controller.switch_session(target)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        return {"ok": True, "sessionId": target}

    @app.get("/api/sessions/{session_id}/messages")
    async def session_messages(session_id: str) -> dict[str, Any]:
        """What was said in a saved conversation, for reading it back."""
        reader = getattr(agent_session, "past_messages", None)
        if reader is None:
            return {"messages": []}
        if not any(s["id"] == session_id for s in await known_sessions()):
            raise _error(404, "session_not_found", f"No saved conversation {session_id} here.")
        try:
            messages = conversation(await reader(session_id))
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI verbatim
            raise _error(502, "session_unreadable", f"Could not read it: {exc}") from exc
        return {"messages": messages}

    @app.get("/api/turns")
    async def list_turns() -> dict[str, Any]:
        # lastEventId: stream events after it, and nothing in this answer is
        # seen twice (see TurnController.history).
        turns, last_event_id = controller.history()
        return {"busy": controller.busy, "turns": turns, "lastEventId": last_event_id}

    @app.get("/api/turns/{turn_id}")
    async def get_turn(turn_id: str) -> dict[str, Any]:
        turn = controller.get(turn_id)
        if turn is None:
            raise _error(404, "turn_not_found", f"No turn {turn_id}.")
        return turn.as_dict(include_diff=True)

    @app.get("/api/locate")
    async def locate_line(file: str, line: int = 1, scan: int = 0) -> dict[str, Any]:
        """Where a source line sits in the PDF.

        Backs the clickable `file:line` references in the chat panel: the
        browser asks where a line landed, then scrolls there itself.

        With `scan`, a line that produced nothing yields to the next one that
        did, up to that many lines further on — what scroll sync asks, since
        the line at the top of an editor is as likely as not to be blank.
        """
        try:
            if scan:
                return await asyncio.to_thread(locate_forward, config, file, line, scan)
            return await asyncio.to_thread(locate, config, file, line)
        except LocateError as exc:
            raise _error(404, "not_locatable", str(exc)) from exc

    @app.get("/api/macros")
    async def macros() -> dict[str, Any]:
        """The paper's simple macros, so math in the agent's replies renders
        with the paper's own notation (see texai.macros)."""
        return {"macros": await asyncio.to_thread(document_macros, config)}

    @app.get("/api/paragraphs")
    async def paragraphs() -> dict[str, Any]:
        """Paragraph gutter bars for the whole document, keyed to the editor's
        palette, so the two panes colour the same block the same way. Cached
        against the build inside; the first request after a rebuild pays for it."""
        return await asyncio.to_thread(paragraph_bars, config)

    @app.get("/api/block")
    async def block(file: str, line: int) -> dict[str, Any]:
        """The sentence and the paragraph a source line belongs to, with where
        each sits on the page: what Pick mode lights up and hands on."""
        found = await asyncio.to_thread(block_at, config, file, line)
        if found is None:
            raise _error(404, "no_block", f"{file}:{line} is not in a paragraph of the text.")
        return found

    @app.get("/api/slides")
    async def slides() -> dict[str, Any]:
        """The frames of a beamer deck: their lines, blocks and pages, for the
        selector icons the page draws on each slide. Empty for a paper."""
        return await asyncio.to_thread(slide_map, config)

    @app.post("/api/provenance")
    async def provenance(payload: ProvenanceRequest) -> dict[str, Any]:
        """What a `%@src` annotation points at, for the peek: which view shows
        it, and where in it to look. The page sends the source as it already
        has it, parsed; `spec`, the text after `%@src`, does as well."""
        try:
            source = source_from_dict(payload.source) if payload.source else payload.spec
            return await asyncio.to_thread(resolve_source, config, source)
        except ProvenanceError as exc:
            raise _error(400, "bad_source", str(exc)) from exc

    @app.get("/api/project-file")
    async def project_file(path: str) -> Response:
        """A file from the project, as it is on disk: the paper or figure a
        `%@src` names. Hidden directories stay out of reach."""
        try:
            resolved = serve_path(config, path)
        except ProvenanceError as exc:
            raise _error(403, "not_served", str(exc)) from exc
        if not resolved.is_file():
            raise _error(404, "file_missing", f"No file {path} in the project.")
        media_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        return FileResponse(resolved, media_type=media_type, headers=NO_STORE)

    # ------------------------------------------------------------------ git

    # One git operation at a time: two concurrent commits, or a commit racing a
    # rebase, would fight over the index.
    git_lock = asyncio.Lock()

    async def _git_status() -> dict[str, Any]:
        # With whether the project is kept in step with its remote, and how.
        return {**(await asyncio.to_thread(git_probe, config)).as_dict(), "sync": sync.mode()}

    def _reason(exc: HTTPException) -> str:
        detail = exc.detail
        return str(detail.get("message") if isinstance(detail, dict) else detail)

    async def _git_action(action: Callable[[], dict[str, Any]], event: str) -> dict[str, Any]:
        if git_lock.locked():
            raise _error(409, "git_busy", "Another git operation is still running.")
        async with git_lock:
            try:
                result = await asyncio.to_thread(action)
            except GitError as exc:
                raise _error(409, "git_failed", str(exc)) from exc
        status = await _git_status()
        remote.seen(int(status.get("behind") or 0))
        bus.publish("git_changed", action=event, **{k: v for k, v in status.items() if k != "files"})
        return {"ok": True, **result, "status": status}

    @app.get("/api/git/status")
    async def git_status(fetch: bool = False) -> dict[str, Any]:
        """Where git stands.

        ``fetch=1`` refreshes remote-tracking refs first, so "behind" is not
        stale. It is rate-limited inside, and a failure there is ignored: the
        local half of the answer is still worth having.
        """
        if fetch:
            try:
                await asyncio.to_thread(fetch_remote, config)
            except GitError:
                pass
        return await _git_status()

    @app.post("/api/git/message")
    async def git_message() -> dict[str, Any]:
        """Ask the agent for a commit message. Never fails: it falls back to a summary."""
        status = await asyncio.to_thread(git_probe, config)
        if not status.repo:
            raise _error(409, "git_unavailable", status.reason or "Not a git repository.")
        if not status.files:
            raise _error(409, "git_clean", "Nothing to commit.")

        diff = await asyncio.to_thread(scoped_diff, config)
        started = time.monotonic()
        proposed = await message_writer(
            config, status, diff, agent_session.model, agent=agent_kind
        )
        record_timing(
            config.root,
            {
                "kind": "commit_message",
                "agent": agent_kind,
                "model": agent_session.model,
                "totalMs": int((time.monotonic() - started) * 1000),
                "source": proposed.get("source"),
                "diffChars": len(diff),
            },
        )
        return {**proposed, "dirty": status.dirty}

    @app.post("/api/git/commit")
    async def git_commit_route(payload: CommitRequest) -> dict[str, Any]:
        return await _git_action(lambda: git_commit(config, payload.message), "commit")

    @app.post("/api/git/ignore-byproducts")
    async def git_ignore_route() -> dict[str, Any]:
        """Leave what a LaTeX build writes out of git, in this clone only."""
        return await _git_action(lambda: git_ignore_byproducts(config.root), "ignore")

    @app.post("/api/git/pull")
    async def git_pull_route() -> dict[str, Any]:
        return await pull_now()

    @app.post("/api/git/sync")
    async def git_sync_route(payload: SyncMode) -> dict[str, Any]:
        """Keep the project in step with its remote: not at all, by pulling
        what is new, or by sending what is done here as well."""
        status = await asyncio.to_thread(git_probe, config)
        if payload.mode != OFF and not (status.repo and status.upstream):
            raise _error(409, "no_upstream", "There is no remote branch to keep in step with.")
        if payload.mode == BOTH:
            # What is sent by itself is the writing: never what a build left,
            # nor the PDF it made, where git does not hold them already.
            try:
                await asyncio.to_thread(git_ignore_byproducts, config.root, (config.pdf_rel,))
            except (GitError, ValueError):
                pass
        sync.set_mode(payload.mode)
        stuck.clear()
        nudge.set()  # looked at now, not in a minute
        status_now = await _git_status()
        bus.publish("git_changed", action="sync_mode", **{k: v for k, v in status_now.items() if k != "files"})
        return {"ok": True, "status": status_now}

    async def pull_now() -> dict[str, Any]:
        """Pull, settling here what the pulled work and the author's both
        changed (see texai.git.pull_settling), and have the agent merge the
        two versions where they can stand together."""
        if controller.busy:
            # It would be handed files that change under it.
            raise _error(409, "agent_busy", "The agent is at work. Pull when it has finished.")
        result = await _git_action(lambda: git_pull_settling(config), "pull")
        conflicts = result.get("conflicts") or []
        if conflicts:
            result["merging"] = await merge_with_agent(conflicts)
            result["output"] = settled_summary(conflicts, result["merging"])
        return result

    def settled_summary(conflicts: list[dict[str, Any]], merging: dict[str, Any]) -> str:
        choices = [c for c in conflicts if c["kind"] == "proposal"]
        both = sorted({c["file"] for c in conflicts if c["kind"] == "both"})
        parts = ["Pulled."]
        if choices:
            n = len(choices)
            parts.append(
                f"{n} passage{'' if n == 1 else 's'} had been changed on both sides: your text "
                f"is kept, and the pulled version is a proposal above {'it' if n == 1 else 'each'}."
            )
        if both:
            parts.append(f"Both sides' lines are kept in {', '.join(both)}.")
        parts.append(
            "The agent is merging them now, in the chat."
            if merging.get("turn")
            else f"The agent was not asked to merge them: {merging.get('reason')}"
        )
        return " ".join(parts)

    async def merge_with_agent(conflicts: list[dict[str, Any]]) -> dict[str, Any]:
        """Ask the agent, unprompted, to merge what was pulled into what was
        kept. Its edits are a turn like any other: seen on the page, accepted
        or rejected there. Only for a server someone is using, or an agent
        handed in: tests start no runtime."""
        if agent is None and not keep_fresh:
            return {"turn": None, "reason": "no agent is running here."}
        try:
            turn = await controller.submit(merge_request(conflicts), [])
        except (TurnBusy, AgentUnavailable) as exc:
            return {"turn": None, "reason": str(exc)}
        return {"turn": turn.id, "reason": None}

    def merge_request(conflicts: list[dict[str, Any]]) -> str:
        choices = [c for c in conflicts if c["kind"] == "proposal"]
        both = [c for c in conflicts if c["kind"] == "both"]
        lines = [
            "I pulled my co-authors' changes, and some of them touch lines I had changed too."
        ]
        if choices:
            lines.append(
                "For each of these, texai kept my text and wrote the pulled version above it "
                "as a `%@propose` choice:"
            )
            lines += [f"- {c['file']}:{c['line']} (choice {c['id']})" for c in choices]
            lines.append(
                "Compare the two versions of each. Where both changes can stand together, "
                "merge them into the text and remove the choice (its `%@propose` and `%>` "
                "lines). Where one simply supersedes the other and it is clear which, do "
                "that. Where they truly exclude each other and it is my call, leave the "
                "choice exactly as it is, so that I can pick on the page."
            )
        if both:
            lines.append(
                "In these files, which cannot hold a choice, the lines of both sides were "
                "kept, the pulled ones first:"
            )
            lines += [f"- {c['file']}:{c['line']}" for c in both]
            lines.append("Check them for an entry that is now there twice, and tidy it.")
        lines.append(
            "Then tell me in a few lines what you merged, and which choices you left to me and why."
        )
        return "\n".join(lines)

    @app.post("/api/git/push")
    async def git_push_route() -> dict[str, Any]:
        return await _git_action(lambda: git_push(config), "push")

    # -------------------------------------------------------------- editing

    @app.get("/api/source/files")
    async def source_files() -> dict[str, Any]:
        return {"files": list_sources(config), "rootTex": (
            to_project_relative(config.root_tex, config.root) if config.root_tex else None
        )}

    @app.get("/api/source")
    async def get_source(file: str) -> dict[str, Any]:
        try:
            return read_source(config, file)
        except SourceError as exc:
            raise _error(404, "source_unavailable", str(exc)) from exc

    @app.post("/api/source/merge")
    async def merge_source(payload: SourceMerge) -> dict[str, Any]:
        """Fold whatever is on disk now into the editor's buffer.

        Read-only, and deliberately allowed while the agent is running: this is
        exactly when the file underneath the editor is moving. The answer is a
        list of splices into the buffer the caller sent, so the editor can keep
        the cursor where it is and colour the lines that arrived.
        """
        try:
            disk = read_source(config, payload.file)
        except SourceError as exc:
            raise _error(404, "source_unavailable", str(exc)) from exc

        merged = merge3(payload.baseText, payload.text, disk["text"])
        # The base handed back is normalised, because that is what the buffer
        # holds and what the next merge will be measured against. The hash is
        # of the file as it really is on disk, since that is what a save is
        # checked against.
        base = normalize_newlines(disk["text"])
        return {
            "file": disk["file"],
            "sha": disk["sha"],
            "base": base,
            "changed": base != normalize_newlines(payload.baseText),
            "clean": merged.clean,
            "edits": [edit.as_dict() for edit in merged.edits],
        }

    @app.post("/api/source")
    async def put_source(payload: SourceWrite) -> dict[str, Any]:
        """Save an edit and recompile."""
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is editing right now; try again in a moment.")
        try:
            written = write_source(config, payload.file, payload.text, payload.baseSha)
        except SourceConflict as exc:
            raise _error(409, "source_conflict", str(exc)) from exc
        except SourceError as exc:
            raise _error(422, "source_unwritable", str(exc)) from exc

        return {"ok": True, **written, "build": await _saved_by_hand(written["file"])}

    async def _saved_by_hand(file: str) -> dict[str, Any]:
        """Fold a hand edit into the review baseline, then rebuild.

        Folded in so hand edits do not show up as agent changes awaiting review.
        """
        controller.absorb_manual_edit(file)
        bus.publish("source_saved", file=file)

        result = await controller.rebuild()
        build = {
            "ok": bool(result and result.ok),
            "errors": list(result.errors) if result else [],
            "summary": result.summary() if result else "No build command configured.",
        }
        bus.publish("build_finished", turnId=None, attempt=1, ok=build["ok"],
                    errors=build["errors"], summary=build["summary"])
        return build

    @app.post("/api/comments")
    async def comments(payload: CommentRequest) -> dict[str, Any]:
        """Add a comment above a source line, or reply to, resolve, reopen or
        delete one: the reader's own edit, saved like one, then rebuilt."""
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is editing right now; try again in a moment.")
        try:
            source = read_source(config, payload.file)
        except SourceError as exc:
            raise _error(404, "source_missing", str(exc)) from exc
        text, by = source["text"], comment_author(config.root)
        if payload.action == "add" or payload.record:
            return await _record_comment(payload, source["file"], by)
        try:
            if payload.action == "add":
                new, _ = add_comment(text, payload.line, payload.text, by)
            elif payload.action == "reply":
                new = reply_to(text, payload.line, payload.kind, payload.said, payload.text, by)
            elif payload.action == "delete":
                new = delete_annotation(text, payload.line, payload.kind, payload.said)
            else:
                status = "done" if payload.action == "resolve" else ""
                new = set_status(text, payload.line, payload.kind, payload.said, status)
        except CommentError as exc:
            raise _error(409, "comment_conflict", str(exc)) from exc
        atomic_write_text(config.root / source["file"], new)
        return {"ok": True, "file": source["file"], "build": await _saved_by_hand(source["file"])}

    @app.post("/api/annotations/externalize")
    async def externalize_annotations() -> dict[str, Any]:
        """Move every inline `%@src` and comment into annotations.jsonl, each
        sentence's into one record, with a marker on the sentence. Intents and
        proposals stay. Lines go, so the paper is rebuilt."""
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is editing right now; try again in a moment.")

        def move() -> tuple[list[str], int]:
            records = json.loads(json.dumps(load_records(config)))
            changed: list[str] = []
            count = 0
            for path in iter_source_files(config.root):
                if path.suffix.lower() != ".tex":
                    continue
                new, moved = externalize(config, path, records)
                if moved:
                    atomic_write_text(path, new)
                    changed.append(to_project_relative(path, config.root))
                    count += moved
            if count:
                save_records(config, records)
            return changed, count

        changed, count = await asyncio.to_thread(move)
        if not count:
            return {"ok": True, "moved": 0, "files": [], "build": None}
        controller.absorb_manual_edit(to_project_relative(records_path(config), config.root))
        for file in changed[:-1]:
            controller.absorb_manual_edit(file)
        build = await _saved_by_hand(changed[-1])
        return {"ok": True, "moved": count, "files": changed, "build": build}

    async def _record_comment(payload: CommentRequest, file: str, by: str) -> dict[str, Any]:
        """A comment kept in annotations.jsonl. Its marker never moves a line,
        so the PDF and SyncTeX stay true and nothing is rebuilt: the page is
        told to read its margins again."""
        try:
            done = await asyncio.to_thread(
                apply_comment,
                config,
                file,
                payload.action,
                line=payload.line,
                text=payload.text,
                record_id=payload.record,
                comment_id=payload.target,
                by=by,
            )
        except RecordError as exc:
            raise _error(409, "comment_conflict", str(exc)) from exc
        controller.absorb_manual_edit(to_project_relative(records_path(config), config.root))
        if done["shifted"]:
            return {"ok": True, "file": file, **done, "build": await _saved_by_hand(file)}
        controller.absorb_manual_edit(file)
        # The marker it put on the sentence touched the .tex and moved no line:
        # there is nothing to rebuild for.
        fresh.handled()
        bus.publish("annotations_changed", file=file)
        return {"ok": True, "file": file, **done, "build": None}

    @app.get("/api/paragraph")
    async def get_paragraph(file: str, line: int, end: int | None = None) -> dict[str, Any]:
        """The paragraph around a source line, for editing it on the page; or,
        with ``end``, exactly those lines: a block of a slide."""
        try:
            if end is not None:
                return read_lines(config, file, line, end)
            return read_paragraph(config, file, line)
        except NoParagraph as exc:
            raise _error(422, "no_paragraph", str(exc)) from exc
        except SourceError as exc:
            raise _error(404, "source_unavailable", str(exc)) from exc

    @app.post("/api/paragraph")
    async def put_paragraph(payload: ParagraphWrite) -> dict[str, Any]:
        """Replace one paragraph and recompile — the save from the page's edit box."""
        if controller.busy:
            raise _error(409, "agent_busy", "The agent is editing right now; try again in a moment.")
        try:
            written = write_paragraph(
                config, payload.file, payload.start, payload.end, payload.original, payload.text
            )
        except SourceConflict as exc:
            raise _error(409, "source_conflict", str(exc)) from exc
        except SourceError as exc:
            raise _error(422, "source_unwritable", str(exc)) from exc

        if not written["changed"]:
            return {"ok": True, **written, "build": None}
        return {"ok": True, **written, "build": await _saved_by_hand(written["file"])}

    @app.post("/api/complete")
    async def complete(payload: CompleteRequest) -> dict[str, Any]:
        """A fill-in-the-middle suggestion for the editor's ghost text, asked
        for on demand (Ctrl-Space) rather than on every pause in typing.

        Read-only, stateless, and allowed while the agent runs: it neither
        touches disk nor goes through the turn controller. ``text`` is the live
        buffer the editor holds, so the suggestion follows what is being typed
        rather than what was last saved.
        """
        started = time.monotonic()
        try:
            suggestion = await complete_text(payload.file, payload.text, payload.offset)
        except CompletionUnavailable as exc:
            warn(f"complete {payload.file} — {exc}")
            raise _error(503, "completion_unavailable", str(exc)) from exc
        ms = int((time.monotonic() - started) * 1000)
        record_timing(
            config.root,
            {
                "kind": "completion",
                "model": COMPLETION_MODEL,
                "totalMs": ms,
                "chars": len(suggestion),
            },
        )
        # One line per suggestion, so the terminal answers "what came back, how
        # slow?" — the questions ghost text hides. The
        # repr of the caret boundary (text just before it, then the insertion)
        # makes mid-word completions and stray leading characters obvious.
        if suggestion:
            tail = payload.text[max(0, payload.offset - 24) : payload.offset]
            note(
                f"complete {payload.file}:{payload.offset} · "
                f"…{tail!r} → {suggestion[:60]!r} ({len(suggestion)} chars, {ms}ms)"
            )
        else:
            note(f"complete {payload.file}:{payload.offset} → no suggestion in {ms}ms")
        return {"text": suggestion}

    @app.get("/api/changes")
    async def session_changes() -> dict[str, Any]:
        """Every change pending review, located in the rebuilt PDF.

        Session-scoped rather than per-turn: a change made three turns ago is
        still shown, and is still described against the state the review
        started from, so accepting or rejecting it cannot disturb later work.
        """
        changes = controller.session_changes()

        def locate_all() -> list[dict[str, Any]]:
            marks: list[dict[str, Any]] = []
            for change in changes:
                boxes: list[dict[str, Any]] = []
                try:
                    boxes = locate_range(
                        config,
                        str(change["file"]),
                        int(change["newStart"]),
                        int(change.get("newEnd") or change["newStart"]),
                    )["boxes"]
                except (LocateError, SyncTexError):
                    boxes = []  # unlocatable changes still list in the panel
                marks.append({**change, "boxes": boxes, "retry": controller.can_retry(change["turnId"])})
            return marks

        return {
            "pending": len(changes),
            "marks": await asyncio.to_thread(locate_all),
        }

    @app.post("/api/changes/accept-all")
    async def accept_all_changes() -> dict[str, Any]:
        try:
            count = await controller.accept_all()
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        return {"ok": True, "accepted": count}

    @app.post("/api/changes/{hunk_id}/accept")
    async def accept_change(hunk_id: str) -> dict[str, Any]:
        try:
            await controller.accept_change(hunk_id)
        except LookupError as exc:
            raise _error(404, "change_not_found", f"No pending change {hunk_id}.") from exc
        return {"ok": True}

    @app.post("/api/changes/{hunk_id}/reject")
    async def reject_change(hunk_id: str) -> dict[str, Any]:
        try:
            await controller.reject_change(hunk_id)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except LookupError as exc:
            raise _error(404, "change_not_found", f"No pending change {hunk_id}.") from exc
        return {"ok": True}

    @app.post("/api/changes/{hunk_id}/retry")
    async def retry_change(hunk_id: str, payload: RetryRequest) -> dict[str, Any]:
        """Turn a change down and send its request again (see retry_change)."""
        try:
            turn = await controller.retry_change(hunk_id, payload.alternatives)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except AgentUnavailable as exc:
            raise _error(503, "agent_unavailable", str(exc)) from exc
        except LookupError as exc:
            raise _error(404, "change_not_found", f"No pending change {hunk_id}.") from exc
        except ValueError as exc:
            raise _error(422, "no_request", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/turns/{turn_id}/revert")
    async def revert_turn(turn_id: str) -> dict[str, Any]:
        try:
            turn = await controller.revert(turn_id)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except KeyError as exc:
            raise _error(404, "turn_not_found", f"No turn {turn_id}.") from exc
        except FileNotFoundError as exc:
            raise _error(410, "snapshot_gone", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/turns/{turn_id}/keep")
    async def keep_offer(turn_id: str, payload: KeepRequest) -> dict[str, Any]:
        """Keep the versions a turn offered as a `%@propose` choice in the source,
        to decide later; runs as a turn."""
        try:
            turn = await controller.keep_offer(turn_id, payload.offer)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except KeyError as exc:
            raise _error(404, "turn_not_found", f"No turn {turn_id}.") from exc
        except OfferError as exc:
            raise _error(409, "not_kept", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/proposals")
    async def settle_proposal(payload: ProposalRequest) -> dict[str, Any]:
        """Pick a version of a `%@propose` choice in the source, or with no
        `option`, dismiss it; runs as a turn."""
        try:
            turn = await controller.settle_proposal(
                payload.file, payload.id, payload.line, payload.option
            )
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except OfferError as exc:
            raise _error(404, "proposal_not_found", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/turns/{turn_id}/again")
    async def fresh_offers(turn_id: str) -> dict[str, Any]:
        """Ask for fresh versions in place of the ones a turn offered."""
        try:
            turn = await controller.fresh_offers(turn_id)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except AgentUnavailable as exc:
            raise _error(503, "agent_unavailable", str(exc)) from exc
        except KeyError as exc:
            raise _error(404, "turn_not_found", f"No turn {turn_id}.") from exc
        except OfferError as exc:
            raise _error(404, "option_not_found", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    @app.post("/api/turns/{turn_id}/pick")
    async def pick_option(turn_id: str, payload: PickRequest) -> dict[str, Any]:
        """Put in place one of the versions a turn offered; runs as a turn."""
        try:
            turn = await controller.pick(turn_id, payload.offer, payload.option)
        except TurnBusy as exc:
            raise _error(409, "agent_busy", str(exc)) from exc
        except KeyError as exc:
            raise _error(404, "turn_not_found", f"No turn {turn_id}.") from exc
        except OfferError as exc:
            raise _error(404, "option_not_found", str(exc)) from exc
        return {"ok": True, "turn": turn.as_dict()}

    return app
