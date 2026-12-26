"""The voice distances of every take of a project, and the bounds they give (``voice_bounds``).

A take's record keeps its voice's distances and the print of the references they were measured
against (``quality.transcript.VoiceDistances``), never the name of its voice: the takes of the
whole project are grouped by print, and a voice of the cast finds its own by the print of the
references it has now (``voice_centre.current_print``).

**Index.** Reading tens of thousands of small files takes a while: ``build/cache/
voice_distances.json`` keeps, per take key, the size and time of its record with the distance,
seconds and print found there (nothing for a record without distances). It holds no name and
no text, and is only a cache: deleted or broken, it is made again. Each look lists the folder of
the takes once and reads only the records that are new or changed.

**In a command** the first look brings the index up to date and writes it, saying so first when
it has many records to read (``ANNOUNCED_FROM``); the bounds then stay the same for the whole of
the work that asked (``VolumeBounds``). **In the page** (a
``filememo.keeping`` block) nothing waits and nothing is written: a thread looks, at most every
``LOOK_EVERY`` seconds, and until it has, the answer is the one before, or no bound at all.
The one before includes the one of the server before, when the work has an index
(``filememo.recall``): the server then looks at the takes itself as it starts
(``hold``, ``adopt``).

Standard library only.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import zlib
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.quality.transcript import (
    TRANSCRIPT_SUFFIX,
    VOICE_FIELD,
    VoiceDistances,
    voice_distances_of,
)
from fullcast.quality.voice_bounds import VoiceBound, voice_bounds
from fullcast.quality.voice_centre import current_print
from fullcast.spoilers import FullcastError, atomic_write_text

INDEX_FILE = Path("build") / "cache" / "voice_distances.json"
INDEX_FORMAT = 1
READERS = 8  # records read at once: thousands of small files, a disk's wait each
ANNOUNCED_FROM = 2000  # records to read, about two seconds on a cold disk: fewer go unsaid
LOOK_EVERY = 30.0  # seconds between two looks of the page's server

_BOUNDS = "voice bounds"  # the kind of the bounds in the index
_MARK = f'"{VOICE_FIELD}"'.encode("ascii")


@dataclass(frozen=True)
class History:
    """``entries``: per take key, ``[size, mtime_ns]`` of its record, then ``distance,
    seconds, print`` when it has them. ``bounds``: per print. ``token``: changes with the
    bounds that are a voice's own; 0 when there is none."""

    stamp: Any = None  # of the folder of the takes, before it was listed
    entries: dict[str, list] = field(default_factory=dict)
    bounds: dict[str, VoiceBound] = field(default_factory=dict)
    token: int = 0


_kept: dict[str, History] = {}
_looked: dict[str, float] = {}  # when the page's last look began
_looking: set[str] = set()
_lock = threading.Lock()  # of the three above
_work = threading.Lock()  # one look at a time


def history(root: Path) -> History | None:
    """The history of the project in ``root``, up to date in a command; in the page, as last
    looked at (None: not yet)."""
    key = str(root)
    stamp = filememo.stamp_of(_takes_dir(root))
    if not filememo.active():
        with _work:
            kept = _kept.get(key)
            if kept is None or kept.stamp != stamp:
                kept = _look(Path(root), save=True)
            return kept
    if key not in _kept and (before := _recall(root)) is not None:
        with _lock:
            _kept.setdefault(key, before)
    with _lock:
        kept = _kept.get(key)
        due = time.monotonic() - _looked.get(key, -LOOK_EVERY) >= LOOK_EVERY
        if (kept is None or kept.stamp != stamp) and due and key not in _looking:
            _looking.add(key)
            _looked[key] = time.monotonic()
            threading.Thread(target=_look_aside, args=(Path(root),), daemon=True).start()
    return kept


def token(root: Path) -> int:
    """``History.token`` of the project now (0: no voice has a bound of its own, or not known
    yet): what an answer kept under it depends on."""
    found = history(root)
    return 0 if found is None else found.token


def _look_aside(root: Path) -> None:
    try:
        with _work:
            _look(root, save=False)
    finally:
        with _lock:
            _looking.discard(str(root))


def hold(root: Path) -> None:
    """The page's server lists the takes itself as it starts (``ui.take_records.look``): no other
    look begins until ``release``, and the bounds are meanwhile those the index holds."""
    with _lock:
        _looking.add(str(root))


def release(root: Path) -> None:
    with _lock:
        _looking.discard(str(root))


def adopt(root: Path, stamp: Any, entries: dict[str, list], *, changed: bool) -> None:
    """Take what the server's own look found: ``entries`` as of ``stamp``; ``changed``: they
    are not those the index held."""
    before = _recall(root)
    if before is not None and before.stamp == stamp and not changed:
        made = History(stamp, entries, before.bounds, before.token)
    else:  # another stamp: a row may have been kept after the bounds were
        made = _history(stamp, entries)
        _remember(root, made)
    with _lock:
        _kept[str(root)] = made


def _recall(root: Path) -> History | None:
    """The bounds as the server before knew them, without the entries they come from."""
    found = filememo.recall(root, _BOUNDS, "", 0)
    if found is filememo.MISSING:
        return None
    stamp, bounds, own = found
    return History(stamp, {}, bounds, own)


def _remember(root: Path, made: History) -> None:
    filememo.remember(root, _BOUNDS, "", 0, (made.stamp, made.bounds, made.token))


def _takes_dir(root: Path) -> Path:
    from fullcast.engine.keys import TAKES_DIR

    return Path(root) / TAKES_DIR


def _look(root: Path, *, save: bool) -> History:
    """List the takes, read the records that changed, and keep what they give."""
    folder = _takes_dir(root)
    stamp = filememo.stamp_of(folder)  # before the listing: a take stored meanwhile is seen next
    kept = _kept.get(str(root))
    known = (kept.entries if kept is not None else None) or _read_index(root)
    entries: dict[str, list] = {}
    fresh: list[tuple[str, int, int]] = []
    with contextlib.suppress(OSError), os.scandir(folder) as listed:
        for item in listed:
            if not item.name.endswith(TRANSCRIPT_SUFFIX):
                continue
            key = item.name[: -len(TRANSCRIPT_SUFFIX)]
            try:
                seen = item.stat()
            except OSError:
                continue  # gone since the listing
            old = known.get(key)
            if old is not None and old[0] == seen.st_size and old[1] == seen.st_mtime_ns:
                entries[key] = old
            else:
                fresh.append((key, seen.st_size, seen.st_mtime_ns))
    changed = bool(fresh) or len(entries) != len(known)
    if save and len(fresh) >= ANNOUNCED_FROM:
        print(
            f"note: reading the voice distances of {len(fresh)} take record(s), once; "
            "with tens of thousands this takes about a minute",
            file=sys.stderr,
        )

    def read(some: list[tuple[str, int, int]]) -> list[tuple[str, list]]:
        out = []
        for key, size, mtime in some:
            try:
                raw = (folder / f"{key}{TRANSCRIPT_SUFFIX}").read_bytes()
            except OSError:
                continue  # read again at the next look
            out.append((key, [size, mtime, *distances(raw)]))
        return out

    if len(fresh) > READERS:
        with ThreadPoolExecutor(READERS) as pool:
            for part in pool.map(read, [fresh[n::READERS] for n in range(READERS)]):
                entries.update(part)
    else:
        entries.update(read(fresh))
    if changed and save:
        _write_index(root, entries)
    if kept is not None and kept.entries and not changed:
        made = History(stamp, entries, kept.bounds, kept.token)
    else:
        made = _history(stamp, entries)
        _remember(root, made)
    with _lock:
        _kept[str(root)] = made
    return made


def _history(stamp: Any, entries: dict[str, list]) -> History:
    found = voice_bounds(
        ("", entry[4], entry[2], entry[3]) for entry in entries.values() if len(entry) == 5
    )
    bounds = {centre: bound for (_, centre), bound in found.items()}
    own = sorted((c, b.usual, b.spread, b.bound) for c, b in bounds.items() if b.own)
    return History(stamp, entries, bounds, zlib.crc32(repr(own).encode("ascii")) if own else 0)


def distances(raw: bytes) -> tuple[float, float, str] | tuple[()]:
    """What the index keeps of a record's bytes (nothing when it has no distances)."""
    if _MARK not in raw:
        return ()
    try:
        found = voice_distances_of(json.loads(raw))
    except ValueError:
        return ()
    return () if found is None else (found.whole, found.seconds, found.centre)


def _read_index(root: Path) -> dict[str, list]:
    try:
        data = json.loads((root / INDEX_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    takes = data.get("takes") if isinstance(data, dict) else None
    if not isinstance(takes, dict) or data.get("format") != INDEX_FORMAT:
        return {}
    return {k: v for k, v in takes.items() if isinstance(v, list) and len(v) in (2, 5)}


def _write_index(root: Path, entries: dict[str, list]) -> None:
    body = json.dumps({"format": INDEX_FORMAT, "takes": entries}, separators=(",", ":"))
    with contextlib.suppress(OSError):  # a cache: made again at the next look
        atomic_write_text(root / INDEX_FILE, body + "\n")


class VolumeBounds:
    """The bounds of the voices of one volume, by voice name, each against the references the
    voice has now. A cast or a reference that cannot be read gives no bound."""

    def __init__(self, project: Any, volume: str, root: Path | None = None) -> None:
        self.project, self.volume = project, volume
        self.root = Path(root if root is not None else project.root)
        self._history: History | None = None
        self._cast: Any = None
        self._hashes: Any = None
        self._centres: dict[str, str] = {}

    def centre(self, voice: str) -> str:
        """The print of the centre ``voice`` has now; "" without one."""
        if voice not in self._centres:
            try:
                self._centres[voice] = self._print(voice)
            except (FullcastError, OSError, ValueError):
                self._centres[voice] = ""
        return self._centres[voice]

    def _print(self, voice: str) -> str:
        from fullcast.casting.cast import Cast
        from fullcast.engine.keys import FileHashes

        if self._cast is None:
            self._cast = Cast.load(self.project, self.volume)
            self._hashes = FileHashes.for_project(self.project)
        found = current_print(self._cast, voice, self._hashes)
        self._hashes.save()  # nothing unless a reference was read; never in the page
        return found

    def of(self, voice: str) -> VoiceBound | None:
        """The bound of ``voice``, its own or the fixed one; None without a take measured
        against its references."""
        found = self._history
        if found is None:
            found = history(self.root)
            if found is None:
                return None
            if not filememo.active():
                self._history = found  # one state for the whole of a command's work
        return found.bounds.get(self.centre(voice)) if found.bounds else None

    def judging(self, voice: str, distances: VoiceDistances | None) -> VoiceBound | None:
        """The bound that judges a kept take of ``voice``: the voice's own, and only for
        distances measured against the references it has now; else None."""
        if distances is None:
            return None
        bound = self.of(voice)
        if bound is None or not bound.own or distances.centre != self.centre(voice):
            return None
        return bound

    def limits(self, voices: Iterable[str]) -> dict[str, tuple[float, str]]:
        """What a synthesis request says of ``voices``: (bound, print of the centre it was
        computed for), for those that have a bound of their own."""
        out = {}
        for voice in sorted(set(voices)):
            bound = self.of(voice)
            if bound is not None and bound.own:
                out[voice] = (bound.bound, self.centre(voice))
        return out
