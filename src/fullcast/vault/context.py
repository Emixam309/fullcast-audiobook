"""The context pack of a chapter: which entities it holds, within which budget.

A context pack answers one question: what does the vault know, just before this chapter, of
what the chapter names? The entities come from the snapshot taken before the chapter
(``merge.snapshot_before``), which never received that chapter nor any later one: an entity
born in the chapter or after it, or an alias learnt later, is not in it, so it can never be
chosen. Nothing here reads a later volume or a later chapter, and no rank is computed over the
whole book.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fullcast import spoilers
from fullcast.languages import get_language
from fullcast.languages.base import Language
from fullcast.project import Project
from fullcast.vault import VaultError
from fullcast.vault.entities import DatedFact, Entity, Registry
from fullcast.vault.extract import normal
from fullcast.vault.merge import Snapshot, snapshot_before
from fullcast.vault.reftext import has_run, name_words, reference_text, words
from fullcast.vault.store import Settings, has_vault, load_settings, write_private
from fullcast.vault.validate import chapter_voices

SPEAKERS = 1
NAMED = 2
OWN_ALIAS = 3
PLACE = 4
TERM = 5
SHARED_ALIAS = 6

_HEADING = re.compile(r"^#{1,3}\s+(.*?)\s*#*\s*$")
_TEXT_PARTS = ("reviewed", "imported")


def summary_section(text: str, title: str) -> str:
    """The text of the section ``title`` of a summary (one to three ``#``, case ignored), up to
    the next heading; an empty string when there is no such section."""
    wanted = title.strip().casefold()
    lines: list[str] | None = None
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            if lines is not None:
                break
            if heading.group(1).casefold() == wanted:
                lines = []
            continue
        if lines is not None:
            lines.append(line)
    return "" if lines is None else "\n".join(lines).strip()


@dataclass(frozen=True)
class Candidate:
    """An entity a chapter touches; ``rank`` is its class, 1 (speakers) to 6 (shared alias)."""

    entity: Entity
    rank: int
    ambiguous: bool


def _summary(project: Project, volume: str, chapter: str) -> str:
    path = project.annotations_dir / volume / f"{chapter}_summary.md"
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise VaultError(
            "{path}: unreadable summary", volume=volume, project=project, path=path
        ) from None


class _Matcher:
    """Finds the entities of a registry in token runs, by name of the moment or by alias."""

    def __init__(self, registry: Registry, language: Language) -> None:
        self.registry = registry
        self.language = language

    def name_in(self, entity: Entity, texts: Sequence[Sequence[str]]) -> bool:
        needle = name_words(self.language, entity.name)
        return any(has_run(text, needle) for text in texts)

    def aliases_in(self, entity: Entity, texts: Sequence[Sequence[str]]) -> tuple[bool, bool]:
        """(found by an alias only it bears, found by an alias it shares)."""
        own = shared = False
        for alias, *_ in entity.aliases:
            needle = words(self.language, alias)
            if not any(has_run(text, needle) for text in texts):
                continue
            if len(self.registry.with_alias(alias)) > 1:
                shared = True
            else:
                own = True
        return own, shared


def _first(entity: Entity) -> tuple[str, int, int, str]:
    volume, chapter, index = entity.first
    return volume, int(chapter), index, entity.handle


def candidates(
    snapshot: Snapshot, project: Project, volume: str, chapter: str, language: Language
) -> list[Candidate]:
    """The entities known before this chapter that it touches, in the order of their classes:
    1 speakers (a voice of the chapter's annotation carried in an earlier chapter, or named in
    the ``Speakers`` of its summary), 2 characters named, 3 characters known by an alias they
    alone bear, 4 places, 5 terms, 6 entities known only by a shared alias (ambiguous). Events
    are never candidates. Within a class: first appearance, then handle."""
    registry = snapshot.registry
    reference = reference_text(project, volume, chapter)
    summary = _summary(project, volume, chapter)
    texts = [tokens for label, tokens in reference.parts if label in _TEXT_PARTS]
    if summary:
        texts.append(words(language, summary))
    speakers_text = summary_section(summary, "Speakers")
    speaker_lines = [words(language, line) for line in speakers_text.splitlines()]
    speaker_lines = [line for line in speaker_lines if line]

    # voices of this chapter carried in an earlier one: the snapshot holds earlier chapters only
    voices = chapter_voices(project, volume, chapter)
    voices |= {normal(line.strip(" -*\t")) for line in speakers_text.splitlines()}
    speaking: set[str] = set()
    for carried in snapshot.carriers.values():
        for voice, handle in carried.items():
            if voice in voices:
                entity = registry.get(handle)
                if entity is not None:
                    speaking.add(entity.handle)

    matcher = _Matcher(registry, language)
    found: list[Candidate] = []
    for entity in registry.entities():
        if entity.type == "event":
            continue
        by_name = matcher.name_in(entity, texts)
        own, shared = matcher.aliases_in(entity, texts)
        if entity.type == "character" and entity.handle not in speaking:
            named_speaker = matcher.name_in(entity, speaker_lines)
            own_speaker, _ = matcher.aliases_in(entity, speaker_lines)
            if named_speaker or own_speaker:
                speaking.add(entity.handle)
        if entity.type == "character" and entity.handle in speaking:
            rank = SPEAKERS
        elif not (by_name or own):
            rank = SHARED_ALIAS if shared else 0
        elif entity.type == "character":
            rank = NAMED if by_name else OWN_ALIAS
        else:
            rank = PLACE if entity.type == "place" else TERM
        if rank:
            found.append(Candidate(entity, rank, rank == SHARED_ALIAS))
    found.sort(key=lambda c: (c.rank, _first(c.entity)))
    return found


@dataclass
class Chosen:
    """The candidates kept and left out, and the pairs of kept characters (handles, in the
    order they entered) that were counted."""

    kept: list[Candidate] = field(default_factory=list)
    left_out: list[Candidate] = field(default_factory=list)
    pairs: list[tuple[str, str]] = field(default_factory=list)


def choose(
    found: Sequence[Candidate],
    *,
    budget: int,
    size: Callable[[Candidate], int],
    pair_size: Callable[[str, str], int],
) -> Chosen:
    """Fill in order up to ``budget``. A pair of characters is counted when its second member
    enters (``pair_size`` 0: no pair); an entity whose entry, pairs included, would go over the
    budget stays out, and the next, smaller ones may still enter."""
    chosen = Chosen()
    used = 0
    characters: list[str] = []
    for candidate in found:
        handle = candidate.entity.handle
        pairs: list[tuple[str, str]] = []
        cost = size(candidate)
        if candidate.entity.type == "character":
            for other in characters:
                extra = pair_size(other, handle)
                if extra > 0:
                    pairs.append((other, handle))
                    cost += extra
        if used + cost > budget:
            chosen.left_out.append(candidate)
            continue
        used += cost
        chosen.kept.append(candidate)
        chosen.pairs += pairs
        if candidate.entity.type == "character":
            characters.append(handle)
    return chosen


# --- the content of the pack ----------------------------------------------------------------------

TITLES = (
    "## Sources",
    "## Who is here",
    "## Pairs",
    "## Places",
    "## Terms",
    "## Recently",
    "## Not included",
)
_PAIR_FACETS = ("address", "relation")


def _date(volume: str, chapter: str) -> str:
    return f"**{volume} ch{chapter}**"


def _order(fact: DatedFact) -> tuple[int, int, int]:
    return (spoilers.volume_number(fact.volume) or 0, int(fact.chapter), fact.line)


def _line(fact: DatedFact, prefix: str = "") -> str:
    head = fact.facet + (" (deduced)" if fact.deduced else "")
    body = f"{head}: {fact.text}" if fact.text else head
    return f"- {_date(fact.volume, fact.chapter)} {prefix}{body}".rstrip()


def _heading(entity: Entity, *, ambiguous: bool = False) -> str:
    kind = f", {entity.kind}" if entity.kind else ""
    mark = " · ambiguous" if ambiguous else ""
    return f"### {entity.name} · {entity.type}{kind} · handle `{entity.handle}`{mark}"


def _label(entity: Entity) -> str:
    kind = f", {entity.kind}" if entity.kind else ""
    return f"{entity.name} · {entity.type}{kind} · handle `{entity.handle}`"


def _last(facts: Sequence[DatedFact], facet: str, count: int) -> list[DatedFact]:
    found = [f for f in facts if f.facet == facet]
    return found[-count:] if count > 0 else []


def _form(fact: DatedFact) -> str:
    return normal(fact.text).casefold()


class _Pack:
    """The blocks of a pack, as a registry stands; ``times`` doubles the line counts."""

    def __init__(self, registry: Registry, settings: Settings, *, reviewer: bool) -> None:
        self.registry = registry
        self.settings = settings
        self.reviewer = reviewer
        self.times = 2 if reviewer else 1

    def facts(self, entity: Entity) -> list[DatedFact]:
        return sorted(entity.facts, key=_order)

    def entity_block(self, entity: Entity, *, ambiguous: bool = False) -> str:
        s, n = self.settings, self.times
        facts = self.facts(entity)
        lines = [_heading(entity, ambiguous=ambiguous)]
        if entity.type == "character":
            if entity.aliases:
                known = ", ".join(f"{a} ({_date(v, c)})" for a, v, c, _ in entity.aliases)
                lines.append(f"- aliases: {known}")
            chosen = _last(facts, "age", 1) + _last(facts, "place", 1)
            chosen += _last(facts, "status", s.status_lines * n)
            identity = [f for f in facts if f.facet == "identity"]
            if identity:
                later = identity[1:]
                count = s.identity_lines * n
                chosen += [identity[0], *(later[-count:] if count > 0 else [])]
            chosen += _last(facts, "speech", s.speech_lines * n)
        else:
            identity = [f for f in facts if f.facet == "identity"]
            chosen = identity[:1]
            own = [f for f in facts if f.facet not in _PAIR_FACETS or f.target is None]
            if own and own[-1] not in chosen:
                chosen.append(own[-1])
        if self.reviewer:
            chosen += [f for f in _last(facts, "fact", s.reviewer_fact_lines) if f not in chosen]
        lines += [_line(fact) for fact in sorted(dict.fromkeys(chosen), key=_order)]
        return "\n".join(lines)

    def _toward(self, one: Entity, other: Entity) -> list[DatedFact]:
        found = []
        for fact in self.facts(one):
            if fact.facet in _PAIR_FACETS and fact.target is not None:
                target = self.registry.get(fact.target)
                if target is not None and target.handle == other.handle:
                    found.append(fact)
        return found

    def _direction(self, one: Entity, other: Entity) -> list[str]:
        facts = self._toward(one, other)
        lines: list[str] = []
        who = f"{one.name} to {other.name}, "
        address = [f for f in facts if f.facet == "address"]
        if address:
            start = len(address) - 1
            while start > 0 and _form(address[start - 1]) == _form(address[-1]):
                start -= 1
            since = address[start]
            line = f"- {_date(since.volume, since.chapter)} {who}address: {address[-1].text}"
            if start > 0:
                before = address[start - 1]
                line += f" (before, {_date(before.volume, before.chapter)}: {before.text})"
            lines.append(line)
        count = self.settings.relation_lines * self.times
        relations = [f for f in facts if f.facet == "relation"]
        lines += [_line(f, who) for f in (relations[-count:] if count > 0 else [])]
        return lines

    def pair_block(self, first: str, second: str) -> str:
        one, other = self.registry.get(first), self.registry.get(second)
        if one is None or other is None:
            return ""
        lines = self._direction(one, other) + self._direction(other, one)
        if not lines:
            return ""
        return "\n".join([f"### {one.name} and {other.name}", *lines])

    def recently(self, budget: int) -> list[str]:
        items: list[tuple[tuple[int, int, int], str]] = [
            (_order(fact), _line(fact)) for fact in self.registry.times()
        ]
        for entity in self.registry.entities():
            if entity.type != "event":
                continue
            prefix = f"{_label(entity)}, "
            items += [(_order(f), _line(f, prefix)) for f in entity.facts if f.text]
        items.sort(key=lambda item: item[0])
        count = self.settings.recent_lines
        lines = [text for _, text in (items[-count:] if count > 0 else [])]
        while lines and sum(len(line) + 1 for line in lines) > budget:
            lines.pop(0)  # the oldest goes first
        return lines


def _sources(snapshot: Snapshot) -> list[str]:
    last = snapshot.volumes[-1] if snapshot.volumes else "none"
    lines = [
        f"- merged through: {last} ({len(snapshot.volumes)} volumes, "
        f"{len(snapshot.chapters)} chapters read)"
    ]
    if snapshot.stopped_before is not None:
        lines.append(
            f"- the reading stopped before {snapshot.stopped_before}, which waits for its merge"
        )
    if snapshot.unreadable:
        lines.append(f"- merged copies left out, they do not read: {len(snapshot.unreadable)}")
        lines += [f"  - {volume} ch{chapter}" for volume, chapter in snapshot.unreadable]
    return lines


def _budget(settings: Settings, reviewer: bool) -> int:
    return settings.reviewer_max_chars if reviewer else settings.max_chars


def render_pack(snapshot: Snapshot, chosen: Chosen, settings: Settings, *, reviewer: bool) -> str:
    """The context pack: what the snapshot knows of the chosen entities, under fixed titles.
    Nothing in it depends on the day or on chance: the same inputs give the same bytes."""
    pack = _Pack(snapshot.registry, settings, reviewer=reviewer)
    reader = "a reviewer" if reviewer else "an annotator"
    sections: dict[str, list[str]] = {title: [] for title in TITLES}
    sections["## Sources"] = _sources(snapshot)
    by_type = {"character": "## Who is here", "place": "## Places", "term": "## Terms"}
    for candidate in chosen.kept:
        title = by_type.get(candidate.entity.type)
        if title is not None:
            block = pack.entity_block(candidate.entity, ambiguous=candidate.ambiguous)
            sections[title] += [block, ""]
    for first, second in chosen.pairs:
        block = pack.pair_block(first, second)
        if block:
            sections["## Pairs"] += [block, ""]
    sections["## Recently"] = pack.recently(_budget(settings, reviewer) // 10)
    left = chosen.left_out
    limit = max(settings.not_included_max, 0)
    sections["## Not included"] = [f"- {_label(c.entity)}" for c in left[:limit]]
    if len(left) > limit:
        sections["## Not included"].append(f"- and {len(left) - limit} more")
    lines = [
        "# Context pack",
        "",
        f"What the vault knew just before this chapter, for {reader}.",
        "",
    ]
    for title in TITLES:
        body = sections[title]
        while body and body[-1] == "":
            body.pop()
        lines += [title, "", *body, ""] if body else [title, ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def _fit(
    snapshot: Snapshot, found: Sequence[Candidate], settings: Settings, *, reviewer: bool
) -> tuple[str, Chosen]:
    """Choose and render within the budget, the list of what is left out included."""
    budget = _budget(settings, reviewer)
    pack = _Pack(snapshot.registry, settings, reviewer=reviewer)

    def size(candidate: Candidate) -> int:
        return len(pack.entity_block(candidate.entity, ambiguous=candidate.ambiguous)) + 2

    def pair_size(first: str, second: str) -> int:
        block = pack.pair_block(first, second)
        return len(block) + 2 if block else 0

    room = budget - len(render_pack(snapshot, Chosen(), settings, reviewer=reviewer))
    while True:
        chosen = choose(found, budget=max(room, 0), size=size, pair_size=pair_size)
        text = render_pack(snapshot, chosen, settings, reviewer=reviewer)
        over = len(text) - budget
        if over <= 0 or room <= 0:
            return text, chosen
        room -= over


@dataclass
class PackReport:
    """What ``build_pack`` wrote: its path (None without a vault), the entities kept by type,
    the number left out, its size in characters, and the last volume read."""

    path: Path | None
    kept: dict[str, int]
    left_out: int
    size: int
    merged_through: str | None


def _pack_name(volume: str, chapter: str, *, reviewer: bool) -> str:
    return f"context/{volume}-{chapter}{'-reviewer' if reviewer else ''}.md"


def build_pack(
    project: Project, volume: str, chapter: str, *, reviewer: bool = False
) -> PackReport:
    """Write the context pack of a chapter as known just before it, under
    ``build/private/vault/context/``; nothing without a vault."""
    if not has_vault(project):
        return PackReport(None, {}, 0, 0, None)
    settings = load_settings(project)
    snapshot = snapshot_before(project, volume, chapter)
    language = get_language(project.language)
    found = candidates(snapshot, project, volume, chapter, language)
    text, chosen = _fit(snapshot, found, settings, reviewer=reviewer)
    path = write_private(project, _pack_name(volume, chapter, reviewer=reviewer), text)
    kept = {kind: 0 for kind in ("character", "place", "term")}
    for candidate in chosen.kept:
        if candidate.entity.type in kept:
            kept[candidate.entity.type] += 1
    merged = snapshot.volumes[-1] if snapshot.volumes else None
    return PackReport(path, kept, len(chosen.left_out), len(text), merged)
