"""The records of the takes as the page shows them: whether a take was accepted, its score, its
reasons, its tries.

A work has tens of thousands of these small files. Each is read once and kept while its size
and time stay the same; with the index of the work (``pageindex``) it is not opened again at
the next launch either. ``look`` compares the index with one listing of the folder when the
server starts, and opens the records that are new or changed alone.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.engine import cache
from fullcast.engine.keys import TAKES_DIR
from fullcast.project import Project
from fullcast.quality import voice_history
from fullcast.quality.transcript import TRANSCRIPT_SUFFIX, transcript_path
from fullcast.quality.verdict import REASONS, THRESHOLD

LIMIT = 100_000  # records kept in memory at most (all forgotten past it)
READERS = 8  # records read at once the first time: thousands of small files, a disk's wait each
AT_ONCE = 400  # records listed or opened between two looks at whether a request is being answered

_lock = threading.Lock()
_kept: dict[tuple[str, str], tuple[tuple[int, int], Record | None]] = {}


class Unfit(Exception):
    """A file that holds something else than it should."""


def is_whole(value: object) -> bool:
    return type(value) is int


def is_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)  # type: ignore[arg-type]


def strict_json(text: str | bytes) -> Any:
    def refuse(word: str) -> Any:
        raise Unfit(word)

    return json.loads(text, parse_constant=refuse)


@dataclass(frozen=True)
class Record:
    accepted: bool
    score: float
    codes: tuple[str, ...]
    tries: int | None
    measures: tuple[tuple[str, float], ...] = ()  # each reason lot 1 owns, with its value


def _record(raw: bytes) -> Record | None:
    try:
        data = strict_json(raw.decode("utf-8"))
    except (ValueError, RecursionError, Unfit):
        return None
    verdict = data.get("verdict") if isinstance(data, dict) else None
    if not isinstance(verdict, dict) or not is_number(verdict.get("score")):
        return None
    reasons = verdict.get("reasons")
    if not isinstance(reasons, list):
        return None
    codes = []
    measures = []
    for reason in reasons:
        if isinstance(reason, list) and reason and isinstance(reason[0], str):
            if reason[0] in REASONS and reason[0] not in codes:  # a code lot 1 owns, only
                codes.append(reason[0])
                value = reason[1] if len(reason) > 1 and is_number(reason[1]) else None
                if value is not None:
                    measures.append((reason[0], float(value)))
    tries = data.get("attempts")
    score = float(verdict["score"])
    return Record(score >= THRESHOLD, score, tuple(codes),
                  tries if is_whole(tries) and tries >= 0 else None, tuple(measures))  # fmt: skip


# -- a record in the index ------------------------------------------------------------------


def _row(seen: tuple[int, int], raw: bytes) -> tuple[Any, ...]:
    found = _record(raw)
    told = None if found is None else json.dumps(
        [found.score, found.codes, found.tries, found.measures], separators=(",", ":"))  # fmt: skip
    return (*seen, told, *(voice_history.distances(raw) or (None, None, None)))


def _from_row(row: tuple[Any, ...]) -> Record | None:
    if row[2] is None:
        return None
    score, codes, tries, measures = json.loads(row[2])
    return Record(score >= THRESHOLD, score, tuple(codes), tries,
                  tuple((code, value) for code, value in measures))  # fmt: skip


# -- asked for by the page ------------------------------------------------------------------


def record_of(project: Project, key: str) -> Record | None:
    path = transcript_path(cache.take_audio(project.root, key))
    found = filememo.stamp(path)
    if found is None:
        return None
    seen, name = found[:2], (str(project.root), key)
    with _lock:
        kept = _kept.get(name)
    if kept is not None and kept[0] == seen:
        return kept[1]
    index = filememo.index_of(project.root)
    row = index.take(key) if index is not None else None
    if row is not None and row[:2] == seen:
        record = _from_row(row)
    else:
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        record = _record(raw)
        if index is not None:
            index.put_takes({key: _row(seen, raw)})
    with _lock:
        if len(_kept) >= LIMIT:
            _kept.clear()
        _kept[name] = (seen, record)
    return record


def read_records(project: Project, keys: Sequence[str]) -> dict[str, Record | None]:
    """The records of takes never looked at yet, by take key: those the index does not hold are
    read several at once."""
    index = filememo.index_of(project.root)
    found: dict[str, Record | None] = {}
    if index is not None:
        found = {key: record_of(project, key) for key in keys if index.take(key) is not None}
    keys = [key for key in dict.fromkeys(keys) if key not in found]
    if keys:
        with ThreadPoolExecutor(READERS) as readers:
            found.update(zip(keys, readers.map(partial(record_of, project), keys), strict=True))
    return found


# -- looked at when the server starts -------------------------------------------------------


def look(project: Project, give_way: Callable[[], bool]) -> None:
    """Bring the index up to date with the folder of the takes, and give the voices' distances
    it holds to ``voice_history``. ``give_way`` waits while a request is being answered;
    False: the server stops."""
    index = filememo.index_of(project.root)
    if index is None:
        return
    folder = Path(project.root) / TAKES_DIR
    stamp = filememo.stamp_of(folder)  # before the listing: a take stored meanwhile is seen
    listed = {}
    with contextlib.suppress(OSError), os.scandir(folder) as entries:
        for count, entry in enumerate(entries):
            if count % AT_ONCE == 0 and not give_way():
                return
            if entry.name.endswith(TRANSCRIPT_SUFFIX):
                with contextlib.suppress(OSError):  # gone since the listing
                    found = entry.stat()
                    key = entry.name[: -len(TRANSCRIPT_SUFFIX)]
                    listed[key] = (found.st_size, found.st_mtime_ns)
    if not give_way():
        return
    rows = index.takes()
    gone = rows.keys() - listed.keys()
    index.put_takes(dict.fromkeys(gone))
    fresh = [key for key, seen in listed.items() if key not in rows or rows[key][:2] != seen]

    def read(key: str) -> tuple[str, tuple[Any, ...] | None]:
        try:
            raw = (folder / f"{key}{TRANSCRIPT_SUFFIX}").read_bytes()
        except OSError:
            return key, None
        return key, _row(listed[key], raw)

    with ThreadPoolExecutor(READERS) as readers:
        for start in range(0, len(fresh), AT_ONCE):
            if not give_way():
                return
            read_now = dict(readers.map(read, fresh[start : start + AT_ONCE]))
            index.put_takes(read_now)
            rows.update(read_now)
    entries = {key: [*row[:2]] if row[3] is None else [*row[:2], *row[3:]]
               for key in listed if (row := rows.get(key)) is not None}  # fmt: skip
    voice_history.adopt(project.root, stamp, entries, changed=bool(fresh or gone))
