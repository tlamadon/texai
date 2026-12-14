"""The agent's sign-in to its provider: whether it holds, when it ends, and making a new one.

The agent answers with a credential texai never holds: a key or a token in the
server's environment, or a sign-in kept by the agent runtime (`claude`) in its
own configuration. A sign-in that had ended was found out when a request
failed, with nothing to do about it from the page: renewing one meant a
terminal where the server runs, which is not where the reader is once texai is
reached from a phone or left running as ``texai serve``.

Brought over from Litmark, which met the same need first.

So the runtime is asked, and the sign-in is made from here. Both are the
runtime's own commands, run as it would be run in a terminal:

- ``claude auth status --json`` says whether there is a sign-in, whose, and
  when it ends.
- ``claude auth login`` prints the address of a page to sign in at, and waits
  for the code that page gives. The reader opens the address in their own
  browser, wherever they are, and pastes the code into texai, which hands
  it on. The runtime then keeps the sign-in itself, and renews it itself: no
  secret is kept by texai or in the project, and nothing has to be started again.

A sign-in made here is used in place of a credential in the environment, since
the runtime would otherwise go on preferring the environment's — the very
token that ran out. That holds until the reader signs out here.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

__all__ = [
    "Account",
    "InvalidCode",
    "SignInFailed",
    "credential_refused",
    "the_account",
]

# Any of these in the environment is a credential the runtime will use, before
# a sign-in of its own. The last is what `claude setup-token` issues: the way
# to use a subscription somewhere a browser sign-in was not possible.
CREDENTIAL_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")

# How long the runtime is given to say where it stands, and to begin a sign-in.
STATUS_SECONDS = 20.0
# How long what it said is gone by before it is asked again.
STATUS_FRESH_SECONDS = 120.0
# How long a sign-in that was begun waits for its code before it is let go.
SIGN_IN_SECONDS = 15 * 60.0
# How long the runtime is given to take a code to the provider and come back.
FINISH_SECONDS = 60.0
# A code refused for how it looks is answered at once; the runtime then waits
# for another. This long with nothing more said is taken for that.
QUIET_SECONDS = 1.5
MAX_CODE_CHARS = 2000

_ADDRESS_RE = re.compile(r"https://[^\s\"'<>]+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
# What the runtime writes to ask for the code: not part of what it says of one.
_PROMPT_RE = re.compile(r"Paste code here if prompted\s*>\s*")
# In a model provider's own words, a credential it would not take.
_REFUSED_RE = re.compile(
    r"authentication_error|invalid api key|invalid x-api-key|oauth token has expired|"
    r"token has been revoked|please run /login|not logged in|invalid bearer token|\b401\b",
    re.IGNORECASE,
)


class SignInFailed(RuntimeError):
    """A sign-in could not be begun, or did not go through."""


class InvalidCode(ValueError):
    """What was pasted is not a code the runtime would take; the sign-in still waits."""


def credential_refused(text: str | None) -> bool:
    """Whether what a failed run said is a provider not taking the agent's credential."""
    return bool(text and _REFUSED_RE.search(text))


def _said(raw: str) -> str:
    """What the runtime wrote, as words: no colours, no prompt, no address to sign in at."""
    text = _PROMPT_RE.sub("\n", _ANSI_RE.sub("", raw))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    kept = [
        line
        for line in lines
        if line and not _ADDRESS_RE.search(line) and not line.startswith(("Opening browser", "If the browser"))
    ]
    return " ".join(kept)[-600:]


class _Attempt:
    """One sign-in under way: the runtime waiting for its code, and what it has said."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self.started = time.monotonic()
        self.url: str | None = None
        self._output = bytearray()
        self._heard = threading.Condition()
        self._last = time.monotonic()
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        while True:
            # As it comes: the prompt for the code ends no line.
            chunk = os.read(stream.fileno(), 4096)
            with self._heard:
                if chunk:
                    self._output += chunk
                    self._last = time.monotonic()
                self._heard.notify_all()
            if not chunk:
                return

    def text(self, since: int = 0) -> str:
        with self._heard:
            return bytes(self._output[since:]).decode("utf-8", "replace")

    def size(self) -> int:
        with self._heard:
            return len(self._output)

    def wait_for_address(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        with self._heard:
            while True:
                # Whole only once something follows it: the prompt, or a new line.
                found = _ADDRESS_RE.search(_ANSI_RE.sub("", bytes(self._output).decode("utf-8", "replace")))
                text = bytes(self._output).decode("utf-8", "replace")
                if found and _PROMPT_RE.search(text):
                    return found.group(0)
                left = deadline - time.monotonic()
                if left <= 0 or self.process.poll() is not None:
                    return found.group(0) if found and self.process.poll() is None else None
                self._heard.wait(min(left, 0.2))

    def wait_for_answer(self, since: int, timeout: float) -> bool:
        """Wait until the runtime ends, or has answered and gone quiet. True: it ended."""
        deadline = time.monotonic() + timeout
        with self._heard:
            while True:
                if self.process.poll() is not None:
                    return True
                answered = len(self._output) > since
                if answered and time.monotonic() - self._last >= QUIET_SECONDS:
                    return False
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._heard.wait(min(left, 0.2))

    def end(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:  # pragma: no cover - nothing more to do about it
            pass
        for stream in (self.process.stdin, self.process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass


class Account:
    """The agent's sign-in, as the runtime knows it. One server has one."""

    def __init__(self, runtime: Callable[[], str | None]) -> None:
        self._runtime = runtime
        # `_lock` guards what is remembered, and is never held while the
        # runtime is waited on: the state every window loads reads through it.
        # `_steps` puts the steps of a sign-in one after another.
        self._lock = threading.RLock()
        self._steps = threading.Lock()
        self._known: dict[str, Any] | None = None
        self._asked = 0.0
        self._asking = False
        self._attempt: _Attempt | None = None
        # Credentials of the environment set aside for a sign-in made here.
        self._set_aside: dict[str, str] = {}

    # ---------------------------------------------------------- environment

    def environment(self) -> list[str]:
        """Which credentials the server was started with: their names, never their values."""
        return [
            name
            for name in CREDENTIAL_VARIABLES
            if os.environ.get(name) or self._set_aside.get(name)
        ]

    def prefer_sign_in(self) -> None:
        """Have the runtime use its own sign-in, not a credential in the environment."""
        with self._lock:
            for name in CREDENTIAL_VARIABLES:
                value = os.environ.pop(name, None)
                if value:
                    self._set_aside[name] = value
            self._known = None

    def prefer_environment(self) -> None:
        """Give the runtime back the credentials the server was started with."""
        with self._lock:
            for name, value in self._set_aside.items():
                os.environ.setdefault(name, value)
            self._set_aside = {}
            self._known = None

    def _own_environment(self) -> dict[str, str]:
        """The environment a sign-in is made and asked after in: without anyone else's credential."""
        env = {key: value for key, value in os.environ.items() if key not in CREDENTIAL_VARIABLES}
        # The page to sign in at is opened by the reader, where they are. Left
        # to itself the runtime would try a browser where the server runs.
        env["BROWSER"] = shutil.which("true") or "true"
        return env

    # --------------------------------------------------------------- status

    def _ask(self, *, own: bool = False) -> dict[str, Any]:
        runtime = self._runtime()
        status: dict[str, Any] = {
            "known": False,
            "signed_in": False,
            "method": None,
            "by": None,
            "email": None,
            "organization": None,
            "plan": None,
            "expires_at": None,
        }
        if runtime is None:
            return status
        try:
            done = subprocess.run(  # noqa: S603 - the agent runtime, by the path it was found at
                [runtime, "auth", "status", "--json"],
                capture_output=True,
                timeout=STATUS_SECONDS,
                stdin=subprocess.DEVNULL,
                env=self._own_environment() if own else None,
                check=False,
            )
            said = json.loads(done.stdout.decode("utf-8", "replace") or "null")
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            log.warning("The agent runtime could not say whether it is signed in: %s", exc)
            return status
        if not isinstance(said, dict) or "loggedIn" not in said:
            return status
        method = said.get("authMethod")
        signed_in = bool(said.get("loggedIn"))
        from_environment = method in ("api_key", "oauth_token") or bool(said.get("apiKeySource"))
        status.update(
            known=True,
            signed_in=signed_in,
            method=method if isinstance(method, str) else None,
            by=None if not signed_in else "environment" if from_environment else "sign-in",
            email=said.get("email") or None,
            organization=said.get("orgName") or None,
            plan=said.get("subscriptionType") or None,
            expires_at=said.get("loginExpiresAt") or None,
        )
        return status

    def _described(self, status: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            attempt = self._attempt
            waiting = attempt is not None and attempt.process.poll() is None
            return {
                **status,
                "environment": self.environment(),
                # The environment's credential is there and not used: a sign-in made here is.
                "set_aside": sorted(self._set_aside),
                "signing_in": {"url": attempt.url} if waiting and attempt is not None else None,
            }

    def status(self, *, fresh: bool = True) -> dict[str, Any]:
        """Where the sign-in stands, asked of the runtime now. It takes a moment."""
        with self._lock:
            known, asked = self._known, self._asked
        if fresh or known is None or time.monotonic() - asked > STATUS_FRESH_SECONDS:
            known = self._ask()
            with self._lock:
                self._known, self._asked = known, time.monotonic()
        return self._described(known)

    def glance(self) -> dict[str, Any] | None:
        """Where it stood when last asked, at once; ``None`` if it never was.

        For what is asked often and must not wait — the state every window
        loads. Asked too long ago, it is asked again behind this answer.
        """
        with self._lock:
            known = self._known
            stale = known is None or time.monotonic() - self._asked > STATUS_FRESH_SECONDS
            if stale and not self._asking:
                self._asking = True
                threading.Thread(target=self._refresh, daemon=True).start()
        return self._described(known) if known is not None else None

    def _refresh(self) -> None:
        try:
            known = self._ask()
            with self._lock:
                self._known, self._asked = known, time.monotonic()
        finally:
            with self._lock:
                self._asking = False

    def forget(self) -> None:
        """What was known may no longer be so: a run was just refused."""
        with self._lock:
            self._asked = 0.0

    def has_own_sign_in(self) -> bool:
        """Whether the runtime holds a sign-in of its own, whatever the environment has."""
        return bool(self._ask(own=True)["signed_in"])

    # -------------------------------------------------------------- sign in

    def begin(self) -> dict[str, Any]:
        """Start a sign-in: the address of the page to sign in at."""
        runtime = self._runtime()
        if runtime is None:
            raise SignInFailed(
                "The agent's `claude` program was not found where the server runs, so "
                "there is nothing to sign in with."
            )
        with self._steps:
            self.cancel()
            try:
                process = subprocess.Popen(  # noqa: S603 - the agent runtime, by the path it was found at
                    [runtime, "auth", "login"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=self._own_environment(),
                    start_new_session=True,
                )
            except OSError as exc:
                raise SignInFailed(f"The sign-in could not be started: {exc}.") from exc
            attempt = _Attempt(process)
            url = attempt.wait_for_address(STATUS_SECONDS)
            if url is None:
                said = _said(attempt.text())
                attempt.end()
                raise SignInFailed(
                    "The agent's program did not give a page to sign in at."
                    + (f" It said: {said}" if said else "")
                )
            attempt.url = url
            with self._lock:
                self._attempt = attempt
            # Not left waiting for ever on a page nobody came back from.
            timer = threading.Timer(SIGN_IN_SECONDS, self._lapse, args=(attempt,))
            timer.daemon = True
            timer.start()
            return {"url": url, "expires_in_seconds": int(SIGN_IN_SECONDS)}

    def _lapse(self, attempt: _Attempt) -> None:
        with self._lock:
            if self._attempt is attempt:
                self._attempt = None
        attempt.end()

    def finish(self, code: str) -> dict[str, Any]:
        """Hand over the code the sign-in page gave. Returns where the sign-in then stands."""
        code = "".join(str(code or "").split())
        if not code or len(code) > MAX_CODE_CHARS:
            raise InvalidCode("Paste the code the sign-in page gave you.")
        with self._steps:
            with self._lock:
                attempt = self._attempt
            if attempt is None or attempt.process.poll() is not None:
                self.cancel()
                raise SignInFailed(
                    "No sign-in is waiting for a code: it was begun too long ago, or the "
                    "server has started again since. Begin it again."
                )
            since = attempt.size()
            try:
                assert attempt.process.stdin is not None
                attempt.process.stdin.write(code.encode("utf-8") + b"\n")
                attempt.process.stdin.flush()
            except OSError as exc:
                self.cancel()
                raise SignInFailed(f"The code could not be handed over: {exc}. Begin again.") from exc
            ended = attempt.wait_for_answer(since, FINISH_SECONDS)
            said = _said(attempt.text(since))
            if not ended:
                if attempt.size() > since:
                    # Refused for how it looks, and another is waited for.
                    raise InvalidCode(said or "That code was not taken. Copy all of it, and try again.")
                self.cancel()
                raise SignInFailed("The sign-in did not come back in time. Begin it again.")
            returned = attempt.process.returncode
            self.cancel()
            # Whether it went through is what the runtime now says of itself,
            # not how it ended: asked without the environment's credentials,
            # which would answer "signed in" for a token that has run out.
            if not self.has_own_sign_in():
                raise SignInFailed(
                    f"The sign-in did not go through: {said}"
                    if said
                    else f"The sign-in did not go through (the program ended with {returned}). "
                    "Begin it again."
                )
            self.prefer_sign_in()
            return self.status()

    def cancel(self) -> None:
        """Let go of a sign-in that was begun. Nothing was changed by beginning it."""
        with self._lock:
            attempt, self._attempt = self._attempt, None
        if attempt is not None:
            attempt.end()

    def sign_out(self) -> dict[str, Any]:
        """End the runtime's own sign-in, and go back to what the server was started with."""
        runtime = self._runtime()
        self.cancel()
        with self._steps:
            if runtime is None:
                self.prefer_environment()
                return self.status()
            try:
                subprocess.run(  # noqa: S603 - the agent runtime, by the path it was found at
                    [runtime, "auth", "logout"],
                    capture_output=True,
                    timeout=STATUS_SECONDS,
                    stdin=subprocess.DEVNULL,
                    env=self._own_environment(),
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise SignInFailed(f"The agent could not be signed out: {exc}.") from exc
            self.prefer_environment()
            return self.status()


# ------------------------------------------------------------- this machine's

# Whether the sign-in in use was made from texai's page: kept with what else
# belongs to the machine (see texai.workspaces.config_dir), so a server started
# again goes on using it in place of a credential in its environment.
_MADE_HERE = "account.json"
_shared: Account | None = None
_shared_lock = threading.Lock()


def _made_here_file() -> Any:
    from .workspaces import config_dir

    return config_dir() / _MADE_HERE


def made_here() -> bool:
    """Whether the runtime's sign-in was made from texai's page."""
    try:
        return bool(json.loads(_made_here_file().read_text(encoding="utf-8")).get("made_here"))
    except (OSError, ValueError, AttributeError):
        return False


def remember_made_here(value: bool) -> None:
    path = _made_here_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"made_here": bool(value)}) + "\n", encoding="utf-8")
    except OSError as exc:
        log.warning("Could not note where the agent's sign-in was made: %s", exc)


def the_account() -> Account:
    """The one sign-in of this server's Claude runtime, shared by every
    document it serves."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = Account(lambda: shutil.which("claude"))
            # A sign-in made from the page is used before whatever the server
            # was started with, as long as the runtime still holds it.
            if made_here() and _shared.environment():
                if _shared.has_own_sign_in():
                    _shared.prefer_sign_in()
                else:
                    remember_made_here(False)
        return _shared


def described(account: Account, status: dict[str, Any]) -> dict[str, Any]:
    """A status as the page is told of it: with whether the sign-in is the
    page's own to end. One made at a terminal is what that terminal goes by."""
    return {**status, "made_here": made_here() and status.get("by") == "sign-in"}
