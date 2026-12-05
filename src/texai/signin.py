"""Signing in to ``texai serve``: a page that asks for the access token, once.

``texai main.tex --host`` lets a browser in by the link it prints, which
carries the token. That is right for one sitting. A server that stays up is
come back to from a phone, from another browser, weeks later, by its address
alone, and the link is by then in a terminal on another machine. So a browser
that arrives without the token is shown a page with one field. It is marked as
a password, so a password manager fills it on the next device; and since the
token is the same at every start (see texai.workspaces), the cookie that
remembers it outlives the server restarting.

The printed link goes on working, and so does a bearer token for a script.
"""

from __future__ import annotations

import html
import threading
import time
from collections import deque
from urllib.parse import quote

__all__ = ["SIGNIN_PATH", "SIGNOUT_PATH", "Attempts", "safe_next", "signin_address", "signin_page"]

SIGNIN_PATH = "/signin"
SIGNOUT_PATH = "/signout"

# One token to guess, and whoever has it types or pastes it right: a handful
# of wrong ones in a few minutes is somebody guessing.
MAX_FAILURES = 8
FAILURE_WINDOW_SECONDS = 5 * 60
FAILURE_DELAY_SECONDS = 0.4


def safe_next(target: str | None) -> str:
    """Where to go once signed in: a path of this server, and nothing else.

    What comes in the address of the sign-in page is not to be trusted with
    sending someone elsewhere afterwards.
    """
    target = (target or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    if any(ord(char) < 32 for char in target) or target.startswith(SIGNIN_PATH):
        return "/"
    return target


def signin_address(path: str, query: str = "") -> str:
    """The sign-in page, remembering where it was asked for from."""
    wanted = safe_next(path + (f"?{query}" if query else ""))
    return SIGNIN_PATH if wanted == "/" else f"{SIGNIN_PATH}?next={quote(wanted, safe='/')}"


class Attempts:
    """Wrong tokens of late, from anyone: there is one token to guess."""

    def __init__(self) -> None:
        self._failures: deque[float] = deque()
        self._lock = threading.Lock()

    def _recent(self, now: float) -> int:
        while self._failures and self._failures[0] <= now - FAILURE_WINDOW_SECONDS:
            self._failures.popleft()
        return len(self._failures)

    def blocked(self) -> bool:
        with self._lock:
            return self._recent(time.monotonic()) >= MAX_FAILURES

    def failed(self) -> None:
        with self._lock:
            self._failures.append(time.monotonic())

    def succeeded(self) -> None:
        with self._lock:
            self._failures.clear()


def signin_page(*, next_path: str = "/", problem: str | None = None) -> str:
    """The sign-in page. Self-contained: it is served before anything else may be.

    There is one user, so the name is fixed and out of sight, but it is there:
    a password manager files a password under a name.
    """
    notice = (
        f'<p class="problem" role="alert" id="problem">{html.escape(problem)}</p>' if problem else ""
    )
    described = ' aria-describedby="problem" aria-invalid="true"' if problem else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="robots" content="noindex">
<meta name="theme-color" content="#2b2f36">
<link rel="icon" type="image/svg+xml" href="static/favicon.svg">
<link rel="apple-touch-icon" href="static/apple-touch-icon.png">
<link rel="manifest" href="manifest.webmanifest">
<title>Sign in — texai</title>
<style>
  :root {{
    --bg: #1f2226; --panel: #2b2f36; --rule: #3a4049; --fg: #e7eaee;
    --muted: #9aa4b2; --accent: #4c8dff; --err: #f85149;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{ height: 100%; margin: 0; }}
  body {{
    display: grid; place-items: center; padding: 1.5rem;
    background: var(--bg); color: var(--fg);
    font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  }}
  form {{
    width: min(22rem, 100%); display: grid; gap: 0.9rem;
    padding: 1.5rem; background: var(--panel);
    border: 1px solid var(--rule); border-radius: 10px;
  }}
  h1 {{
    display: flex; align-items: center; gap: 0.6rem;
    margin: 0; font-size: 1.2rem; font-weight: 600; letter-spacing: 0.02em;
  }}
  p {{ margin: 0; color: var(--muted); font-size: 0.9rem; }}
  code {{ color: var(--fg); }}
  label {{ display: grid; gap: 0.3rem; font-size: 0.85rem; color: var(--muted); }}
  input[type='password'] {{
    width: 100%; padding: 0.55rem 0.7rem; font: inherit; color: var(--fg);
    background: var(--bg); border: 1px solid var(--rule); border-radius: 6px;
  }}
  input[type='password']:focus-visible, button:focus-visible {{
    outline: 2px solid var(--accent); outline-offset: 1px;
  }}
  button {{
    padding: 0.55rem 0.8rem; font: inherit; font-weight: 600; cursor: pointer;
    color: #fff; background: var(--accent);
    border: 1px solid var(--accent); border-radius: 6px;
  }}
  .problem {{ color: var(--err); }}
  /* Out of sight, not absent: a password manager files the token under it. */
  .name {{
    position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
    overflow: hidden; clip-path: inset(50%); white-space: nowrap; border: 0;
  }}
</style>
</head>
<body>
<form method="post" action="{SIGNIN_PATH}">
  <h1><img src="static/favicon.svg" width="32" height="32" alt="">texai</h1>
  <p>This server asks for its access token: the one in the link
     <code>texai serve</code> printed when it started.</p>
  <input class="name" type="text" name="username" value="texai"
         autocomplete="username" tabindex="-1" aria-hidden="true">
  <label for="token">Access token
    <input id="token" type="password" name="token" autocomplete="current-password"
           required autofocus{described}>
  </label>
  {notice}
  <input type="hidden" name="next" value="{html.escape(next_path, quote=True)}">
  <button type="submit">Sign in</button>
</form>
</body>
</html>
"""
