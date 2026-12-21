"""The hold: what is kept out of the view before anything is written, closed by default.

An extract or a summary of a volume read may have been written by an agent that knew more.
The names to stop are those the volumes not read write (section titles, aliases, right-hand
names of a ``rename``), read leniently from every merged copy that exists, whatever the state
of the merge, plus every name and alias of ``characters.json``. A name to stop is accepted
only when its tokens follow each other in the reference text of a kept chapter of a volume
read: nothing else accepts it, and no list of accepted words is ever written. A line that
holds a name stopped and not accepted is held; an entity whose own name is held has no note;
a borrowed text that holds one is left out whole. The details go to a private file: paths,
line numbers and ranks, never the word nor where the suspicion comes from.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from fullcast.languages import get_language
from fullcast.languages.base import Language
from fullcast.project import Project
from fullcast.text.chapters import volume_chapters
from fullcast.vault.compose import Borrowed, Hold
from fullcast.vault.extract import CHAPTER, IDENTITY, normal
from fullcast.vault.merge import Snapshot
from fullcast.vault.reftext import name_words, reference_text, words
from fullcast.vault.store import (
    MERGED_DIR,
    extract_path,
    merged_path,
    rel,
    split_by_boundary,
    store_dir,
    volume_dir,
    write_private,
)
from fullcast.vault.validate import cast_names

HELD_FILE = "held.json"
_TITLE = re.compile(r"^##\s+(.*)$")
_ALIASES = re.compile(r"^aliases:(.*)$")
_RENAME = re.compile(r"^-\s*rename:.*>\s*\[\[([^\[\]]*)\]\]\s*$")
_COPY = re.compile(r"([0-9]+)\.md")


# --- the names to stop ----------------------------------------------------------------------------


def written_names(text: str) -> list[tuple[int, str]]:
    """(line number, name) of every section title, alias and right-hand name of a ``rename``
    of a merged copy, read line by line without the strict reader: a damaged copy still gives
    what can be read in it."""
    found: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        title = _TITLE.match(line)
        if title:
            name = title.group(1).rpartition("|")[0] or title.group(1)
            name = normal(name)
            if name and name not in (CHAPTER, IDENTITY):
                found.append((number, name))
            continue
        aliases = _ALIASES.match(line)
        if aliases:
            found += [(number, normal(a)) for a in aliases.group(1).split(";") if a.strip()]
            continue
        rename = _RENAME.match(line)
        if rename and rename.group(1).strip():
            found.append((number, normal(rename.group(1))))
    return found


def unread_volumes(project: Project) -> list[str]:
    """The folders of ``vault-store/`` beyond the boundary (a name that does not compare is
    always beyond)."""
    folder = store_dir(project)
    if not folder.is_dir():
        return []
    names = sorted(p.name for p in folder.iterdir() if p.is_dir())
    return split_by_boundary(project, names)[1]


def stop_names(
    project: Project, language: Language, *, unread: Sequence[str]
) -> frozenset[tuple[str, ...]]:
    """The tokens of every name written in the merged copies of these volumes, valid, to merge
    again or damaged alike, and of every name of ``characters.json``. Nothing else of these
    volumes is opened, and nothing is taken out for being known to the extracts read."""
    found: set[tuple[str, ...]] = set(cast_names(project, language))
    for volume in unread:
        folder = volume_dir(project, volume) / MERGED_DIR
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or not _COPY.fullmatch(path.name):
                continue
            text = path.read_bytes().decode("utf-8", errors="replace")
            for _, name in written_names(text):
                tokens = name_words(language, name)
                if tokens:
                    found.add(tokens)
    return frozenset(found)


# --- the words accepted ---------------------------------------------------------------------------


class ReadText:
    """The reference texts of the chapters read, searched by runs of tokens; never written."""

    def __init__(self, parts: Iterable[tuple[str, ...]]) -> None:
        self._parts = [p for p in parts if p]
        self._at: dict[str, list[tuple[int, int]]] = {}
        for index, tokens in enumerate(self._parts):
            for position, token in enumerate(tokens):
                self._at.setdefault(token, []).append((index, position))

    def accepts(self, run: Sequence[str]) -> bool:
        """Whether the tokens of ``run`` follow each other within one part of a text read."""
        if not run:
            return False
        target = tuple(run)
        size = len(target)
        return any(
            self._parts[index][position : position + size] == target
            for index, position in self._at.get(target[0], ())
        )


def read_text(project: Project, language: Language, volumes: Sequence[str]) -> ReadText:
    """The reference text of every kept chapter of these volumes, annotated or not."""
    parts: list[tuple[str, ...]] = []
    for volume in volumes:
        for chapter in volume_chapters(project, volume, checking=True):
            parts += [tokens for _, tokens in reference_text(project, volume, chapter).parts]
    return ReadText(parts)


# --- what is held ---------------------------------------------------------------------------------


def _first_blocked(tokens: Sequence[str], blocked: frozenset[tuple[str, ...]]) -> int | None:
    """The rank (from 1) of the first token of a blocked run in ``tokens``; None for none."""
    sizes = sorted({len(run) for run in blocked})
    for start in range(len(tokens)):
        for size in sizes:
            if tuple(tokens[start : start + size]) in blocked:
                return start + 1
    return None


class _Copies:
    """The lines of the merged copies of the volumes read, read once each."""

    def __init__(self, project: Project, language: Language) -> None:
        self.project = project
        self.language = language
        self._lines: dict[tuple[str, str], list[str]] = {}

    def tokens(self, volume: str, chapter: str, line: int) -> tuple[str, ...]:
        key = (volume, chapter)
        if key not in self._lines:
            path = merged_path(self.project, volume, chapter)
            try:
                text = path.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                text = ""
            self._lines[key] = text.split("\n")
        lines = self._lines[key]
        return words(self.language, lines[line - 1]) if 0 < line <= len(lines) else ()

    def detail(self, volume: str, chapter: str, line: int, word: int) -> dict:
        return {
            "copy": rel(self.project, merged_path(self.project, volume, chapter)),
            "extract": rel(self.project, extract_path(self.project, volume, chapter)),
            "line": line,
            "word": word,
        }


def _summary_file(project: Project, volume: str, chapter: str | None) -> str:
    name = "volume_summary.md" if chapter is None else f"{chapter}_summary.md"
    return rel(project, project.annotations_dir / volume / name)


def find_held(
    project: Project,
    language: Language,
    *,
    read: Snapshot,
    unread: Sequence[str],
    borrowed: Borrowed,
) -> tuple[Hold, list[dict]]:
    """What the view must not write, and the private details of it."""
    stop = stop_names(project, language, unread=unread)
    volumes_read = split_by_boundary(project, project.volumes())[0]
    text = read_text(project, language, volumes_read)
    blocked = frozenset(run for run in stop if not text.accepts(run))
    copies = _Copies(project, language)
    lines: dict[tuple[str, str, int], dict] = {}
    entities: set[str] = set()
    summaries: list[tuple[str, str | None]] = []
    summary_details: list[dict] = []

    def check_line(volume: str, chapter: str, line: int) -> None:
        if (volume, chapter, line) in lines:
            return
        rank = _first_blocked(copies.tokens(volume, chapter, line), blocked)
        if rank is not None:
            lines[(volume, chapter, line)] = copies.detail(volume, chapter, line, rank)

    if blocked:
        for entity in read.registry.entities():
            if _first_blocked(words(language, entity.name), blocked) is not None:
                entities.add(entity.handle)
                for _, volume, chapter, line in entity.names:
                    check_line(volume, chapter, line)
            for _, volume, chapter, line in entity.aliases:
                check_line(volume, chapter, line)
            for fact in entity.facts:
                check_line(fact.volume, fact.chapter, fact.line)
        for fact in read.registry.times():
            check_line(fact.volume, fact.chapter, fact.line)
        for volume, story in sorted(borrowed.volumes.items()):
            if _first_blocked(words(language, story), blocked) is not None:
                summaries.append((volume, None))
        for (volume, chapter), events in sorted(borrowed.chapters.items()):
            if _first_blocked(words(language, events), blocked) is not None:
                summaries.append((volume, chapter))
        summary_details = [{"file": _summary_file(project, v, c)} for v, c in summaries]

    ordered = sorted(lines.items(), key=lambda item: (item[0][0], int(item[0][1]), item[0][2]))
    hold = Hold(lines=set(lines), entities=entities, summaries=set(summaries))
    return hold, [*(detail for _, detail in ordered), *summary_details]


# --- the details ----------------------------------------------------------------------------------


def write_details(project: Project, details: list[dict]) -> Path:
    """``build/private/vault/held.json``: the lines held and the summaries left out."""
    data = {
        "format": 1,
        "lines": [d for d in details if "copy" in d],
        "summaries": [d for d in details if "file" in d],
    }
    return write_private(project, HELD_FILE, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def held_counts(details: list[dict]) -> dict[str, int]:
    """The number of lines held, by volume."""
    counts: dict[str, int] = {}
    for detail in details:
        if "copy" in detail:
            volume = detail["copy"].split("/")[1]
            counts[volume] = counts.get(volume, 0) + 1
    return counts


def hold_for(project: Project, read: Snapshot, borrowed: Borrowed) -> tuple[Hold, list[dict]]:
    """``find_held`` with the language of the work and the volumes beyond its boundary."""
    language = get_language(project.language)
    return find_held(
        project, language, read=read, unread=unread_volumes(project), borrowed=borrowed
    )
