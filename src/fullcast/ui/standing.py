"""Where a volume stands by what exists on the disk, whatever made it: its takes made out of
those planned, its chapters assembled and mixed, its book, the copy in the library. The
events of ``produce`` say how a run went; they say nothing of a volume another tool made, or
of what a run left behind.

Counts, booleans and fixed words only (``Label``): the same for a volume past the boundary,
except that nothing is ever planned from its text here.

Two things are too slow for an answer, and are looked at in threads of their own; an answer
gives what is known so far, and says when that is nothing yet:

- **The plan of a volume** that has no recorded one (``build/produce/<vol>.plan.json``), or one
  older than what it was made from: planned in memory, kept under the times of its sources.
- **The library** (``output_dir``), often a network drive: a missing one holds a ``stat`` for
  twenty seconds. One look at the drive, then one per book, at most every ``LOOK_EVERY``.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.assembly import m4b
from fullcast.assembly.chapter import CHAPTERS_DIR, chapter_path, timeline_path
from fullcast.engine.keys import TAKES_DIR
from fullcast.produce_state import STATE_DIR
from fullcast.project import Project
from fullcast.spoilers import FullcastError, Label

GIVE_WAY = 0.005  # seconds between two looks while a request is being answered
LOOK_EVERY = 15.0  # seconds between two looks at the library
PATIENCE = 8.0  # seconds after which a library that does not answer is said unreachable
CLOCK_SLACK_NS = 2 * 10**9  # two clocks: the library's machine dates its own files

Keys = Mapping[str, frozenset[str]]  # the keys of a volume's takes, by chapter

# how much is known of the takes planned
KNOWN, CHECKING, UNKNOWN = Label("known"), Label("checking"), Label("unknown")
# the library's book beside the one of ``build/m4b/``
NONE, SAME, OLDER, NEWER = Label("none"), Label("same"), Label("older"), Label("newer")
UNREACHABLE = Label("unreachable")
IN_LIBRARY = (SAME, OLDER, NEWER)


def _listing(folder: Path) -> dict[str, int]:
    """The files of ``folder`` with their modification times, in one read of the folder."""
    try:
        with os.scandir(folder) as entries:
            return {entry.name: entry.stat().st_mtime_ns for entry in entries}
    except OSError:
        return {}


# -- the takes ------------------------------------------------------------------------------

_lock = threading.Lock()
_made: dict[str, tuple[Any, frozenset[str]]] = {}


def takes_made(project: Project) -> frozenset[str]:
    """The keys of the takes stored whole, for the whole work: the folder is listed once, and
    again when a take came or went. The record is written last (``engine.cache``)."""
    folder = Path(project.root) / TAKES_DIR
    stamp = filememo.stamp(folder)  # before the listing
    if stamp is None:
        return frozenset()
    with _lock:
        kept = _made.get(str(folder))
        if kept is None or kept[0] != stamp:
            names = os.listdir(folder)
            records = {n.removesuffix(".transcript.json") for n in names
                       if n.endswith(".transcript.json")}  # fmt: skip
            sounds = {n.removesuffix(".wav") for n in names if n.endswith(".wav")}
            kept = _made[str(folder)] = (stamp, frozenset(sounds & records))
        return kept[1]


def read_plan(path: Path) -> Keys | None:
    """The takes of a recorded plan, by chapter; None when it cannot be read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(chapter["chapter"]): frozenset(str(take[0]) for take in chapter["takes"])
                for chapter in data["chapters"]}  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def all_keys(keys: Keys) -> frozenset[str]:
    """A take said in two chapters counts once."""
    return frozenset().union(*keys.values())


@dataclass(frozen=True)
class _Work:
    project: Project
    volume: str
    chapters: tuple[str, ...]
    stamp: tuple[Any, ...]
    at_work: Callable[[], bool]


_plans: dict[tuple[str, str], tuple[Any, Keys | None]] = {}
_asked: dict[tuple[str, str], _Work] = {}
_planning = False


def _sources(project: Project, volume: str, chapters: Iterable[str]) -> tuple[Any, ...]:
    """What a volume's plan is made from: the rules (``takes_api``), each annotation; and the
    state of its last run, after which it is looked at again (a reference put in its place
    changes none of those files, and a plan made again the same is not written again)."""
    from fullcast.ui import takes_api

    folder = project.annotations_dir / volume
    return (takes_api._rules_stamp(project, volume),
            filememo.stamp(Path(project.root) / STATE_DIR / f"{volume}.json"),
            tuple((c, filememo.stamp(folder / f"{c}.json")) for c in chapters))  # fmt: skip


def _is_older(plan: Path, project: Project, volume: str, chapters: Iterable[str]) -> bool:
    """Whether something the recorded plan was made from changed after it. A plan made again
    the same is not written again: older says nothing more than to look."""
    from fullcast.ui import takes_api

    recorded = filememo.stamp(plan)
    folder = project.annotations_dir / volume
    files = (*takes_api.rules_files(project, volume), *(folder / f"{c}.json" for c in chapters))
    stamps = [filememo.stamp(path) for path in files]
    return recorded is None or any(s is not None and s[1] > recorded[1] for s in stamps)


def _plan_all(busy: Callable[[], bool]) -> None:
    global _planning
    while True:
        with _lock:
            if not _asked:
                _planning = False
                return
            key = next(iter(_asked))
            work = _asked[key]
        held = work.at_work()  # something started since: asked again once it has ended
        keys = None if held else _plan(work, busy)
        with _lock:
            if not held:
                _plans[key] = (work.stamp, keys)
            if _asked.get(key) is work:
                del _asked[key]


def _plan(work: _Work, busy: Callable[[], bool]) -> Keys | None:
    """The takes of the volume as it would be planned now; None when a chapter cannot be."""
    from fullcast.ui import takes_api, warmup

    found = {}
    try:
        with filememo.keeping():
            planner = takes_api.Planner(work.project, work.volume)
            for name in work.chapters:
                for step in warmup.lines(work.project, work.volume, name):
                    while busy():
                        time.sleep(GIVE_WAY)
                    step()
                chapter = takes_api.load_chapter(work.project, work.volume, name)
                found[name] = frozenset(planner.readings(chapter))
                if not found[name]:
                    return None
    except Exception:  # noqa: BLE001 - `fullcast check` says what is wrong with the volume
        return None
    return found


def _plan_now(project: Project, volume: str, chapters: tuple[str, ...], plannable: bool,
              busy: Callable[[], bool],
              at_work: Callable[[], bool]) -> tuple[Label, Keys | None]:  # fmt: skip
    """The volume planned from its files as they are, or what was known of it last until the
    thread has planned it again (asked only when ``plannable``)."""
    global _planning
    key = (str(project.root), volume)
    stamp = _sources(project, volume, chapters)
    with _lock:
        kept = _plans.get(key)
        fresh = kept is not None and kept[0] == stamp
        if plannable and not fresh:
            waiting = _asked.get(key)
            if waiting is None or waiting.stamp != stamp:
                _asked[key] = _Work(project, volume, chapters, stamp, at_work)
            if not _planning:
                _planning = True
                threading.Thread(target=_plan_all, args=(busy,), daemon=True).start()
    if kept is None or not fresh:
        return CHECKING, None if kept is None else kept[1]
    return (UNKNOWN if kept[1] is None else KNOWN), kept[1]


def _planned(project: Project, volume: str, chapters: tuple[str, ...], recorded: Keys | None,
             plannable: bool, busy: Callable[[], bool],
             at_work: Callable[[], bool]) -> tuple[Label, Keys | None]:  # fmt: skip
    """How much is known of the takes planned, and these. Until a plan older than its sources
    is looked at, its takes are given as being checked; when the volume can no longer be
    planned, none are."""
    if recorded is not None and not chapters:
        return KNOWN, recorded
    if recorded is not None and set(chapters) <= set(recorded):
        recorded = {c: recorded[c] for c in chapters}
        plan = Path(project.root) / STATE_DIR / f"{volume}.plan.json"
        if not _is_older(plan, project, volume, chapters):
            return KNOWN, recorded
    else:
        recorded = None  # chapters annotated since: it does not say what is planned
    if not chapters:
        return KNOWN, {}  # nothing annotated yet: nothing to make
    known, keys = _plan_now(project, volume, chapters, plannable, busy, at_work)
    if known == CHECKING and keys is None:
        keys = recorded
        if keys is None and not plannable:
            return UNKNOWN, None
    return known, keys


# -- the chapters ---------------------------------------------------------------------------

_mixes: dict[tuple[str, str], tuple[Any, int | None]] = {}


def _to_mix(project: Project, volume: str, chapters: tuple[str, ...]) -> int | None:
    """How many of ``chapters`` have a music source (``mixes.volume_sources``); None when a
    plan of the music cannot be read."""
    from fullcast.music import mixes, paths

    if not paths.has_music(project):
        return 0
    bookends = paths.bookends_plan_path(project, volume)
    stamp = (chapters, *(filememo.stamp(p) for p in
                         (bookends.parent, bookends, paths.bookends_path(project))))  # fmt: skip
    key = (str(project.root), volume)
    with _lock:
        kept = _mixes.get(key)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    try:
        count = len(mixes.volume_sources(project, volume, chapters))
    except (FullcastError, OSError, ValueError):
        count = None
    with _lock:
        _mixes[key] = (stamp, count)
    return count


def _chapters(project: Project, volume: str, *, checking: bool) -> tuple[str, ...]:
    from fullcast.text.chapters import volume_chapters

    try:
        return tuple(volume_chapters(project, volume, checking=checking))
    except (FullcastError, OSError, ValueError):  # ``fullcast check`` says why
        return ()


# -- the library ----------------------------------------------------------------------------


class _Library:
    """The books of one library as last seen. One look at a time, in a thread of its own."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[Path, tuple[int, int] | Label] = {}
        self._begun = self._ended = 0.0
        self._looking = False

    def look(self, paths: Iterable[Path]) -> None:
        """See ``paths`` again, unless it was done lately; never waits."""
        paths = tuple(paths)
        with self._lock:
            fresh = time.monotonic() - self._ended < LOOK_EVERY and self._ended > 0
            if self._looking or (fresh and all(p in self._seen for p in paths)) or not paths:
                return
            self._looking, self._begun = True, time.monotonic()
        threading.Thread(target=self._look, args=(paths,), daemon=True).start()

    def _look(self, paths: tuple[Path, ...]) -> None:
        try:  # the drive or the share itself: an absent one is waited for once only
            os.stat(paths[0].absolute().anchor)
            seen = {path: self._stat(path) for path in paths}
        except OSError:
            seen = dict.fromkeys(paths, UNREACHABLE)
        with self._lock:
            self._seen.update(seen)
            self._looking, self._ended = False, time.monotonic()

    @staticmethod
    def _stat(path: Path) -> tuple[int, int] | Label:
        try:
            found = path.stat()
        except FileNotFoundError as error:
            # Windows also calls so a network path that is gone (53, 67): only 2 and 3 are
            # a file or a folder that is not there
            return NONE if getattr(error, "winerror", None) in (None, 2, 3) else UNREACHABLE
        except OSError:
            return UNREACHABLE
        return found.st_size, found.st_mtime_ns

    def made_at(self, path: Path) -> int | None:
        """When the library's book at ``path`` was made (ns), as last seen."""
        with self._lock:
            seen = self._seen.get(path)
        return seen[1] if isinstance(seen, tuple) else None

    def book(self, path: Path, made: tuple[int, ...] | None) -> Label:
        """The library's book at ``path`` beside the one made here (size and time, or None)."""
        with self._lock:
            seen = self._seen.get(path)
            slow = self._looking and time.monotonic() - self._begun > PATIENCE
        if slow:
            return UNREACHABLE
        if seen is None:
            return CHECKING
        if isinstance(seen, Label):
            return seen
        if made is None:
            return NEWER
        if seen[1] < made[1] - CLOCK_SLACK_NS:
            return OLDER
        return SAME if seen[0] == made[0] else NEWER


_libraries: dict[str, _Library] = {}


def look_at_library(project: Project, volumes: Iterable[str]) -> None:
    """Have the library's books of ``volumes`` looked at, in one go."""
    if project.output_dir is None:
        return
    paths = [path for v in volumes if (path := m4b.library_path(project, v)) is not None]
    _library(project).look(paths)


def _library(project: Project) -> _Library:
    with _lock:
        return _libraries.setdefault(str(project.output_dir), _Library())


# -- the whole ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Standing:
    word: Label  # the furthest thing that exists (``_furthest``)
    exists: dict[str, Any]  # the counts
    complete: bool  # the book, with all that is planned made, assembled, mixed, older than it
    # made, stale, library (a word, or None without a library), what is known of the two files
    book: dict[str, Any]


def _date(time_ns: int | None) -> str | None:
    if time_ns is None:
        return None
    return datetime.fromtimestamp(time_ns / 10**9, UTC).isoformat(timespec="seconds")


def _seconds(book: Path) -> float | None:
    """How long the book lasts, read once from its header."""
    return filememo.read("m4b.seconds", book, lambda: m4b.book_seconds(book))


def _furthest(exists: Mapping[str, Any], made: bool, library: Label | None) -> Label:
    if made:
        return Label("book")
    for field, word in (("mixed", "mixed"), ("assembled", "assembled"), ("made", "takes")):
        if exists[field]:
            return Label(word)
    if library in IN_LIBRARY:
        return Label("library")
    return exists["plan"] if exists["planned"] is None else Label("empty")


def standing(project: Project, volume: str, recorded: Keys | None, *, plannable: bool,
             busy: Callable[[], bool] = lambda: False,
             at_work: Callable[[], bool] = lambda: False) -> Standing:  # fmt: skip
    """What exists of ``volume``. ``recorded``: its recorded plan; ``plannable``: it may be
    planned from its text when that plan does not do (never past the boundary, nor while
    anything of the work is at work); ``busy``: whether a request is being answered (the thread
    gives way); ``at_work``: whether something of the work is at work now (the thread asks it
    before it plans a volume)."""
    root = Path(project.root)
    files = _listing(root / CHAPTERS_DIR / volume)
    annotated = _chapters(project, volume, checking=False)
    names = _chapters(project, volume, checking=True) or tuple(
        sorted(n[:-4] for n in files if n.endswith(".wav") and n[:-4].isdigit())
    )
    assembled = [
        c for c in names
        if (audio := chapter_path(root, volume, c)).name in files
        and timeline_path(audio).name in files
    ]  # fmt: skip
    # a mix older than its chapter is the mix of another one
    mixed = [c for c in assembled if f"{c}.mix.json" in files
             and files.get(f"{c}.mix.flac", 0) >= files[f"{c}.wav"]]  # fmt: skip
    plan, keys = _planned(project, volume, annotated, recorded, plannable, busy, at_work)
    done = takes_made(project)
    exists = {
        "plan": plan,
        "planned": None if keys is None else len(all_keys(keys)),
        "made": None if keys is None else len(all_keys(keys) & done),
        "chapters": len(names),
        "annotated": len(annotated),
        "assembled": len(assembled),
        "to_mix": _to_mix(project, volume, names),
        "mixed": len(mixed),
    }
    book = filememo.stamp(m4b.book_path(project, volume))
    stale = book is not None and any(
        time_ns > book[1] for name, time_ns in files.items() if name.endswith((".wav", ".flac"))
    )
    target = m4b.library_path(project, volume)
    library = None if target is None else _library(project).book(target, book)
    complete = (
        book is not None
        and not stale
        and plan == KNOWN
        and exists["made"] == exists["planned"]
        and len(assembled) == len(names)
        and exists["to_mix"] is not None
        and len(mixed) >= exists["to_mix"]
    )
    return Standing(
        word=_furthest(exists, book is not None, library),
        exists=exists,
        complete=complete,
        book={
            "made": book is not None,
            "stale": stale,
            "seconds": None if book is None else _seconds(m4b.book_path(project, volume)),
            "size": None if book is None else book[0],
            "made_at": None if book is None else _date(book[1]),
            "library": library,
            "library_at": _date(_library(project).made_at(target))
            if target is not None and library in IN_LIBRARY
            else None,
        },
    )
