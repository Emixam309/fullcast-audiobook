"""The chapter extract (``vault-store/<vol>/<CC>.md``) and its strict reader.

The reader is pure: it reads the text it is given, never the disk nor the text of the work. It
refuses the whole file at the first error, and names every problem with its line and code,
never with a word of the extract (boundary rule R4). The grammar is in
``skills/reference/vault.md``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from fullcast.vault.codes import ERROR, Problem

TYPES = ("character", "place", "term", "event")
KINDS: dict[str, tuple[str, ...]] = {
    "character": ("group",),
    "term": ("group", "object", "title", "creature", "practice", "concept", "other"),
}
CHAPTER = "@chapter"
IDENTITY = "@identity"
FACETS: dict[str, tuple[str, ...]] = {
    "character": (
        "identity",
        "age",
        "status",
        "place",
        "relation",
        "address",
        "speech",
        "fact",
    ),
    "place": ("identity", "status", "place", "relation", "fact"),
    "term": ("identity", "status", "relation", "fact"),
    "event": ("identity", "time", "place", "with", "fact"),
    CHAPTER: ("time",),
}
MODES = ("review", "catch-up")
HEADER_KEYS = ("format", "volume", "chapter", "mode")
# facets whose target is required; "with" is also the only one that may go without text
TARGET_REQUIRED = ("relation", "address", "with")
NO_TEXT_NEEDED = ("with",)

_ANY_FACET = frozenset(f for facets in FACETS.values() for f in facets)
_HEADER_LINE = re.compile(r"^([^:\s]+): ?(.*)$")
_BRACKETED = r"\[\[([^\[\]]*)\]\]"
_FACT = re.compile(
    rf"^- (?P<facet>[^\s:]+)(?: > {_BRACKETED})?(?P<deduced> \(deduced\))?(?::(?P<rest>.*))?$"
)
_LIST_LINE = re.compile(r"^(aliases|voice|unnamed):(.*)$")
_QUOTE = re.compile(r"^[ \t]+quote:(.*)$")
_RENAME = re.compile(rf"^- rename: {_BRACKETED} > {_BRACKETED}$")
_SAME = re.compile(rf"^- same: {_BRACKETED} = {_BRACKETED}$")
_LINK = re.compile(_BRACKETED)


@dataclass(frozen=True)
class Fact:
    """``- <facet>[ > [[Target]]][ (deduced)]: <text>``, and its optional quote line."""

    line: int
    facet: str
    target: str | None
    deduced: bool
    text: str
    links: tuple[str, ...]  # names linked in the text, without their shown text
    quote: str | None


@dataclass(frozen=True)
class Section:
    """``## <name> | <type>[ <kind>]``: one entity named in the chapter."""

    line: int
    name: str
    type: str
    kind: str | None
    aliases: tuple[str, ...]
    aliases_line: int | None
    aliases_quote: str | None
    voices: tuple[str, ...]
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class IdentityLine:
    """``- rename: [[Old]] > [[New]]`` or ``- same: [[A]] = [[B]]``."""

    line: int
    op: str
    left: str
    right: str
    quote: str | None


@dataclass(frozen=True)
class Extract:
    volume: str
    chapter: str
    mode: str
    sections: tuple[Section, ...]
    unnamed: tuple[str, ...]
    times: tuple[Fact, ...]
    identities: tuple[IdentityLine, ...]


def normal(name: str) -> str:
    """A name as the vault compares it: Unicode NFC, case kept."""
    return unicodedata.normalize("NFC", name.strip())


def _bad_name(name: str) -> bool:
    return not name or "|" in name or "[[" in name or "]]" in name or name.startswith("@")


@dataclass
class _Draft:
    line: int
    name: str
    type: str | None  # None: the title's type was refused
    kind: str | None
    aliases: tuple[str, ...] = ()
    aliases_line: int | None = None
    aliases_quote: str | None = None
    voices: tuple[str, ...] = ()
    voice_seen: bool = False
    facts: list[Fact] = field(default_factory=list)


class _Reader:
    def __init__(self, path: str, volume: str, chapter: str) -> None:
        self.path = path
        self.volume = volume
        self.chapter = chapter
        self.problems: list[Problem] = []
        self.header: dict[str, str] = {}
        self.drafts: list[_Draft] = []
        self.titles: dict[str, str | None] = {}  # name -> type, for the rule of closure
        self.specials: set[str] = set()
        self.unnamed: tuple[str, ...] | None = None
        self.times: list[Fact] = []
        self.identities: list[IdentityLine] = []
        self.links: list[tuple[int, str]] = []  # every [[Name]] that must be a title
        self.addresses: list[tuple[int, str]] = []
        self.rights: list[tuple[int, str]] = []  # right-hand names of rename and same
        # where the current section is: a draft, CHAPTER, IDENTITY or None (before any)
        self.section: _Draft | str | None = None
        self.facts_begun = False
        self.attach: Callable[[str], None] | None = None  # takes the quote of the line above

    def problem(self, line: int, code: str) -> None:
        self.problems.append(Problem(self.path, line, code))

    # --- header ---------------------------------------------------------------------------------

    def read_header(self, lines: list[str]) -> int:
        """Check the header; return the index of the first line of the body."""
        if not lines or lines[0] != "---":
            self.problem(1, "bad_header")
            return 0
        try:
            end = lines.index("---", 1)
        except ValueError:
            self.problem(1, "bad_header")
            return len(lines)
        seen: set[str] = set()
        for index in range(1, end):
            raw = lines[index]
            if not raw:
                continue
            match = _HEADER_LINE.match(raw)
            key, value = (match.group(1), match.group(2).strip()) if match else ("", "")
            if key not in HEADER_KEYS or key in seen or not self._header_value(key, value):
                self.problem(index + 1, "bad_header")
            else:
                self.header[key] = value
            if key in HEADER_KEYS:
                seen.add(key)
        if seen != set(HEADER_KEYS):
            self.problem(1, "bad_header")
        return end + 1

    def _header_value(self, key: str, value: str) -> bool:
        if key == "format":
            return value == "1"
        if key == "volume":
            return value == self.volume
        if key == "chapter":
            return value == f'"{self.chapter}"'
        return value in MODES

    # --- body -----------------------------------------------------------------------------------

    def read_body(self, lines: list[str], start: int) -> None:
        for index in range(start, len(lines)):
            raw, number = lines[index], index + 1
            attach, self.attach = self.attach, None
            if not raw:
                continue
            if raw.startswith("## "):
                self.title(raw[3:], number)
                continue
            quote = _QUOTE.match(raw)
            if quote:
                self.quote(quote.group(1), number, attach)
            elif isinstance(self.section, _Draft):
                self.entity_line(self.section, raw, number)
            elif self.section == CHAPTER:
                self.chapter_line(raw, number)
            elif self.section == IDENTITY:
                self.identity_line(raw, number)
            else:
                self.problem(number, "bad_line")

    def quote(self, rest: str, number: int, attach: Callable[[str], None] | None) -> None:
        if attach is None or (rest and not rest.startswith(" ")):
            self.problem(number, "bad_line")
        elif not rest.strip():
            self.problem(number, "bad_quote")
        else:
            attach(rest.strip())

    def title(self, title: str, number: int) -> None:
        self.facts_begun = False
        if title in (CHAPTER, IDENTITY):
            if title in self.specials:
                self.problem(number, "duplicate_section")
            self.specials.add(title)
            self.section = title
            return
        name_part, bar, type_part = title.rpartition("|")
        if not bar:
            name_part, type_part = title, ""
        name = normal(name_part)
        if _bad_name(name):
            self.problem(number, "bad_name")
        words = type_part.split()
        type_: str | None = words[0] if words and words[0] in TYPES else None
        kind = words[1] if len(words) == 2 else None
        if type_ is None or len(words) > 2 or (kind and kind not in KINDS.get(type_, ())):
            self.problem(number, "bad_type")
            type_ = None
        draft = _Draft(number, name, type_, kind)
        if not _bad_name(name):
            if name in self.titles:
                self.problem(number, "duplicate_section")
            else:
                self.titles[name] = type_
        self.drafts.append(draft)
        self.section = draft

    def list_line(self, raw: str) -> tuple[str, tuple[str, ...]] | None:
        """``aliases:``, ``voice:`` or ``unnamed:`` and its items; None for any other line."""
        match = _LIST_LINE.match(raw)
        if not match:
            return None
        rest = match.group(2)
        if rest and not rest.startswith(" "):
            return match.group(1), ()
        return match.group(1), tuple(
            normal(item) for item in rest.split(";")
        ) if rest.strip() else ()

    def entity_line(self, draft: _Draft, raw: str, number: int) -> None:
        listed = self.list_line(raw)
        if listed is None:
            self.fact(raw, number, draft.name, draft.type, draft.facts)
            return
        key, items = listed
        if key == "unnamed" or self.facts_begun or not items:
            self.problem(number, "bad_line")
        elif key == "aliases":
            if draft.aliases_line is not None:
                self.problem(number, "bad_line")
            elif any(_bad_name(item) for item in items):
                self.problem(number, "bad_name")
            else:
                draft.aliases, draft.aliases_line = items, number

                def attach(quote: str) -> None:
                    draft.aliases_quote = quote

                self.attach = attach
        else:  # voice
            if draft.voice_seen or (draft.type is not None and draft.type != "character"):
                self.problem(number, "bad_line")
            elif not all(items):
                self.problem(number, "bad_line")
            else:
                draft.voices, draft.voice_seen = items, True

    def chapter_line(self, raw: str, number: int) -> None:
        listed = self.list_line(raw)
        if listed is None:
            self.fact(raw, number, None, CHAPTER, self.times)
            return
        key, items = listed
        if key != "unnamed" or self.facts_begun or self.unnamed is not None:
            self.problem(number, "bad_line")
        elif not items or not all(items):
            self.problem(number, "bad_line")
        else:
            self.unnamed = items

    def fact(
        self, raw: str, number: int, subject: str | None, type_: str | None, facts: list[Fact]
    ) -> None:
        match = _FACT.match(raw)
        if not match:
            self.problem(number, "bad_line")
            return
        self.facts_begun = True
        codes: list[str] = []
        facet = match.group("facet")
        if facet not in (FACETS[type_] if type_ else _ANY_FACET):
            codes.append("bad_facet")
        target = match.group(2)
        if target is not None:
            if "#" in target:
                codes.append("bad_line")
            elif _bad_name(normal(target)):
                codes.append("bad_name")
            target = normal(target)
        if target is None and facet in TARGET_REQUIRED:
            codes.append("bad_target")
        elif target is not None and target == subject:
            codes.append("bad_target")
        rest = match.group("rest")
        if rest and not rest.startswith(" "):
            codes.append("bad_line")
        text = (rest or "").strip()
        if not text and facet not in NO_TEXT_NEEDED:
            codes.append("bad_line")
        links = self.text_links(text, codes)
        for code in dict.fromkeys(codes):
            self.problem(number, code)
        if target is not None and "bad_line" not in codes and "bad_name" not in codes:
            self.links.append((number, target))
            if facet == "address":
                self.addresses.append((number, target))
        self.links += [(number, name) for name in links]
        facts.append(Fact(number, facet, target, bool(match.group("deduced")), text, links, None))
        index = len(facts) - 1

        def attach(quote: str) -> None:
            facts[index] = replace(facts[index], quote=quote)

        self.attach = attach

    def text_links(self, text: str, codes: list[str]) -> tuple[str, ...]:
        names: list[str] = []
        for inner in _LINK.findall(text):
            name = normal(inner.partition("|")[0])
            if "#" in inner:
                codes.append("bad_line")
            elif _bad_name(name):
                codes.append("bad_name")
            else:
                names.append(name)
        rest = _LINK.sub("", text)
        if "[[" in rest or "]]" in rest:
            codes.append("bad_line")
        return tuple(dict.fromkeys(names))

    def identity_line(self, raw: str, number: int) -> None:
        match = _RENAME.match(raw) or _SAME.match(raw)
        if not match:
            self.problem(number, "bad_line")
            return
        op = "rename" if raw.startswith("- rename:") else "same"
        left, right = (normal(n) for n in match.groups())
        if "#" in left or "#" in right:
            self.problem(number, "bad_line")
            return
        if _bad_name(left) or _bad_name(right):
            self.problem(number, "bad_name")
            return
        if left == right:
            self.problem(number, "bad_identity")
        else:
            self.rights.append((number, right))
        self.identities.append(IdentityLine(number, op, left, right, None))
        index = len(self.identities) - 1

        def attach(quote: str) -> None:
            self.identities[index] = replace(self.identities[index], quote=quote)

        self.attach = attach

    # --- the rule of closure --------------------------------------------------------------------

    def close(self) -> None:
        for number, name in dict.fromkeys(self.links):
            if name not in self.titles:
                self.problem(number, "unknown_link")
        for number, name in self.addresses:
            if self.titles.get(name, "character") not in ("character", None):
                self.problem(number, "bad_target")
        for number, name in self.rights:
            if name not in self.titles:
                self.problem(number, "bad_identity")

    def extract(self) -> Extract:
        sections = tuple(
            Section(
                d.line,
                d.name,
                d.type or "",
                d.kind,
                d.aliases,
                d.aliases_line,
                d.aliases_quote,
                d.voices,
                tuple(d.facts),
            )
            for d in self.drafts
        )
        return Extract(
            self.header["volume"],
            self.header["chapter"].strip('"'),
            self.header["mode"],
            sections,
            self.unnamed or (),
            tuple(self.times),
            tuple(self.identities),
        )


def _lines(text: str) -> list[str]:
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return [line.rstrip() for line in text.split("\n")]


def parse_extract(
    text: str, *, path: str, volume: str, chapter: str
) -> tuple[Extract | None, list[Problem]]:
    """Read a chapter extract strictly: the extract and no problem, or None and every problem.

    ``path`` is only written into the problems; ``volume`` and ``chapter`` are those of the
    path, which the header must repeat.
    """
    reader = _Reader(path, volume, chapter)
    lines = _lines(text)
    start = reader.read_header(lines)
    reader.read_body(lines, start)
    reader.close()
    problems = sorted(reader.problems, key=lambda p: p.line)
    if any(p.severity == ERROR for p in problems):
        return None, problems
    return reader.extract(), problems
