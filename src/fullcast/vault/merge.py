"""The merged state of a volume, its merged copies, and reading the vault as of a point.

A merged copy (``vault-store/<vol>/merged/<CC>.md``) is the working extract of its chapter,
byte for byte, as it was when the volume was merged; ``merged.json`` holds numbers and hashes
only, and is written last. A merge is valid when ``merged.json`` exists, each copy of its table
matches its hash, and the chain is the hash of the earlier annotated volumes as they are merged
today. The table of chapters is that of the chapters as they were merged: a chapter annotated
since, or no longer kept, cuts nothing (later checks signal it), and readers read the chapters
of the table.

Readers never take the lock and never read a working extract: they read the merged copies,
volume by volume in order, up to the first annotated volume without a valid merge. A snapshot
is a registry given those copies up to a point, and nothing after it: it opens no file of a
volume later than the point (boundary rule R2), and it is never had by filtering the dates of
a fuller registry.

For each volume up to its point, a snapshot reads the book's list of chapters
(``text/<vol>/chapters.toml``) and the annotations, never the text of a chapter nor
``source/``. So a list of chapters or an annotation that does not read in an earlier volume
makes every reader of the later points raise, with an error that names a path only.

Merging a volume (``merge_volume``) checks its working extracts, in the order of chapters,
against the merged copies of the earlier volumes, and writes nothing at the first error; each
working extract is read once, and the bytes checked are the bytes copied. In a volume already
merged, a line added or changed since its merged copy must carry its ``quote:``
(``missing_quote``). It looks backwards only (boundary rule R2) to check and to write its
problems. Once the volume is merged, it checks again, in silence, the later merged volumes from
their merged copies (never their working extracts): one that passes has its chain rewritten and
nothing else; at the first that does not, it stops, and that volume and those after it are to
merge again. Everything it does with a later volume is under a guard that lets no error of
theirs out (boundary rule R3).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.languages import get_language
from fullcast.project import Project
from fullcast.text.chapters import volume_chapters
from fullcast.vault import VaultError
from fullcast.vault.codes import ERROR, WARNING, Problem
from fullcast.vault.entities import Introduced, Registry
from fullcast.vault.extract import CHAPTER, IDENTITY, Extract, Fact, normal, parse_extract
from fullcast.vault.store import (
    MERGED_DIR,
    VaultLock,
    extract_path,
    handle_key,
    merged_path,
    rel,
    require_vault,
    state_path,
    volume_dir,
)
from fullcast.vault.validate import cast_names, chapter_inputs, chapter_voices, validate_extract

FORMAT = 1
COUNTS = ("extracts", "entities", "facts")
NONE, UNMERGED, NEEDS_MERGE, MERGED = "none", "unmerged", "needs_merge", "merged"

# How long a reader that meets a copy not matching its hash reads again (a merge is writing).
_PATIENCE = 3.0
_POLL = 0.05

# A chapter of a table is named as ``volume_chapters`` names it: digits only. Any other key
# (``../../vol05/merged/01``) would become a path: the state is broken.
_CHAPTER = re.compile(r"[0-9]+")
# No chapter number is longer: a longer key would make a path too long, or an int() refused.
_CHAPTER_DIGITS = 6

# How long a merge waits for the lock of the vault before it refuses.
_LOCK_WAIT = 30.0

_Table = dict[str, str]  # chapter -> sha256 of its merged copy


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _number(volume: str) -> int:
    number = spoilers.volume_number(volume)
    if number is None:
        raise VaultError("invalid volume name: expected vol and a number")
    return number


# -- volumes -------------------------------------------------------------------------------------


def annotated_volumes(project: Project) -> list[str]:
    """The volumes with at least one kept and annotated chapter, in order."""
    return [volume for volume in project.volumes() if volume_chapters(project, volume)]


def _annotated_through(project: Project, limit: int | None) -> list[tuple[str, list[str]]]:
    """The annotated volumes up to number ``limit`` (all with None), with their chapters.

    Only the names of the folders are listed: no volume past ``limit`` is opened.
    """
    found = []
    for volume in project.volumes():
        if limit is not None and _number(volume) > limit:
            continue
        chapters = volume_chapters(project, volume)
        if chapters:
            found.append((volume, chapters))
    return found


# -- the state -----------------------------------------------------------------------------------


_ABSENT = object()  # no merged.json
_BROKEN = object()  # a merged.json that does not read


def _read_state(project: Project, volume: str) -> dict[str, Any] | object:
    try:
        data = json.loads(state_path(project, volume).read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return _ABSENT
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return _BROKEN
    if (
        not isinstance(data, dict)
        or data.get("format") != FORMAT
        or not isinstance(data.get("chain"), str)
        or not isinstance(data.get("chapters"), dict)
        or not all(
            isinstance(k, str)
            and len(k) <= _CHAPTER_DIGITS
            and _CHAPTER.fullmatch(k)
            and isinstance(v, str)
            for k, v in data["chapters"].items()
        )
        # two keys of one chapter ("1" and "01") would give it twice to a reader
        or len({int(k) for k in data["chapters"]}) != len(data["chapters"])
    ):
        return _BROKEN
    return data


def _table(state: dict[str, Any] | object) -> _Table | None:
    return dict(state["chapters"]) if isinstance(state, dict) else None


def _chain_of(prior: list[tuple[str, _Table | None]]) -> str:
    """The hash of the earlier annotated volumes: each name and its table, in order."""
    text = json.dumps([[name, table] for name, table in prior], sort_keys=True)
    return _sha(text.encode("utf-8"))


def _chain(project: Project, volume: str) -> str:
    number = _number(volume)
    prior = [
        (name, _table(_read_state(project, name)))
        for name, _ in _annotated_through(project, number - 1)
    ]
    return _chain_of(prior)


def _read_bytes(path: Path) -> bytes | None:
    """A working extract, or None when it is absent; one that cannot be opened raises."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _read_copy(path: Path) -> bytes | None:
    """A merged copy, or None: a copy that cannot be opened is a copy that is missing."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _in_order(chapters: Iterable[str]) -> list[str]:
    return sorted(chapters, key=lambda c: (int(c), c))


def _valid_copies(
    project: Project, volume: str, state: object, chain: str
) -> dict[str, bytes] | None:
    """The copies of the chapters of the table, in order, when the state is valid against
    ``chain``; None otherwise. Reads the merged copies, never a working extract."""
    if not isinstance(state, dict) or state["chain"] != chain:
        return None
    return _copies_of(project, volume, _table(state) or {})


def _copies_of(project: Project, volume: str, table: _Table) -> dict[str, bytes] | None:
    """The copies of the chapters of a table, in order, each matching its hash; None at the
    first that is missing, cannot be opened or does not match. Does not look at the chain."""
    copies: dict[str, bytes] = {}
    for chapter in _in_order(table):
        data = _read_copy(merged_path(project, volume, chapter))
        if data is None or _sha(data) != table[chapter]:
            return None
        copies[chapter] = data
    return copies


def _statuses(project: Project, limit: int) -> Iterator[tuple[str, str]]:
    """Each annotated volume up to number ``limit``, in order, with its ``merge_status``."""
    prior: list[tuple[str, _Table | None]] = []
    earlier_merged = True
    for name, _chapters in _annotated_through(project, limit):
        state = _read_state(project, name)
        valid = state is not _ABSENT and (
            _valid_copies(project, name, state, _chain_of(prior)) is not None
        )
        if state is _ABSENT:
            yield name, UNMERGED
        else:
            yield name, MERGED if valid and earlier_merged else NEEDS_MERGE
        earlier_merged = earlier_merged and valid
        prior.append((name, _table(state)))


def merge_status(project: Project, volume: str) -> str:
    """``none``, ``unmerged``, ``needs_merge`` or ``merged``; opens no later volume."""
    number = _number(volume)
    for name, status in _statuses(project, number):
        if _number(name) == number:
            return status
    return NONE


def merged_prefix(project: Project) -> list[str]:
    """The annotated volumes, in order, up to the first one that is not ``merged`` (excluded)."""
    prefix: list[str] = []
    prior: list[tuple[str, _Table | None]] = []
    for name, _chapters in _annotated_through(project, None):
        state = _read_state(project, name)
        if _valid_copies(project, name, state, _chain_of(prior)) is None:
            break
        prefix.append(name)
        prior.append((name, _table(state)))
    return prefix


def pending_extracts(project: Project, volume: str) -> list[str]:
    """In a volume that has a ``merged.json``: the chapters whose working extract differs from
    its merged copy, or has none. A working extract that cannot be opened is pending: it
    exists, and nothing says it is its copy."""
    if not state_path(project, volume).is_file():
        return []
    pending = []
    for chapter in volume_chapters(project, volume):
        try:
            working = _read_bytes(extract_path(project, volume, chapter))
        except OSError:
            pending.append(chapter)
            continue
        if working is not None and working != _read_copy(merged_path(project, volume, chapter)):
            pending.append(chapter)
    return pending


def merged_table(project: Project, volume: str) -> dict[str, str] | None:
    """The table of ``merged.json`` (chapter -> hash of its copy); None without a state, or
    when the state is broken. Reads ``merged.json`` only: it says nothing of the validity of
    the merge (that is ``merge_status``)."""
    return _table(_read_state(project, volume))


def dropped_chapters(project: Project, volume: str) -> list[str]:
    """The chapters of the table that are no longer kept or no longer annotated: their copy is
    still read until the next merge. Empty without a table."""
    table = merged_table(project, volume)
    if not table:
        return []
    current = set(volume_chapters(project, volume))
    return [chapter for chapter in _in_order(table) if chapter not in current]


def to_merge_again(project: Project, volume: str) -> bool:
    """The one sense of "to merge again": the state no longer holds (``needs_merge``), or a
    chapter of the table is no longer kept or annotated (a ``none`` volume with a table too)."""
    return merge_status(project, volume) == NEEDS_MERGE or bool(dropped_chapters(project, volume))


# -- writing -------------------------------------------------------------------------------------


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``path`` atomically, these bytes and no other (no newline nor encoding change)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        spoilers.replace_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_state_file(path: Path, text: str) -> None:
    spoilers.atomic_write_text(path, text)


def _stray_copies(project: Project, volume: str, table: _Table) -> list[Path]:
    folder = volume_dir(project, volume) / MERGED_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.md") if p.is_file() and p.stem not in table)


def write_state(
    project: Project,
    volume: str,
    *,
    counts: Mapping[str, int] | None = None,
    contents: Mapping[str, bytes] | None = None,
    chain: str | None = None,
) -> bool:
    """Write the merged copies and ``merged.json`` of a volume, without any check.

    ``contents``: per chapter, the bytes that become its copy; no working extract is read
    again (what was checked is what is written). None: the working extract of each kept and
    annotated chapter is read on the disk. ``chain``: the chain the volume was checked against,
    written as it is (if the earlier volumes moved since, ``merge_status`` sees the volume to
    merge again); None: the chain of the earlier volumes as they are merged now. Copies of
    absent chapters are removed, and ``merged.json`` is written last. If the copies, the table
    and the chain are already these, nothing is rewritten, ``merged_at`` included, and the
    result is False.
    """
    require_vault(project)
    chapters = volume_chapters(project, volume)
    if contents is not None:
        if set(contents) != set(chapters):
            raise ValueError("contents must give every kept and annotated chapter, and no other")
        data = {chapter: bytes(contents[chapter]) for chapter in chapters}
    else:
        data = {}
        for chapter in chapters:
            path = extract_path(project, volume, chapter)
            found = _read_bytes(path)
            if found is None:
                raise VaultError(
                    "{path}: no chapter extract to copy", volume=volume, project=project, path=path
                )
            data[chapter] = found
    numbers = {key: 0 for key in COUNTS}
    if counts is not None:
        if set(counts) - set(COUNTS):
            raise ValueError("unknown count")
        numbers.update({key: int(value) for key, value in counts.items()})
    table = {chapter: _sha(data[chapter]) for chapter in chapters}
    chain = _chain(project, volume) if chain is None else chain
    state = _read_state(project, volume)
    if (
        isinstance(state, dict)
        and _table(state) == table
        and state["chain"] == chain
        and all(_read_copy(merged_path(project, volume, c)) == data[c] for c in chapters)
        and not _stray_copies(project, volume, table)
    ):
        return False
    for chapter in chapters:
        path = merged_path(project, volume, chapter)
        if _read_copy(path) != data[chapter]:
            _atomic_write_bytes(path, data[chapter])
    for stray in _stray_copies(project, volume, table):
        stray.unlink(missing_ok=True)
    record = {
        "format": FORMAT,
        "merged_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chapters": table,
        "counts": numbers,
        "chain": chain,
    }
    _write_state_file(state_path(project, volume), json.dumps(record, indent=2) + "\n")
    return True


def write_chain(project: Project, volume: str, *, chain: str | None = None) -> bool:
    """Rewrite the ``chain`` field of a volume's ``merged.json``, atomically, and nothing else:
    no copy, nor ``chapters``, ``counts`` or ``merged_at``.

    ``chain``: the chain the volume's copies were checked against, written as it is; None: the
    chain of the earlier volumes as they are merged now. False, and nothing written, when the
    chain is already that one; a volume without a readable state raises ``VaultError``.
    """
    require_vault(project)
    state = _read_state(project, volume)
    if not isinstance(state, dict):
        raise VaultError("no merged state whose chain to write")
    chain = _chain(project, volume) if chain is None else chain
    if state["chain"] == chain:
        return False
    state["chain"] = chain
    _write_state_file(state_path(project, volume), json.dumps(state, indent=2) + "\n")
    return True


# -- reading -------------------------------------------------------------------------------------


def _parse(project: Project, volume: str, chapter: str, data: bytes) -> Extract | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    path = rel(project, merged_path(project, volume, chapter))
    extract, _ = parse_extract(text, path=path, volume=volume, chapter=chapter)
    return extract


def _read_copies(
    project: Project, volume: str, patience: float
) -> list[tuple[str, Extract | None]] | None:
    deadline = time.monotonic() + patience
    while True:
        state = _read_state(project, volume)
        if state is _ABSENT:
            return None
        copies = _valid_copies(project, volume, state, _chain(project, volume))
        if copies is not None:
            return [(c, _parse(project, volume, c, data)) for c, data in copies.items()]
        if time.monotonic() >= deadline:
            return None
        time.sleep(_POLL)


def read_copies(
    project: Project, volume: str, *, patience: float = 3.0
) -> list[tuple[str, Extract]] | None:
    """The merged copies of a volume, read without the lock: the chapters of the table of its
    ``merged.json``, in the order of chapters, as they were merged.

    A state that does not hold (a copy that does not match its hash, as when a merge is
    writing; a chain that no longer matches) is read again for ``patience`` seconds, then the
    result is None; so it is at once without ``merged.json``. It does not check that the
    earlier volumes are merged: a result that is not None does not mean "merged" (that is
    ``merge_status``). Never reads a working extract. A copy that does not read as an extract
    (only a store forced by hand holds one) is left out.
    """
    copies = _read_copies(project, volume, patience)
    if copies is None:
        return None
    return [(chapter, extract) for chapter, extract in copies if extract is not None]


@dataclass
class Snapshot:
    """The vault as of a point: a registry given every merged copy up to it, in order.

    ``stopped_before``: the first annotated volume that is not merged and that the point asked
    for would have taken in; None when nothing was left out. ``unreadable``: (volume, chapter)
    of the merged copies the point took in that match their hash but do not read as an
    extract (only a store forced by hand holds one); they are left out.
    """

    registry: Registry
    volumes: tuple[str, ...] = ()
    chapters: tuple[tuple[str, str], ...] = ()
    extracts: dict[tuple[str, str], Extract] = field(default_factory=dict)
    introduced: dict[tuple[str, str], tuple[Introduced, ...]] = field(default_factory=dict)
    carriers: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    stopped_before: str | None = None
    unreadable: tuple[tuple[str, str], ...] = ()


def _snapshot(project: Project, limit: int | None, before: str | None) -> Snapshot:
    """Every merged copy of the volumes up to number ``limit`` (all with None); in volume
    ``limit``, only the chapters before ``before`` when ``before`` is given."""
    require_vault(project)
    language = get_language(project.language)
    snapshot = Snapshot(Registry(handle_key(project), language))
    volumes: list[str] = []
    chapters: list[tuple[str, str]] = []
    unreadable: list[tuple[str, str]] = []
    for volume, names in _annotated_through(project, limit):
        bound = before is not None and _number(volume) == limit

        def due(chapter: str, bound: bool = bound) -> bool:
            return not bound or int(chapter) < int(before or 0)

        copies = _read_copies(project, volume, _PATIENCE)
        if copies is None:
            if any(due(c) for c in names):
                snapshot.stopped_before = volume
            break
        entered = False
        for chapter, extract in copies:
            if not due(chapter):
                continue
            entered = True
            key = (volume, chapter)
            if extract is None:
                unreadable.append(key)
                continue
            voices = chapter_voices(project, volume, chapter)
            path = rel(project, merged_path(project, volume, chapter))
            added = snapshot.registry.add(extract, path=path, voices=voices, alone=False)
            chapters.append(key)
            snapshot.extracts[key] = extract
            snapshot.introduced[key] = added.introduced
            snapshot.carriers[key] = dict(added.carriers)
        if entered:
            volumes.append(volume)
    snapshot.volumes = tuple(volumes)
    snapshot.chapters = tuple(chapters)
    snapshot.unreadable = tuple(unreadable)
    return snapshot


def snapshot_before(project: Project, volume: str, chapter: str | None = None) -> Snapshot:
    """Everything merged strictly before this chapter (the earlier chapters of the same volume
    only if it is merged), or before this volume when ``chapter`` is None."""
    number = _number(volume)
    if chapter is None:
        return _snapshot(project, number - 1, None)
    if not chapter.isdigit():
        raise VaultError("invalid chapter: expected a number")
    return _snapshot(project, number, chapter)


def snapshot_through(project: Project, volume: str | None) -> Snapshot:
    """Everything merged up to the end of this volume; None: everything merged."""
    return _snapshot(project, None if volume is None else _number(volume), None)


# -- checking and merging ------------------------------------------------------------------------


@dataclass
class _Trial:
    """A merge tried without writing: its problems, the bytes it would copy, and the chain of
    the earlier volumes it was checked against."""

    problems: list[Problem]
    contents: dict[str, bytes]
    counts: dict[str, int]
    chain: str


def _volume_path(project: Project, volume: str) -> str:
    return rel(project, volume_dir(project, volume))


def _waiting(project: Project, volume: str, severity: str) -> list[Problem]:
    """``out_of_order`` with the number of earlier annotated volumes not merged; opens none
    after ``volume``."""
    count = sum(1 for _, status in _statuses(project, _number(volume) - 1) if status != MERGED)
    if not count:
        return []
    return [Problem(_volume_path(project, volume), 0, "out_of_order", severity, count)]


def _working_extract(
    project: Project, volume: str, chapter: str
) -> tuple[bytes | None, Extract | None, list[Problem]]:
    """The working extract of a chapter, read once: its bytes, the extract, its problems.

    Absent: ``missing_extract``. One that cannot be opened, or is not UTF-8, is never taken
    for absent: ``bad_header`` on the whole file.
    """
    path = extract_path(project, volume, chapter)
    shown = rel(project, path)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None, None, [Problem(shown, 0, "missing_extract")]
    except OSError:
        return None, None, [Problem(shown, 0, "bad_header")]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data, None, [Problem(shown, 0, "bad_header")]
    extract, problems = parse_extract(text, path=shown, volume=volume, chapter=chapter)
    return data, extract, problems


def _unexpected(project: Project, volume: str, chapters: Iterable[str]) -> list[Problem]:
    """``unexpected_extract`` for each working extract of a chapter not kept or not annotated."""
    folder = volume_dir(project, volume)
    if not folder.is_dir():
        return []
    expected = set(chapters)
    found = [p for p in folder.glob("*.md") if p.is_file() and _CHAPTER.fullmatch(p.stem)]
    return [
        Problem(rel(project, path), 0, "unexpected_extract")
        for path in sorted(found, key=lambda p: (int(p.stem), p.stem))
        if path.stem not in expected
    ]


def _validate(
    registry: Registry,
    project: Project,
    volume: str,
    chapter: str,
    extract: Extract,
    *,
    cast: frozenset[tuple[str, ...]] | None = None,
    alone: bool = False,
) -> list[Problem]:
    """Add one extract to the registry, checked against its text and its annotation."""
    language = get_language(project.language)
    inputs = chapter_inputs(project, volume, chapter, language, cast=cast)
    path = rel(project, extract_path(project, volume, chapter))
    return validate_extract(
        registry, extract, inputs, path=path, language=language, alone=alone
    ).problems


# -- lines changed in an extract already merged --------------------------------------------------

_LINK = re.compile(r"\[\[([^\[\]]*)\]\]")


@dataclass(frozen=True)
class _Line:
    """A line of an extract as the comparison sees it: what must be equal (``shape``), and the
    names it links (``links``: the target first for a fact), compared by the rule of links."""

    number: int
    kind: str  # "fact", "aliases" or "identity"
    shape: tuple[object, ...]
    links: tuple[str | None, ...]


def _fact_line(fact: Fact) -> _Line:
    names: list[str] = []

    def unlinked(match: re.Match[str]) -> str:
        name, bar, shown = match.group(1).partition("|")
        names.append(normal(name))
        return f"[[{bar}{shown}]]"

    text = _LINK.sub(unlinked, fact.text)
    return _Line(fact.line, "fact", (fact.facet, fact.deduced, text), (fact.target, *names))


def _lines_by_section(extract: Extract) -> dict[str, list[_Line]]:
    """The fact, alias and identity lines of each section, by title (``@chapter`` and
    ``@identity`` included), in the order of the file within a section."""
    sections: dict[str, list[_Line]] = {}
    for section in extract.sections:
        lines: list[_Line] = []
        if section.aliases_line is not None:
            lines.append(_Line(section.aliases_line, "aliases", section.aliases, ()))
        sections[section.name] = lines + [_fact_line(fact) for fact in section.facts]
    sections[CHAPTER] = [_fact_line(fact) for fact in extract.times]
    sections[IDENTITY] = [
        _Line(ident.line, "identity", (ident.op,), (ident.left, ident.right))
        for ident in extract.identities
    ]
    return sections


def _same_line(old: _Line, new: _Line, gone: set[str]) -> bool:
    """The same line: same kind and shape, and each link the same name, or an old name that is
    a title gone from the working extract."""
    return (
        old.kind == new.kind
        and old.shape == new.shape
        and len(old.links) == len(new.links)
        and all(
            a == b or (a is not None and b is not None and a in gone)
            for a, b in zip(old.links, new.links, strict=True)
        )
    )


def changed_lines(working: Extract, merged: Extract) -> list[int]:
    """The lines of the working extract (facts, aliases, identities) added or changed since its
    merged copy, in order.

    Sections are paired by their title. A line is unchanged when the copy has the same line in
    the section of the same title, or in a section whose title is gone from the working extract;
    each line of the copy answers for one line only (of two lines alike, one may be new). Two
    links are the same when they have the same name, or when the old name is a title gone. A
    line removed is no line of the working extract: it asks nothing.
    """
    old = _lines_by_section(merged)
    new = _lines_by_section(working)
    gone = set(old) - set(new)
    pools = {title: list(lines) for title, lines in old.items()}
    changed: list[int] = []
    for title, lines in new.items():
        for line in lines:
            if not _take(pools, [title, *sorted(gone)], line, gone):
                changed.append(line.number)
    return sorted(changed)


def _take(pools: dict[str, list[_Line]], titles: list[str], line: _Line, gone: set[str]) -> bool:
    for title in titles:
        pool = pools.get(title, [])
        for index, old in enumerate(pool):
            if _same_line(old, line, gone):
                del pool[index]
                return True
    return False


def _quoted_lines(extract: Extract) -> set[int]:
    lines = {s.aliases_line for s in extract.sections if s.aliases_quote is not None}
    lines |= {f.line for s in extract.sections for f in s.facts if f.quote is not None}
    lines |= {f.line for f in extract.times if f.quote is not None}
    lines |= {i.line for i in extract.identities if i.quote is not None}
    return {line for line in lines if line is not None}


def _missing_quotes(project: Project, volume: str, chapter: str, extract: Extract) -> list[Problem]:
    """``missing_quote`` on each line added or changed since the merged copy of the chapter
    that has no ``quote:`` line. Reads the state and the copy of this chapter of this volume
    only.

    A chapter the table of ``merged.json`` does not name (never merged, or no state) asks no
    quote. One it names whose copy does not read as an extract (missing, cannot be opened, not
    UTF-8, refused by the reader) has every line of its working extract counted as changed.
    With a broken state, the copy is compared when it reads as an extract, else nothing is
    asked.
    """
    state = _read_state(project, volume)
    if state is _ABSENT:
        return []
    table = _table(state)
    named = table is not None and chapter in table
    if table is not None and not named:
        return []
    data = _read_copy(merged_path(project, volume, chapter))
    copy = None if data is None else _parse(project, volume, chapter, data)
    if copy is None:
        if not named:
            return []
        copy = replace(extract, sections=(), unnamed=(), times=(), identities=())
    quoted = _quoted_lines(extract)
    path = rel(project, extract_path(project, volume, chapter))
    return [
        Problem(path, line, "missing_quote")
        for line in changed_lines(extract, copy)
        if line not in quoted
    ]


def _born(registry: Registry, known: Iterable[str]) -> int:
    """The entities of the registry that are none of ``known`` (handles of before), nor one
    that a ``same`` joined to one of them."""
    kept = {entity.handle for entity in map(registry.get, known) if entity is not None}
    return sum(1 for entity in registry.entities() if entity.handle not in kept)


def _trial(project: Project, volume: str) -> _Trial:
    """Every working extract of the volume, in the order of chapters, checked against what is
    merged before it (``alone=False``); nothing is written, no later volume is opened.

    Counts are the volume's own: its extracts, the entities it gives birth to, the fact lines
    of its extracts (times of ``## @chapter`` left out).
    """
    require_vault(project)
    chain = _chain(project, volume)
    problems = _waiting(project, volume, ERROR)
    chapters = volume_chapters(project, volume)
    registry = snapshot_before(project, volume).registry
    known = [entity.handle for entity in registry.entities()]
    cast = cast_names(project, get_language(project.language))
    contents: dict[str, bytes] = {}
    facts = 0
    for chapter in chapters:
        data, extract, found = _working_extract(project, volume, chapter)
        problems += found
        if data is not None:
            contents[chapter] = data
        if extract is None:
            continue
        facts += sum(len(section.facts) for section in extract.sections)
        checked = _validate(registry, project, volume, chapter, extract, cast=cast)
        checked += _missing_quotes(project, volume, chapter, extract)
        problems += sorted(checked, key=lambda problem: problem.line)
    problems += _unexpected(project, volume, chapters)
    counts = {"extracts": len(contents), "entities": _born(registry, known), "facts": facts}
    return _Trial(problems, contents, counts, chain)


def _numbered(paths: Iterable[Path]) -> set[str]:
    """The names of these files that are chapter numbers: digits only, and not too long."""
    return {
        p.stem
        for p in paths
        if _CHAPTER.fullmatch(p.stem) and len(p.stem) <= _CHAPTER_DIGITS and p.is_file()
    }


def _chapter_named(project: Project, volume: str, chapter: str) -> str:
    """The chapter as the volume names it, when ``chapter`` is the number of exactly one
    chapter of the text, annotated chapter or working extract on the disk (``4`` for ``04``);
    else ``chapter`` itself. Only names of digits are taken."""
    known = set(volume_chapters(project, volume, checking=True))
    known |= _numbered((project.annotations_dir / volume).glob("*.json"))
    known |= _numbered(volume_dir(project, volume).glob("*.md"))
    same = [c for c in known if int(c) == int(chapter)]
    return same[0] if len(same) == 1 else chapter


def check_volume(project: Project, volume: str, *, chapter: str | None = None) -> list[Problem]:
    """Check a volume as a merge would (a dry run), or one working extract alone; writes nothing.

    Without ``chapter``: every working extract of the volume, in order, against the merged
    volumes before it, with ``out_of_order``, ``missing_extract`` and ``unexpected_extract``.
    With ``chapter``: that extract alone (``alone=True``), against what is merged before the
    volume, or before the first earlier annotated volume that is not merged; ``out_of_order``
    is then only a warning: a chapter reviewer is never stopped by a vault that lags behind.
    A chapter is found by its number (``1`` is ``01``); a chapter that is not kept and
    annotated, whether its extract exists or not, is ``unexpected_extract``. In a volume
    already merged, both ask the ``quote:`` of each line added or changed since the merged copy
    of its chapter (``missing_quote``).
    """
    if chapter is None:
        return _trial(project, volume).problems
    if not _CHAPTER.fullmatch(chapter) or len(chapter) > _CHAPTER_DIGITS:
        raise VaultError("invalid chapter: expected a number")
    require_vault(project)
    problems = _waiting(project, volume, WARNING)
    chapter = _chapter_named(project, volume, chapter)
    if chapter not in volume_chapters(project, volume):
        path = extract_path(project, volume, chapter)
        return problems + [Problem(rel(project, path), 0, "unexpected_extract")]
    _data, extract, found = _working_extract(project, volume, chapter)
    problems += found
    if extract is None:
        return problems
    registry = snapshot_before(project, volume).registry
    checked = _validate(registry, project, volume, chapter, extract, alone=True)
    checked += _missing_quotes(project, volume, chapter, extract)
    return problems + sorted(checked, key=lambda problem: problem.line)


@dataclass
class MergeReport:
    """What ``merge_volume`` did.

    ``merged``: the merge was not refused (False: nothing was written, and ``problems`` holds
    every error). ``later_still_merged`` and ``later_to_merge_again``: the later volumes, after
    the merge and its revalidation, that are ``merged`` and not to merge again, and those to
    merge again (``to_merge_again``); a later volume never merged is in neither. The command
    applies the boundary to these two lists.
    """

    merged: bool
    problems: list[Problem]
    extracts: int
    entities: int
    facts: int
    later_still_merged: list[str] = field(default_factory=list)
    later_to_merge_again: list[str] = field(default_factory=list)


# Any error raised while reading a later volume: none comes out (boundary rule R3), whatever
# its type (a field of the wrong type in an annotation raises TypeError, a file nested too
# deep RecursionError). Never BaseException: an interruption goes through.
_GUARDED = Exception


def _later(project: Project, volume: str) -> tuple[list[str], list[str]]:
    """The later volumes still merged, and those to merge again.

    No error raised while reading a later volume ever comes out (its text could carry the path
    of an unread volume, boundary rule R3): a volume for which one is raised is to merge again
    if it has a table (in neither list if even its table cannot be read). An interruption
    goes through.
    """
    number = _number(volume)
    still: list[str] = []
    again: list[str] = []
    for name in project.volumes():
        if _number(name) <= number:
            continue
        try:
            if to_merge_again(project, name):
                again.append(name)
            elif merge_status(project, name) == MERGED:
                still.append(name)
        except _GUARDED:
            try:
                table = merged_table(project, name)
            except _GUARDED:
                table = None
            if table is not None:
                again.append(name)
    return still, again


def _table_copies(project: Project, volume: str, table: _Table) -> list[tuple[str, Extract]] | None:
    """The merged copies of a table, each read as an extract, without waiting and without
    looking at the chain; None when one is missing, does not match or does not read."""
    copies = _copies_of(project, volume, table)
    if copies is None:
        return None
    found: list[tuple[str, Extract]] = []
    for chapter, data in copies.items():
        extract = _parse(project, volume, chapter, data)
        if extract is None:
            return None
        found.append((chapter, extract))
    return found


def _revalidate(project: Project, volume: str) -> None:
    """Check again, in silence, the later merged volumes, once ``volume`` is merged.

    In order, a later volume without a kept and annotated chapter is skipped; the first one
    without a readable ``merged.json`` stops it. Each volume reached is checked from its merged
    copies (the chapters of its table, never its working extracts) against the merged volumes
    before it (``alone=False``); when all of them pass, its chain alone is rewritten
    (``write_chain``), with the chain it was checked against. At the first volume that does
    not pass, or on any error raised while reading one (any ``Exception``: an interruption
    goes through), it stops: that volume and those after it keep their chain and are to merge
    again. Nothing it learns comes out: no problem, no error, no message.
    """
    number = _number(volume)
    later = [name for name in project.volumes() if _number(name) > number]
    if not later:
        return
    # the merged volumes up to this one: their registry, and the chain they make
    prior = [(name, merged_table(project, name)) for name, _ in _annotated_through(project, number)]
    snapshot = snapshot_through(project, volume)
    if snapshot.stopped_before is not None:
        return
    registry = snapshot.registry
    cast = cast_names(project, get_language(project.language))
    for name in later:
        try:
            if not volume_chapters(project, name):
                continue
            table = merged_table(project, name)
            copies = None if table is None else _table_copies(project, name, table)
            if table is None or copies is None:
                return
            chain = _chain_of(prior)
            for chapter, extract in copies:
                found = _validate(registry, project, name, chapter, extract, cast=cast)
                if any(problem.severity == ERROR for problem in found):
                    return
            write_chain(project, name, chain=chain)
        except _GUARDED:
            return
        prior.append((name, table))


def merge_volume(project: Project, volume: str) -> MergeReport:
    """Merge a volume, under the lock of the vault: all or nothing.

    The same checks as ``check_volume`` without a chapter; at the first error nothing is
    written and every problem is returned. Each working extract is read once, in bytes: the
    text of those bytes is what is checked, and those bytes are what ``write_state`` copies (an
    extract changed on the disk meanwhile stays pending). Merging again a merged volume
    rewrites nothing. A volume with no kept and annotated chapter left loses its copies and
    keeps an empty table; with neither copies nor table, nothing is written. The volume is
    written against the chain its trial was checked against. Once it is merged, whether
    anything was written or not, the later merged volumes are checked again in silence
    (``_revalidate``): only their chain may be rewritten, and none of their problems is
    returned.
    """
    require_vault(project)
    with VaultLock(project).held(wait=_LOCK_WAIT):
        trial = _trial(project, volume)
        report = MergeReport(
            merged=False,
            problems=trial.problems,
            extracts=trial.counts["extracts"],
            entities=trial.counts["entities"],
            facts=trial.counts["facts"],
        )
        if any(problem.severity == ERROR for problem in trial.problems):
            return report
        if _chain(project, volume) != trial.chain:
            # an earlier volume changed during the trial (annotations are not under the
            # lock): the volume was not checked against the chain it would be written with
            report.problems = [
                Problem(_volume_path(project, volume), 0, "out_of_order"),
                *trial.problems,
            ]
            return report
        if trial.contents or merged_table(project, volume) or _stray_copies(project, volume, {}):
            write_state(
                project, volume, counts=trial.counts, contents=trial.contents, chain=trial.chain
            )
        report.merged = True
        _revalidate(project, volume)
        report.later_still_merged, report.later_to_merge_again = _later(project, volume)
    return report
