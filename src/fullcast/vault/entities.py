"""Entities over time: names, renames, identities, handles and carried voices.

A ``Registry`` is fed chapter extracts in the order of volumes and chapters. Each section of an
extract designates an entity (``skills/reference/vault.md``, "Entities over time"): the entity a
``rename`` of the extract gives that name, else the entity whose name of the moment it is, else the
entity that bore it (``former_name``), else a new one. Names are compared as ``extract.normal``
writes them: Unicode NFC, case kept. Every problem names a path, a line and a code, never a word of
an extract (boundary rule R4).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from fullcast.languages.base import Language
from fullcast.vault import VaultError
from fullcast.vault.codes import Problem
from fullcast.vault.extract import Extract, Fact, IdentityLine, Section, normal
from fullcast.vault.reftext import words
from fullcast.vault.store import make_handle

_HANDLE_LENGTH = 8
_HANDLE_MAX = 64  # a SHA-256 in hexadecimal


@dataclass(frozen=True)
class DatedFact:
    """A fact with its chapter; ``subject``, ``target`` and linked entities are handles.

    ``subject`` is the handle the section designated when the fact was added (``get`` follows a
    later ``same``), or an empty string for a fact of ``## @chapter``.
    """

    volume: str
    chapter: str
    line: int
    subject: str
    facet: str
    target: str | None
    deduced: bool
    text: str
    links: tuple[tuple[str, str], ...]  # (name as written, handle)


@dataclass(frozen=True)
class Entity:
    """An entity as known after the extracts given so far.

    ``first`` is (volume, chapter, index of the section in its extract, from 0). ``names`` and
    ``aliases`` are (name, volume, chapter, line of the extract that gave it), oldest first: a
    name comes from a section title or a ``rename`` line; an alias from an ``aliases:`` line,
    or from the ``rename`` or ``same`` line that made a former name an alias.

    It is the entity as the registry stands after its last extract: dates say where each part
    comes from, never what a reader at an earlier chapter may see (that is a registry built
    without the later chapters). After a ``same``, inherited aliases, facts and mentions keep
    their original date and line. ``kind`` is not dated: it is the first explicit one.
    """

    handle: str
    type: str
    kind: str | None
    first: tuple[str, str, int]
    name: str
    names: tuple[tuple[str, str, str, int], ...]
    aliases: tuple[tuple[str, str, str, int], ...]
    facts: tuple[DatedFact, ...]
    mentions: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Introduced:
    """A name an extract introduces; ``what`` is ``title``, ``rename`` or ``alias``."""

    line: int
    name: str
    type: str
    what: str


@dataclass
class Added:
    """What adding one extract gave: its problems, the names it introduces, who carries what."""

    problems: list[Problem] = field(default_factory=list)
    introduced: tuple[Introduced, ...] = ()
    carriers: dict[str, str] = field(default_factory=dict)  # voice -> handle of its carrier


@dataclass
class _Record:
    """An entity being built up. It changes only through the methods below ``entity``: each
    forgets the entity built, which ``entity`` otherwise keeps from one reading to the next."""

    handle: str
    type: str
    kind: str | None
    first: tuple[str, str, int]
    order: tuple[int, int]  # (chapter added, section index): the order of first appearance
    name: str
    names: list[tuple[str, str, str, int]]
    aliases: list[tuple[str, str, str, int]]
    facts: list[tuple[tuple[int, int], DatedFact]] = field(default_factory=list)
    mentions: list[tuple[int, tuple[str, str]]] = field(default_factory=list)
    _built: Entity | None = None

    def alias_names(self) -> set[str]:
        return {alias for alias, *_ in self.aliases}

    def entity(self) -> Entity:
        if self._built is None:
            self._built = self._build()
        return self._built

    def _build(self) -> Entity:
        return Entity(
            self.handle,
            self.type,
            self.kind,
            self.first,
            self.name,
            tuple(self.names),
            tuple(self.aliases),
            tuple(fact for _, fact in sorted(self.facts, key=lambda item: item[0])),
            tuple(dict.fromkeys(m for _, m in sorted(self.mentions, key=lambda item: item[0]))),
        )

    def mention(self, added: int, chapter: tuple[str, str]) -> None:
        self.mentions.append((added, chapter))
        self._built = None

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self._built = None

    def add_alias(self, alias: str, volume: str, chapter: str, line: int) -> None:
        self.aliases.append((alias, volume, chapter, line))
        self._built = None

    def add_fact(self, order: tuple[int, int], fact: DatedFact) -> None:
        self.facts.append((order, fact))
        self._built = None

    def rename(self, name: str, volume: str, chapter: str, line: int) -> None:
        self.name = name
        self.names.append((name, volume, chapter, line))
        self._built = None

    def absorb(self, old: _Record, at: tuple[str, str, int]) -> None:
        """Take what ``old`` holds (a same): its name becomes an alias dated ``at``."""
        known = self.alias_names()
        for alias in [(old.name, *at), *old.aliases]:
            if alias[0] not in known and alias[0] != self.name:
                self.aliases.append(alias)
                known.add(alias[0])
        self.facts += old.facts
        self.mentions += old.mentions
        if old.order < self.order:
            self.order, self.first = old.order, old.first
        self.kind = self.kind or old.kind
        self._built = None


def _without_accents(token: str) -> str:
    decomposed = unicodedata.normalize("NFD", token)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


class Registry:
    """The entities of the extracts given so far, in the order of volumes and chapters.

    A registry is the state after the last extract given to ``add``, and nothing else. The
    state before a chapter is that of a registry that was never given that chapter (nor any
    after it): it is never had by filtering the dates of a fuller registry. After a ``same``,
    what the kept entity inherits (names as aliases, facts, mentions, ``first``) keeps its own
    date and line, earlier than the ``same``; a registry built past that ``same`` shows the
    joined entity with that whole history, which a registry stopped before it does not hold.
    """

    def __init__(self, key: bytes, language: Language) -> None:
        self._key = key
        self._language = language
        self._records: dict[str, _Record] = {}  # every handle ever given, absorbed ones too
        self._absorbed: dict[str, str] = {}  # handle -> the handle it joined by a same
        self._current: dict[str, str] = {}  # name of the moment -> handle
        self._former: dict[str, str] = {}  # a name borne before -> handle
        self._aliases: dict[str, list[str]] = {}  # alias -> handles
        self._carrier: dict[str, str] = {}  # voice -> handle of its last carrier
        # (from, to) -> ((chapter added, line), form) of its latest address fact
        self._address: dict[tuple[str, str], tuple[tuple[int, int], tuple[str, ...]]] = {}
        self._times: list[DatedFact] = []
        self._added = 0
        self._bare: dict[str, tuple[str, ...]] = {}  # name -> its words without accents

    # --- reading --------------------------------------------------------------------------------

    def _resolve(self, handle: str) -> str:
        while handle in self._absorbed:
            handle = self._absorbed[handle]
        return handle

    def _owner(self, name: str) -> str | None:
        """The entity that bears ``name`` now, else the one that bore it."""
        handle = self._current.get(name) or self._former.get(name)
        return None if handle is None else self._resolve(handle)

    def _bare_words(self, name: str) -> tuple[str, ...]:
        """The words of a name without their accents, split once per name."""
        bare = self._bare.get(name)
        if bare is None:
            bare = tuple(_without_accents(word) for word in words(self._language, name))
            self._bare[name] = bare
        return bare

    def entities(self) -> list[Entity]:
        """The entities, in the order of first appearance; one absorbed by a same is left out."""
        records = [r for h, r in self._records.items() if h not in self._absorbed]
        return [r.entity() for r in sorted(records, key=lambda r: r.order)]

    def get(self, handle: str) -> Entity | None:
        """The entity of a handle; after a same, the entity it joined."""
        if handle not in self._records:
            return None
        return self._records[self._resolve(handle)].entity()

    def find(self, name: str) -> Entity | None:
        """The entity whose name of the moment is ``name``, else the one that bore it."""
        handle = self._owner(normal(name))
        return None if handle is None else self._records[handle].entity()

    def with_alias(self, alias: str) -> list[Entity]:
        handles = dict.fromkeys(self._resolve(h) for h in self._aliases.get(normal(alias), ()))
        records = sorted((self._records[h] for h in handles), key=lambda r: r.order)
        return [r.entity() for r in records]

    def times(self) -> list[DatedFact]:
        """The facts of ``## @chapter`` sections, in order."""
        return list(self._times)

    # --- adding an extract ----------------------------------------------------------------------

    def add(
        self,
        extract: Extract,
        *,
        path: str,
        voices: frozenset[str] = frozenset(),
        alone: bool = False,
    ) -> Added:
        """Add the next extract. ``voices``: the voices of the chapter's annotation. ``alone``:
        the extract is checked without the other chapters of its volume, so the left-hand name
        of a ``rename``, or a member of a ``same``, that is not known is not signalled."""
        self._added += 1
        chapter = _Chapter(self, extract, path, alone)
        chapter.identities()
        chapter.sections()
        chapter.duplicates()
        chapter.aliases()
        chapter.facts()
        chapter.joins()
        chapter.renames()
        chapter.voices(frozenset(normal(v) for v in voices))
        return Added(
            sorted(chapter.problems, key=lambda p: p.line),
            tuple(sorted(chapter.introduced, key=lambda i: i.line)),
            chapter.carriers,
        )

    def _new_handle(self, type_: str, name: str) -> str:
        for length in range(_HANDLE_LENGTH, _HANDLE_MAX + 1):
            handle = make_handle(self._key, type_, name, length)
            if handle not in self._records:
                return handle
        # a name borne once is never a new entity again, so only one type and name met twice
        # could take all 64 characters: never, unless the store is broken
        raise VaultError("no free handle for a new entity")

    def _join(self, gone: str, kept: str, at: tuple[str, str, int]) -> None:
        """Entity ``gone`` joins ``kept`` (a same): its name becomes an alias dated ``at``."""
        old, new = self._records[gone], self._records[kept]
        self._absorbed[gone] = kept
        self._current.pop(old.name, None)
        self._former[old.name] = gone
        new.absorb(old, at)
        for (source, target), latest in list(self._address.items()):
            pair = (self._resolve(source), self._resolve(target))
            if pair != (source, target):
                del self._address[(source, target)]
                # two pairs joined: the most recent form of the two holds
                self._address[pair] = max(self._address.get(pair, latest), latest)


class _Chapter:
    """One extract being added: the steps of ``Registry.add``, in order."""

    def __init__(self, registry: Registry, extract: Extract, path: str, alone: bool) -> None:
        self.r = registry
        self.extract = extract
        self.path = path
        self.alone = alone
        self.problems: list[Problem] = []
        self.introduced: list[Introduced] = []
        self.carriers: dict[str, str] = {}
        self.titles = {s.name: s for s in extract.sections}
        self.renamed: dict[str, tuple[str, IdentityLine]] = {}  # right name -> (handle, line)
        self.joined: list[tuple[str, str, IdentityLine]] = []  # (left, right, line)
        self.designated: dict[str, str] = {}  # title -> handle
        self.former: set[str] = set()  # titles that are a former name
        # names and aliases known before this chapter, for possible_duplicate
        self.names_before = [*registry._current, *registry._former]
        self.aliases_before = set(registry._aliases)

    def problem(self, line: int, code: str) -> None:
        self.problems.append(Problem(self.path, line, code))

    def date(self, line: int) -> tuple[str, str, int]:
        return self.extract.volume, self.extract.chapter, line

    # --- @identity ------------------------------------------------------------------------------

    def identities(self) -> None:
        r = self.r
        for ident in self.extract.identities:
            section = self.titles.get(ident.right)
            if section is None:
                continue  # the reader refuses it
            left = r._owner(ident.left)
            if ident.op == "rename":
                if left is None:
                    if not self.alone:
                        self.problem(ident.line, "bad_identity")
                    continue
                bearer = r._owner(ident.right)
                if (
                    r._records[left].type != section.type
                    or ident.right in self.renamed
                    or (bearer is not None and bearer != left)  # a name borne never serves again
                ):
                    self.problem(ident.line, "bad_identity")
                    continue
                self.renamed[ident.right] = (left, ident)
            else:
                right = r._owner(ident.right)
                if left is None or right is None:  # a member born in this chapter, or unknown
                    if not self.alone:
                        self.problem(ident.line, "bad_identity")
                    continue
                if left == right or r._records[left].type != r._records[right].type:
                    self.problem(ident.line, "bad_identity")
                    continue
                self.joined.append((left, right, ident))

    # --- sections -------------------------------------------------------------------------------

    def sections(self) -> None:
        r = self.r
        volume, chapter = self.extract.volume, self.extract.chapter
        created: list[Section] = []
        for index, section in enumerate(self.extract.sections):
            name = section.name
            if name in self.renamed:
                handle = self.renamed[name][0]
            elif name in r._current:
                handle = r._resolve(r._current[name])
            elif name in r._former:
                handle = r._resolve(r._former[name])
                self.former.add(name)
            else:
                handle = r._new_handle(section.type, name)
                r._records[handle] = _Record(
                    handle,
                    section.type,
                    section.kind,
                    (volume, chapter, index),
                    (r._added, index),
                    name,
                    [(name, volume, chapter, section.line)],
                    [],
                )
                created.append(section)
                self.introduced.append(Introduced(section.line, name, section.type, "title"))
            self.designated[name] = handle
            record = r._records[handle]
            record.mention(r._added, (volume, chapter))
            if not created or created[-1] is not section:
                self.check_type(record, section)
        for section in created:
            r._current[section.name] = self.designated[section.name]
            if self.possible_duplicate(section.name):
                self.problem(section.line, "possible_duplicate")

    def check_type(self, record: _Record, section: Section) -> None:
        if record.type != section.type:
            self.problem(section.line, "type_conflict")
        elif section.kind and record.kind and section.kind != record.kind:
            self.problem(section.line, "type_conflict")
        elif section.kind and not record.kind:
            # an absent kind is inherited; the first explicit one holds
            record.set_kind(section.kind)

    def possible_duplicate(self, title: str) -> bool:
        if title in self.aliases_before:
            return True
        others = [*self.names_before, *(name for name in self.titles if name != title)]
        return any(self.alike(title, other) for other in others if other != title)

    def alike(self, one: str, other: str) -> bool:
        if one.casefold() == other.casefold():
            return True
        language = self.r._language
        bare = self.r._bare_words(one)
        if bare and bare == self.r._bare_words(other):
            return True
        rules = language.speech_tags
        return rules is not None and rules.strip_article(one) == rules.strip_article(other)

    def duplicates(self) -> None:
        """Two titles of one extract that designate one entity; then former names."""
        seen: set[str] = set()
        for section in self.extract.sections:
            handle = self.designated[section.name]
            if handle in seen:
                self.problem(section.line, "duplicate_section")
            seen.add(handle)
            if section.name in self.former:
                self.problem(section.line, "former_name")

    # --- aliases --------------------------------------------------------------------------------

    def aliases(self) -> None:
        r = self.r
        names = {name: r._resolve(h) for name, h in (*r._former.items(), *r._current.items())}
        names.update(self.designated)
        # a same of this extract already makes its two entities one: a name of the left-hand
        # entity belongs to the right-hand one (a chapter that reveals an identity may well
        # call the entity by its old name)
        joining = {r._resolve(left): r._resolve(right) for left, right, _ in self.joined}

        def entity_of(handle: str) -> str:
            handle = r._resolve(handle)
            return joining.get(handle, handle)

        for section in self.extract.sections:
            if section.aliases_line is None:
                continue
            handle = self.designated[section.name]
            record = r._records[handle]
            is_name = shared = False
            for alias in section.aliases:
                owner = names.get(alias)
                if owner is not None and entity_of(owner) != entity_of(handle):
                    is_name = True
                bearers = {entity_of(h) for h in r._aliases.get(alias, ())}
                if bearers - {entity_of(handle)}:
                    shared = True
                if alias == record.name or alias in record.alias_names():
                    continue
                record.add_alias(alias, *self.date(section.aliases_line))
                r._aliases.setdefault(alias, []).append(handle)
                if owner is None:  # a name already borne was introduced by its own chapter
                    self.introduced.append(
                        Introduced(section.aliases_line, alias, record.type, "alias")
                    )
            if is_name:
                self.problem(section.aliases_line, "alias_is_name")
            if shared:
                self.problem(section.aliases_line, "shared_alias")

    # --- facts ----------------------------------------------------------------------------------

    def dated(self, fact: Fact, subject: str) -> DatedFact:
        links = tuple((n, self.designated[n]) for n in fact.links if n in self.designated)
        target = None if fact.target is None else self.designated.get(fact.target)
        volume, chapter, line = self.date(fact.line)
        return DatedFact(
            volume, chapter, line, subject, fact.facet, target, fact.deduced, fact.text, links
        )

    def facts(self) -> None:
        r = self.r
        for section in self.extract.sections:
            handle = self.designated[section.name]
            record = r._records[handle]
            for fact in section.facts:
                dated = self.dated(fact, handle)
                record.add_fact((r._added, fact.line), dated)
                if fact.facet == "address" and dated.target is not None:
                    self.address(dated)
        r._times += [self.dated(fact, "") for fact in self.extract.times]

    def address(self, fact: DatedFact) -> None:
        r = self.r
        assert fact.target is not None
        pair = (r._resolve(fact.subject), r._resolve(fact.target))
        form = words(r._language, fact.text)
        before = r._address.get(pair)
        if before is not None and before[1] != form:
            self.problem(fact.line, "address_change")
        r._address[pair] = ((r._added, fact.line), form)

    # --- @identity, applied ---------------------------------------------------------------------

    def joins(self) -> None:
        r = self.r
        for left, right, ident in self.joined:
            gone, kept = r._resolve(left), r._resolve(right)
            if gone != kept:
                r._join(gone, kept, self.date(ident.line))

    def renames(self) -> None:
        r = self.r
        for name, (handle, ident) in self.renamed.items():
            record = r._records[r._resolve(handle)]
            old = record.name
            if old == name:
                continue
            borne = any(n == name for n, *_ in record.names)
            r._current.pop(old, None)
            r._former[old] = record.handle
            r._former.pop(name, None)
            r._current[name] = record.handle
            if old not in record.alias_names():
                record.add_alias(old, *self.date(ident.line))
            record.rename(name, *self.date(ident.line))
            if not borne:
                self.introduced.append(Introduced(ident.line, name, record.type, "rename"))

    # --- voices ---------------------------------------------------------------------------------

    def voices(self, voices: frozenset[str]) -> None:
        r = self.r
        speakers: dict[str, int] = {}  # handle of a character section -> line of its title
        for section in self.extract.sections:
            if section.type == "character":
                speakers.setdefault(r._resolve(self.designated[section.name]), section.line)
        carriers: dict[str, str] = {}
        for section in self.extract.sections:  # 1. the section whose voice: line names it
            if section.type == "character":
                for voice in section.voices:
                    carriers.setdefault(voice, r._resolve(self.designated[section.name]))
        for voice in sorted(voices - set(self.extract.unnamed) - set(carriers)):
            section = self.titles.get(voice)
            if section is not None and section.type == "character":  # 2. a title like the voice
                carriers[voice] = r._resolve(self.designated[voice])
            elif voice in r._carrier and r._resolve(r._carrier[voice]) in speakers:
                carriers[voice] = r._resolve(r._carrier[voice])  # 3. its last carrier
        for voice in sorted(carriers):
            handle = carriers[voice]
            last = r._carrier.get(voice)
            if last is not None and r._resolve(last) != handle:
                self.problem(speakers[handle], "voice_two_entities")
            r._carrier[voice] = handle
            self.carriers[voice] = handle
