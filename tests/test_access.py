"""Listening beyond loopback: the names answered to, and the access token."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from texai.access import Access, hostname_of
from texai.cli import _find_port, build_parser
from texai.config import AppConfig
from texai.server import create_app

TAILNET = "100.64.0.7"


@pytest.fixture()
def config(tmp_path: Path) -> AppConfig:
    root = tmp_path / "project"
    (root / "build").mkdir(parents=True)
    (root / "main.tex").write_text("\\documentclass{article}\n")
    (root / "build" / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    return AppConfig.create(root.resolve(), root / "build" / "main.pdf")


def client_for(config: AppConfig, access: Access, host: str) -> TestClient:
    return TestClient(create_app(config, access=access), base_url=f"http://{host}:{access.port}")


def test_loopback_asks_for_no_token():
    access = Access.create(port=8765)
    assert access.token is None and access.loopback
    assert access.url() == "http://127.0.0.1:8765/"
    assert access.host_allowed("localhost:8765") and not access.host_allowed("example.com")


def test_another_host_comes_with_a_token_in_its_link():
    access = Access.create(TAILNET, 8765)
    assert access.token and not access.loopback
    assert access.url() == f"http://{TAILNET}:8765/?token={access.token}"
    assert Access.create(TAILNET, 8765, token=False).token is None


@pytest.mark.parametrize(
    ("header", "name"),
    [("127.0.0.1:8765", "127.0.0.1"), ("[::1]:8765", "::1"), ("Box.Tail.ts.net", "box.tail.ts.net")],
)
def test_the_name_in_a_host_header(header, name):
    assert hostname_of(header) == name


def test_requests_without_the_token_are_refused(config: AppConfig):
    access = Access.create(TAILNET, 8765)
    client = client_for(config, access, TAILNET)

    assert client.get("/api/info").status_code == 401
    assert client.get("/api/info").json()["detail"]["error"] == "token_required"
    page = client.get("/")
    assert page.status_code == 401 and "link texai printed" in page.text
    assert client.get("/static/app.js").status_code == 401
    assert client.get("/api/info", params={"token": "wrong"}).status_code == 401


def test_the_printed_link_lets_the_browser_in_and_keeps_the_token_out_of_the_address(
    config: AppConfig,
):
    access = Access.create(TAILNET, 8765)
    client = client_for(config, access, TAILNET)

    first = client.get("/", params={"token": access.token}, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"] == "/"
    assert access.cookie in first.headers["set-cookie"]
    # The cookie is all the page's own requests carry from then on.
    assert client.get("/").status_code == 200
    assert client.get("/api/info").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_a_bearer_token_does_for_a_client_without_cookies(config: AppConfig):
    access = Access.create(TAILNET, 8765)
    client = client_for(config, access, TAILNET)
    headers = {"Authorization": f"Bearer {access.token}"}
    assert client.get("/api/info", headers=headers).status_code == 200


def test_only_the_names_given_are_answered_to(config: AppConfig):
    access = Access.create(TAILNET, 8765, allow=["box.tail.ts.net"], token=False)
    client = client_for(config, access, TAILNET)

    assert client.get("/api/info").status_code == 200
    assert client.get("/api/info", headers={"Host": "box.tail.ts.net:8765"}).status_code == 200
    refused = client.get("/api/info", headers={"Host": "evil.example.com"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["error"] == "forbidden_host"


def test_every_interface_answers_to_any_name_but_still_wants_the_token(config: AppConfig):
    access = Access.create("0.0.0.0", 8765)
    client = client_for(config, access, "192.168.1.20")
    assert client.get("/api/info").status_code == 401
    assert client.get("/api/info", params={"token": access.token}).status_code == 200


def test_the_default_is_still_loopback_only(config: AppConfig):
    args = build_parser().parse_args(["main.tex"])
    assert args.host == "127.0.0.1" and args.allow_host == [] and not args.no_token


def test_an_address_the_machine_does_not_have_is_said_plainly():
    with pytest.raises(SystemExit, match="not an address of this machine"):
        _find_port(8765, "203.0.113.9")


def test_the_icon_is_given_without_the_token(config: AppConfig):
    """What a phone asks for on its own, to keep texai on its home screen."""
    access = Access.create(TAILNET, 8765)
    client = client_for(config, access, TAILNET)

    assert client.get("/static/favicon.svg").status_code == 200
    assert client.get("/static/apple-touch-icon.png").status_code == 200
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200 and manifest.json()["name"] == "texai"
    # And nothing else is.
    assert client.get("/static/app.js").status_code == 401
    assert client.get("/api/info").status_code == 401

