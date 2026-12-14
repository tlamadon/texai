"""A page of the web as text an agent can read.

Fetched through the narrow fetch in :mod:`texai.fetch` (public hosts only,
checked at each redirect), and reduced to its words with its links written
out. Brought over from Litmark (its web.py).
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser

from .fetch import FETCH_SECONDS, FetchError, check_url, fetch

MAX_PAGE_BYTES = 3 * 1024 * 1024
# About ten thousand words: a personal page or a paper's landing page, whole.
MAX_PAGE_CHARS = 40_000


@dataclass
class Page:
    url: str
    title: str | None
    text: str
    truncated: bool


def read_page(url: str, *, timeout: float = FETCH_SECONDS) -> Page:
    """Fetch a public page and give its text. Raises ``FetchError`` with the reason."""
    target = urllib.parse.urlunsplit(check_url(url))
    got = fetch(
        target,
        accept="text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
        max_bytes=MAX_PAGE_BYTES,
        too_large=f"The page at {target} is too large to read here.",
        timeout=timeout,
    )
    kind = got.headers.get_content_type()
    if b"%PDF-" in got.data[:1024] or kind == "application/pdf":
        raise FetchError(
            f"{got.url} is a PDF, not a page. To keep it with the project's "
            "papers, use download_paper."
        )
    if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
        raise FetchError(f"What {got.url} returned is not a page that can be read (it is {kind}).")
    charset = got.headers.get_content_charset() or _declared_charset(got.data) or "utf-8"
    try:
        source = got.data.decode(charset, errors="replace")
    except LookupError:
        source = got.data.decode("utf-8", errors="replace")
    if kind == "text/plain":
        title, text = None, _tidy(source)
    else:
        title, text = page_text(source, base=got.url)
    truncated = len(text) > MAX_PAGE_CHARS
    return Page(url=got.url, title=title, text=text[:MAX_PAGE_CHARS], truncated=truncated)


_CHARSET_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9_\-]+)", re.IGNORECASE)


def _declared_charset(data: bytes) -> str | None:
    match = _CHARSET_RE.search(data[:4096])
    return match.group(1).decode("ascii", "replace") if match else None


# What is on a page and is not what it says.
_SKIPPED = {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "object", "select"}
# What begins on a line of its own.
_BLOCKS = {
    "p", "div", "section", "article", "main", "header", "footer", "nav", "aside", "ul", "ol",
    "li", "table", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "dl", "dt",
    "dd", "form", "figure", "figcaption", "address", "hr", "br",
}  # fmt: skip
_HEADINGS = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "#### ", "h6": "#### "}


class _PageText(HTMLParser):
    """A page as what it says: its words, a line to a block, its links written out."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts: list[str] = []
        self.title: list[str] = []
        self._skipping = 0
        self._in_title = False
        # The link being read: where it goes, and where its words begin.
        self._link: tuple[str, int] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skipping += 1
            return
        if self._skipping:
            return
        if tag == "title":
            self._in_title = True
        elif tag in _BLOCKS:
            self.parts.append("\n")
            if tag == "li":
                self.parts.append("- ")
            elif tag in _HEADINGS:
                self.parts.append(_HEADINGS[tag])
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag == "a":
            self._end_link()
            href = _followable(dict(attrs).get("href"), self.base)
            if href:
                self._link = (href, len(self.parts))

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skipping = max(0, self._skipping - 1)
            return
        if self._skipping:
            return
        if tag == "title":
            self._in_title = False
        elif tag == "a":
            self._end_link()
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skipping:
            return
        if self._in_title:
            self.title.append(data)
        else:
            # Where a line ends in the markup is nothing to the page: only its
            # blocks begin a line.
            self.parts.append(re.sub(r"\s+", " ", data))

    def _end_link(self) -> None:
        if self._link is None:
            return
        href, start = self._link
        self._link = None
        words = " ".join("".join(self.parts[start:]).split())
        del self.parts[start:]
        # Words that are only the address again say it once.
        if not words or words == href:
            self.parts.append(f"<{href}>")
        else:
            self.parts.append(f"[{words}]({href})")


def _followable(href: str | None, base: str) -> str | None:
    """A link as an address of the web that could be gone to; ``None`` for any other."""
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    try:
        absolute = urllib.parse.urljoin(base, href.strip())
        parts = urllib.parse.urlsplit(absolute)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return urllib.parse.urlunsplit(parts._replace(fragment=""))


def _tidy(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.replace("\r", "\n").split("\n")]
    # A block to a line and nothing between them: the markup's own spacing is
    # of no use to a reader of the text, and a page is long enough.
    return "\n".join(line for line in lines if line)


def page_text(html: str, *, base: str) -> tuple[str | None, str]:
    """``(title, text)`` of a page: what a reader of it would read, and where its links go."""
    parser = _PageText(base)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - what was read before the markup broke is still the page
        pass
    parser._end_link()
    title = " ".join("".join(parser.title).split()) or None
    return title, _tidy("".join(parser.parts))
