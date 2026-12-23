"""The note of an entity: what the vault knows of it, as a registry stands.

The registry is the point: a registry that was never given the later chapters (a snapshot).
Nothing here filters by date. Voices and ``main`` never reach a note.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from fullcast import spoilers
from fullcast.vault.entities import DatedFact, Entity, Registry
from fullcast.vault.extract import normal

IDENTITY_FACETS = ("identity", "age", "status", "place")
RELATION_FACETS = ("relation", "address", "with")
SPEECH_FACETS = ("speech",)
# facets written without their name: the text says enough
_UNLABELLED = ("identity", "relation", "speech", "fact")
_LINK = re.compile(r"\[\[([^\[\]|]*)(?:\|([^\[\]]*))?\]\]")

Link = Callable[[Entity, str], str]
_Entries = list[tuple[tuple[int, int, int], str]]


def default_link(entity: Entity, shown: str) -> str:
    """``[[<name>]]``, or ``[[<name>|<shown>]]`` when the text shows another name."""
    if normal(shown) == entity.name:
        return f"[[{entity.name}]]"
    return f"[[{entity.name}|{shown}]]"


def _date(volume: str, chapter: str) -> str:
    return f"**{volume} ch{chapter}**"


def _order(fact: DatedFact) -> tuple[int, int, int]:
    return (spoilers.volume_number(fact.volume) or 0, int(fact.chapter), fact.line)


class _Writer:
    def __init__(self, registry: Registry, link: Link) -> None:
        self.registry = registry
        self.link = link

    def text(self, fact: DatedFact) -> str:
        """The text of a fact, each ``[[Name]]`` rendered by ``link``."""
        handles = {normal(name): handle for name, handle in fact.links}

        def render(match: re.Match[str]) -> str:
            handle = handles.get(normal(match.group(1)))
            entity = None if handle is None else self.registry.get(handle)
            if entity is None:
                return match.group(0)
            return self.link(entity, match.group(2) or match.group(1))

        return _LINK.sub(render, fact.text)

    def line(self, fact: DatedFact) -> str:
        head = "" if fact.facet in _UNLABELLED else fact.facet
        if fact.deduced:
            head = f"{head} (deduced)".strip()
        body = self.text(fact)
        if head:
            body = f"{head}: {body}" if body else head
        return f"- {_date(fact.volume, fact.chapter)} {body}".rstrip()


def fact_line(fact: DatedFact, registry: Registry, *, link: Link | None = None) -> str:
    """One fact as a dated list line, each ``[[Name]]`` rendered by ``link``."""
    return _Writer(registry, link or default_link).line(fact)


def _target(registry: Registry, fact: DatedFact) -> Entity | None:
    return None if fact.target is None else registry.get(fact.target)


def entity_note(
    entity: Entity,
    registry: Registry,
    *,
    link: Link | None = None,
    skip: Callable[[DatedFact], bool] | None = None,
    skip_alias: Callable[[str, str, str, int], bool] | None = None,
) -> str:
    """The body of the note of ``entity``, in Markdown, as ``registry`` knows it."""
    writer = _Writer(registry, link or default_link)
    lines = [f"# {entity.name}", ""]
    kind = f", {entity.kind}" if entity.kind else ""
    lines += [f"{entity.type}{kind} · handle `{entity.handle}`", ""]

    aliases = [a for a in entity.aliases if skip_alias is None or not skip_alias(*a)]
    if aliases:
        lines.append("Aliases:")
        lines += [f"- {_date(volume, chapter)} {alias}" for alias, volume, chapter, _ in aliases]
        lines.append("")

    # relations, grouped by the other entity: its own lines, then those written from the other
    groups: dict[str, tuple[Entity, _Entries]] = {}

    def group(other: Entity) -> _Entries:
        return groups.setdefault(other.handle, (other, []))[1]

    identity: list[str] = []
    speech: list[str] = []
    by_volume: dict[str, list[str]] = {}
    last_form: dict[str, str] = {}
    for fact in sorted(entity.facts, key=_order):  # (changed) compares in the order of the book
        if skip is not None and skip(fact):
            continue
        other = _target(registry, fact) if fact.facet in RELATION_FACETS else None
        if other is not None and other.handle != entity.handle:
            text = writer.line(fact)
            if fact.facet == "address":
                form = normal(fact.text).casefold()
                before = last_form.get(other.handle)
                if before is not None and before != form:
                    text += " (changed)"
                last_form[other.handle] = form
            group(other).append((_order(fact), text))
        elif fact.facet in IDENTITY_FACETS:
            identity.append(writer.line(fact))
        elif fact.facet in SPEECH_FACETS:
            speech.append(writer.line(fact))
        else:
            by_volume.setdefault(fact.volume, []).append(writer.line(fact))
    for other in registry.entities():
        if other.handle == entity.handle:
            continue
        for fact in other.facts:
            if fact.facet not in RELATION_FACETS:
                continue
            # the target before ``skip``, the dearer of the two: this runs for every relation of
            # the vault, for every entity
            target = _target(registry, fact)
            if target is None or target.handle != entity.handle:
                continue
            if skip is None or not skip(fact):
                group(other).append((_order(fact), "- From: " + writer.line(fact)[2:]))

    lines += ["## Identity", "", *identity, "", "## Relations", ""]
    for other, entries in sorted(groups.values(), key=lambda g: min(o for o, _ in g[1])):
        lines += [f"### {writer.link(other, other.name)}", ""]
        lines += [text for _, text in sorted(entries, key=lambda e: e[0])]
        lines.append("")
    lines += ["## Speech", "", *speech, "", "## Facts by volume", ""]
    for volume in sorted(by_volume, key=lambda v: spoilers.volume_number(v) or 0):
        lines += [f"### {volume}", "", *by_volume[volume], ""]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n"
