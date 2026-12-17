"""`texai serve`: several documents behind one address, and the door to them."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai.access import PUBLIC_PATHS, Access
from texai.agent_tools import TOOLS_PATH
from texai.hub import Hub, Settings, create_hub
from texai.sessions import remember
from texai.workspaces import Registry

TAILNET = "100.64.0.7"
NAME = "box.tail.ts.net"
TOKEN = "a-token-kept-from-start-to-start"
PAGE = {"accept": "text/html,application/xhtml+xml"}


def paper(directory: Path, text: str = "x") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "main.tex").write_text(
        f"\\documentclass{{article}}\n\\begin{{document}}\n{text}\n\\end{{document}}\n"
    )
    (directory / "main.pdf").write_bytes(f"%PDF-1.4\n%{directory.name}\n%%EOF\n".encode())
    (directory / "main.synctex.gz").write_bytes(b"\x1f\x8b")
    return directory


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    base = (tmp_path / "papers").resolve()
    paper(base / "alpha", "first")
    paper(base / "beta", "second")
    return base


@pytest.fixture()
def registry(base: Path, tmp_path: Path) -> Registry:
    return Registry(base, tmp_path / "config" / "workspaces.json")


def hub_for(registry: Registry, access: Access | None = None, **settings) -> Hub:
    # No watcher: these projects have a PDF and nothing here should run latexmk.
    return Hub(registry, access, Settings(keep_fresh=False, **settings))


def client_for(hub: Hub, host: str = "127.0.0.1") -> TestClient:
    return TestClient(create_hub(hub), base_url=f"http://{host}")


# ---------------------------------------------------------------- the list


def test_the_page_of_workspaces_and_what_it_asks_for(registry: Registry, base: Path):
    with client_for(hub_for(registry)) as client:
        page = client.get("/")
        assert page.status_code == 200 and "Workspaces" in page.text
        # Everything it asks for is asked from where it is, so nothing is
        # written from the top of the site.
        assert 'src="static/home.js"' in page.text and '"/static' not in page.text
        assert client.get("/static/home.js").status_code == 200
        assert client.get("/static/home.css").status_code == 200

        listing = client.get("/api/workspaces").json()
        assert listing["base"] == str(base) and listing["baseName"] == "papers"
        assert listing["workspaces"] == [] and listing["signedIn"] is False


def test_making_renaming_putting_away_and_forgetting(registry: Registry, base: Path):
    with client_for(hub_for(registry)) as client:
        made = client.post("/api/workspaces", json={"path": "alpha"})
        assert made.status_code == 201
        workspace = made.json()["workspace"]
        assert workspace["id"] == "alpha" and workspace["path"] == "alpha"
        assert workspace["document"] == "main.tex"
        assert not workspace["open"] and not workspace["missing"]

        again = client.post("/api/workspaces", json={"path": "alpha"})
        assert again.status_code == 409
        assert again.json()["detail"]["error"] == "exists"
        assert again.json()["detail"]["workspace"] == "alpha"

        renamed = client.patch("/api/workspaces/alpha", json={"name": "Wages"}).json()
        assert renamed["workspace"]["name"] == "Wages" and renamed["workspace"]["id"] == "alpha"
        assert client.patch("/api/workspaces/alpha", json={}).status_code == 400
        assert client.patch("/api/workspaces/nope", json={"name": "x"}).status_code == 404

        away = client.patch("/api/workspaces/alpha", json={"putAway": True}).json()
        assert away["workspace"]["putAway"] is True

        assert client.delete("/api/workspaces/alpha").json() == {"id": "alpha", "forgotten": True}
        assert client.get("/api/workspaces").json()["workspaces"] == []
        assert (base / "alpha" / "main.tex").is_file()
        assert client.delete("/api/workspaces/alpha").status_code == 404


def test_what_cannot_be_made_a_workspace_is_refused_with_its_reason(registry: Registry, base: Path):
    (base / "empty").mkdir()
    with client_for(hub_for(registry)) as client:
        outside = client.post("/api/workspaces", json={"path": "../.."})
        assert outside.status_code == 403 and outside.json()["detail"]["error"] == "outside"
        nothing = client.post("/api/workspaces", json={"path": "empty"})
        assert nothing.status_code == 422 and nothing.json()["detail"]["error"] == "no_document"
        assert client.get("/api/browse", params={"path": ".."}).status_code == 403
        assert [d["name"] for d in client.get("/api/browse").json()["dirs"]] == [
            "alpha", "beta", "empty"
        ]


# ---------------------------------------------------------------- a workspace


def test_a_workspace_is_the_documents_own_page_under_its_address(registry: Registry, base: Path):
    registry.create("alpha")
    hub = hub_for(registry)
    with client_for(hub) as client:
        # The address without its last slash is sent on, by path alone.
        bare = client.get("/w/alpha", follow_redirects=False)
        assert bare.status_code == 307 and bare.headers["location"] == "/w/alpha/"

        page = client.get("/w/alpha/")
        assert page.status_code == 200 and 'id="viewer"' in page.text
        # The page that is served at / for one document, asking for
        # everything from where it now is.
        assert 'src="static/app.js"' in page.text
        assert 'href="/static' not in page.text and 'src="/static' not in page.text
        assert client.get("/w/alpha/static/app.js").status_code == 200

        info = client.get("/w/alpha/api/info").json()
        assert info["root"] == str(base / "alpha")
        assert info["workspace"] == {"id": "alpha", "name": "alpha", "home": "../../"}
        assert client.get("/w/alpha/api/pdf").content.startswith(b"%PDF-1.4\n%alpha")
        assert client.get("/w/alpha/api/source", params={"file": "main.tex"}).status_code == 200

        assert client.get("/api/workspaces").json()["workspaces"][0]["open"] is True


def test_no_page_script_asks_for_anything_from_the_top_of_the_site():
    """One address written from the root is a workspace that half works."""
    static = Path(__file__).parent.parent / "src" / "texai" / "static"
    offenders = []
    for path in [*static.glob("*.js"), *static.glob("*.html")]:
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for quote in "'\"`":
                if f"{quote}/api/" in line or f"{quote}/static/" in line:
                    offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == []


def test_each_workspace_is_its_own_document_and_its_own_conversation(registry: Registry, base: Path):
    registry.create("alpha")
    registry.create("beta")
    hub = hub_for(registry)
    with client_for(hub) as client:
        alpha = client.get("/w/alpha/api/info").json()
        beta = client.get("/w/beta/api/info").json()
        assert alpha["root"] == str(base / "alpha") and beta["root"] == str(base / "beta")
        assert client.get("/w/alpha/api/pdf").content != client.get("/w/beta/api/pdf").content
        assert "first" in client.get("/w/alpha/api/source", params={"file": "main.tex"}).json()["text"]
        assert "second" in client.get("/w/beta/api/source", params={"file": "main.tex"}).json()["text"]

        one, other = hub._sessions["alpha"].app, hub._sessions["beta"].app
        assert one is not other
        assert one.state.agent is not other.state.agent
        assert one.state.bus is not other.state.bus
        assert one.state.agent.config.root == base / "alpha"
        assert other.state.agent.config.root == base / "beta"


def test_a_workspace_is_started_when_first_asked_for_and_then_kept(registry: Registry):
    registry.create("alpha")
    registry.create("beta")
    built: list[str] = []
    hub = hub_for(registry)
    real = hub._opener

    def counting(workspace):
        built.append(workspace.id)
        return real(workspace)

    hub._opener = counting
    with client_for(hub) as client:
        assert client.get("/api/workspaces").status_code == 200
        assert built == []  # listing them starts none
        client.get("/w/alpha/api/info")
        client.get("/w/alpha/api/status")
        client.get("/w/alpha/")
        assert built == ["alpha"]
        client.get("/w/beta/api/info")
        assert built == ["alpha", "beta"]


def test_a_workspace_carries_on_the_conversation_it_had_last(registry: Registry, base: Path):
    registry.create("alpha")
    registry.create("beta")
    remember(base / "alpha", "claude", "older")
    remember(base / "alpha", "claude", "newest")
    hub = hub_for(registry)
    with client_for(hub) as client:
        assert client.get("/w/alpha/api/info").json()["agent"]["sessionId"] == "newest"
        # One with no conversation yet starts a new one.
        assert client.get("/w/beta/api/info").json()["agent"]["sessionId"] is None


def test_opening_a_workspace_brings_it_to_the_head_of_the_list(registry: Registry, monkeypatch):
    clock = iter(range(100, 400))
    monkeypatch.setattr("texai.workspaces.time.time", lambda: float(next(clock)))
    registry.create("alpha")
    registry.create("beta")
    registry.put_away("alpha", True)
    with client_for(hub_for(registry)) as client:
        order = lambda: [w["id"] for w in client.get("/api/workspaces").json()["workspaces"]]  # noqa: E731
        assert order() == ["beta", "alpha"]
        client.get("/w/alpha/api/info")  # the page asking in the background is not a visit
        assert order() == ["beta", "alpha"]
        client.get("/w/alpha/")
        assert order() == ["alpha", "beta"]
        # And going to one that was put away brings it back.
        assert client.get("/api/workspaces").json()["workspaces"][0]["putAway"] is False


def test_putting_away_and_forgetting_stop_a_workspace(registry: Registry):
    registry.create("alpha")
    registry.create("beta")
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.get("/w/alpha/api/info")
        client.get("/w/beta/api/info")
        alpha_task = hub._sessions["alpha"]._task
        assert set(hub._sessions) == {"alpha", "beta"}

        client.patch("/api/workspaces/alpha", json={"putAway": True})
        assert set(hub._sessions) == {"beta"} and alpha_task.done()
        client.delete("/api/workspaces/beta")
        assert hub._sessions == {}
        # A forgotten workspace has no address any more.
        assert client.get("/w/beta/api/info").status_code == 404


def test_a_workspace_at_work_is_not_put_away_or_forgotten_under_the_agent(registry: Registry):
    registry.create("alpha")
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.get("/w/alpha/api/info")
        hub._sessions["alpha"].app.state.turns._task = _Running()
        assert client.get("/api/workspaces").json()["workspaces"][0]["busy"] is True
        assert hub.pending() == ["alpha"]
        for refused in (
            client.patch("/api/workspaces/alpha", json={"putAway": True}),
            client.delete("/api/workspaces/alpha"),
        ):
            assert refused.status_code == 409 and refused.json()["detail"]["error"] == "busy"
        hub._sessions["alpha"].app.state.turns._task = None


class _Running:
    """A turn in flight, as the controller sees one."""

    def done(self) -> bool:
        return False

    def cancel(self) -> None:
        pass


def test_the_server_stopping_stops_every_workspace(registry: Registry):
    registry.create("alpha")
    registry.create("beta")
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.get("/w/alpha/api/info")
        client.get("/w/beta/api/info")
        tasks = [session._task for session in hub._sessions.values()]
        assert len(tasks) == 2 and not any(task.done() for task in tasks)
    assert hub._sessions == {} and all(task.done() for task in tasks)


def test_a_workspace_that_cannot_be_opened_says_why(registry: Registry, base: Path):
    registry.create("alpha")
    (base / "alpha" / "main.tex").unlink()
    with client_for(hub_for(registry)) as client:
        assert client.get("/api/workspaces").json()["workspaces"][0]["missing"] is True
        page = client.get("/w/alpha/")
        assert page.status_code == 409 and "cannot be opened" in page.text
        assert 'href="/"' in page.text
        api = client.get("/w/alpha/api/info")
        assert api.status_code == 409 and api.json()["detail"]["error"] == "document_gone"

        unknown = client.get("/w/nope/")
        assert unknown.status_code == 404 and "All workspaces" in unknown.text
        assert client.get("/w/nope/api/info").json()["detail"]["error"] == "unknown_workspace"

        # Put back, it opens: nothing was remembered against it.
        paper(base / "alpha")
        assert client.get("/w/alpha/api/info").status_code == 200


def test_an_entry_can_say_how_its_document_is_built(registry: Registry, base: Path):
    registry.create("alpha")
    data = json.loads(registry.path.read_text())
    data["workspaces"][0].update({"build_cmd": "make pdf", "model": "opus", "effort": "low"})
    registry.path.write_text(json.dumps(data))
    with client_for(hub_for(registry, model="sonnet")) as client:
        info = client.get("/w/alpha/api/info").json()
        assert info["buildCommand"] == "make pdf"
        assert info["agent"]["model"] == "opus" and info["agent"]["effort"] == "low"


def test_codex_reaches_a_workspaces_tools_under_its_address(registry: Registry):
    pytest.importorskip("mcp")
    registry.create("alpha")
    hub = hub_for(registry, agent="codex")
    with client_for(hub) as client:
        assert client.get("/w/alpha/api/info").json()["agent"]["kind"] == "codex"
        # Where the agent was told to find them.
        told = hub._sessions["alpha"].app.state.agent.tools_url
        assert told.endswith(f"/w/alpha{TOOLS_PATH}")
        response = client.post(
            f"/w/alpha{TOOLS_PATH}",
            headers={"accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )
        assert response.status_code == 200 and "texai" in response.text


# ---------------------------------------------------------------- the door


def test_on_this_machine_alone_nobody_is_asked_who_they_are(registry: Registry):
    registry.create("alpha")
    with client_for(hub_for(registry, Access.create(port=8765))) as client:
        assert client.get("/", headers=PAGE).status_code == 200
        assert client.get("/w/alpha/api/info").status_code == 200
        # Still only under its own names, which is what blunts DNS rebinding.
        other = client.get("/api/workspaces", headers={"host": "evil.example"})
        assert other.status_code == 403
        assert other.json()["detail"]["error"] == "forbidden_host"
        assert "--allow-host" in other.json()["detail"]["message"]


def test_a_name_it_was_given_is_answered_to_and_asks_for_the_token(registry: Registry):
    registry.create("alpha")
    # As behind `tailscale serve`: on loopback, reached under the machine's name.
    access = Access.create(port=8765, allow=[NAME], token=TOKEN)
    assert access.token == TOKEN and access.loopback
    with client_for(hub_for(registry, access), NAME) as client:
        for path in ("/api/workspaces", "/w/alpha/api/info", "/w/alpha/static/app.js"):
            refused = client.get(path)
            assert refused.status_code == 401, path
            assert refused.json()["detail"]["error"] == "token_required"
        assert client.post("/api/workspaces", json={"path": "beta"}).status_code == 401
        # Nothing was opened for someone who was not let in.
        assert client.get("/api/workspaces", headers={"authorization": f"Bearer {TOKEN}"}).json()[
            "workspaces"
        ][0]["open"] is False


def test_a_browser_without_the_token_is_shown_where_to_give_it(registry: Registry):
    registry.create("alpha")
    access = Access.create(TAILNET, 8765, token=TOKEN)
    with client_for(hub_for(registry, access), TAILNET) as client:
        home = client.get("/", headers=PAGE, follow_redirects=False)
        assert home.status_code == 303 and home.headers["location"] == "/signin"
        deep = client.get("/w/alpha/", headers=PAGE, follow_redirects=False)
        assert deep.status_code == 303 and deep.headers["location"] == "/signin?next=/w/alpha/"

        form = client.get("/signin", params={"next": "/w/alpha/"})
        assert form.status_code == 200
        assert 'type="password"' in form.text and 'autocomplete="current-password"' in form.text
        assert 'name="next" value="/w/alpha/"' in form.text
        # Nothing behind the door is needed to draw it: only the icon, which is public.
        asked = set(re.findall(r'(?:href|src)="([^"]+)"', form.text))
        assert asked == {"static/favicon.svg", "static/apple-touch-icon.png", "manifest.webmanifest"}
        assert all(client.get(f"/{path}").status_code == 200 for path in asked)

        wrong = client.post("/signin", data={"token": "guess", "next": "/w/alpha/"})
        assert wrong.status_code == 401 and "not the token" in wrong.text
        assert access.cookie not in wrong.headers.get("set-cookie", "")

        right = client.post(
            "/signin", data={"token": TOKEN, "next": "/w/alpha/"}, follow_redirects=False
        )
        assert right.status_code == 303 and right.headers["location"] == "/w/alpha/"
        cookie = right.headers["set-cookie"]
        assert access.cookie in cookie and "HttpOnly" in cookie and "Max-Age=31536000" in cookie
        # Signed in: the list, and every workspace, with nothing more to give.
        assert client.get("/", headers=PAGE).status_code == 200
        assert client.get("/api/workspaces").json()["signedIn"] is True
        assert client.get("/w/alpha/api/info").status_code == 200
        # And the sign-in page has nothing more to ask.
        again = client.get("/signin", follow_redirects=False)
        assert again.status_code == 303 and again.headers["location"] == "/"

        out = client.post("/signout", follow_redirects=False)
        assert out.status_code == 303 and out.headers["location"] == "/signin"
        client.cookies.clear()
        assert client.get("/api/workspaces").status_code == 401


def test_the_printed_link_still_lets_a_browser_in(registry: Registry):
    registry.create("alpha")
    access = Access.create(TAILNET, 8765, token=TOKEN)
    assert access.url() == f"http://{TAILNET}:8765/?token={TOKEN}"
    with client_for(hub_for(registry, access), f"{TAILNET}:8765") as client:
        first = client.get("/w/alpha/", params={"token": TOKEN}, follow_redirects=False)
        assert first.status_code == 303 and first.headers["location"] == "/w/alpha/"
        assert access.cookie in first.headers["set-cookie"]
        assert client.get("/w/alpha/api/info").status_code == 200


def test_a_wrong_token_in_the_address_is_not_carried_past_the_sign_in(registry: Registry):
    access = Access.create(TAILNET, 8765, token=TOKEN)
    with client_for(hub_for(registry, access), TAILNET) as client:
        stale = client.get(
            "/w/alpha/", params={"token": "an-old-one", "page": "3"}, headers=PAGE,
            follow_redirects=False,
        )
        assert stale.status_code == 303
        assert stale.headers["location"] == "/signin?next=/w/alpha/%3Fpage%3D3"


def test_signing_in_does_not_send_anyone_elsewhere(registry: Registry):
    access = Access.create(TAILNET, 8765, token=TOKEN)
    with client_for(hub_for(registry, access), TAILNET) as client:
        for target in ("https://evil.example/", "//evil.example/", "/\\evil", "/signin?next=/signin"):
            answer = client.post(
                "/signin", data={"token": TOKEN, "next": target}, follow_redirects=False
            )
            assert answer.status_code == 303 and answer.headers["location"] == "/", target
            client.cookies.clear()


def test_guessing_the_token_is_cut_short(registry: Registry, monkeypatch):
    monkeypatch.setattr("texai.hub.FAILURE_DELAY_SECONDS", 0)
    access = Access.create(TAILNET, 8765, token=TOKEN)
    with client_for(hub_for(registry, access), TAILNET) as client:
        for _ in range(8):
            assert client.post("/signin", data={"token": "guess"}).status_code == 401
        blocked = client.post("/signin", data={"token": TOKEN}, follow_redirects=False)
        assert blocked.status_code == 429 and "Too many" in blocked.text


def test_behind_https_the_cookie_is_for_https_only(registry: Registry):
    access = Access.create(port=8765, allow=[NAME], token=TOKEN)
    with client_for(hub_for(registry, access), NAME) as client:
        plain = client.post("/signin", data={"token": TOKEN}, follow_redirects=False)
        assert "Secure" not in plain.headers["set-cookie"]
        client.cookies.clear()
        proxied = client.post(
            "/signin",
            data={"token": TOKEN},
            headers={"x-forwarded-proto": "https"},
            follow_redirects=False,
        )
        assert "Secure" in proxied.headers["set-cookie"]


def test_with_no_token_asked_for_the_sign_in_page_steps_aside(registry: Registry):
    with client_for(hub_for(registry)) as client:
        answer = client.get("/signin", params={"next": "/w/alpha/"}, follow_redirects=False)
        assert answer.status_code == 303 and answer.headers["location"] == "/w/alpha/"


# ---------------------------------------------------------------- the icon


def test_every_page_carries_the_icon_and_what_a_phone_needs(registry: Registry):
    registry.create("alpha")
    with client_for(hub_for(registry)) as client:
        for page in (client.get("/").text, client.get("/w/alpha/").text):
            assert '<link rel="icon" type="image/svg+xml" href="static/favicon.svg">' in page
            assert '<link rel="apple-touch-icon" href="static/apple-touch-icon.png">' in page
            assert '<link rel="manifest" href="manifest.webmanifest">' in page

        icon = client.get("/static/favicon.svg")
        assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
        assert client.get("/static/apple-touch-icon.png").content.startswith(b"\x89PNG")

        manifest = client.get("/manifest.webmanifest")
        assert manifest.headers["content-type"].startswith("application/manifest+json")
        told = manifest.json()
        # The whole server is the application, wherever it is served from.
        assert (told["name"], told["start_url"], told["scope"]) == ("texai", "./", "./")
        for listed in told["icons"]:
            assert client.get(f"/{listed['src']}").status_code == 200, listed["src"]
        # A workspace alone has the same to say of itself.
        assert client.get("/w/alpha/manifest.webmanifest").json() == told


def test_the_icon_is_given_without_the_token_and_nothing_else_is(registry: Registry):
    """A phone asks for the icon and the manifest on its own, without the cookie."""
    registry.create("alpha")
    access = Access.create(TAILNET, 8765, token=TOKEN)
    hub = hub_for(registry, access)
    with client_for(hub, TAILNET) as client:
        for path in sorted(PUBLIC_PATHS):
            assert client.get(path).status_code == 200, path
            # To be read, not written to.
            assert client.post(path).status_code == 401, path
        assert client.get("/static/home.js").status_code == 401
        assert client.get("/static/styles.css").status_code == 401
        # A workspace's own copy stays behind the door: asking for anything of
        # a workspace starts it, and a stranger starts nothing.
        assert client.get("/w/alpha/static/favicon.svg").status_code == 401
        assert client.get("/w/alpha/manifest.webmanifest").status_code == 401
        assert hub._sessions == {}



# ------------------------------------------------------------ the examples


@pytest.mark.parametrize(("name", "tex"), [("paper", "main.tex"), ("slides", "talk.tex")])
def test_an_example_is_copied_once_and_is_a_workspace_like_any_other(
    registry: Registry, base: Path, name: str, tex: str
):
    client = client_for(hub_for(registry))
    made = client.post("/api/workspaces/example", json={"name": name})
    assert made.status_code == 200
    workspace = made.json()["workspace"]
    assert workspace["name"] == f"Example {name}"
    # Under the server's own directory, in a folder of its own, without what a build leaves.
    copy = base / "texai-examples" / name
    assert (copy / tex).is_file() and not list(copy.glob("*.aux"))

    # Asked for again, it is the same workspace, and what was done to it stays.
    (copy / tex).write_text((copy / tex).read_text() + "% mine\n")
    again = client.post("/api/workspaces/example", json={"name": name}).json()["workspace"]
    assert again["id"] == workspace["id"]
    assert (copy / tex).read_text().endswith("% mine\n")
    assert [w["id"] for w in client.get("/api/workspaces").json()["workspaces"]].count(workspace["id"]) == 1


def test_only_the_examples_there_are_can_be_asked_for(registry: Registry):
    client = client_for(hub_for(registry))
    assert client.post("/api/workspaces/example", json={"name": "thesis"}).status_code == 422


def test_a_path_given_whole_is_taken_when_it_is_under_the_servers_directory(
    registry: Registry, base: Path, tmp_path: Path
):
    """What the Mac application's open dialog hands back: a whole path."""
    client = client_for(hub_for(registry))
    inside = paper(base / "thesis")
    made = client.post("/api/workspaces", json={"path": str(inside), "document": None})
    assert made.status_code == 201
    outside = paper(tmp_path / "elsewhere")
    refused = client.post("/api/workspaces", json={"path": str(outside), "document": None})
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "outside"


# ------------------------------------------------------- a link to a document


def test_a_link_to_a_document_asks_and_makes_nothing(registry: Registry, base: Path):
    """What an agent hands over: followed, it is the page with a question on it."""
    with client_for(hub_for(registry)) as client:
        page = client.get("/open", params={"path": "alpha", "name": "First paper"})
        assert page.status_code == 200 and 'id="link"' in page.text
        # Asked from where it is, as the list is: /open is beside it.
        assert 'src="static/home.js"' in page.text

        asked = client.get("/api/open", params={"path": "alpha", "name": "First  paper"}).json()
        assert asked["path"] == "alpha" and asked["document"] == "main.tex"
        assert asked["name"] == "First paper" and asked["existing"] is None
        # Neither following it nor asking about it made anything.
        assert client.get("/api/workspaces").json()["workspaces"] == []

        # A whole path is the same document, and one outside is refused as ever.
        whole = client.get("/api/open", params={"path": str(base / "alpha" / "main.tex")}).json()
        assert whole["path"] == "alpha" and whole["name"] == "alpha"
        outside = client.get("/api/open", params={"path": str(base.parent)})
        assert outside.status_code == 403 and outside.json()["detail"]["error"] == "outside"
        assert client.get("/api/open").status_code == 422


def test_a_link_to_what_is_a_workspace_already_says_so_and_what_would_change(
    registry: Registry, base: Path
):
    (base / "alpha" / "talk.tex").write_text("\\documentclass{beamer}\n\\begin{document}\\end{document}\n")
    with client_for(hub_for(registry)) as client:
        client.post("/api/workspaces", json={"path": "alpha"})

        same = client.get("/api/open", params={"path": "alpha"}).json()
        assert same["existing"]["id"] == "alpha"
        assert same["differs"] == {"document": False, "name": False}

        named = client.get("/api/open", params={"path": "alpha", "name": "Alpha, again"}).json()
        assert named["differs"] == {"document": False, "name": True}

        other = client.get("/api/open", params={"path": "alpha", "document": "talk.tex"}).json()
        assert other["existing"]["document"] == "main.tex"
        assert other["document"] == "talk.tex"
        assert other["differs"] == {"document": True, "name": False}


def test_replacing_a_workspace_keeps_its_address_and_stops_the_old_one(
    registry: Registry, base: Path
):
    (base / "alpha" / "talk.tex").write_text("\\documentclass{beamer}\n\\begin{document}\\end{document}\n")
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.post("/api/workspaces", json={"path": "alpha"})
        assert client.get("/w/alpha/").status_code == 200 and "alpha" in hub._sessions
        ask = {"path": "alpha", "document": "talk.tex", "name": "The talk"}

        # Not without being told to.
        refused = client.post("/api/workspaces", json=ask)
        assert refused.status_code == 409 and refused.json()["detail"]["workspace"] == "alpha"

        made = client.post("/api/workspaces", json={**ask, "replace": True})
        assert made.status_code == 201
        workspace = made.json()["workspace"]
        assert workspace["id"] == "alpha" and workspace["name"] == "The talk"
        assert workspace["document"] == "talk.tex" and workspace["open"] is False
        assert "alpha" not in hub._sessions
        assert [w["id"] for w in client.get("/api/workspaces").json()["workspaces"]] == ["alpha"]
        assert (base / "alpha" / "main.tex").is_file()

        # With nothing there to replace, it is made like any other.
        fresh = client.post("/api/workspaces", json={"path": "beta", "replace": True})
        assert fresh.status_code == 201 and fresh.json()["workspace"]["id"] == "beta"


def test_a_workspace_at_work_is_not_replaced_under_the_agent(registry: Registry):
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.post("/api/workspaces", json={"path": "alpha"})
        client.get("/w/alpha/")
        hub._sessions["alpha"].app.state.turns._task = _Running()
        refused = client.post("/api/workspaces", json={"path": "alpha", "name": "x", "replace": True})
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == "busy"
        assert "alpha" in hub._sessions
        hub._sessions["alpha"].app.state.turns._task = None


def test_a_link_to_several_documents_asks_which(registry: Registry, base: Path):
    crowded = base / "crowded"
    crowded.mkdir()
    for name in ("draft.tex", "reply.tex"):
        (crowded / name).write_text("\\documentclass{article}\n\\begin{document}x\\end{document}\n")
    with client_for(hub_for(registry)) as client:
        asked = client.get("/api/open", params={"path": "crowded"})
        detail = asked.json()["detail"]
        assert asked.status_code == 409 and detail["error"] == "several_documents"
        assert detail["documents"] == ["draft.tex", "reply.tex"] and "workspace" not in detail

        client.post("/api/workspaces", json={"path": "crowded", "document": "draft.tex"})
        again = client.get("/api/open", params={"path": "crowded"}).json()["detail"]
        assert again["workspace"] == "crowded"


def test_an_agent_is_told_how_a_link_is_written(registry: Registry, base: Path):
    with client_for(hub_for(registry)) as client:
        told = client.get("/agent-skill")
        assert told.status_code == 200 and told.headers["content-type"].startswith("text/markdown")
        assert told.text.startswith("---\nname: texai-open\n")
        assert "http://127.0.0.1/open?path=<path>" in told.text and str(base) in told.text


def test_the_skill_is_given_without_the_token_but_not_where_the_papers_are(
    registry: Registry, base: Path
):
    access = Access.create(port=8765, allow=[NAME], token=TOKEN)
    with client_for(hub_for(registry, access), NAME) as client:
        stranger = client.get("/agent-skill", headers={"x-forwarded-proto": "https"})
        assert stranger.status_code == 200
        # Written for the address it was asked at, so the links in it work from there.
        assert f"https://{NAME}/open?path=" in stranger.text
        assert str(base) not in stranger.text and TOKEN not in stranger.text
        # The link itself is behind the door, and comes back to itself once through.
        sent = client.get("/open?path=alpha&name=A%20paper", headers=PAGE, follow_redirects=False)
        assert sent.status_code == 303
        assert sent.headers["location"] == "/signin?next=/open%3Fpath%3Dalpha%26name%3DA%2Bpaper"
        assert client.get("/api/open", params={"path": "alpha"}).status_code == 401

        known = client.get("/agent-skill", headers={"authorization": f"Bearer {TOKEN}"})
        assert str(base) in known.text and TOKEN not in known.text


# ------------------------------------------- another document of the project


def test_a_workspace_can_be_made_the_workspace_of_another_of_its_documents(
    registry: Registry, base: Path
):
    document = "\\documentclass{beamer}\n\\begin{document}\\end{document}\n"
    (base / "alpha" / "talk.tex").write_text(document)
    (base / "alpha" / "slides").mkdir()
    (base / "alpha" / "slides" / "seminar.tex").write_text(document)
    (base / "alpha" / "slides" / "part.tex").write_text("\\section{Not a document}\n")
    (base / "alpha" / ".hidden").mkdir()
    (base / "alpha" / ".hidden" / "old.tex").write_text(document)
    hub = hub_for(registry)
    with client_for(hub) as client:
        client.post("/api/workspaces", json={"path": "alpha"})
        assert client.get("/w/alpha/api/info").json()["rootTex"] == "main.tex"

        listed = client.get("/api/workspaces/alpha/documents").json()
        assert listed == {
            "current": "main.tex",
            "documents": ["main.tex", "talk.tex", "slides/seminar.tex"],
        }

        changed = client.patch("/api/workspaces/alpha", json={"document": "talk.tex"})
        assert changed.status_code == 200 and changed.json()["workspace"]["document"] == "talk.tex"
        # Stopped, and started on the other document when next asked for.
        assert "alpha" not in hub._sessions
        info = client.get("/w/alpha/api/info").json()
        assert info["rootTex"] == "talk.tex" and info["root"] == str(base / "alpha")

        # One further down is still of this project: the same root, and so
        # the same conversation and the same address.
        client.patch("/api/workspaces/alpha", json={"document": "slides/seminar.tex"})
        info = client.get("/w/alpha/api/info").json()
        assert info["rootTex"] == "slides/seminar.tex" and info["root"] == str(base / "alpha")
        assert registry.get("alpha").root == base / "alpha"

        for document_, status in [("../beta/main.tex", 400), ("nothing.tex", 404), ("main.pdf", 400)]:
            refused = client.patch("/api/workspaces/alpha", json={"document": document_})
            assert refused.status_code == status, document_
        assert registry.get("alpha").document == base / "alpha" / "slides" / "seminar.tex"


def test_a_workspaces_context_folders_are_held_to_the_servers_directory(
    registry: Registry, base: Path, tmp_path: Path
):
    (base / "library").mkdir()
    (tmp_path / "elsewhere").mkdir()
    with client_for(hub_for(registry)) as client:
        client.post("/api/workspaces", json={"path": "alpha"})
        assert client.get("/w/alpha/api/context").json() == {"folders": [], "limit": str(base)}
        added = client.post("/w/alpha/api/context", json={"path": "library"})
        assert [f["name"] for f in added.json()["folders"]] == ["library"]
        refused = client.post("/w/alpha/api/context", json={"path": str(tmp_path / "elsewhere")})
        assert refused.status_code == 403
        # Each workspace has its own.
        client.post("/api/workspaces", json={"path": "beta"})
        assert client.get("/w/beta/api/context").json()["folders"] == []
