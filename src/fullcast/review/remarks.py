"""Remarks left in the page on a take or on a voice, and the AI marking them done.

A remark on a take names its volume, chapter and segment, and the take it was left on: its key
(``take``), the mark of its audio (``mark``) and, for a line cut into several takes, its part
(``part``, from 1). Lines written before these fields keep working without them. A remark on a
voice (the Voices tab, when the owner refuses a voice) names its volume and the voice, and no
chapter or segment: while it is not marked done, that voice is refused in that volume
(``RemarkLog.refusals``). A remark made of a bookmark of the owner's player (``fullcast remarks
bookmarks``) also says where it comes from (``source``) and which bookmark it is (``bookmark``:
``item``, ``time``, ``createdAt``), so that it is never taken twice. A remark left at an instant
of the finished book, by a bookmark or by ``fullcast remarks at --note``, says why its take may
not be the one heard (``doubts``, codes of ``DOUBTS``); without a doubt it has no such field.

``review/remarks.jsonl`` is written by ``RemarkLog`` only, for the page's server and for the
commands that leave a remark (``fullcast remarks at --note`` and ``bookmarks``): one JSON
object per line, the whole file replaced atomically on each remark.
``review/remarks_done.json`` is written by ``fullcast remarks done``, and by the page when the
owner approves a voice they had refused: marking a remark done never rewrites the remarks.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from fullcast import filememo
from fullcast.project import Project
from fullcast.review.requests import (
    ID_RE,
    MAX_TEXT,
    REVIEW_DIR,
    ReviewError,
    new_id,
    now_text,
    read_json,
    write_json,
)
from fullcast.spoilers import atomic_write_text

REMARKS_FILE = REVIEW_DIR / "remarks.jsonl"
DONE_FILE = REVIEW_DIR / "remarks_done.json"

_VOLUME_RE = re.compile(r"vol\d+")
_CHAPTER_RE = re.compile(r"\d{1,4}")
_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
_TAKE_RE = re.compile(r"[0-9a-f]{8,64}")
_MARK_RE = re.compile(r"[0-9a-f]{1,64}")
MAX_VOICE = 200  # characters of a voice name (as a voice request's ``voice``)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")
AUDIOBOOKSHELF = "audiobookshelf"  # the ``source`` of a remark made of one of its bookmarks
OLDER_BOOK, APPROXIMATE, REMADE_BOOK = "older_book", "approximate", "remade_book"
# why the take of a remark left at an instant of the book is not certain (its ``doubts``)
DOUBTS = {
    OLDER_BOOK: "the book was older than its chapters",
    APPROXIMATE: "the nearest one or a guess (a silence, music alone, an opening or an ending)",
    REMADE_BOOK: "the book was made again since the bookmark",
}
_LOCK = threading.Lock()  # the server may take two remarks at once


def _check_text(text: object, problems: list[str]) -> None:
    if not isinstance(text, str) or not text.strip():
        problems.append("text: expected a non-empty text")
    elif len(text) > MAX_TEXT:
        problems.append(f"text: longer than {MAX_TEXT} characters")


def usable_voice_name(voice: object) -> bool:
    """Whether a remark may name ``voice``: 1 to ``MAX_VOICE`` characters, no control
    character, not blank."""
    return (isinstance(voice, str) and bool(voice.strip()) and len(voice) <= MAX_VOICE
            and not _CONTROL_RE.search(voice))  # fmt: skip


def one_line(text: str) -> str:
    """``text`` as a remark can hold it on one line: control characters (and halves of a
    character that UTF-8 cannot write) and runs of spaces made one space."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]", " ", text).split())


@dataclass(frozen=True)
class Bookmark:
    """Which bookmark of an Audiobookshelf server: its item, its instant in seconds and when it
    was made (milliseconds), as the server gives them."""

    item: str
    time: int | float
    created_at: int | float | None

    def record(self) -> dict[str, Any]:
        return {"item": self.item, "time": self.time, "createdAt": self.created_at}


def _bookmark_of(record: Mapping[str, Any]) -> Bookmark | None:
    found = record.get("bookmark")
    if record.get("source") != AUDIOBOOKSHELF or not isinstance(found, dict):
        return None
    return Bookmark(found.get("item"), found.get("time"), found.get("createdAt"))


def doubts_of(record: Mapping[str, Any]) -> list[str]:
    """The doubts a remark keeps on its take, those of ``DOUBTS`` only; none for a remark
    without the field."""
    kept = record.get("doubts")
    return [doubt for doubt in DOUBTS if doubt in kept] if isinstance(kept, list) else []


class RemarkLog:
    """The remarks of one work."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.path = Path(project.root).joinpath(*REMARKS_FILE.parts)
        self.done_path = Path(project.root).joinpath(*DONE_FILE.parts)

    def _records(self) -> list[dict[str, Any]]:
        """Every readable remark. A truncated or corrupt line is skipped, never fatal."""
        raw = b""
        for attempt in range(6):
            try:
                raw = self.path.read_bytes()
                break
            except FileNotFoundError:
                return []
            except PermissionError:  # being replaced right now on Windows (as read_json)
                if attempt == 5:
                    raise
                time.sleep(0.01 * (attempt + 1))
        records = []
        # lines end with \n only: U+2028, U+2029 or U+0085 inside a text (written as they are,
        # ensure_ascii=False) are no line end, as str.splitlines would take them
        for line in raw.decode("utf-8", errors="replace").split("\n"):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                records.append(record)
        return records

    def _done(self) -> set[str]:
        try:
            data = read_json(self.done_path)
        except ValueError:
            return set()
        done = data.get("done") if isinstance(data, dict) else None
        return {d for d in done if isinstance(d, str)} if isinstance(done, list) else set()

    def add(
        self,
        volume: str,
        chapter: str,
        segment_id: str,
        text: str,
        *,
        take: str | None = None,
        mark: str | None = None,
        part: int | None = None,
        doubts: Sequence[str] = (),
    ) -> str:
        """Record a remark on one segment of a chapter (``take``, ``mark``, ``part``: the take
        it was left on, ``doubts``: why it may not be the one heard, as the module says);
        returns its id."""
        problems = []
        if take is not None and not (isinstance(take, str) and _TAKE_RE.fullmatch(take)):
            problems.append("take: expected a take key")
        if mark is not None and not (isinstance(mark, str) and _MARK_RE.fullmatch(mark)):
            problems.append("mark: expected the mark of a take's audio")
        if part is not None and not (type(part) is int and part >= 1):
            problems.append("part: expected a part number from 1")
        if not isinstance(volume, str) or not _VOLUME_RE.fullmatch(volume):
            problems.append("volume: expected a volume name like 'vol03'")
        if not isinstance(chapter, str) or not _CHAPTER_RE.fullmatch(chapter):
            problems.append("chapter: expected a chapter number like '07'")
        if not isinstance(segment_id, str) or not _SEGMENT_RE.fullmatch(segment_id):
            problems.append("segment_id: expected a segment id like '0012'")
        _check_text(text, problems)
        fields: dict[str, Any] = {"volume": volume, "chapter": chapter, "segment_id": segment_id}
        named = {"take": take, "mark": mark, "part": part}
        fields.update({k: v for k, v in named.items() if v is not None})
        if doubts:
            fields["doubts"] = list(doubts)
        return self._append(problems, {**fields, "text": text})

    def add_on_take(
        self,
        volume: str,
        chapter: str,
        take: Any,
        text: str,
        part: Sequence[int] | None,
        doubts: Sequence[str] = (),
    ) -> str:
        """``add`` on a take of the chapter as it is assembled (``take``: its ``key``, ``mark``
        and ``segments``), with its ``part`` (``line_parts``); returns the remark's id."""
        return self.add(volume, chapter, take.segments[0], text, take=take.key,
                        mark=take.mark or None, part=part[0] if part else None,
                        doubts=doubts)  # fmt: skip

    def bookmarks(self) -> set[Bookmark]:
        """The bookmarks already made remarks, whether these are marked done or not."""
        return {b for r in self._records() if (b := _bookmark_of(r)) is not None}

    def add_bookmarks(self, found: Sequence[tuple[Bookmark, Any, str, Sequence[str]]]) -> list[str]:
        """Record a remark for each bookmark (with the ``book_time.Place`` it falls on, the
        remark's text and its ``doubts``), in one write; one already there is left
        out. Returns the new ids."""
        problems: list[str] = []
        fields = []
        for bookmark, place, text, doubts in found:
            take = place.take
            _check_text(text, problems)
            entry = {"volume": place.volume, "chapter": place.chapter,
                     "segment_id": take.segments[0], "take": take.key, "mark": take.mark,
                     "part": take.part[0] if take.part else None}  # fmt: skip
            if doubts:
                entry["doubts"] = list(doubts)
            fields.append({**{k: v for k, v in entry.items() if v}, "text": text,
                           "source": AUDIOBOOKSHELF, "bookmark": bookmark.record()})  # fmt: skip
        return self._append_all(problems, fields)

    def add_voice(self, volume: str, voice: str, text: str) -> str:
        """Record a remark on a voice of a volume (no chapter, no segment); returns its id."""
        problems = []
        if not isinstance(volume, str) or not _VOLUME_RE.fullmatch(volume):
            problems.append("volume: expected a volume name like 'vol03'")
        if not usable_voice_name(voice):
            problems.append(f"voice: expected a voice name of 1 to {MAX_VOICE} characters")
        _check_text(text, problems)
        return self._append(problems, {"volume": volume, "voice": voice, "text": text})

    def _open_on_voices(self, volume: str | None) -> list[dict[str, Any]]:
        """The remarks on the voices of ``volume`` not marked done, oldest first."""
        found = filememo.read("voice remarks", self.path, lambda: [
            r for r in self._records()
            if isinstance(r.get("voice"), str) and ID_RE.fullmatch(r["id"])
        ])  # fmt: skip
        found = [r for r in found if r.get("volume") == volume]
        if not found:
            return []
        done = filememo.read("remarks done", self.done_path, self._done)
        return [r for r in found if r["id"] not in done]

    def refusals(self, volume: str | None) -> dict[str, dict[str, str]]:
        """The voices the owner refused in ``volume``, by name, each with the latest of its open
        remarks (``id``, ``at``, ``text``)."""
        return {r["voice"]: {k: str(r.get(k, "")) for k in ("id", "at", "text")}
                for r in self._open_on_voices(volume)}  # fmt: skip

    def close_refusals(self, volume: str, voice: str) -> None:
        """Mark done every open remark on ``voice`` of ``volume``: the owner approved it."""
        for remark in self._open_on_voices(volume):
            if remark["voice"] == voice:
                self.mark_done(remark["id"])

    def _append(self, problems: list[str], fields: dict[str, Any]) -> str:
        return self._append_all(problems, [fields])[0]

    def _append_all(self, problems: list[str], added: Sequence[dict[str, Any]]) -> list[str]:
        if problems:
            raise ReviewError("remark refused: {count} problem(s)", problems, count=len(problems))
        new: list[str] = []
        with _LOCK:
            records = self._records()
            taken = {b for r in records if (b := _bookmark_of(r)) is not None}
            ids = [r["id"] for r in records if ID_RE.fullmatch(r["id"])]
            last = [max(ids)] if ids else []
            for fields in added:
                bookmark = _bookmark_of(fields)
                if bookmark is not None:
                    if bookmark in taken:
                        continue
                    taken.add(bookmark)
                last = [new_id(last)]
                new += last
                records.append({"id": last[0], "at": now_text(), **fields})
            if new:
                atomic_write_text(
                    self.path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
                )
        return new

    def records(self) -> list[dict[str, Any]]:
        """Every readable remark, oldest first, each with ``done`` (marked done by the AI)."""
        done = self._done()
        return [{**r, "done": r["id"] in done} for r in self._records()]

    def pending(self) -> list[dict[str, Any]]:
        """The remarks not marked done, oldest first."""
        done = self._done()
        return [r for r in self._records() if r["id"] not in done]

    def mark_done(self, remark_id: str) -> None:
        """Mark a remark dealt with. Twice changes nothing."""
        if not isinstance(remark_id, str) or not ID_RE.fullmatch(remark_id):
            raise ReviewError("not a remark id (expected an id `fullcast remarks list` gave)")
        if remark_id not in {r["id"] for r in self._records()}:
            raise ReviewError(
                "no remark {remark} in {path}",
                remark=PurePosixPath(remark_id),
                path=REMARKS_FILE,
            )
        done = self._done()
        if remark_id not in done:
            write_json(self.done_path, {"done": sorted(done | {remark_id})})


def line_parts(segments: Sequence[tuple[str, ...]]) -> list[tuple[int, int] | None]:
    """For the takes of a chapter, each by the segments it reads: the place of those cut from
    one line (the same segments, one after the other) in their run, ``(n, of)``; None for a
    take alone."""
    parts: list[tuple[int, int] | None] = [None] * len(segments)
    i = 0
    while i < len(segments):
        j = i
        while j + 1 < len(segments) and segments[j + 1] == segments[i]:
            j += 1
        if j > i:
            for k in range(i, j + 1):
                parts[k] = (k - i + 1, j - i + 1)
        i = j + 1
    return parts


def take_of_remark(
    takes: Sequence[Any], record: Mapping[str, Any]
) -> tuple[int | None, bool | None]:
    """The take a remark is about, as the chapter stands now, and whether that take changed
    since the remark (made again, or cut otherwise): None when the remark named no take (a
    line written before remarks did). Found by the take it named; else by its segment, the
    part it named of a line cut into several takes, else the first take that reads it.
    ``takes``: the chapter's takes (``index``, ``key``, ``mark``, ``segments``)."""
    segment = record.get("segment_id")
    key, mark, part = record.get("take"), record.get("mark"), record.get("part")
    named = isinstance(key, str)
    if named:
        for take in takes:
            if take.key == key and take.segments[0] == segment:
                changed = (
                    isinstance(mark, str) and bool(mark) and bool(take.mark) and (take.mark != mark)
                )
                return take.index, changed
    if not isinstance(segment, str):
        return None, None
    starting = [t for t in takes if t.segments[0] == segment]
    if starting:
        number = part if type(part) is int and 1 <= part <= len(starting) else 1
        return starting[number - 1].index, (True if named else None)
    reading = next((t for t in takes if segment in t.segments), None)
    if reading is None:
        return None, None
    return reading.index, (True if named else None)


@dataclass(frozen=True)
class _Placed:
    index: int
    key: str
    mark: str
    segments: tuple[str, ...]


def take_changed(project: Project, record: Mapping[str, Any]) -> bool | None:
    """Whether the take a remark on a take was left on changed since (made again, or the line
    cut otherwise), as the chapter is assembled now; None when the remark names no take, or
    its chapter cannot be read."""
    from fullcast.assembly.chapter import chapter_path, read_chapter
    from fullcast.spoilers import FullcastError

    volume, chapter = record.get("volume"), record.get("chapter")
    if not isinstance(record.get("take"), str) or not isinstance(volume, str):
        return None
    if not (_VOLUME_RE.fullmatch(volume) and isinstance(chapter, str)
            and _CHAPTER_RE.fullmatch(chapter)):  # fmt: skip
        return None
    try:
        timeline = read_chapter(chapter_path(Path(project.root), volume, chapter))
    except (FullcastError, OSError, ValueError):
        return None
    takes = [_Placed(i, e.key, e.mark, e.segment_ids) for i, e in enumerate(timeline.takes)
             if e.segment_ids]  # fmt: skip
    index, changed = take_of_remark(takes, record)
    return True if index is None else changed
