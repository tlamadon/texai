"""The agent's sign-in to its provider: asked of the runtime, and made from the page.

The runtime here is a stand-in that behaves as `claude auth …` does at a
terminal: it says where its sign-in stands, prints a page to sign in at and
waits for the code, and keeps what it was given in a place of its own.
(The stand-in and the first tests came over from Litmark with the helper.)
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai import account as account_module
from texai.account import Account, InvalidCode, SignInFailed, credential_refused
from texai.config import AppConfig
from texai.server import create_app

PAGE = "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz"

STAND_IN = r'''#!{python}
import json, os, sys

home = os.environ["STAND_IN_HOME"]
kept = os.path.join(home, "sign-in.json")
args = sys.argv[1:]

def say(text):
    sys.stdout.write(text)
    sys.stdout.flush()

if args[:2] == ["auth", "status"]:
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        answer = {{"loggedIn": True, "authMethod": "oauth_token", "loginExpiresAt": None}}
    elif os.environ.get("ANTHROPIC_API_KEY"):
        answer = {{"loggedIn": True, "authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"}}
    elif os.path.exists(kept):
        answer = {{
            "loggedIn": True, "authMethod": "claude.ai", "email": "reader@example.org",
            "orgName": "Reader's Organization", "subscriptionType": "max",
            "loginExpiresAt": "2027-01-01T00:00:00.000Z",
        }}
    else:
        answer = {{"loggedIn": False, "authMethod": "none", "loginExpiresAt": None}}
    print(json.dumps(answer, indent=2))
elif args[:2] == ["auth", "login"]:
    seen = {{name: os.environ.get(name) for name in ("BROWSER", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")}}
    with open(os.path.join(home, "seen.json"), "w") as handle:
        json.dump(seen, handle)
    say("\x1b[1mOpening browser to sign in…\x1b[0m\nIf the browser didn't open, visit:\n{page}\nPaste code here if prompted > ")
    while True:
        line = sys.stdin.readline()
        if not line:
            sys.exit(1)
        code = line.strip()
        if "#" not in code:
            say("That doesn't look like the full code. Copy all of it, including the # in the middle.\nPaste code here if prompted > ")
            continue
        if code != "good#code":
            say("Couldn't log in: That code wasn't accepted.\n")
            sys.exit(1)
        with open(kept, "w") as handle:
            handle.write("{{}}")
        say("Login successful.\n")
        sys.exit(0)
elif args[:2] == ["auth", "logout"]:
    if os.path.exists(kept):
        os.remove(kept)
    print("Successfully logged out.")
else:
    sys.exit(2)
'''


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch) -> Path:
    """A stand-in `claude`, with nobody signed in and nothing in the environment."""
    home = tmp_path / "stand-in"
    home.mkdir()
    program = home / "claude"
    program.write_text(STAND_IN.format(python=sys.executable, page=PAGE), "utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("STAND_IN_HOME", str(home))
    for name in account_module.CREDENTIAL_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    # A code refused for its looks is answered at once: no need to wait long to be sure.
    monkeypatch.setattr(account_module, "QUIET_SECONDS", 0.3)
    return program


def account_of(runtime: Path) -> Account:
    return Account(lambda: str(runtime))


# ----------------------------------------------------------------- asking


def test_the_runtime_is_asked_where_its_sign_in_stands(runtime):
    account = account_of(runtime)
    status = account.status()
    assert status == {
        "known": True,
        "signed_in": False,
        "method": "none",
        "by": None,
        "email": None,
        "organization": None,
        "plan": None,
        "expires_at": None,
        "environment": [],
        "set_aside": [],
        "signing_in": None,
    }
    # Asked at once of what was last known, for what must not wait.
    assert account.glance()["signed_in"] is False


def test_a_credential_in_the_environment_is_named_and_never_shown(runtime, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-do-not-print")
    status = account_of(runtime).status()
    assert (status["signed_in"], status["by"], status["method"]) == (True, "environment", "oauth_token")
    assert status["environment"] == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert "do-not-print" not in json.dumps(status)


def test_a_runtime_that_cannot_say_is_not_taken_at_its_word(tmp_path, runtime):
    nothing = Account(lambda: None).status()
    assert (nothing["known"], nothing["signed_in"]) == (False, False)
    broken = tmp_path / "claude"
    broken.write_text("#!/bin/sh\necho 'not json'\n", "utf-8")
    broken.chmod(0o755)
    assert Account(lambda: str(broken)).status()["known"] is False
    assert Account(lambda: str(tmp_path / "absent")).status()["known"] is False
    with pytest.raises(SignInFailed, match="was not found"):
        Account(lambda: None).begin()
    with pytest.raises(SignInFailed, match="did not give a page"):
        Account(lambda: str(broken)).begin()


def test_what_is_known_is_asked_again_behind_a_glance(runtime):
    account = account_of(runtime)
    assert account.glance() is None  # Never asked: nothing to say yet, and nobody kept waiting.
    deadline = time.monotonic() + 10
    while account.glance() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert account.glance()["known"] is True


# ---------------------------------------------------------------- signing in


def test_signing_in_is_a_page_to_open_and_a_code_to_bring_back(runtime, monkeypatch):
    account = account_of(runtime)
    begun = account.begin()
    assert begun["url"] == PAGE and begun["expires_in_seconds"] > 60
    assert account.status(fresh=False)["signing_in"] == {"url": PAGE}

    # A code that is not all of it is said to be so, in the runtime's words, and another is waited for.
    with pytest.raises(InvalidCode, match="doesn't look like the full code"):
        account.finish("  half-of-it  ")
    assert account.status(fresh=False)["signing_in"] == {"url": PAGE}
    with pytest.raises(InvalidCode):
        account.finish("   ")

    status = account.finish(" good#code\n")
    assert status["signed_in"] is True and status["by"] == "sign-in"
    assert (status["email"], status["plan"]) == ("reader@example.org", "max")
    assert status["expires_at"] == "2027-01-01T00:00:00.000Z"
    assert status["signing_in"] is None
    # The page is opened by the reader, where they are: not by a browser where the server runs.
    seen = json.loads((runtime.parent / "seen.json").read_text())
    assert seen["BROWSER"] and Path(seen["BROWSER"]).name == "true"
    # Done: there is no sign-in left waiting for a code.
    with pytest.raises(SignInFailed, match="No sign-in is waiting"):
        account.finish("good#code")


def test_a_code_that_is_not_accepted_ends_the_sign_in_and_says_why(runtime):
    account = account_of(runtime)
    account.begin()
    with pytest.raises(SignInFailed, match="That code wasn't accepted") as refused:
        account.finish("wrong#code")
    # Nothing of the address, or of how the runtime colours its words, is in what is said.
    assert "https://" not in str(refused.value) and "\x1b" not in str(refused.value)
    assert account.status()["signed_in"] is False
    assert account.status(fresh=False)["signing_in"] is None


def test_a_sign_in_can_be_let_go_of_and_begun_again(runtime, monkeypatch):
    account = account_of(runtime)
    account.begin()
    first = account._attempt
    account.cancel()
    assert first.process.poll() is not None and account.status(fresh=False)["signing_in"] is None
    account.cancel()  # Nothing to let go of is nothing to do.

    # Begun twice, the first is let go of: one waits for a code at a time.
    account.begin()
    earlier = account._attempt
    account.begin()
    assert earlier.process.poll() is not None and account._attempt is not earlier
    # And one nobody came back to does not wait for ever.
    account._lapse(account._attempt)
    assert account.status(fresh=False)["signing_in"] is None
    with pytest.raises(SignInFailed, match="Begin it again"):
        account.finish("good#code")


def test_a_sign_in_made_here_is_used_before_the_environments(runtime, monkeypatch):
    """The token the server was started with is the one that ran out."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-ran-out")
    account = account_of(runtime)
    assert account.status()["by"] == "environment"

    account.begin()
    # The sign-in is made without anyone else's credential in the way.
    assert json.loads((runtime.parent / "seen.json").read_text())["CLAUDE_CODE_OAUTH_TOKEN"] is None
    status = account.finish("good#code")
    assert status["by"] == "sign-in" and status["email"] == "reader@example.org"
    # Set aside, not forgotten: named still, and not what the runtime is given.
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ
    assert status["environment"] == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert status["set_aside"] == ["CLAUDE_CODE_OAUTH_TOKEN"]

    # Signed out here, the agent is back to what the server was started with.
    back = account.sign_out()
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-ran-out"
    assert (back["by"], back["set_aside"]) == ("environment", [])
    assert not (runtime.parent / "sign-in.json").exists()

# ----------------------------------------------------------- the application


@pytest.fixture
def client(tmp_path: Path, runtime: Path, monkeypatch) -> TestClient:
    """texai on one document, its Claude runtime the stand-in."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.tex").write_text("\\documentclass{article}\n")
    (root / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setenv("TEXAI_CONFIG_DIR", str(tmp_path / "config"))
    one = account_of(runtime)
    monkeypatch.setattr("texai.server.the_account", lambda: one)
    app = create_app(AppConfig.create(root.resolve(), root / "main.pdf"))
    with TestClient(app, base_url="http://127.0.0.1") as made:
        yield made
    one.cancel()


def test_the_sign_in_is_made_from_the_page(client: TestClient):
    before = client.get("/api/agent/account").json()
    assert (before["signed_in"], before["made_here"]) == (False, False)

    begun = client.post("/api/agent/sign-in", json={}).json()
    assert begun["url"] == PAGE
    assert client.get("/api/agent/account").json()["signing_in"] == {"url": PAGE}

    # Not all of it: said so, and the same sign-in still waits.
    half = client.post("/api/agent/sign-in/code", json={"code": "half"})
    assert half.status_code == 422 and half.json()["detail"]["error"] == "code_not_taken"

    done = client.post("/api/agent/sign-in/code", json={"code": "good#code"})
    assert done.status_code == 200
    after = done.json()
    assert (after["signed_in"], after["by"], after["made_here"]) == (True, "sign-in", True)
    assert after["email"] == "reader@example.org"

    out = client.post("/api/agent/sign-out", json={}).json()
    assert (out["signed_in"], out["made_here"]) == (False, False)


def test_a_refused_code_ends_the_sign_in(client: TestClient):
    client.post("/api/agent/sign-in", json={})
    refused = client.post("/api/agent/sign-in/code", json={"code": "wrong#code"})
    assert refused.status_code == 409
    assert "wasn't accepted" in refused.json()["detail"]["message"]
    assert client.get("/api/agent/account").json()["signing_in"] is None


def test_a_sign_in_begun_can_be_let_go(client: TestClient):
    client.post("/api/agent/sign-in", json={})
    assert client.delete("/api/agent/sign-in").json() == {"ok": True}
    assert client.get("/api/agent/account").json()["signing_in"] is None
    late = client.post("/api/agent/sign-in/code", json={"code": "good#code"})
    assert late.status_code == 409


def test_a_sign_in_made_at_a_terminal_is_not_the_pages_to_end(client: TestClient, runtime: Path):
    (runtime.parent / "sign-in.json").write_text("{}")
    status = client.get("/api/agent/account").json()
    assert (status["signed_in"], status["by"], status["made_here"]) == (True, "sign-in", False)


@pytest.mark.parametrize(
    "said",
    [
        "API Error: 401 authentication_error",
        "OAuth token has expired. Please run /login",
        "Invalid API key · Please run /login",
    ],
)
def test_a_provider_not_taking_the_credential_is_told_apart(said):
    assert credential_refused(said)


@pytest.mark.parametrize("said", [None, "", "Interrupted.", "RuntimeError: the build failed"])
def test_other_failures_are_left_as_they_were_said(said):
    assert not credential_refused(said)
