"""Read an EPUB into titled sections of plain paragraphs, with the standard library only.

Reading order comes from the spine; section starts and titles from the EPUB 3 navigation
document, else the EPUB 2 NCX, else one section per spine file. A table-of-contents entry may
point inside a file (several chapters in one file) and a section runs until the next entry
(one chapter over several files). An entry whose file is not in the spine, or whose anchor is
not found, is kept as an empty section with the reason (``Section.missing``), never dropped
silently. Members are read from the archive in memory, never extracted to disk, within a size
budget.

Text is kept as written: ruby readings are dropped (their base is kept), footnote markers
(noteref links, links to a note, linked superscripts) and footnote bodies marked as such are
dropped, images are ignored, inline tags (drop caps included) join without a space, no-break
and other special spaces become plain spaces, soft hyphens and zero-width spaces are removed.
Lines of decoration only become ``***``.
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urldefrag
from xml.etree import ElementTree

from fullcast.spoilers import FullcastError
from fullcast.text.epub_html import (
    SCENE_BREAK,
    Block,
    ContentParser,
    NavParser,
    clean,
    is_decoration,
    note_ids,
)

__all__ = ["Book", "EpubError", "Section", "clean", "is_decoration", "read_epub"]

MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024


class EpubError(FullcastError):
    """The file is not a readable EPUB. Messages carry paths and numbers only."""


@dataclass
class Section:
    """A run of the book between two table-of-contents entries (or one spine file)."""

    title: str | None
    paragraphs: list[str] = field(default_factory=list)
    headings: int = 0  # how many of the first paragraphs came from heading elements
    in_toc: bool = True
    linear: bool = True
    nav: bool = False
    # why a table-of-contents entry starts no section: "anchor_not_found" (its text is in the
    # section before), "file_not_in_spine", "same_place_as" (another entry starts there),
    # "not_linear" or "toc_page" (inside a file read whole)
    missing: str | None = None
    toc_entry: bool = False  # this section stands for one table-of-contents entry


@dataclass
class Book:
    title: str | None
    author: str | None
    language: str | None
    sections: list[Section]


# -- archive -------------------------------------------------------------------------------


class _Archive:
    """Members read in memory, each under MAX_MEMBER_BYTES, all under MAX_TOTAL_BYTES.

    Sizes are checked on the bytes actually read: the sizes in the zip directory may lie.
    """

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.zip = archive
        self.total = 0

    def read(self, name: str) -> bytes | None:
        try:
            info = self.zip.getinfo(name)
        except KeyError:
            return None
        with self.zip.open(info) as handle:
            data = handle.read(MAX_MEMBER_BYTES + 1)
        if len(data) > MAX_MEMBER_BYTES:
            raise EpubError("an EPUB member is larger than {limit} bytes", limit=MAX_MEMBER_BYTES)
        self.total += len(data)
        if self.total > MAX_TOTAL_BYTES:
            raise EpubError("the EPUB holds more than {limit} bytes of text", limit=MAX_TOTAL_BYTES)
        return data

    def namelist(self) -> list[str]:
        return self.zip.namelist()


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    declared = re.match(rb"<\?xml[^>]*encoding=[\"']([A-Za-z0-9_.-]+)", data)
    encoding = declared.group(1).decode() if declared else "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _resolve(base_dir: str, href: str) -> tuple[str, str]:
    """Archive member and fragment that ``href`` names, relative to ``base_dir``."""
    path, fragment = urldefrag(href)
    member = posixpath.normpath(posixpath.join(base_dir, unquote(path))) if path else ""
    return member.lstrip("/"), unquote(fragment)


def _xml(data: bytes) -> ElementTree.Element | None:
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return None


def _text_of(element: ElementTree.Element | None) -> str | None:
    if element is None:
        return None
    text = clean("".join(element.itertext()))
    return text or None


# -- package document ----------------------------------------------------------------------


@dataclass
class _Package:
    title: str | None
    author: str | None
    language: str | None
    spine: list[tuple[str, bool]]  # member, linear
    nav: str | None
    ncx: str | None


def _package(archive: _Archive) -> _Package:
    opf_name = None
    container = archive.read("META-INF/container.xml")
    root = _xml(container) if container else None
    if root is not None:
        rootfile = root.find(".//{*}rootfile")
        if rootfile is not None and rootfile.get("full-path"):
            opf_name = rootfile.get("full-path", "").lstrip("/")
    if not opf_name or archive.read(opf_name) is None:
        opf_name = next((n for n in archive.namelist() if n.lower().endswith(".opf")), None)
    if not opf_name:
        raise EpubError("no package document (.opf) in the EPUB")
    opf = _xml(archive.read(opf_name) or b"")
    if opf is None:
        raise EpubError("the package document is not valid XML")
    base = posixpath.dirname(opf_name)
    items: dict[str, tuple[str, str, str]] = {}
    for item in opf.iterfind(".//{*}manifest/{*}item"):
        href = item.get("href")
        if item.get("id") and href:
            member, _ = _resolve(base, href)
            items[item.get("id", "")] = (
                member,
                item.get("media-type", ""),
                item.get("properties", ""),
            )
    spine_element = opf.find(".//{*}spine")
    spine: list[tuple[str, bool]] = []
    ncx = None
    if spine_element is not None:
        for ref in spine_element.iterfind("{*}itemref"):
            if ref.get("idref") in items:
                spine.append((items[ref.get("idref", "")][0], ref.get("linear", "yes") != "no"))
        toc = spine_element.get("toc")
        ncx = items[toc][0] if toc in items else None
    if ncx is None:
        ncx = next((m for m, t, _ in items.values() if t == "application/x-dtbncx+xml"), None)
    nav = next((m for m, _, p in items.values() if "nav" in p.split()), None)
    metadata = opf.find(".//{*}metadata")
    return _Package(
        title=_text_of(metadata.find("{*}title")) if metadata is not None else None,
        author=_text_of(metadata.find("{*}creator")) if metadata is not None else None,
        language=_text_of(metadata.find("{*}language")) if metadata is not None else None,
        spine=spine,
        nav=nav,
        ncx=ncx,
    )


# -- table of contents ---------------------------------------------------------------------


def _toc(archive: _Archive, package: _Package) -> list[tuple[str, str, str]]:
    """(member, fragment, title) for each entry, in table-of-contents order."""
    entries: list[tuple[str, str, str]] = []
    if package.nav:
        data = archive.read(package.nav)
        if data:
            parser = NavParser()
            parser.feed(_decode(data))
            base = posixpath.dirname(package.nav)
            for href, words in parser.links:
                member, fragment = _resolve(base, href)
                entries.append((member, fragment, clean("".join(words))))
    if not entries and package.ncx:
        root = _xml(archive.read(package.ncx) or b"")
        if root is not None:
            base = posixpath.dirname(package.ncx)
            for point in root.iter():
                if not point.tag.endswith("navPoint"):
                    continue
                content = point.find("{*}content")
                label = point.find("{*}navLabel")
                if content is not None and content.get("src"):
                    member, fragment = _resolve(base, content.get("src", ""))
                    entries.append((member, fragment, _text_of(label) or ""))
    return entries


# -- sections ------------------------------------------------------------------------------


def _add(section: Section, block: Block) -> None:
    text = SCENE_BREAK if is_decoration(block.text) else block.text
    if text == SCENE_BREAK and (not section.paragraphs or section.paragraphs[-1] == SCENE_BREAK):
        return
    if block.heading and len(section.paragraphs) == section.headings:
        section.headings += 1
    section.paragraphs.append(text)


class _Builder:
    """Sections in order; an empty untitled section that no entry names is dropped."""

    def __init__(self) -> None:
        self.sections: list[Section] = []
        self.current: Section | None = None
        self.pending: list[Section] = []  # entries whose anchor was not found in this run

    def finish(self) -> None:
        section = self.current
        self.current = None
        if section is not None:
            while section.paragraphs and section.paragraphs[-1] == SCENE_BREAK:
                section.paragraphs.pop()
            if section.title is None and section.headings:
                section.title = section.paragraphs[0]
            if section.paragraphs or section.title is not None or section.nav or section.toc_entry:
                self.sections.append(section)
        self.sections += self.pending
        self.pending = []

    def start(self, section: Section, before: list[Section] | None = None) -> Section:
        self.finish()
        self.sections += before or []
        self.current = section
        return section


def _records(titles: list[str], reason: str) -> list[Section]:
    """Entries that start no section of their own, kept with the reason."""
    return [Section(title=t or None, missing=reason, toc_entry=True) for t in titles]


def read_epub(path: str | Path) -> Book:
    """The sections of an EPUB in reading order (see the module docstring).

    Every table-of-contents entry gives exactly one section with ``toc_entry`` set: the
    section it starts, or a record with the reason it starts none (``Section.missing``).
    """
    try:
        opened = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        raise EpubError("{path} is not a readable EPUB (zip) file", path=Path(path)) from None
    with opened:
        archive = _Archive(opened)
        package = _package(archive)
        entries = _toc(archive, package)
        spine_members = {member for member, _ in package.spine}
        starts: dict[str, list[tuple[str, str]]] = {}
        build = _Builder()
        lost: list[Section] = []
        for member, fragment, title in entries:
            if member in spine_members:
                starts.setdefault(member, []).append((fragment, title))
            else:
                lost += _records([title], "file_not_in_spine")
        seen: set[str] = set()
        for member, linear in package.spine:
            if member in seen:  # a member listed twice in the spine is read once
                continue
            seen.add(member)
            standalone = not linear or member == package.nav
            here = starts.get(member, [])
            titles_at_start = [title for fragment, title in here if not fragment]
            titles_at: dict[str, list[str]] = {}
            for fragment, title in here:
                if fragment:
                    titles_at.setdefault(fragment, []).append(title)
            if standalone or build.current is None or titles_at_start or not entries:
                build.start(
                    Section(
                        title=(titles_at_start[-1] or None) if titles_at_start else None,
                        in_toc=bool(titles_at_start) or not entries,
                        linear=linear,
                        nav=member == package.nav,
                        toc_entry=bool(titles_at_start),
                    ),
                    before=_records(titles_at_start[:-1], "same_place_as"),
                )
            if standalone:
                # read whole: an entry inside it starts nothing
                inside = [t for titles in titles_at.values() for t in titles]
                reason = "toc_page" if linear and member == package.nav else "not_linear"
                build.pending += _records(inside, reason)
                titles_at = {}
            data = archive.read(member)
            html = _decode(data) if data else ""
            parser = ContentParser(set(titles_at), note_ids(html))
            parser.feed(html)
            parser.close()
            for item in parser.items:
                if isinstance(item, str):
                    titles = titles_at[item]
                    build.start(
                        Section(title=titles[-1] or None, toc_entry=True),
                        before=_records(titles[:-1], "same_place_as"),
                    )
                else:
                    assert build.current is not None
                    _add(build.current, item)
            for fragment, titles in titles_at.items():
                if fragment not in parser.found:
                    build.pending += _records(titles, "anchor_not_found")
            if standalone:
                build.finish()
        build.finish()
    return Book(package.title, package.author, package.language, build.sections + lost)
