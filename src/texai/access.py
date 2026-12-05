"""Who may reach the server: which address it listens on, under which names
it answers, and whether a request has to carry the access token.

By default texai listens on loopback and answers only to loopback names,
which is all a paper on your own machine needs and what blunts DNS rebinding.
``--host`` binds it to another address of the machine instead (a Tailscale
address, say, to read from a phone). Whoever can reach that address can ask
the agent to edit the project, so a host that is not loopback comes with a
token: the link printed at startup carries it, the first page load keeps it in
a cookie, and every other request is refused. ``--no-token`` is for a network
that is trusted as it is.
"""

from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from typing import Iterable, Mapping

__all__ = ["LOOPBACK", "LOOPBACK_NAMES", "MANIFEST_PATH", "PUBLIC_PATHS", "Access", "hostname_of"]

LOOPBACK = "127.0.0.1"
LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})
# What is given without the token: the icon and what a phone needs to keep
# texai on its home screen. A phone asks for these on its own, without the
# cookie of whoever is signed in, and they say nothing a stranger does not
# already know from the package being public.
MANIFEST_PATH = "/manifest.webmanifest"
PUBLIC_PATHS = frozenset(
    {
        MANIFEST_PATH,
        "/static/favicon.svg",
        "/static/apple-touch-icon.png",
        "/static/icon-192.png",
        "/static/icon-512.png",
    }
)
# Addresses that mean "every interface": no one name to answer to.
_ANY = frozenset({"0.0.0.0", "::"})


def _bare(name: str) -> str:
    return name.strip().strip("[]").lower()


def hostname_of(header: str) -> str:
    """The name in a Host header, without its port or an IPv6 literal's brackets."""
    header = header.strip()
    if header.startswith("["):
        return header[1:].split("]", 1)[0].lower()
    return header.rsplit(":", 1)[0].lower() if ":" in header else header.lower()


def _is_loopback(host: str) -> bool:
    if _bare(host) == "localhost":
        return True
    try:
        return ipaddress.ip_address(_bare(host)).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Access:
    """The address listened on, the names answered to, and the token if any."""

    host: str = LOOPBACK
    port: int = 0
    names: frozenset[str] = LOOPBACK_NAMES
    any_host: bool = False  # listening on every interface: any name may be right
    token: str | None = None
    loopback: bool = field(default=True)

    @classmethod
    def create(
        cls,
        host: str = LOOPBACK,
        port: int = 0,
        allow: Iterable[str] = (),
        token: bool | str = True,
    ) -> "Access":
        """Access for a server on ``host``. A host that is not loopback gets a
        token unless ``token`` is false; ``allow`` names it also answers to,
        such as the machine's name on the network.

        A ``token`` given as a string is the token, and is asked for wherever
        the server listens: ``texai serve`` keeps one from start to start, and
        is often on loopback behind something that carries it further."""
        loopback = _is_loopback(host)
        if isinstance(token, str):
            secret: str | None = token
        else:
            secret = secrets.token_urlsafe(18) if token and not loopback else None
        names = LOOPBACK_NAMES | {_bare(host)} | {_bare(name) for name in allow if name.strip()}
        return cls(
            host=host,
            port=port,
            names=frozenset(names),
            any_host=_bare(host) in _ANY,
            token=secret,
            loopback=loopback,
        )

    @property
    def cookie(self) -> str:
        """The cookie the token is kept in. Cookies are not kept apart by port,
        so two texais on one machine each need a name of their own."""
        return f"texai_token_{self.port}"

    def _authority(self) -> str:
        host = "localhost" if self.any_host else self.host
        return f"[{host}]:{self.port}" if ":" in host else f"{host}:{self.port}"

    def url(self, path: str = "/", with_token: bool = True) -> str:
        """Where the server is reached, with the token when one is needed."""
        query = f"?token={self.token}" if self.token and with_token else ""
        return f"http://{self._authority()}{path}{query}"

    def host_allowed(self, header: str | None) -> bool:
        """Whether a request's Host header names this server."""
        if self.any_host or not header:
            return True
        return hostname_of(header) in self.names

    def authorised(
        self, query: Mapping[str, str], cookies: str | None, authorization: str | None
    ) -> bool:
        """Whether a request carries the token: in its query, its cookie, or a
        bearer header. Always true when no token is asked for."""
        if self.token is None:
            return True
        offered = [query.get("token")]
        if cookies:
            jar: SimpleCookie = SimpleCookie()
            try:
                jar.load(cookies)
            except Exception:  # noqa: BLE001 - a malformed cookie is no cookie
                jar = SimpleCookie()
            if self.cookie in jar:
                offered.append(jar[self.cookie].value)
        if authorization and authorization.lower().startswith("bearer "):
            offered.append(authorization[7:].strip())
        return any(
            value is not None and secrets.compare_digest(value, self.token) for value in offered
        )
