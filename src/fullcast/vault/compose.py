"""The reading view: notes to open in a note-taking tool, composed from a snapshot.

``compose`` is pure: it reads nothing, writes nothing, and gives the same bytes for the same
input. What it is given decides everything: the snapshot (a registry that never received the
volumes past the point), the borrowed summaries and voices of the volumes read, and a ``Hold``
of what must not be written. A line, an entity or a summary held is left out without a mark.
``characters.json`` is never read here; no voice name and no ``main`` reaches the view.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from fullcast import spoilers
from fullcast.annotation.model import NARRATOR
from fullcast.project import Project
from fullcast.vault import VaultError
from fullcast.vault.context import summary_section
from fullcast.vault.entities import DatedFact, Entity, Registry
from fullcast.vault.extract import normal
from fullcast.vault.merge import Snapshot
from fullcast.vault.notes import entity_note, fact_line
from fullcast.vault.reftext import chapter_annotation

FOLDERS = {"character": "Characters", "place": "Places", "term": "Terms", "event": "Events"}
GENERATED_MARK = "generated: fullcast"
VOLUMES_FOLDER = "Volumes"

# sections of a summary that cite voices: never borrowed
_VOICE_SECTIONS = ("speakers", "points of view", "traps")
_EVENTS = "Events"
_HEADING = re.compile(r"^(#{1,3})\s+(.*?)\s*#*\s*$")
# what breaks a file name on Windows or a link in a note-taking tool
_FORBIDDEN = re.compile(r'[<>:"/\\|?*#^\[\]\x00-\x1f\x7f]')
_DEVICES = {"con", "prn", "aux", "nul"} | {f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10)}
_TAKEN = re.compile(r"(?:index|timeline|vol[0-9]+)", re.IGNORECASE)
_CHAPTER_SUMMARY = re.compile(r"([0-9]+)_summary\.md")
_ANNOTATION = re.compile(r"([0-9]+)\.json")


# --- file names ----------------------------------------------------------------------------------


def _clean(name: str) -> str:
    text = _FORBIDDEN.sub(" ", unicodedata.normalize("NFC", name))
    text = re.sub(r"\s+", " ", text).strip().rstrip(". ")
    if text.split(".")[0].strip().casefold() in _DEVICES:
        text = f"{text}_"
    return text


def file_names(entities: Sequence[Entity]) -> dict[str, str]:
    """Handle -> file name (no extension), unique across the view, case ignored.

    ``Index``, ``Timeline`` and the names of volumes are taken. A suffix ``(2)``, ``(3)``...
    is given among these entities only, in their order: an entity's file does not change when
    later entities are added, and no suffix tells of an entity that is not given.
    """
    taken: set[str] = set()
    names: dict[str, str] = {}
    for entity in entities:
        base = _clean(entity.name) or entity.handle
        name, n = base, 1
        while _TAKEN.fullmatch(name) or name.casefold() in taken:
            n += 1
            name = f"{base} ({n})"
        taken.add(name.casefold())
        names[entity.handle] = name
    return names


# --- what is held, what is borrowed --------------------------------------------------------------


@dataclass(frozen=True)
class Hold:
    """What the view must not write, without a mark: lines of the merged copies (volume,
    chapter, line), entities (handles), and summaries (volume, chapter or None)."""

    lines: frozenset[tuple[str, str, int]] = frozenset()
    entities: frozenset[str] = frozenset()
    summaries: frozenset[tuple[str, str | None]] = frozenset()

    def __post_init__(self) -> None:
        for name in ("lines", "entities", "summaries"):
            object.__setattr__(self, name, frozenset(getattr(self, name)))

    @classmethod
    def none(cls) -> Hold:
        return cls()


@dataclass(frozen=True)
class Borrowed:
    """What the view takes from the volumes read, besides the vault: the story of the volume
    summaries, the ``Events`` of the chapter summaries, and the voices of the annotations."""

    volumes: dict[str, str] = field(default_factory=dict)
    chapters: dict[tuple[str, str], str] = field(default_factory=dict)
    pov: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    speakers: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)


def _read(project: Project, volume: str, name: str) -> str:
    path = project.annotations_dir / volume / name
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise VaultError(
            "{path}: unreadable summary", volume=volume, project=project, path=path
        ) from None


def _story(text: str) -> str:
    """A volume summary without the sections that cite voices; headings become bold lines."""
    kept: list[str] = []
    skipping = False
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            skipping = heading.group(2).casefold() in _VOICE_SECTIONS
            if not skipping:
                kept.append(f"**{heading.group(2)}**")
            continue
        if not skipping:
            kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def borrowed(project: Project, volumes: Sequence[str], *, summaries: bool) -> Borrowed:
    """The summaries (with ``summaries``) and the voices of the annotations of these volumes;
    no other volume is opened."""
    result = Borrowed()
    for volume in volumes:
        folder = project.annotations_dir / volume
        if not folder.is_dir():
            continue
        files = sorted(p.name for p in folder.iterdir() if p.is_file())
        if summaries and "volume_summary.md" in files:
            story = _story(_read(project, volume, "volume_summary.md"))
            if story:
                result.volumes[volume] = story
        for name in files:
            match = _CHAPTER_SUMMARY.fullmatch(name)
            if summaries and match:
                events = summary_section(_read(project, volume, name), _EVENTS)
                if events:
                    result.chapters[(volume, match.group(1))] = events
            match = _ANNOTATION.fullmatch(name)
            if match:
                annotation = chapter_annotation(project, volume, match.group(1))
                if annotation is None:
                    continue
                key = (volume, match.group(1))
                segments = annotation.segments
                result.pov[key] = tuple(
                    dict.fromkeys(normal(s.pov) for s in segments if s.pov and not s.ignore)
                )
                result.speakers[key] = tuple(
                    dict.fromkeys(
                        normal(s.voice)
                        for s in segments
                        if s.voice and s.voice != NARRATOR and not s.ignore
                    )
                )
    return result


# --- composing ------------------------------------------------------------------------------------


def _yaml(value: str | None) -> str:
    return "null" if value is None else json.dumps(value, ensure_ascii=False)


def _yaml_list(key: str, values: Iterable[str]) -> list[str]:
    values = list(values)
    if not values:
        return [f"{key}: []"]
    return [f"{key}:", *(f"  - {_yaml(v)}" for v in values)]


def _header(lines: list[str]) -> str:
    return "\n".join(["---", *lines, GENERATED_MARK, "---", ""])


def _order(volume: str) -> int:
    return spoilers.volume_number(volume) or 0


class _View:
    def __init__(self, snapshot: Snapshot, borrowed: Borrowed, hold: Hold) -> None:
        self.registry: Registry = snapshot.registry
        self.snapshot = snapshot
        self.borrowed = borrowed
        self.hold = hold
        held = set(hold.entities)
        for handle in hold.entities:
            entity = self.registry.get(handle)
            if entity is not None:
                held.add(entity.handle)
        self.held = held
        self.entities = [e for e in self.registry.entities() if e.handle not in held]
        self.files = file_names(self.entities)

    # what is left out

    def _resolve(self, handle: str | None) -> str | None:
        if not handle:
            return None
        entity = self.registry.get(handle)
        return handle if entity is None else entity.handle

    def skip(self, fact: DatedFact) -> bool:
        if (fact.volume, fact.chapter, fact.line) in self.hold.lines:
            return True
        handles = [fact.subject, fact.target, *(h for _, h in fact.links)]
        return any(self._resolve(h) in self.held for h in handles if h)

    def skip_alias(self, alias: str, volume: str, chapter: str, line: int) -> bool:
        return (volume, chapter, line) in self.hold.lines

    # links

    def link(self, entity: Entity, shown: str) -> str:
        file = self.files.get(entity.handle)
        return shown if file is None else f"[[{file}|{shown}]]"

    def link_handle(self, handle: str) -> str | None:
        entity = self.registry.get(handle)
        if entity is None or entity.handle not in self.files:
            return None
        return self.link(entity, entity.name)

    def path(self, entity: Entity) -> str:
        return f"{FOLDERS[entity.type]}/{self.files[entity.handle]}.md"

    # entity notes

    def entity_note(self, entity: Entity) -> str:
        file = self.files[entity.handle]
        aliases = [alias for alias, *date in entity.aliases if not self.skip_alias(alias, *date)]
        if file != entity.name:
            aliases.insert(0, entity.name)
        volumes = dict.fromkeys(v for v, _ in entity.mentions)
        header = [
            f"type: {_yaml(entity.type)}",
            f"kind: {_yaml(entity.kind)}",
            *_yaml_list("aliases", dict.fromkeys(aliases)),
            f"first: {_yaml(f'{entity.first[0]} ch{entity.first[1]}')}",
            *_yaml_list("volumes", sorted(volumes, key=_order)),
        ]
        body = entity_note(
            entity, self.registry, link=self.link, skip=self.skip, skip_alias=self.skip_alias
        )
        return _header(header) + "\n" + body

    # volume notes

    def _times(self, volume: str, chapter: str) -> list[str]:
        return [
            fact_line(fact, self.registry, link=self.link)
            for fact in self.registry.times()
            if fact.volume == volume and fact.chapter == chapter and not self.skip(fact)
        ]

    def _carried(self, key: tuple[str, str], voices: Sequence[str]) -> list[Entity]:
        carriers = self.snapshot.carriers.get(key, {})
        found: dict[str, Entity] = {}
        for voice in voices:
            handle = carriers.get(normal(voice))
            entity = None if handle is None else self.registry.get(handle)
            if entity is not None and entity.handle in self.files:
                found.setdefault(entity.handle, entity)
        return list(found.values())

    def volume_note(self, volume: str) -> str:
        lines = [f"# {volume}", ""]
        story = self.borrowed.volumes.get(volume)
        if story and (volume, None) not in self.hold.summaries:
            lines += [story, ""]
        in_volume: list[Entity] = []
        for v, chapter in self.snapshot.chapters:
            if v != volume:
                continue
            key = (volume, chapter)
            lines += [f"## Chapter {chapter}", ""]
            events = self.borrowed.chapters.get(key)
            if events and key not in self.hold.summaries:
                lines += [events, ""]
            pov = self._carried(key, self.borrowed.pov.get(key, ()))
            speakers = self._carried(key, self.borrowed.speakers.get(key, ()))
            present = {e.handle for e in pov + speakers}
            here = [e for e in self.entities if key in e.mentions]
            in_volume += [e for e in here if e not in in_volume]
            groups = [
                ("Point of view", pov),
                ("Speakers", speakers),
                ("Named", [e for e in here if e.type == "character" and e.handle not in present]),
                ("Places", [e for e in here if e.type == "place"]),
            ]
            for title, entities in groups:
                if entities:
                    lines.append(f"{title}: " + ", ".join(self.link(e, e.name) for e in entities))
            times = self._times(volume, chapter)
            if times:
                lines += ["", "Time:", *times, ""]
            for title, type_ in (("Events", "event"), ("Terms", "term")):
                entities = [e for e in here if e.type == type_]
                if entities:
                    lines.append(f"{title}: " + ", ".join(self.link(e, e.name) for e in entities))
            lines.append("")
        if in_volume:
            lines += ["## Index", ""]
            for type_, folder in FOLDERS.items():
                of_type = [e for e in in_volume if e.type == type_]
                if not of_type:
                    continue
                lines += [f"### {folder} ({len(of_type)})", ""]
                kinds = dict.fromkeys(e.kind for e in of_type)
                for kind in sorted(kinds, key=lambda k: (k is not None, k or "")):
                    of_kind = [e for e in of_type if e.kind == kind]
                    if kind is not None:
                        lines += [f"#### {kind} ({len(of_kind)})", ""]
                    lines += [f"- {self.link(e, e.name)}" for e in of_kind]
                    lines.append("")
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip("\n") + "\n"
        return _header([f"type: {_yaml('volume')}"]) + "\n" + text

    # index and timeline

    def index(self, boundary: str | None) -> str:
        lines = ["# Index", ""]
        volumes = sorted(self.snapshot.volumes, key=_order)
        if boundary is not None:
            lines.append(f"Read up to: {boundary}")
        lines.append(f"Merged through: {volumes[-1]}" if volumes else "Nothing merged yet.")
        lines.append("")
        for type_, folder in FOLDERS.items():
            count = sum(1 for e in self.entities if e.type == type_)
            if count:
                lines.append(f"- {folder}: {count}")
        if volumes:
            lines += ["", "## Volumes", "", *(f"- [[{v}]]" for v in volumes)]
        text = "\n".join(lines).rstrip("\n") + "\n"
        return _header([f"type: {_yaml('index')}"]) + "\n" + text

    def timeline(self) -> str:
        lines = ["# Timeline", ""]
        current = None
        for volume, chapter in self.snapshot.chapters:
            entries = self._times(volume, chapter)
            entries += [
                f"- **{volume} ch{chapter}** event: {self.link(e, e.name)}"
                for e in self.entities
                if e.type == "event" and e.first[:2] == (volume, chapter)
            ]
            if not entries:
                continue
            if volume != current:
                lines += [f"## {volume}", ""]
                current = volume
            lines += [*entries, ""]
        text = "\n".join(lines).rstrip("\n") + "\n"
        return _header([f"type: {_yaml('timeline')}"]) + "\n" + text


def compose(
    snapshot: Snapshot, *, boundary: str | None, borrowed: Borrowed, hold: Hold
) -> dict[str, str]:
    """The files of the view, relative path -> content. Pure: the same input gives the same
    bytes. An empty snapshot gives ``Index.md`` alone."""
    view = _View(snapshot, borrowed, hold)
    files = {"Index.md": view.index(boundary)}
    if not snapshot.volumes:
        return files
    files["Timeline.md"] = view.timeline()
    for volume in sorted(snapshot.volumes, key=_order):
        files[f"{VOLUMES_FOLDER}/{volume}.md"] = view.volume_note(volume)
    for entity in view.entities:
        files[view.path(entity)] = view.entity_note(entity)
    return files
