"""Command line entry point: ``texai paper.tex`` (or the PDF it builds)."""

from __future__ import annotations

import argparse
import asyncio
import errno
import socket
import sys
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__
from .access import LOOPBACK, Access
from .agent import AGENT_KINDS, EFFORT_LEVELS, agent_status, create_agent
from .agent_tools import tools_url
from .codex_agent import CODEX_EFFORT_LEVELS
from .build import BuildError, detect_engine, forced, run_build, running_builds
from .config import AppConfig
from .demo import DEMOS, DemoError, unpack_demo
from .console import note, warn
from .discover import DiscoveryError, discover
from .doctor import checks as doctor_checks
from .doctor import remedy, report
from .doctor import run as run_doctor
from .events import EventBus
from .freshness import Freshness
from .hub import Hub, Settings, create_hub
from .paths import PathOutsideRootError
from .server import create_app
from .synctex import synctex_data_file
from .quick import QuickSession
from .sessions import last_session
from .timing import timings_path
from .update import Restart, UpdateCheck
from .workspaces import WORKSPACES_FILENAME, Registry, WorkspaceError, config_dir, stored_token

__all__ = [
    "main",
    "build_parser",
    "build_serve_parser",
    "build_missing_pdf",
    "rebuild_stale_pdf",
    "pending_work",
    "serve",
]

HOST = LOOPBACK  # where it listens unless --host says otherwise
DEFAULT_PORT = 8765
PORT_SCAN = 20


# `texai doctor`: check the machine instead of opening a document.
DOCTOR = "doctor"

# `texai serve`: a server that stays up, with a workspace for each document.
SERVE = "serve"

# `--resume` on its own: whichever conversation texai had here last.
LAST_SESSION = "last"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="texai",
        description=(
            "Serve a PDF in a local PDF.js viewer and record Cmd/Ctrl-clicked "
            "locations as LaTeX source positions for a coding agent."
        ),
    )
    parser.add_argument(
        "document",
        nargs="?",
        default=None,
        help=(
            "the .tex to work on, or the .pdf it builds, or a directory holding one "
            "(default: the document in the current directory). Everything else is "
            "inferred from it. `texai doctor` checks instead that TeX, SyncTeX and "
            "the agent are installed, and says how to install what is not. "
            "`texai serve [DIRECTORY]` is a server for several documents, each a "
            "workspace at one address (see `texai serve --help`)."
        ),
    )
    parser.add_argument(
        "--root",
        default=None,
        help="project root; everything stays inside it (default: the document's directory)",
    )
    parser.add_argument(
        "--pdf",
        default=None,
        help="PDF to review (default: where latexmk writes it, next to the .tex)",
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help=f"port to listen on (default: {DEFAULT_PORT})"
    )
    parser.add_argument(
        "--host",
        default=HOST,
        metavar="ADDRESS",
        help=(
            f"address of this machine to listen on (default: {HOST}, reachable from this "
            "machine only). Another one, such as its Tailscale address, makes texai "
            "reachable from there: the link printed at startup then carries an access "
            "token, and requests without it are refused."
        ),
    )
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "a name this machine is reached by, besides --host itself (its name on the "
            "tailnet, say); requests addressed to any other name are refused. Repeatable."
        ),
    )
    parser.add_argument(
        "--no-token",
        action="store_true",
        help="with --host: ask for no access token. Anyone who can reach the address can "
        "then have the agent edit the project.",
    )
    parser.add_argument(
        "--synctex", default="synctex", help="synctex executable (default: synctex)"
    )
    parser.add_argument(
        "--build-cmd",
        default=None,
        metavar="CMD",
        help=(
            "command used to rebuild the document "
            "(default: latexmk -pdf -synctex=1 -interaction=nonstopmode <root.tex>). "
            "Run without a shell, so pipes and && are not supported — use a script."
        ),
    )
    parser.add_argument(
        "--build-dir",
        default=None,
        metavar="DIR",
        help="directory to run the build in (default: the root .tex file's directory)",
    )
    parser.add_argument(
        "--agent",
        choices=AGENT_KINDS,
        default=AGENT_KINDS[0],
        help=(
            "which coding agent edits the document (default: claude). codex needs the "
            "optional extra: texai[codex]"
        ),
    )
    parser.add_argument(
        "--model", default=None, help="model for the agent (default: the agent's own default)"
    )
    parser.add_argument(
        "--effort",
        default=None,
        metavar="LEVEL",
        help=(
            "how hard the agent thinks before it answers; lower is faster "
            f"(default: the agent's own). Claude: {', '.join(EFFORT_LEVELS)}; "
            f"Codex: {', '.join(CODEX_EFFORT_LEVELS)}"
        ),
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="do not ask PyPI whether a newer texai is out",
    )
    parser.add_argument(
        "--no-quick",
        action="store_true",
        help=(
            "send requests about one marked passage to the agent too, instead of "
            "the quick editor that answers them in one model call (Claude only)"
        ),
    )
    parser.add_argument(
        "--resume",
        nargs="?",
        const=LAST_SESSION,
        default=None,
        metavar="SESSION",
        help=(
            "carry on an earlier agent conversation instead of starting a new one: "
            "the last one texai had here, or the Claude Code / Codex session id given"
        ),
    )
    parser.add_argument(
        "--demo",
        nargs="?",
        const="paper",
        default=None,
        choices=sorted(DEMOS),
        help=(
            "try texai on a document of its own instead of yours: a short paper "
            "(the default) or a beamer deck. It is copied to a new directory, "
            "built, and opened in the browser"
        ),
    )
    parser.add_argument("--open", action="store_true", help="open the viewer in a browser")
    parser.add_argument("--version", action="version", version=f"texai {__version__}")
    return parser


def _find_port(preferred: int, host: str = HOST, scan: int = PORT_SCAN) -> int:
    """Return ``preferred`` if free on ``host``, else the next free port in a small range.

    ``scan=1`` is that port or none: a server that is bookmarked cannot turn
    up one port along because something else was on its own.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for candidate in range(preferred, preferred + scan):
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, candidate))
            except OSError as exc:
                if exc.errno in (errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT) or isinstance(
                    exc, socket.gaierror
                ):
                    raise SystemExit(
                        f"texai: cannot listen on {host}: it is not an address of this "
                        "machine (--host takes an IP address the machine has, such as its "
                        "Tailscale one)."
                    ) from exc
                continue
            return candidate
    if scan == 1:
        raise SystemExit(
            f"texai: port {preferred} on {host} is taken — is texai already serving there? "
            "(--port picks another.)"
        )
    raise SystemExit(f"texai: no free port in {preferred}..{preferred + scan - 1} on {host}")


def build_missing_pdf(config: AppConfig) -> str | None:
    """Compile the document when its PDF is not there yet.

    A fresh clone, or a `latexmk -C`, used to be a hard error telling you to go
    and run the build yourself — a build texai already knows how to run. The
    root .tex is the one named after the PDF (`find_root_tex`), and the command
    is the same one every turn uses, so the first build is the same build.

    Returns None once the PDF is in place, or the reason it is not.
    """
    try:
        argv = config.build_argv()
    except BuildError as exc:
        return f"PDF not found: {config.pdf_path}\n{exc}"

    note(f"{config.pdf_rel} is not there yet, and {config.build_dir} is where it is built")
    try:
        result = asyncio.run(
            run_build(
                argv,
                config.build_dir,
                log_path=config.pdf_path.with_suffix(".log"),
                reason="the first build",
            )
        )
    except BuildError as exc:
        return str(exc)

    if not result.ok:
        return result.summary()
    # latexmk can be told to write somewhere else entirely, so a build that
    # succeeds is not proof that this is the PDF it wrote.
    if not config.pdf_path.is_file():
        return (
            f"the build succeeded but {config.pdf_rel} is still not there — "
            "check --pdf against the directory the build writes to."
        )
    return None


def rebuild_stale_pdf(config: AppConfig) -> bool:
    """Compile again at startup when the PDF that is there is behind: a source
    is newer than it, or its SyncTeX data is missing or from an older build.

    A PDF that does not match its source is worse than a slow start: the page
    shows text that is no longer in the file, and clicks resolve to lines that
    have moved. A build that fails here does not stop texai; the old PDF is
    still something to read, and the errors are on the console.

    Returns whether a build was run.
    """
    fresh = Freshness(config)
    which = fresh.stale(quiet=0)
    unsynced = None if which else fresh.unsynced(quiet=0)
    if which is None and unsynced is None:
        return False
    try:
        argv = config.build_argv()
    except BuildError:
        return False
    reason = f"{which} is newer than {config.pdf_rel}" if which else unsynced
    try:
        result = asyncio.run(
            run_build(
                argv if which else forced(argv),
                config.build_dir,
                log_path=config.pdf_path.with_suffix(".log"),
                reason=reason,
            )
        )
    except BuildError as exc:
        warn(f"warning: could not rebuild ({exc}); showing the PDF as it is.")
        return True
    if not result.ok:
        warn("warning: the rebuild failed; showing the PDF as it was before.")
    return True


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else list(argv)
    if given[:1] == [SERVE] and not Path(SERVE).exists():
        return serve(given[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.resume and args.document is None and Path(args.resume).exists():
        # `texai --resume main.tex`: the optional id swallowed the document.
        args.document, args.resume = args.resume, LAST_SESSION
    if args.document == DOCTOR and not Path(DOCTOR).exists():
        return run_doctor(args.agent, args.synctex)
    if args.demo:
        if args.document is not None:
            parser.error("--demo opens its own document; leave yours out, or drop --demo")
        try:
            args.document = str(unpack_demo(args.demo))
        except DemoError as exc:
            print(f"texai: {exc}", file=sys.stderr)
            return 2
        args.open = True
        note(f"demo ({args.demo}) copied to {Path(args.document).parent} — yours to edit")
    levels = CODEX_EFFORT_LEVELS if args.agent == "codex" else EFFORT_LEVELS
    if args.effort and args.effort not in levels:
        parser.error(f"--effort for {args.agent} must be one of: {', '.join(levels)}")

    try:
        layout = discover(args.document, root=args.root, pdf=args.pdf)
        config = AppConfig.create(
            layout.root,
            layout.pdf,
            synctex_executable=args.synctex,
            build_command=args.build_cmd,
            build_dir=args.build_dir,
            root_tex=layout.tex,
        )
    except (DiscoveryError, NotADirectoryError) as exc:
        print(f"texai: {exc}", file=sys.stderr)
        return 2
    except PathOutsideRootError as exc:
        print(
            f"texai: {exc.path} is outside the project root {exc.root} — pass --root "
            "a directory that holds both the .tex and the PDF.",
            file=sys.stderr,
        )
        return 2

    # What the machine is missing, said once and with the way to get it.
    missing = {
        check.name: check
        for check in doctor_checks(args.agent, args.synctex)
        if check.required and not check.ok
    }
    if not config.pdf_path.is_file() and not args.build_cmd and "latexmk" in missing:
        # Nothing to show and no way to make it: the first run on a machine
        # without TeX. Everything that is missing, not only the first of it.
        print(
            f"texai: {config.pdf_rel} has to be built first, and there is no TeX here to "
            f"build it with.\n\n{report(list(doctor_checks(args.agent, args.synctex)))}",
            file=sys.stderr,
        )
        return 2

    if not config.pdf_path.is_file():
        problem = build_missing_pdf(config)
        if problem is not None:
            print(f"texai: {problem}", file=sys.stderr)
            return 2
    else:
        rebuild_stale_pdf(config)

    for name in ("latexmk", args.synctex, "perl", "claude"):
        if name in missing and not (name == args.synctex and Path(name).is_file()):
            if name == "latexmk" and args.build_cmd:
                continue  # the build is the user's own command
            warn(f"warning: {remedy(missing[name])}")
    if synctex_data_file(config.pdf_path) is None:
        warn(
            f"warning: no .synctex.gz next to {config.pdf_path.name}; "
            "recompile with `latexmk -pdf -synctex=1 -interaction=nonstopmode <root.tex>`."
        )

    port = _find_port(args.port, args.host)
    access = Access.create(args.host, port, allow=args.allow_host, token=not args.no_token)
    url = access.url()
    if not access.loopback and access.token is None:
        warn(
            f"warning: listening on {args.host} with no access token. Anyone who can reach "
            "it can have the agent edit this project."
        )

    available, reason = agent_status(args.agent)
    build = config.build_description or "not configured (pass --build-cmd)"
    if config.build_description and not config.build_command and config.root_tex:
        # Say why when it is not pdfLaTeX: a surprise engine should explain itself.
        _engine, why = detect_engine(config.root_tex)
        if why:
            build += f"  ({why})"

    resume = args.resume
    if resume == LAST_SESSION:
        resume = last_session(config.root, args.agent)
        if resume is None:
            warn("warning: no earlier conversation here to resume; starting a new one.")
    session = f"resuming {resume}" if resume else "new (switch from the chat panel)"

    # flush: agents commonly start this with stdout redirected to a log.
    banner = "\n".join(
        [
            f"texai {__version__}",
            f"  root:      {config.root}",
            f"  tex:       {_relative(config.root_tex, config.root)}",
            f"  pdf:       {config.pdf_rel}",
            f"  selection: {config.selection_file}",
            f"  build:     {build}",
            f"  agent:     {args.agent}{_agent_settings(args)} — "
            f"{'ready' if available else f'disabled: {reason}'}",
            f"  session:   {session}",
            f"  timings:   {timings_path(config.root)}",
            f"  viewer:    {url}",
            "  Cmd/Ctrl-click a passage, write an instruction, send. Ctrl-C to stop.",
        ]
    )
    print(banner, flush=True)

    if args.open:
        webbrowser.open(url)

    import uvicorn  # imported late so --help stays fast

    agent = create_agent(
        args.agent,
        config,
        EventBus(),
        model=args.model,
        tools_url=tools_url(args.host, port, access),
        effort=args.effort,
    )
    if resume:
        agent.resume(resume)
    quick = None
    if args.agent == "claude" and not args.no_quick:
        quick = QuickSession(config, agent.bus, model=args.model, effort=args.effort)
    update_check = None if args.no_update_check else UpdateCheck(__version__)
    restart = Restart()
    app = create_app(
        config,
        agent=agent,
        quick=quick,
        update_check=update_check,
        restart=restart,
        keep_fresh=True,
        access=access,
    )
    server = _announcing_server(uvicorn, app, port, args.host)
    restart.server = server
    server.run()
    # Uvicorn cancels whatever request was in flight on the way out, which can
    # print a traceback of its own. A last line makes it plain that the noise
    # above was the shutdown finishing rather than something going wrong.
    note("stopping for the update." if restart.asked else "stopped.")
    return restart.code()


def _agent_settings(args: argparse.Namespace) -> str:
    """The model and effort asked for, when either was."""
    bits = [f"model {args.model}" if args.model else "", f"effort {args.effort}" if args.effort else ""]
    shown = ", ".join(bit for bit in bits if bit)
    return f" ({shown})" if shown else ""


def _relative(path: Path | None, root: Path) -> str:
    if path is None:
        return "not found (pass --build-cmd to rebuild)"
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def build_serve_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="texai serve",
        description=(
            "Serve several documents from one address: each is a workspace, with its "
            "own PDF, source and conversation with the agent, opened and made from a "
            "page that lists them. Meant to be left running."
        ),
    )
    parser.add_argument(
        "directory",
        nargs="?",
        default=".",
        help=(
            "where the documents are (default: the current directory). Only what is "
            "under it can be made a workspace."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"port to listen on (default: {DEFAULT_PORT}); that one or none, so the "
        "address stays the same",
    )
    parser.add_argument(
        "--host",
        default=HOST,
        metavar="ADDRESS",
        help=(
            f"address of this machine to listen on (default: {HOST}). Leave it there "
            "behind `tailscale serve` or a proxy, and name the machine with --allow-host."
        ),
    )
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "a name this machine is reached by (its name on the tailnet, say). Repeatable. "
            "Naming one means the server is reached from elsewhere, so it then asks for "
            "the access token."
        ),
    )
    parser.add_argument(
        "--no-token",
        action="store_true",
        help="ask for no access token, wherever it is reached from. Anyone who can reach "
        "it can then have the agent edit what is under the directory.",
    )
    parser.add_argument(
        "--agent",
        choices=AGENT_KINDS,
        default=AGENT_KINDS[0],
        help="which coding agent edits the documents (default: claude)",
    )
    parser.add_argument("--model", default=None, help="model for the agent (default: its own)")
    parser.add_argument(
        "--effort", default=None, metavar="LEVEL", help="how hard the agent thinks (default: its own)"
    )
    parser.add_argument(
        "--no-quick",
        action="store_true",
        help="send requests about one marked passage to the agent too (see `texai --help`)",
    )
    parser.add_argument(
        "--synctex", default="synctex", help="synctex executable (default: synctex)"
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="do not ask PyPI whether a newer texai is out",
    )
    parser.add_argument("--open", action="store_true", help="open the page in a browser")
    return parser


def serve(argv: list[str]) -> int:
    """``texai serve``: the page of workspaces, and each of them under it."""
    parser = build_serve_parser()
    args = parser.parse_args(argv)
    levels = CODEX_EFFORT_LEVELS if args.agent == "codex" else EFFORT_LEVELS
    if args.effort and args.effort not in levels:
        parser.error(f"--effort for {args.agent} must be one of: {', '.join(levels)}")

    try:
        registry = Registry(args.directory)
    except NotADirectoryError as exc:
        print(f"texai: {exc}", file=sys.stderr)
        return 2

    for check in doctor_checks(args.agent, args.synctex):
        if check.required and not check.ok:
            warn(f"warning: {remedy(check)}")

    port = _find_port(args.port, args.host, scan=1)
    # Reached from elsewhere, by its address or under a name it was given, it
    # asks who is there; on this machine alone it does not.
    elsewhere = bool(args.allow_host) or not Access.create(args.host).loopback
    try:
        token: bool | str = stored_token() if elsewhere and not args.no_token else False
    except WorkspaceError as exc:
        print(f"texai: {exc}", file=sys.stderr)
        return 2
    access = Access.create(args.host, port, allow=args.allow_host, token=token)
    if elsewhere and access.token is None:
        warn(
            "warning: reachable from other machines with no access token. Anyone who can "
            f"reach it can have the agent edit what is under {registry.base}."
        )

    available, reason = agent_status(args.agent)
    count = len(registry.list())
    lines = [
        f"texai {__version__} — workspaces",
        f"  under:      {registry.base}",
        f"  workspaces: {count} (listed in {config_dir() / WORKSPACES_FILENAME})",
        f"  agent:      {args.agent}{_agent_settings(args)} — "
        f"{'ready' if available else f'disabled: {reason}'}",
        f"  address:    {access.url()}",
    ]
    if access.token is not None:
        lines.append(
            "  token:      in the link above, and the same at every start; a browser that "
            "comes without it is asked for it once"
        )
    for name in args.allow_host:
        lines.append(f"  also at:    {name}")
    lines.append("  Ctrl-C to stop.")
    print("\n".join(lines), flush=True)

    if args.open:
        webbrowser.open(access.url())

    import uvicorn  # imported late so --help stays fast

    restart = Restart()
    hub = Hub(
        registry,
        access,
        Settings(
            restart=restart,
            agent=args.agent,
            model=args.model,
            effort=args.effort,
            quick=not args.no_quick,
            synctex=args.synctex,
            update_check=None if args.no_update_check else UpdateCheck(__version__),
        ),
    )
    server = _announcing_server(uvicorn, create_hub(hub), port, args.host)
    restart.server = server
    server.run()
    note("stopping for the update." if restart.asked else "stopped.")
    return restart.code()


def pending_work(app: Any) -> str:
    """What is in flight, phrased for the line an interrupt prints."""
    parts: list[str] = []
    builds = running_builds()
    if builds:
        parts.append(f"a build has been running for {builds[0]:.0f}s")
    controller = getattr(getattr(app, "state", None), "turns", None)
    if controller is not None and getattr(controller, "busy", False):
        parts.append("the agent is mid-turn")
    hub = getattr(getattr(app, "state", None), "hub", None)
    if hub is not None and hub.pending():
        parts.append(f"the agent is mid-turn in {', '.join(hub.pending())}")
    return ", ".join(parts)


def _announcing_server(uvicorn: Any, app: Any, port: int, host: str = HOST) -> Any:
    """A server that answers Ctrl-C out loud.

    Interrupting a process that has been quiet for an hour is an act of faith:
    nothing acknowledges the keystroke, and a compile in flight can hold the
    exit for a few seconds — long enough to wonder whether it was heard at all.
    So the first interrupt says it was, and what it is waiting for; the second
    stops waiting.
    """

    class AnnouncingServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            if self.should_exit:
                note("stopping now.")
            else:
                pending = pending_work(app)
                note(
                    f"interrupt received — stopping{f' (waiting: {pending})' if pending else ''}."
                    " Ctrl-C again to stop at once."
                )
            super().handle_exit(sig, frame)

    return AnnouncingServer(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="warning",
            # The viewer holds an SSE connection open indefinitely, so a graceful
            # shutdown never completes on its own. Without a timeout the first
            # Ctrl-C waits forever; cap it so the stream is cancelled and we exit.
            timeout_graceful_shutdown=2,
        )
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
