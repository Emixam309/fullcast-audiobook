"""HTML side of EPUB reading: plain paragraphs from XHTML, and the links of a nav document.

``html.parser`` is used rather than an XML parser: content documents often hold HTML
entities (``&nbsp;``) or small errors that a strict parser refuses.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser

SCENE_BREAK = "***"

_BLOCK_TAGS = frozenset(
    "p div li blockquote dt dd pre td th tr table ul ol dl section article header footer "
    "figure figcaption body main aside nav h1 h2 h3 h4 h5 h6".split()
)
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
_SKIPPED_TAGS = frozenset("head script style rt rp title svg math".split())
_NOTE_TYPES = ("footnote", "endnote", "rearnote", "note")
_MARKER = re.compile(r"\s*[\[(]?\s*(?:\d{1,3}|[*†‡§]{1,3})\s*[\])]?\s*")
_REMOVED = dict.fromkeys(map(ord, "­​﻿⁠"), None)
_SPACES = re.compile(r"[\s  -   　]+")
_DECORATION = re.compile(r"[*＊·•◇◆◊○●◎☆★✦✧✩♦♢~〜～#_=・ ]+|[—―–-]{3,}")
_NOTE_ID = re.compile(
    r"<[a-z]+\b[^>]*?epub:type=[\"'][^\"']*(?:footnote|endnote|rearnote)[^\"']*[\"'][^>]*>",
    re.I,
)
_ID = re.compile(r"(?<![\w:-])id=[\"']([^\"']+)[\"']")


def clean(text: str) -> str:
    """One paragraph of plain text: NFC, plain single spaces, invisible characters removed."""
    text = unicodedata.normalize("NFC", text).translate(_REMOVED)
    return _SPACES.sub(" ", text).strip()


def is_decoration(text: str) -> bool:
    return bool(text) and _DECORATION.fullmatch(text) is not None


def note_ids(html: str) -> set[str]:
    """Ids of the elements marked as footnotes or endnotes in a document."""
    return {m.group(1) for tag in _NOTE_ID.finditer(html) for m in [_ID.search(tag.group(0))] if m}


class NavParser(HTMLParser):
    """Links of the ``toc`` nav (or of the first nav when none is typed), in order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0  # inside the chosen nav
        self.done = False
        self.typed = False
        self.links: list[tuple[str, list[str]]] = []
        self._current: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "nav" and not self.done:
            kind = (values.get("epub:type") or values.get("role") or "").lower()
            if self.depth:
                self.depth += 1
            elif "toc" in kind or (not self.links and not kind):
                if "toc" in kind and self.links and not self.typed:
                    self.links = []  # an untyped nav came first; the typed one wins
                self.typed = "toc" in kind
                self.depth = 1
            return
        if self.depth and tag == "a" and values.get("href"):
            self._current = []
            self.links.append((values["href"] or "", self._current))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._current = None
        elif tag == "nav" and self.depth:
            self.depth -= 1
            if not self.depth and self.typed:
                self.done = True

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._current.append(data)


@dataclass
class Block:
    text: str
    heading: bool


@dataclass
class _Capture:
    """Inline text held until its end tag decides whether it is a footnote marker."""

    tag: str
    marker_place: bool  # a noteref, a link to a note, or a superscript with a link
    words: list[str]


class ContentParser(HTMLParser):
    """Blocks of a content document, and where the wanted anchors fall between them.

    ``items`` holds blocks and, as plain strings, the wanted anchor ids met, in order;
    ``found`` every wanted anchor met. Any element with an id can be an anchor, self-closing
    ones included.
    """

    def __init__(self, anchors: set[str], notes: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors = anchors
        self.notes = notes
        self.found: set[str] = set()
        self.items: list[Block | str] = []
        self.buffer: list[str] = []
        self.skip = 0
        self.skip_tag = ""
        self.heading = 0
        self.captures: list[_Capture] = []

    def _release(self) -> None:
        """Give held inline text back as plain text: a link that holds an anchor or a block is
        no footnote marker, and its text must stay where it is."""
        while self.captures:
            words = "".join(self.captures.pop().words)
            self._out().append(words)

    def _out(self) -> list[str]:
        return self.captures[-1].words if self.captures else self.buffer

    def flush(self, heading: bool = False) -> None:
        text = clean("".join(self.buffer))
        self.buffer = []
        if text:
            self.items.append(Block(text, heading or self.heading > 0))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: v or "" for k, v in attrs}
        kind = values.get("epub:type", "").lower().split()
        if self.skip:
            self.skip += tag == self.skip_tag
            return
        if tag in _SKIPPED_TAGS or any(t in kind for t in _NOTE_TYPES):
            self.skip, self.skip_tag = 1, tag
            return
        anchor = values.get("id") or (values.get("name") if tag == "a" else None)
        if anchor and anchor in self.anchors and anchor not in self.found:
            self.found.add(anchor)
            self._release()
            self.flush()
            self.items.append(anchor)
        href = values.get("href", "")
        if tag == "br":
            self._out().append(" ")
        elif tag == "hr":
            self.flush()
            self.items.append(Block(SCENE_BREAK, False))
        elif tag in _BLOCK_TAGS:
            self._release()
            self.flush()
            self.heading += tag in _HEADINGS
        elif tag == "a" and ("noteref" in kind or href.partition("#")[2] in self.notes - {""}):
            self.captures.append(_Capture(tag, True, []))
        elif tag == "a" and href:
            self.captures.append(_Capture(tag, False, []))
        elif tag == "sup":
            linked = any(c.tag == "a" for c in self.captures)
            self.captures.append(_Capture(tag, linked, []))

    def handle_endtag(self, tag: str) -> None:
        if self.skip:
            if tag == self.skip_tag:
                self.skip -= 1
            return
        if self.captures and self.captures[-1].tag == tag:
            capture = self.captures.pop()
            text = "".join(capture.words)
            if capture.tag == "a" and self.captures and self.captures[-1].tag == "sup":
                self.captures[-1].marker_place = True  # <sup><a>1</a></sup>
            if capture.tag == "sup" and capture.marker_place and self.captures:
                self.captures[-1].marker_place = True  # <a><sup>1</sup></a>
            if not (capture.marker_place and (_MARKER.fullmatch(text) or not text.strip())):
                self._out().append(text)
            return
        if tag in _BLOCK_TAGS:
            self._release()
            self.flush(heading=tag in _HEADINGS)
            if tag in _HEADINGS and self.heading:
                self.heading -= 1

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self._out().append(data)

    def close(self) -> None:
        super().close()
        self._release()
        self.flush()
