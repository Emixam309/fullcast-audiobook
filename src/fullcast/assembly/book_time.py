"""From an instant of the finished book to the take heard there.

``read_book`` lays the chapters of a volume out as the m4b step does (``m4b.book_order``,
``mixes.gap_before``, ``m4b.place_chapters``; a chapter with music lasts as long as its mix)
from the chapters as they are now: each one's timeline and its mix's description, no plan and
no audio. ``Book.at`` then answers as many instants as asked, reading nothing more.

- The instant within a chapter is counted on the chapter's voice (``build/chapters/<vol>/
  <CC>.wav``), the sound the Takes tab plays: the lead-in of a mix is taken off.
- Where no take is said (a pause, the music before the voice, the silence between two
  chapters): the nearest take, ``inside`` False.
- An opening or an ending with music has its lines placed one by one on the song, and where is
  not kept: its take is a guess from the start of the mix (``approximate``).
- The book may differ from what is laid out here: ``Book.older`` when a chapter or a mix was
  made after it, when a mix is missing or was made of another voice, or when the book does not
  last as long as this layout. It is a warning, never a refusal; a chapter not assembled at all
  is refused.
- Whether a volume with music was made with ``--no-music`` is recorded nowhere: the layout of
  the voice alone is taken only when the book lasts as long as it, and not as long as the one
  with the mixes.

Ids and numbers only: ``words_of`` gives the voice and the text of a take, for a volume read.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.assembly import m4b
from fullcast.assembly.chapter import (
    CHAPTERS_DIR,
    AssemblyError,
    Timeline,
    chapter_path,
    read_chapter,
)
from fullcast.review.remarks import APPROXIMATE, OLDER_BOOK, REMADE_BOOK, line_parts
from fullcast.spoilers import FullcastError

SAME_LENGTH = 2.0  # seconds: a book this close to a layout's length was made from it

_COLONS = re.compile(r"(?:(\d+):)?(\d+):(\d{1,2}(?:\.\d+)?)")
_SECONDS = re.compile(r"\d+(?:\.\d+)?")
_LETTERS = re.compile(
    r"(?:(\d+)h)?(?:(\d+)(?:min|mn|m))?(?:(\d+(?:\.\d+)?)s?)?", re.IGNORECASE
)  # fmt: skip


class BookTimeError(AssemblyError):
    """No answer for this instant; ``code``: ``bad_time``, ``past_the_end``, ``no_chapter`` or
    ``book_not_assembled``."""

    def __init__(self, code: str, message: str, **params: Any) -> None:
        super().__init__(message, **params)
        self.code = code


@dataclass(frozen=True)
class Take:
    """A take of a chapter, its place in seconds of the chapter's voice."""

    index: int
    key: str
    mark: str
    segments: tuple[str, ...]
    start: float
    end: float
    part: tuple[int, int] | None  # its place among the takes of one line cut in several


@dataclass(frozen=True)
class BookChapter:
    """A chapter in the book: from ``start`` to ``end``, its voice from ``voice_start``
    (seconds of the book)."""

    name: str
    start: float
    end: float
    voice_start: float
    seconds: float  # of its voice
    approximate: bool
    takes: tuple[Take, ...]


@dataclass(frozen=True)
class Place:
    """What is heard at an instant of the book."""

    volume: str
    chapter: str
    time: float  # the instant asked, in the book
    at: float  # the same in the chapter, as the Takes tab plays it
    take: Take
    takes: int  # how many the chapter has
    inside: bool  # the take is said at that instant (else: the nearest one)
    approximate: bool  # an opening or an ending: a guess


@dataclass(frozen=True)
class Book:
    volume: str
    chapters: tuple[BookChapter, ...]
    made: bool  # ``build/m4b/<vol>.m4b`` exists
    older: bool  # that book is older than its chapters
    made_ns: int | None = None  # when that book was made (nanoseconds since 1970)

    @property
    def seconds(self) -> float:
        return self.chapters[-1].end

    def at(self, seconds: float) -> Place:
        """What is heard ``seconds`` after the start of the book; ``BookTimeError``
        (``past_the_end``) after its end."""
        if seconds > self.seconds:
            raise BookTimeError(
                "past_the_end",
                "this instant is past the end of the book: its chapters last {hours} h "
                "{minutes} min {seconds} s",
                hours=int(self.seconds // 3600),
                minutes=int(self.seconds % 3600 // 60),
                seconds=int(self.seconds % 60),
            )
        index = bisect_right([c.start for c in self.chapters], seconds) - 1
        chapter = self.chapters[index]
        if seconds >= chapter.end and index + 1 < len(self.chapters):  # between two chapters
            following = self.chapters[index + 1]
            if _first_said(following) - seconds < seconds - _last_said(chapter):
                chapter = following
        at = seconds - chapter.voice_start
        take, inside = _nearest(chapter.takes, at)
        return Place(self.volume, chapter.name, seconds, min(max(at, 0.0), chapter.seconds), take,
                     len(chapter.takes), inside and not chapter.approximate,
                     chapter.approximate)  # fmt: skip


def doubts(book: Book, place: Place, heard_ms: float | None = None) -> list[str]:
    """Why the take of ``place`` may not be the one that was heard, as a remark keeps it
    (``remarks.DOUBTS``); ``heard_ms``: when the instant was noted (milliseconds since 1970)."""
    remade = heard_ms is not None and book.made_ns is not None and heard_ms * 1e6 < book.made_ns
    said = {OLDER_BOOK: book.older, APPROXIMATE: not place.inside, REMADE_BOOK: remade}
    return [doubt for doubt, applies in said.items() if applies]


def _first_said(chapter: BookChapter) -> float:
    return chapter.start if chapter.approximate else chapter.voice_start + chapter.takes[0].start


def _last_said(chapter: BookChapter) -> float:
    return chapter.end if chapter.approximate else chapter.voice_start + chapter.takes[-1].end


def _nearest(takes: tuple[Take, ...], at: float) -> tuple[Take, bool]:
    """The take said at ``at`` (True), or the nearest one (False)."""
    index = bisect_right([t.start for t in takes], at) - 1
    if index < 0:
        return takes[0], False
    take = takes[index]
    if at < take.end:
        return take, True
    if index + 1 < len(takes) and takes[index + 1].start - at < at - take.end:
        take = takes[index + 1]
    return take, False


def parse_time(text: str) -> float:
    """The seconds of ``1:02:03``, ``62:03``, ``3723``, ``1h02m03`` (or ``1 h 02 min 03 s``;
    ``1h02``: two minutes past one hour)."""
    text = re.sub(r"\s+", "", text)
    hours = minutes = seconds = None
    if _SECONDS.fullmatch(text):
        return float(text)
    if found := _COLONS.fullmatch(text):
        hours, minutes, seconds = found.groups()
    elif text and (found := _LETTERS.fullmatch(text)):
        hours, minutes, seconds = found.groups()
        if hours and seconds and not minutes and text[-1] not in "sS":
            minutes, seconds = seconds, None
    values = float(hours or 0), float(minutes or 0), float(seconds or 0)
    if found is None or values[2] >= 60 or (hours and values[1] >= 60):
        raise BookTimeError(
            "bad_time",
            "not an instant of the book: write 1:02:03, 62:03 (minutes and seconds), 3723 "
            "(seconds) or 1h02m03",
        )
    return values[0] * 3600 + values[1] * 60 + values[2]


def clock(seconds: float) -> str:
    """``1:02:03``, or ``2:03`` under an hour."""
    whole = int(round(seconds, 3))
    hours, minutes, rest = whole // 3600, whole % 3600 // 60, whole % 60
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"


# -- the layout of a volume's book ------------------------------------------------------------


@dataclass(frozen=True)
class _Mix:
    seconds: float
    offset: float  # seconds of music before the voice
    bookend: bool


def read_book(project: Any, volume: str) -> Book:
    """The book of ``volume`` as its chapters would make it now, read once for any number of
    instants. ``BookTimeError``: ``no_chapter``, ``book_not_assembled``."""
    from fullcast.text.chapters import volume_chapters

    root = Path(project.root)
    names = volume_chapters(project, volume)
    if not names:
        raise BookTimeError(
            "no_chapter", "{where}: no annotated chapter in this volume", where=Path(volume)
        )
    timelines: dict[str, Timeline] = {}
    for name in names:
        try:
            timelines[name] = read_chapter(chapter_path(root, volume, name), project)
        except AssemblyError:
            continue  # said below, when the book needs it
    sources, older = _mixed_chapters(project, volume, names)
    own = _bookends(project, volume, names)
    mixes: dict[str, _Mix] = {}
    for name in sources:
        mix = _mix_of(project, volume, name, timelines.get(name))
        if mix is None:
            older = True
        else:
            mixes[name] = mix
    layouts, missing = [], []
    for mode in ("mix", "voice") if sources else ("voice",):
        order = m4b.book_order(names, own, mode)
        absent = [name for name in order if name not in timelines]
        missing.append(absent)
        if order and not absent:
            layouts.append(_lay_out(project, volume, order, timelines,
                                    mixes if mode == "mix" else {}, bool(own)))  # fmt: skip
    if not layouts:
        raise BookTimeError(
            "book_not_assembled",
            "{where}: {count} chapter(s) not assembled, or whose audio and timeline do not match "
            "(first: {first}); assemble them with fullcast produce or fullcast assemble",
            where=Path(volume), count=len(missing[0]), first=Path(missing[0][0]),
        )  # fmt: skip
    chosen = layouts[0]
    book = m4b.book_path(project, volume)
    length = m4b.book_seconds(book)
    if length is not None:  # the one with the mixes first
        fitting = [found for found in layouts if abs(found[-1].end - length) <= SAME_LENGTH]
        chosen = fitting[0] if fitting else layouts[0]
        older = not fitting or (older and chosen is layouts[0])
    mixed = bool(sources) and chosen is layouts[0]
    made = book.is_file()
    made_ns = book.stat().st_mtime_ns if made else None
    if made_ns is not None and not older:
        folder = root / CHAPTERS_DIR / volume
        files = {p.name: p.stat().st_mtime_ns for p in folder.glob("*.*" if mixed else "*.wav")}
        older = m4b.older_than(made_ns, files)
    return Book(volume, chosen, made, made and older, made_ns)


def _mixed_chapters(project: Any, volume: str, names: list[str]) -> tuple[list[str], bool]:
    """The chapters the book takes by their mix, in order; and whether that is not sure (a
    music plan that cannot be read: those that have a mix)."""
    from fullcast.music import mixes, paths

    if not paths.has_music(project):
        return [], False
    try:
        return list(mixes.volume_sources(project, volume, names)), False
    except FullcastError:
        return [n for n in names if paths.mix_path(project, volume, n).is_file()], True


def _bookends(project: Any, volume: str, names: list[str]) -> dict[str, str]:
    """The volume's opening, quote and ending, left out of a book of the voice alone; none
    when ``music/bookends.toml`` cannot be read."""
    from fullcast.music import bookends

    try:
        return bookends.among(project, volume, names)
    except FullcastError:
        return {}


def _mix_of(project: Any, volume: str, chapter: str, timeline: Timeline | None) -> _Mix | None:
    """The chapter's mix; None without one, or when it was made of another voice."""
    from fullcast.music import mixes, placing

    try:
        info = mixes.read_mix(project, volume, chapter)
    except FullcastError:
        return None
    if info is None or timeline is None:
        return None
    voice = (info.voice.get("audio_size"), info.voice.get("audio_mtime_ns"))
    if voice != (timeline.audio_size, timeline.audio_mtime_ns):
        return None
    return _Mix(info.samples / info.rate, info.voice_offset / info.rate,
                info.kind in placing.BOOKEND_KINDS)  # fmt: skip


def _lay_out(project: Any, volume: str, order: list[str], timelines: Mapping[str, Timeline],
             mixed: Mapping[str, _Mix], bookended: bool) -> tuple[BookChapter, ...]:  # fmt: skip
    from fullcast.music import mixes

    voices = [timelines[name].samples / timelines[name].rate for name in order]
    lengths = [mixed[n].seconds if n in mixed else s for n, s in zip(order, voices, strict=True)]
    gaps = [mixes.gap_before(project, volume, name) if mixed and bookended else m4b.GAP_SECONDS
            for name in order[1:]]  # fmt: skip
    spans = m4b.place_chapters(lengths, gaps)
    found = []
    for name, seconds, (start, end) in zip(order, voices, spans, strict=True):
        mix = mixed.get(name)
        found.append(BookChapter(name, start, end, start + (mix.offset if mix else 0.0), seconds,
                                 bool(mix and mix.bookend),
                                 _takes(timelines[name])))  # fmt: skip
    return tuple(found)


def _takes(timeline: Timeline) -> tuple[Take, ...]:
    parts = line_parts([entry.segment_ids for entry in timeline.takes])
    return tuple(
        Take(index, entry.key, entry.mark, entry.segment_ids, entry.start, entry.end, part)
        for index, (entry, part) in enumerate(zip(timeline.takes, parts, strict=True))
    )


def words_of(
    project: Any, volume: str, chapter: str, segments: Iterable[str]
) -> tuple[str | None, str | None]:
    """The voice and the text of the segments a take reads, as the annotation is now; (None,
    None) past ``read_up_to``, or when the annotation cannot be read or lost them."""
    from fullcast.annotation.model import load_annotation

    if project.is_restricted(volume):
        return None, None
    try:
        annotation = load_annotation(Path(project.annotations_dir) / volume / f"{chapter}.json")
    except (FullcastError, OSError, ValueError):
        return None, None
    by_id = {segment.id: segment for segment in annotation.segments}
    read = [by_id[ident] for ident in segments if ident in by_id]
    if not read:
        return None, None
    return read[0].voice, "".join(segment.text for segment in read).strip() or None
