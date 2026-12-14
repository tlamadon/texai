"""Fetching from the web, narrowly: a paper to keep, or a page to read.

The agent may be given an address (an arXiv page, a working paper on an
author's site) or find one by searching, and fetch what is there when the
author allows it (see :mod:`texai.web`).

Fetching an address named by an agent that reads untrusted text is a way out
of the machine, so it is narrow. Only ``http`` and ``https``; only hosts on the
public internet, checked on the connection actually made, at every redirect —
never this machine, the local network, or a private one such as a tailnet; a
paper only as a PDF, up to a size. No proxy is used and nothing is sent but the
request.

Brought over from texai (its downloads.py), with what asks the reader.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from email.message import Message
from typing import Any

from . import __version__


class FetchError(ValueError):
    """An address that may not be fetched, or was not: said in words for the agent."""

ALWAYS = "always"
ASK = "ask"
NEVER = "never"
MODES = (ALWAYS, ASK, NEVER)
DEFAULT_MODE = ASK

# What the reader can answer a request with, and what it can come to without them.
ALLOW = "allow"
ALLOW_ALWAYS = "always"
DENY = "deny"
EXPIRED = "expired"
STOPPED = "stopped"
ANSWERS = (ALLOW, ALLOW_ALWAYS, DENY)

# How long a request waits for the reader before the agent is told to move on.
ASK_SECONDS = 600.0
# How many replies' answers are remembered at once; older ones are let go.
MAX_SETTLED = 400
FETCH_SECONDS = 60.0
MAX_REDIRECTS = 5
CHUNK = 64 * 1024
USER_AGENT = f"texai/{__version__}"

_ARXIV_ABS = re.compile(r"^/abs/(?P<id>[^?#]+?)(?:\.pdf)?/?$")
# A file on Google Drive as its link is shared: the page that shows it, with
# `/u/<n>` in it for whoever has several accounts open.
_DRIVE_FILE = re.compile(r"^(?:/u/\d+)?/file(?:/u/\d+)?/d/(?P<id>[\w-]+)(?:/[^/]*)?/?$")
_DRIVE_ID = re.compile(r"^[\w-]+$")
_DRIVE_HOSTS = ("drive.google.com", "docs.google.com")
# Where Drive hands over the file itself. `confirm` is its own way past the
# page that says a large file was not scanned for viruses.
_DRIVE_DOWNLOAD_HOST = "drive.usercontent.google.com"
_DRIVE_DOWNLOAD = f"https://{_DRIVE_DOWNLOAD_HOST}/download?id={{id}}&export=download&confirm=t"
# A file on Dropbox as its link is shared, in the older form and the newer.
# A folder (`/sh/`, `/scl/fo/`) is not a file, and is not in this.
_DROPBOX_FILE = re.compile(r"^/(?:s|scl/fi)/[^/]+/[^/]+/?$")
_DROPBOX_HOSTS = ("dropbox.com", "www.dropbox.com")


def check_url(url: str) -> urllib.parse.SplitResult:
    """An address that could be fetched at all. Raises ``FetchError`` if not."""
    if not isinstance(url, str) or not url.strip():
        raise FetchError("Give the address of the PDF to download.")
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise FetchError("Only http and https addresses can be downloaded.")
    if not parts.hostname:
        raise FetchError(f"{url!r} is not a complete address.")
    if parts.username or parts.password:
        raise FetchError("An address with a user name or password in it is not fetched.")
    return parts


def _drive_file(parts: urllib.parse.SplitResult) -> str | None:
    """The ID of the file a Google Drive link is to; ``None`` for any other address."""
    if (parts.hostname or "").lower() not in _DRIVE_HOSTS:
        return None
    match = _DRIVE_FILE.match(parts.path)
    if match:
        return match.group("id")
    # The older ways of writing the same link: `/open?id=…` and `/uc?id=…`.
    if parts.path.rstrip("/") in ("/open", "/uc"):
        given = urllib.parse.parse_qs(parts.query).get("id", [""])[0]
        return given if _DRIVE_ID.match(given) else None
    return None


def _is_dropbox_file(parts: urllib.parse.SplitResult) -> bool:
    return (parts.hostname or "").lower() in _DROPBOX_HOSTS and bool(_DROPBOX_FILE.match(parts.path))


def _dropbox_file(parts: urllib.parse.SplitResult) -> str | None:
    """A Dropbox link to a file, asking for the file; ``None`` for any other address.

    The link is the same for the page that shows the file and for the file:
    `dl=0` on it, as it is shared, is the page, and `dl=1` the file. What else
    is on it — the key the newer links carry — is kept as it is.
    """
    if not _is_dropbox_file(parts):
        return None
    asked = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if key != "dl"
    ]
    query = urllib.parse.urlencode([*asked, ("dl", "1")])
    return urllib.parse.urlunsplit(parts._replace(query=query, fragment=""))


def _kept_at(target: str) -> str | None:
    """Whose file an address to fetch is, where it was made from a link shared there."""
    parts = urllib.parse.urlsplit(target)
    if parts.hostname == _DRIVE_DOWNLOAD_HOST:
        return "Google Drive"
    if _is_dropbox_file(parts):
        return "Dropbox"
    return None


def normalize(url: str) -> str:
    """The address to fetch: as given, but a page known to stand for a file becomes the file.

    An arXiv abstract page becomes its PDF, and a link to a file on Google
    Drive or on Dropbox — which is to a page that shows the file — becomes
    the file.
    """
    parts = check_url(url)
    host = (parts.hostname or "").lower()
    if host in ("arxiv.org", "www.arxiv.org"):
        match = _ARXIV_ABS.match(parts.path)
        if match:
            return f"https://arxiv.org/pdf/{match.group('id')}"
    drive = _drive_file(parts)
    if drive:
        return _DRIVE_DOWNLOAD.format(id=drive)
    return _dropbox_file(parts) or urllib.parse.urlunsplit(parts)


def _is_public(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(parsed, "ipv4_mapped", None)
    return (mapped or parsed).is_global


class _Refused(OSError):
    """The connection reached somewhere that is not the public internet."""


def _check_peer(connection: http.client.HTTPConnection) -> None:
    peer = connection.sock.getpeername()[0] if connection.sock else ""
    if not _is_public(str(peer)):
        connection.close()
        raise _Refused(
            f"{connection.host} is not on the public internet, so it is not fetched."
        )


class _PublicHTTPConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        super().connect()
        _check_peer(self)


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    def connect(self) -> None:
        super().connect()
        _check_peer(self)


class _PublicHTTP(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_PublicHTTPConnection, req)


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_PublicHTTPSConnection, req, context=self._context)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    # Built by hand so that nothing else is in it: no proxy from the
    # environment, no file: or ftp: handler a redirect could reach.
    opener = urllib.request.OpenerDirector()
    for handler in (
        _PublicHTTP(),
        _PublicHTTPS(),
        _CheckedRedirects(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


def _filename(final_url: str, headers: Message) -> str:
    name = headers.get_filename() or ""
    if not name:
        path = urllib.parse.urlsplit(final_url).path
        name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" .") or "paper"
    return name if name.lower().endswith(".pdf") else f"{name}.pdf"


@dataclass
class Fetched:
    data: bytes
    filename: str
    url: str


@dataclass
class Got:
    """What a public address answered with, before anything is made of it."""

    data: bytes
    url: str
    headers: Message


def fetch(
    target: str,
    *,
    accept: str,
    max_bytes: int,
    too_large: str,
    timeout: float = FETCH_SECONDS,
) -> Got:
    """Fetch what is at a public address, whatever it is. Raises ``FetchError``.

    The one way out of the machine an agent's request has: a paper is fetched
    through it, and so is a page the agent asks to read (`web.py`). Every rule
    at the top of this module is kept here, for both.
    """
    check_url(target)
    request = urllib.request.Request(target, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with _opener().open(request, timeout=timeout) as response:
            declared = response.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise FetchError(too_large)
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise FetchError(too_large)
                chunks.append(chunk)
            return Got(data=b"".join(chunks), url=response.geturl(), headers=response.headers)
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        raise FetchError(f"{target} answered {exc.code} {exc.reason}.") from exc
    except _Refused as exc:
        raise FetchError(str(exc)) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, _Refused):
            raise FetchError(str(reason)) from exc
        raise FetchError(f"{target} could not be reached: {reason}.") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise FetchError(f"{target} could not be fetched: {exc}.") from exc


def fetch_pdf(url: str, *, max_bytes: int, timeout: float = FETCH_SECONDS) -> Fetched:
    """Fetch the PDF at a public address. Raises ``FetchError`` with the reason."""
    target = normalize(url)
    got = fetch(
        target,
        accept="application/pdf,*/*;q=0.5",
        max_bytes=max_bytes,
        too_large=(
            f"The file at {target} is larger than the {max_bytes // (1024 * 1024)} MB a paper may be."
        ),
        timeout=timeout,
    )
    if b"%PDF-" not in got.data[:1024]:
        kept_at = _kept_at(target)
        if kept_at:
            # Asked for the file, they answer with a page — their own, or the
            # one to sign in at — for a file they will not hand to someone
            # who is not signed in; and with the file, whatever it is.
            raise FetchError(
                f"{kept_at} did not give a PDF at {url}: it answered with "
                f"{got.headers.get_content_type()}. That is what it does when a file is "
                "not shared with anyone who has the link, or is not a PDF."
            )
        raise FetchError(
            f"What {got.url} returned is not a PDF (it is {got.headers.get_content_type()}). "
            "Give the address of the PDF file itself, not of a page about the paper."
        )
    return Fetched(data=got.data, filename=_filename(got.url, got.headers), url=got.url)


@dataclass
class _Pending:
    run_id: str
    url: str
    answered: threading.Event = field(default_factory=threading.Event)
    answer: str = EXPIRED


class Permissions:
    """Requests waiting for the reader's yes or no. Held in memory.

    The tool that asked waits here, on its own thread, until the reader
    answers in the conversation, the run is stopped, or the wait runs out. A
    restart forgets them, as it ends the runs that were waiting.
    """

    def __init__(self, *, wait_seconds: float = ASK_SECONDS) -> None:
        self.wait_seconds = wait_seconds
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()
        # What the reader said of something asked once for a whole reply —
        # looking at the web — so the reply's next search does not ask again.
        self._settled: dict[tuple[str, str], bool] = {}
        self._asking: dict[tuple[str, str], threading.Lock] = {}

    def asking(self, run_id: str, what: str) -> threading.Lock:
        """Held while a reply asks about one kind of thing: two steps of it ask once."""
        with self._lock:
            return self._asking.setdefault((run_id, what), threading.Lock())

    def settle(self, run_id: str, what: str, allowed: bool) -> None:
        """Keep the reader's answer for the rest of this reply."""
        with self._lock:
            if len(self._settled) > MAX_SETTLED:
                # Replies long over: nothing asks on their behalf any more.
                for key in list(self._settled)[: MAX_SETTLED // 2]:
                    del self._settled[key]
                    self._asking.pop(key, None)
            self._settled[(run_id, what)] = allowed

    def settled(self, run_id: str, what: str) -> bool | None:
        """What was answered for this reply; ``None`` if nothing was asked yet."""
        with self._lock:
            return self._settled.get((run_id, what))

    def open(self, run_id: str, url: str) -> str:
        request_id = f"ask-{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._pending[request_id] = _Pending(run_id=run_id, url=url)
        return request_id

    def wait(self, request_id: str) -> str:
        """Block until the request is settled, and say how."""
        with self._lock:
            pending = self._pending.get(request_id)
        if pending is None:
            return EXPIRED
        pending.answered.wait(self.wait_seconds)
        with self._lock:
            self._pending.pop(request_id, None)
        return pending.answer

    def answer(self, request_id: str, answer: str) -> bool:
        """Settle a request. False when it is no longer waiting."""
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None or pending.answered.is_set():
                return False
            pending.answer = answer
            pending.answered.set()
        return True

    def stop_run(self, run_id: str) -> None:
        """A run that was stopped is not waiting for anything any more."""
        with self._lock:
            waiting = [key for key, item in self._pending.items() if item.run_id == run_id]
        for request_id in waiting:
            self.answer(request_id, STOPPED)
