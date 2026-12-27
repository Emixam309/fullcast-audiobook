"""The routes of the Takes tab: a chapter heard take by take, what deserves an ear, a remark
left on a take, a take made again.

- ``GET /api/volumes/<volume>/chapters``: each chapter of the volume (lot 1's list: kept by
  ``chapters.toml`` and annotated) with its state (``assembled``, ``not_assembled``,
  ``unmatched``: its audio and timeline do not belong together, ``unreadable``), its number
  of takes, its length, how many of its takes are to listen to, and a ``version`` that changes
  when it is assembled again.
- ``GET /api/volumes/<volume>/chapters/<chapter>``: the chapter's audio (one address, the
  assembled WAV, served in parts) and each take in reading order: its place (``start``,
  ``end``, ``pause`` in seconds of the chapter), its segments, and for a volume read its text,
  voice, emotion, verdict, tries, why it is to listen to, the remarks left on it.
- ``GET /api/volumes/<volume>/to-listen``: lot 1's three lists in one (the extracts to relisten
  written at assembly, the takes kept under the threshold, the speech tags spoken alone), each
  take once, each entry with why and a sound that plays it in context. ``?chapter=<chapter>``:
  the entries of that chapter only (the counts stay the volume's).
- ``GET /api/volumes/<volume>/book-time?time=1:02:03``: what is heard at that instant of the
  book (``assembly.book_time``): the chapter, the instant in it (``at``, seconds as its player
  counts them), the index of the take, whether it is said then (``inside``) or is the nearest
  one, ``approximate`` in an opening or an ending with music, ``older`` when the book is older
  than its chapters.
- ``POST /api/remarks`` ``{"volume", "chapter", "segment", "take", "text"}``: a remark on that
  take (its key; without it, the first take that starts with the segment), written to
  ``review/remarks.jsonl`` (``RemarkLog``) with the take's key, the mark of its audio and its
  part of a line cut in several takes: the page and ``fullcast remarks list`` then tell when
  that take was made again since.
- ``GET /api/volumes/<volume>/chapters/<chapter>/retake?segment=<id>``: ``{"waiting": n}``,
  how many other takes of the chapter, as its annotation is now, are not made: a retake makes
  them too (null: cannot be told now). The page's confirmation says it before anything starts.
- ``POST /api/volumes/<volume>/retake`` ``{"chapter", "segment"}``: starts ``fullcast produce
  <volume> --retake <chapter>/<segment> --chapters <chapter> --no-auto-retakes`` detached: that
  take made again, checked (the audit reports, asks no automatic retake), and its chapter
  assembled again, with the chapter's takes whose plan changed since it was assembled (counted
  above). No other chapter, no book, no copy to the library: the book is rebuilt by the
  owner's own "Run the production again". Started as the Follow-up tab starts a production
  (``follow.start_production``: one volume of the work at a time).

**Files read, never written** (lot 1's): ``build/chapters/<vol>/<CC>.wav`` and its
``.timeline.json`` (checked as ``read_chapter`` checks them: the timeline must name its
audio's size and time; every value is checked for its type and its place, a timeline that
does not fit is "unreadable", never half shown), ``build/relisten/<vol>/<CC>/relisten.json``
and its extracts, ``build/audit/<vol>.json`` (its ``to_listen``; volumes read only, lot 1
writes the others' to ``build/private/``), ``build/takes/<key>.transcript.json`` (verdict and
tries), ``annotations/<vol>/<CC>.json`` (text, voice, emotion).

**Spoilers.** A restricted volume gets its chapters and counts only (``volume_view``): no
text, no voice, no emotion, no segment id, no sound address. A remark or a retake there is
refused (403 ``restricted_volume``): the owner cannot name a take they cannot see.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.assembly.chapter import TIMELINE_FORMAT, chapter_path, timeline_path
from fullcast.assembly.relisten import (
    INDEX_FILE,
    KINDS,
    MARGIN_SECONDS,
    MAX_EXTRACT_SECONDS,
    RELISTEN_DIR,
)
from fullcast.casting.cast import CAST_FILE
from fullcast.casting.characters import CHARACTERS_FILE
from fullcast.casting.nuances import NUANCES_FILE
from fullcast.engine import cache, wav
from fullcast.engine.retakes import Retakes
from fullcast.project import Project
from fullcast.quality import voice_history
from fullcast.quality.audit import LISTEN_NOTES, SUSPECT
from fullcast.quality.audit_command import AUDIT_DIR
from fullcast.quality.transcript import transcript_path
from fullcast.quality.verdict import REASONS, THRESHOLD
from fullcast.review.remarks import RemarkLog, doubts_of, line_parts, take_of_remark
from fullcast.review.requests import MAX_TEXT, ReviewError
from fullcast.spoilers import FullcastError, Label
from fullcast.text.lexicon import LEXICON_FILE
from fullcast.ui import follow, views
from fullcast.ui.routing import ApiError, Reply, Request, route
from fullcast.ui.take_records import (
    Record,
    Unfit,
    is_number,
    is_whole,
    read_records,
    record_of,
    strict_json,
)

# the refusals of these routes: each has a sentence in the page's string table
ERROR_CODES = ("unknown_volume", "unknown_chapter", "not_assembled", "unknown_take", "bad_body",
               "bad_remark", "restricted_volume", "already_running", "another_running",
               "start_failed", "bad_time", "past_the_end", "book_not_assembled")  # fmt: skip
# why a take is to listen to: lot 1's extract kinds (relisten.KINDS), then the audit's notes
LISTEN_REASONS = (*KINDS, *LISTEN_NOTES)
STATES = ("assembled", "not_assembled", "unmatched", "unreadable")
# the restricted views' own field names (``volume_view(fields=...)``)
FIELDS = ("chapters", "chapter", "state", "seconds", "to_listen", "version", "revision", "below",
          "whole", "reasons", "started", "take", "at", "inside", "approximate", "older",
          *LISTEN_REASONS)  # fmt: skip

_CHAPTER = re.compile(r"[0-9]{1,4}")  # as review/remarks.py and lot 1's annotations name them
_SEGMENT = re.compile(r"[0-9]{4,24}[a-z]{0,8}")  # annotation.model.ID_RE, ASCII digits only
_KEY = re.compile(r"[0-9a-f]{8,64}")
_MARK = re.compile(r"[0-9a-f]{1,64}")
_EXTRACT = re.compile(r"[0-9]{3,6}-[a-z_+]{1,64}\.wav")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_TIMELINE_BYTES = 64 << 20  # about 250,000 takes: far past any chapter


@dataclass(frozen=True)
class Take:
    index: int
    key: str
    segments: tuple[str, ...]
    start_sample: int
    end_sample: int
    pause_samples: int
    mark: str = ""  # a mark of the take's audio (lot 1's ``audio_mark``): "" when unreadable


@dataclass(frozen=True)
class Chapter:
    name: str
    state: str
    rate: int = 0
    takes: tuple[Take, ...] = ()
    audio: Path | None = None
    version: int | None = None
    stamp: tuple[int, ...] = ()

    @property
    def assembled(self) -> bool:
        return self.state == "assembled"

    @property
    def samples(self) -> int:
        return self.takes[-1].end_sample if self.takes else 0

    def seconds(self, samples: int) -> float:
        return round(samples / self.rate, 6) if self.rate else 0.0


@dataclass
class Group:
    """Takes heard together: one extract of lot 1, or one take in its context."""

    start: int  # samples of the chapter
    end: int
    takes: list[int]
    extract: Path | None = None
    reasons: list[str] = field(default_factory=list)


# -- the files of lot 1, read back ----------------------------------------------------------


_memo_lock = threading.Lock()
_log = logging.getLogger(__name__)
_chapters: dict[tuple[str, str, str], tuple[tuple[int, ...], Chapter]] = {}
_ANNOTATIONS = views._FileMemo()
_INDEXES = views._FileMemo(limit=4096)
_AUDITS = views._FileMemo()


_NONE = filememo.MISSING


def _find(memo: dict[Any, tuple[Any, Any]], limit: int, project: Project, kind: str,
          key: tuple[str, ...], stamp: tuple[Any, ...],
          more: Callable[[], Any] | None = None) -> Any:  # fmt: skip
    """What ``memo`` holds for ``key`` under ``stamp``, else the index of the work (``kind``;
    ``more``: what it asks besides), else ``_NONE``. The first of ``key`` is the work."""
    with _memo_lock:
        kept = memo.get(key)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    if filememo.index_of(project.root) is None:
        return _NONE
    found = filememo.recall(project.root, kind, "/".join(key[1:]), (stamp, more and more()))
    if found is not _NONE:
        _keep(memo, limit, key, stamp, found)
    return found


def _keep(memo: dict[Any, tuple[Any, Any]], limit: int, key: tuple[str, ...],
          stamp: tuple[Any, ...], found: Any) -> None:  # fmt: skip
    with _memo_lock:
        if len(memo) > limit:
            memo.clear()
        memo[key] = (stamp, found)


def _keep_too(project: Project, kind: str, key: tuple[str, ...], stamp: tuple[Any, ...],
              found: Any, more: Callable[[], Any] | None = None) -> None:  # fmt: skip
    """In the index as well, under what ``_find`` asks."""
    if filememo.index_of(project.root) is not None:
        filememo.remember(project.root, kind, "/".join(key[1:]), (stamp, more and more()), found)


def _stat(path: Path) -> tuple[int, int] | None:
    found = filememo.stamp(path)
    return None if found is None else (found[0], found[1])


def load_chapter(project: Project, volume: str, name: str) -> Chapter:
    """The chapter as its two files say, checked; kept while neither file changes."""
    audio = chapter_path(project.root, volume, name)
    timeline = timeline_path(audio)
    sound, line = _stat(audio), _stat(timeline)
    if sound is None and line is None:
        return Chapter(name, "not_assembled")
    if sound is None or line is None:
        return Chapter(name, "unmatched")
    stamp = (*sound, *line)
    key = (str(project.root), volume, name)
    with _memo_lock:
        kept = _chapters.get(key)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    try:
        chapter = _parse(volume, name, audio, timeline, sound, line)
    except Unfit:
        chapter = Chapter(name, "unreadable")
    chapter = Chapter(chapter.name, chapter.state, chapter.rate, chapter.takes, chapter.audio,
                      chapter.version, stamp)  # fmt: skip
    with _memo_lock:
        if len(_chapters) > 2048:
            _chapters.clear()
        _chapters[key] = (stamp, chapter)
    return chapter


def _parse(volume: str, name: str, audio: Path, timeline: Path, sound: tuple[int, int],
           line: tuple[int, int]) -> Chapter:  # fmt: skip
    if line[0] > MAX_TIMELINE_BYTES:
        raise Unfit("too large")
    try:
        data = strict_json(timeline.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise Unfit("not JSON") from error
    if not isinstance(data, dict) or data.get("format") != TIMELINE_FORMAT:
        raise Unfit("format")
    size, mtime = data.get("audio_size"), data.get("audio_mtime_ns")
    if not (is_whole(size) and is_whole(mtime)):
        raise Unfit("audio")
    if (size, mtime) != sound:  # an assembly interrupted between the two renames
        return Chapter(name, "unmatched")
    if (data.get("volume"), data.get("chapter"), data.get("audio")) != (volume, name, audio.name):
        raise Unfit("names")
    rate = data.get("rate")
    if not is_whole(rate) or rate <= 0:
        raise Unfit("rate")
    try:
        file_rate, count = wav.info(audio)
    except (OSError, ValueError) as error:
        raise Unfit("audio") from error
    if file_rate != rate:
        raise Unfit("rate")
    items = data.get("takes")
    if not isinstance(items, list) or not items:
        raise Unfit("takes")
    takes = []
    previous = 0
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise Unfit("take")
        key, ids = item.get("key"), item.get("segment_ids")
        start, end = item.get("start_sample"), item.get("end_sample")
        if not (isinstance(key, str) and _KEY.fullmatch(key)):
            raise Unfit("key")
        if not (isinstance(ids, list) and ids and len(ids) <= 4096):
            raise Unfit("segments")
        if not all(isinstance(i, str) and _SEGMENT.fullmatch(i) for i in ids):
            raise Unfit("segments")
        if not (is_whole(start) and is_whole(end) and previous <= start < end <= count):
            raise Unfit("place")  # backwards, overlapping, negative, or past the file's end
        mark = item.get("mark")
        mark = mark if isinstance(mark, str) and _MARK.fullmatch(mark) else ""
        takes.append(Take(index, key, tuple(ids), start, end, start - previous, mark))
        previous = end
    return Chapter(name, "assembled", rate, tuple(takes), audio, line[1] // 1000)


def chapter_names(project: Project, volume: str) -> list[str]:
    """The chapters of the volume, in order: lot 1's one list (``text.chapters
    .volume_chapters``: those ``chapters.toml`` keeps, annotated), ASCII digits only. A
    ``chapters.toml`` that cannot be read lists none (``fullcast check`` says why)."""
    from fullcast.text.chapters import volume_chapters

    try:
        names = volume_chapters(project, volume)
    except (FullcastError, OSError, ValueError):
        return []
    return [n for n in names if _CHAPTER.fullmatch(n)]


@dataclass(frozen=True)
class SegmentInfo:
    text: str
    voice: str | None
    family: str | None
    nuance: str | None
    tag: bool


def _read_annotation(path: Path) -> dict[str, SegmentInfo]:
    from fullcast.annotation.model import load_annotation

    try:
        annotation = load_annotation(path)
    except Exception:  # noqa: BLE001 - a broken annotation only hides its words here
        return {}
    out = {}
    for s in annotation.segments:
        if not isinstance(s.id, str):
            continue
        out[s.id] = SegmentInfo(
            s.text if isinstance(s.text, str) else "",
            s.voice if isinstance(s.voice, str) else None,
            s.family if isinstance(s.family, str) else None,
            s.nuance if isinstance(s.nuance, str) and s.nuance else None,
            s.dialogue_tag is True,
        )
    return out


def segments_of(project: Project, volume: str, name: str) -> dict[str, SegmentInfo]:
    return _ANNOTATIONS.get(project.annotations_dir / volume / f"{name}.json",
                            _read_annotation) or {}  # fmt: skip


@dataclass(frozen=True)
class Extract:
    file: str
    kinds: tuple[str, ...]
    segments: tuple[str, ...]
    start: float
    end: float


def _read_index(path: Path) -> tuple[bool, tuple[Extract, ...]] | None:
    try:
        data = strict_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, Unfit):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("whole_chapter"), bool):
        return None
    items = data.get("extracts")
    if not isinstance(items, list):
        return None
    found = []
    for item in items:
        if not isinstance(item, dict):
            return None
        name, kinds, ids = item.get("file"), item.get("kinds"), item.get("segment_ids")
        start, end = item.get("start"), item.get("end")
        if not (isinstance(name, str) and _EXTRACT.fullmatch(name)):
            return None
        if not (isinstance(kinds, list) and kinds and all(k in KINDS for k in kinds
                                                           if isinstance(k, str))):  # fmt: skip
            return None
        if not all(isinstance(k, str) for k in kinds):
            return None
        if not (isinstance(ids, list) and all(isinstance(i, str) and _SEGMENT.fullmatch(i)
                                              for i in ids)):  # fmt: skip
            return None
        if not (is_number(start) and is_number(end) and 0 <= start < end):
            return None
        found.append(Extract(name, tuple(kinds), tuple(ids), float(start), float(end)))
    return data["whole_chapter"], tuple(found)


Index = tuple[bool, tuple[Extract, ...]]


def relisten_of(project: Project, volume: str, name: str) -> Index | None:
    return _INDEXES.get(project.root / RELISTEN_DIR / volume / name / INDEX_FILE, _read_index)


def _read_audit(path: Path) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    try:
        data = strict_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, Unfit):
        return "unreadable", ()
    items = data.get("to_listen") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return "unreadable", ()
    found = []
    for item in items:
        if not isinstance(item, dict):
            continue
        chapter, key, reason = item.get("chapter"), item.get("key"), item.get("reason")
        if (isinstance(chapter, str) and _CHAPTER.fullmatch(chapter) and isinstance(key, str)
                and _KEY.fullmatch(key) and reason in (*LISTEN_NOTES, SUSPECT)):  # fmt: skip
            found.append((chapter, key, reason))
    return "ok", tuple(found)


def audit_of(project: Project, volume: str) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    """The audit's ``to_listen`` (none, ok or unreadable), for a volume read only: past the
    boundary lot 1 writes the audit to ``build/private/``, and the page shows counts only."""
    if project.is_restricted(volume):
        return "none", ()
    found = _AUDITS.get(project.root / AUDIT_DIR / f"{volume}.json", _read_audit)
    return found if found is not None else ("none", ())


# -- what to listen to ------------------------------------------------------------------------


def _ordered(reasons: set[str]) -> list[str]:
    return [r for r in LISTEN_REASONS if r in reasons]


@dataclass(frozen=True)
class Listen:
    groups: list[Group]
    reasons: dict[int, list[str]]  # each take to listen to, with its own reasons

    @property
    def count(self) -> int:
        return len(self.reasons)


_listens: dict[tuple[str, str, str], tuple[tuple[Any, ...], Listen]] = {}


def rules_files(project: Project, volume: str) -> tuple[Path, ...]:
    """The files the plan of a chapter reads besides its annotation: the lexicon, the cast, the
    volume's retakes."""
    root = Path(project.root)
    return (root / LEXICON_FILE, root / CAST_FILE, root / CHARACTERS_FILE,
            root / NUANCES_FILE, Retakes.path_for(project, volume))  # fmt: skip


def _rules_stamp(project: Project, volume: str) -> tuple[Any, ...]:
    """What the plan of a chapter reads besides its annotation (``Planner.readings``): the
    settings themselves (``project`` may be older than its file), the voices refused, then
    ``rules_files`` by size and time."""
    return (project, RemarkLog(project).refusals(volume),
            *(_stat(p) for p in rules_files(project, volume)))  # fmt: skip


def _listen_stamp(project: Project, volume: str, chapter: Chapter,
                  audit: tuple[tuple[str, str, str], ...],
                  rules: tuple[Any, ...]) -> tuple[Any, ...]:  # fmt: skip
    """What ``find_listen`` reads, by size and time (``listen_of``); ``rules``: those of the
    judge it asks."""
    return (chapter.stamp, audit, rules, voice_history.token(project.root),
            _stat(project.root / RELISTEN_DIR / volume / chapter.name / INDEX_FILE),
            _stat(project.annotations_dir / volume / f"{chapter.name}.json"),
            _stat(cache.take_audio(project.root, "x").parent))  # fmt: skip


def revision_of(project: Project, volume: str, chapter: Chapter,
                audit: tuple[tuple[str, str, str], ...]) -> int | None:  # fmt: skip
    """A number that changes when what the chapter's view shows changes without the chapter
    being assembled again (a take's record, an extract, the annotation, the audit, a remark):
    the page fetches the chapter again, but keeps its player (``version`` did not change).
    A checksum of sizes and times: it says nothing of the files' content."""
    if not chapter.assembled:
        return None
    rules = _rules_stamp(project, volume)
    stamp = (_listen_stamp(project, volume, chapter, audit, rules), _stat(RemarkLog(project).path))
    return zlib.crc32(repr(stamp).encode("utf-8"))


_finding: dict[tuple[str, str, str], threading.Lock] = {}


def listen_of(project: Project, volume: str, chapter: Chapter,
              audit: tuple[tuple[str, str, str], ...] = (),
              judge: Judge | None = None) -> Listen:  # fmt: skip
    """``find_listen``, kept while none of the files it reads changes: the chapter's two
    files, its relisten index, its annotation, the audit (``audit``), the settings, lexicon
    and cast it is planned with, the bounds of the voices, and the folder of the take records
    (a record is written by a rename into it, which changes the folder's time): a poll of the
    chapter list then costs a few ``stat`` per chapter, not one per take. Two answers never
    look for the same chapter at once: the second waits for the first. ``judge``: the volume's,
    for several chapters; what it finds is kept under its own rules, so never served once they
    changed."""
    if not chapter.assembled:
        return Listen([], {})
    judge = judge or Judge(project, volume)
    stamp = _listen_stamp(project, volume, chapter, audit, judge.planner.rules)
    key = (str(project.root), volume, chapter.name)

    def played() -> str:
        return judge.planner.played

    with _memo_lock:
        finding = _finding.setdefault(key, threading.Lock())
    with finding:
        found = _find(_listens, 2048, project, "listen", key, stamp, played)
        if found is _NONE:
            records = None
            if key not in _listens:
                records = read_records(project, [take.key for take in chapter.takes])
            found = find_listen(project, volume, chapter, audit, judge, records)
            _keep(_listens, 2048, key, stamp, found)
            if not judge.planner.failed:  # else made without the plan: not for the next launch
                _keep_too(project, "listen", key, stamp, found, played)
    return found


def listen_known(project: Project, volume: str, chapter: Chapter,
                 audit: tuple[tuple[str, str, str], ...], judge: Judge) -> bool:  # fmt: skip
    """Whether ``listen_of`` has nothing to look for."""
    stamp = _listen_stamp(project, volume, chapter, audit, judge.planner.rules)
    key = (str(project.root), volume, chapter.name)
    return _find(_listens, 2048, project, "listen", key, stamp,
                 lambda: judge.planner.played) is not _NONE  # fmt: skip


def checks_of(project: Project, volume: str, chapter: Chapter, listen: Listen,
              judge: Judge) -> dict[int, dict[str, Any]]:  # fmt: skip
    """What is shown beside each take of ``chapter`` to listen to, by its index."""
    from fullcast.languages import project_language

    segments = segments_of(project, volume, chapter.name)
    readings = judge.planner.readings(chapter) if listen.groups else {}
    language = project_language(project)
    found = {}
    for i in dict.fromkeys(i for group in listen.groups for i in group.takes):
        take = chapter.takes[i]
        text = _words(take, segments)["text"]
        mine = readings.get(take.key) or ([text] if text else [])
        found[i] = check_of(project, take, mine, language, judge, chapter,
                            SUSPECT in listen.reasons.get(i, ()))  # fmt: skip
    return found


def find_listen(project: Project, volume: str, chapter: Chapter,
                audit: tuple[tuple[str, str, str], ...] = (),
                judge: Judge | None = None,
                records: dict[str, Record | None] | None = None) -> Listen:  # fmt: skip
    """The places of ``chapter`` to listen to, in chapter order, each take once: lot 1's
    extracts first, then each take flagged by its record or by the audit and in no extract,
    alone with lot 1's margins. A take inside an extract gets the extract's kinds that fit it
    (``tag`` for a speech tag, ``changed`` for one with no other reason), or all of them when
    nothing tells which is its own."""
    if not chapter.assembled:
        return Listen([], {})
    takes = chapter.takes
    reasons: dict[int, set[str]] = {}
    now = judge or Judge(project, volume)
    for take in takes:
        record = records[take.key] if records else record_of(project, take.key)
        if record is None:
            continue
        if not record.accepted and not now.accepted(chapter, take, record):
            reasons.setdefault(take.index, set()).add("below_threshold")
        for note in LISTEN_NOTES:
            if note in record.codes:
                reasons.setdefault(take.index, set()).add(note)
    by_key: dict[str, list[int]] = {}
    for take in takes:
        by_key.setdefault(take.key, []).append(take.index)
    for name, key, reason in audit:
        if name == chapter.name:
            for index in by_key.get(key, []):
                reasons.setdefault(index, set()).add(reason)
    segments = segments_of(project, volume, chapter.name)
    groups: list[Group] = []
    placed: set[int] = set()
    index = relisten_of(project, volume, chapter.name)
    folder = project.root / RELISTEN_DIR / volume / chapter.name
    for extract in index[1] if index else ():
        start = round(extract.start * chapter.rate)
        end = round(extract.end * chapter.rate)
        if end > chapter.samples + chapter.rate:  # an extract of another assembly
            continue
        ids = set(extract.segments)
        inside = [t.index for t in takes if t.index not in placed and set(t.segments) <= ids
                  and t.start_sample < end and t.end_sample > start]  # fmt: skip
        if not inside:
            continue
        for i in inside:
            mine = reasons.setdefault(i, set())
            tag = all(segments.get(s) is not None and segments[s].tag for s in takes[i].segments)
            if "tag" in extract.kinds and tag:
                mine.add("tag")
        if "changed" in extract.kinds:
            plain = [i for i in inside if not reasons[i]]
            for i in plain or inside:
                reasons[i].add("changed")
        for i in inside:
            if not reasons[i]:  # nothing tells which kind is its own: the extract's
                reasons[i].update(extract.kinds)
        placed.update(inside)
        groups.append(Group(start, min(end, chapter.samples), inside, folder / extract.file))
    margin = round(MARGIN_SECONDS * chapter.rate)
    cap = round(MAX_EXTRACT_SECONDS * chapter.rate)
    for i in sorted(reasons):
        if i in placed or not reasons[i]:
            continue
        take = takes[i]
        following = takes[i + 1].start_sample if i + 1 < len(takes) else take.end_sample
        start = max(0, take.start_sample - take.pause_samples - margin)
        end = min(chapter.samples, following + margin)
        if end - start > cap:  # long pauses around it: the take and its margins only
            start = max(0, take.start_sample - margin)
            end = min(chapter.samples, take.end_sample + margin)
        groups.append(Group(start, end, [i]))
    for group in groups:
        group.reasons = _ordered(set().union(*(reasons[i] for i in group.takes)))
    groups.sort(key=lambda g: (g.start, g.takes[0]))
    taken = {i for g in groups for i in g.takes}
    return Listen(groups, {i: _ordered(reasons[i]) for i in sorted(taken)})


# -- why a take is to listen to: its words, score, reasons and tries --------------------------


# of the chapter as it is planned now: the readings of its takes by key, the keys of those that
# are speech tags behind their carrier, the voice of each
_Planned = tuple[dict[str, list[str]], set[str], dict[str, str]]
_plans: dict[tuple[str, str, str], tuple[tuple[Any, ...], _Planned]] = {}


class Planner:
    """Loads the volume's plan context once, for the chapters that need it (one request)."""

    def __init__(self, project: Project, volume: str) -> None:
        self.project, self.volume = project, volume
        self._context: Any = None
        self._played: Any = None
        self.failed = False  # a chapter could not be planned: perhaps only just now
        self.rules = _rules_stamp(project, volume)

    @property
    def played(self) -> str:
        """The files the voices of the volume play, by size and times: a plan reads them too.
        In memory a plan is kept without looking at them; in the index, which outlives the
        server, never."""
        from fullcast.ui.voices_api import played_stamps

        if self._played is None:
            try:
                stamps = played_stamps(self.project, self.volume)
            except (FullcastError, OSError, ValueError):
                stamps = {}
                self.failed = True
            told = repr(sorted((str(path), stamp) for path, stamp in stamps.items()))
            self._played = hashlib.sha256(told.encode("utf-8", "replace")).hexdigest()
        return self._played

    def _stamp(self, chapter: Chapter) -> tuple[Any, ...]:
        annotation = self.project.annotations_dir / self.volume / f"{chapter.name}.json"
        return chapter.stamp, self.rules, _stat(annotation)

    def known(self, chapter: Chapter) -> _Planned | None:
        """``chapter`` as planned from the files as they are, when that was done already."""
        key = (str(self.project.root), self.volume, chapter.name)
        found = _find(_plans, 2048, self.project, "plan", key, self._stamp(chapter),
                      lambda: self.played)  # fmt: skip
        return None if found is _NONE else found

    def _planned(self, chapter: Chapter) -> _Planned:
        """The chapter as planned now; kept while its files do not change. Empty when it cannot
        be planned now."""
        from fullcast.engine.plan import PlanContext, build_plan
        from fullcast.quality.audit import _readings

        known = self.known(chapter)
        if known is not None:
            return known
        key, stamp = (str(self.project.root), self.volume, chapter.name), self._stamp(chapter)
        found: _Planned = ({}, set(), {})
        try:
            if self._context is None:
                self._context = PlanContext.load(self.project, self.volume)
            plan = build_plan(self.project, self.volume, chapter.name, context=self._context)
            readings, tags, voices = found
            for take in plan:
                readings.setdefault(take.key, _readings(take, self._context.language))
                voices[take.key] = take.voice
                if take.carrier:
                    tags.add(take.key)
            if not self.failed:
                _keep_too(self.project, "plan", key, stamp, found, lambda: self.played)
        except Exception:  # noqa: BLE001 - an annotation that cannot be planned: book text only
            found = ({}, set(), {})
            self.failed = True
        _keep(_plans, 2048, key, stamp, found)
        return found

    def readings(self, chapter: Chapter) -> dict[str, list[str]]:
        """The expected readings of each take of ``chapter``, by key (``audit._readings``:
        the text sent and the book's; for a speech tag behind its carrier, the tag), as the
        chapter is planned now. Empty when it cannot be planned now."""
        return self._planned(chapter)[0]

    def voice_of(self, chapter: Chapter, key: str) -> str:
        """The voice of take ``key`` of ``chapter``, as planned now ("": not planned)."""
        return self._planned(chapter)[2].get(key, "")

    def is_tag(self, chapter: Chapter, key: str) -> bool:
        """Whether take ``key`` of ``chapter`` is a speech tag behind its carrier, as planned
        now."""
        return key in self._planned(chapter)[1]


_accepted: dict[tuple[str, str, str, str], tuple[tuple[Any, ...], bool]] = {}


class Judge:
    """The verdict of a stored take as the rule stands now (``quality.forced``), for the
    takes of one volume: a refused record may be accepted now (Whisper's spelling of a word
    said right). Loads the plan and the lexicon only when a refused record is met."""

    def __init__(self, project: Project, volume: str) -> None:
        self.project, self.volume = project, volume
        self.planner = Planner(project, volume)
        self._rejudge: Any = None

    def rejudge(self) -> Any:
        from fullcast.quality.forced import Rejudge

        if self._rejudge is None:
            try:
                self._rejudge = Rejudge.for_project(self.project, self.volume)
            except (FullcastError, OSError, ValueError):
                _log.debug("rejudge: the volume's settings or lexicon cannot be read")
                self._rejudge = False
        return self._rejudge

    def verdict(self, chapter: Chapter, take: Take, readings: list[str]) -> Any:
        """The current verdict of ``take`` (None: no record, or none to judge with)."""
        from fullcast.quality.transcript import read_take_record

        rejudge = self.rejudge()
        if not rejudge or not readings:
            return None
        try:
            stored = read_take_record(cache.take_audio(self.project.root, take.key))
            if stored is None:
                return None
            return rejudge.verdict(stored, readings, self.planner.is_tag(chapter, take.key),
                                   self.planner.voice_of(chapter, take.key))  # fmt: skip
        except Exception:  # noqa: BLE001 - a record of another shape: judged as stored
            _log.debug("rejudge: a record could not be judged again")
            return None

    def stamp_of(self, chapter: Chapter, take: Take, readings: list[str],
                 by_its_bound: bool) -> tuple[Any, ...]:  # fmt: skip
        """What a verdict on ``take`` is made from: its record, what it is expected to say, the
        rules of the words, and (``by_its_bound``) the print of its voice's references and the
        voice's bound."""
        rejudge = self.rejudge()
        rules = rejudge and (rejudge.plausible, rejudge.lexicon.fingerprint)
        voice = self.planner.voice_of(chapter, take.key) if by_its_bound else ""
        bound = (rejudge.bounds.centre(voice), rejudge.bounds.of(voice)) if (
            rejudge and voice) else None  # fmt: skip
        return (_stat(transcript_path(cache.take_audio(self.project.root, take.key))), take.key,
                readings, self.planner.is_tag(chapter, take.key), self.project.language,
                self.project.spoken_numbers, rules, bound)  # fmt: skip

    def accepted(self, chapter: Chapter, take: Take, record: Record) -> bool:
        """Whether ``take``, refused in its ``record``, is accepted now; kept while neither
        its record, nor what it is expected to say, nor the lexicon, nor the bound of its
        voice changes."""
        from fullcast.quality.forced import CUT_AWAY, TEXT_CODES

        # a drift is forgiven only by a voice's own bound
        drifted = "voice_drift" in record.codes and voice_history.token(self.project.root) != 0
        if not drifted and not any(c in TEXT_CODES or c in CUT_AWAY for c in record.codes):
            return False  # nothing the rule judges again: no plan needed
        readings = self.planner.readings(chapter).get(take.key, [])
        rejudge = self.rejudge()
        if not rejudge or not readings:
            return False
        stamp = self.stamp_of(chapter, take, readings, drifted)
        key = (str(self.project.root), self.volume, chapter.name, str(take.index))
        found = _find(_accepted, 100_000, self.project, "accepted", key, stamp)
        if found is _NONE:
            verdict = self.verdict(chapter, take, readings)
            found = verdict is not None and verdict.accepted
            _keep(_accepted, 100_000, key, stamp, found)
            _keep_too(self.project, "accepted", key, stamp, found)
        return found


_checks: dict[tuple[str, str, str, str], tuple[tuple[Any, ...], dict[str, Any]]] = {}


def check_of(project: Project, take: Take, readings: list[str], language: Any, judge: Judge,
             chapter: Chapter, suspect: bool) -> dict[str, Any]:  # fmt: skip
    """``take_check``, kept while nothing it looks at changes: what a verdict on the take is
    made from (``Judge.stamp_of``; the bound of its voice for a take refused for its drift, or
    a suspect one) and, for a suspicion, the take's audio, whose length counts. Nobody changes
    what is given back."""
    record = record_of(project, take.key)
    by_its_bound = suspect or (record is not None and "voice_drift" in record.codes)
    stamp = (*judge.stamp_of(chapter, take, readings, by_its_bound), suspect,
             suspect and _stat(cache.take_audio(project.root, take.key)))  # fmt: skip
    key = (str(project.root), judge.volume, chapter.name, str(take.index))
    found = _find(_checks, 100_000, project, "check", key, stamp)
    if found is _NONE:
        found = take_check(project, take, readings, language, judge, chapter, suspect)
        _keep(_checks, 100_000, key, stamp, found)
        _keep_too(project, "check", key, stamp, found)
    return found


def take_check(project: Project, take: Take, readings: list[str],
               language: Any, judge: Judge | None = None,
               chapter: Chapter | None = None,
               suspect: bool = False) -> dict[str, Any]:  # fmt: skip
    """What the page shows beside a take to listen to (readable volumes only): the words
    expected and heard, aligned and marked (``quality.alignment``), those that differ paired
    in ``runs`` (word ranges on both sides), the score and the threshold, each reason with its
    value and unit, and the tries. Words are None when the take has no record, or nothing to
    compare with. ``suspect``: one of the volume's most suspect takes (``fullcast audit``),
    with its suspicion and its parts (``quality.suspicion``)."""
    from fullcast.quality.alignment import align
    from fullcast.quality.transcript import read_take_record

    record = record_of(project, take.key)
    try:
        stored = read_take_record(cache.take_audio(project.root, take.key))
    except Exception:  # noqa: BLE001 - a record of another shape only hides its words here
        stored = None
    words = None
    now = None
    if judge is not None and chapter is not None and record is not None and not record.accepted:
        now = judge.verdict(chapter, take, readings)
        if now is not None and not now.accepted:
            now = None
    if stored is not None and readings and any(r.strip() for r in readings):
        aligned = align(readings, stored.transcript, language)
        if judge is not None and judge.rejudge():
            _mark_excused(aligned, readings, stored.transcript, judge.rejudge())
        words = aligned.to_dict()
        words["heard_text"] = stored.transcript.text.strip()
        # the text sent to the engine was the closest, and its words are not the book's
        words["as_sent"] = (
            words.pop("reading") == 0
            and len(readings) > 1
            and language.tokens(readings[0]) != language.tokens(readings[-1])
        )
        # the words that differ, paired: what the page says in sentences
        book = readings[-1] if words["as_sent"] else None
        words["runs"] = [run.to_dict() for run in aligned.runs(language, book)]
    measures = record.measures if record is not None else ()
    if now is not None:  # accepted as the rule stands now: its verdict
        measures = tuple((r.code, r.value) for r in now.reasons if r.code in REASONS)
    found = None
    if suspect and stored is not None and stored.verdict is not None:
        from fullcast.quality.suspicion import suspicion

        rejudge = judge.rejudge() if judge is not None and chapter is not None else None
        try:
            rate, count = wav.info(cache.take_audio(project.root, take.key))
            if rejudge:
                found = rejudge.suspicion(stored, now or stored.verdict, count / rate,
                                          judge.planner.voice_of(chapter, take.key))  # fmt: skip
            else:
                found = suspicion(now or stored.verdict, count / rate)
        except (OSError, ValueError):
            found = None
    return {
        "index": take.index,
        "score": None if record is None else (now.score if now is not None else record.score),
        "threshold": THRESHOLD,
        "accepted": None if record is None else (now is not None or record.accepted),
        "reasons": [] if record is None else [
            {"code": code, "value": value, "unit": REASONS[code].unit}
            for code, value in measures],
        "tries": None if record is None else record.tries,
        "words": words,
        # the book's words of this take alone: a line cut into several takes gives each its part
        "book": readings[-1].strip() if readings else None,
        **({"suspicion": {"value": found.value, "parts": [
            {"code": code, "value": value} for code, value in found.parts]}}
           if found is not None else {}),
    }  # fmt: skip


def _mark_excused(aligned: Any, readings: list[str], transcript: Any, rejudge: Any) -> None:
    """Mark ``excused`` each span written otherwise that the rule forgives
    (``quality.forced.span_excuse``), each expected word of it with its forced probability."""
    from fullcast.quality.forced import by_reading, span_excuse

    options = [r for r in readings if r and r.strip()] or readings[:1]
    reading = readings[aligned.reading] if aligned.reading < len(readings) else options[0]
    probabilities = by_reading(transcript).get(reading)
    variants = rejudge.variants(readings)
    words = getattr(rejudge.language, "audit_words", None)
    for span in aligned.spans:
        if span.op != "replace":
            continue
        said = aligned.expected_tokens[span.i1 : span.i2]
        got = aligned.heard_tokens[span.j1 : span.j2]
        if span_excuse(said, got, span.i1, probabilities, rejudge.plausible, variants,
                       words) is None:  # fmt: skip
            continue
        aligned.mark(span, "excused")
        for i in range(span.i1, span.i2):
            if probabilities and i in probabilities:
                aligned.expected[aligned.expected_word_of[i]].probability = probabilities[i]


# -- the routes -----------------------------------------------------------------------------


def _known(project: Project, volume: str) -> str:
    """``volume`` when it is a volume of the work (``views.known_volumes``: the overview's)."""
    if not (views.is_volume_name(volume) and volume in views.known_volumes(project)):
        raise ApiError(404, "unknown_volume")
    return volume


def _known_volume(request: Request) -> str:
    return _known(request.project, request.params["volume"])


def _named_chapter(project: Project, volume: str, name: object) -> str:
    if not isinstance(name, str) or not _CHAPTER.fullmatch(name):
        raise ApiError(404, "unknown_chapter")
    if name not in chapter_names(project, volume):
        raise ApiError(404, "unknown_chapter")
    return name


def _assembled(project: Project, volume: str, name: object) -> Chapter:
    chapter = load_chapter(project, volume, _named_chapter(project, volume, name))
    if not chapter.assembled:
        raise ApiError(409, "not_assembled")
    return chapter


def _sound(request: Request, path: Path | None, volume: str) -> str | None:
    if path is None:
        return None
    try:
        return request.app.listed_media_url(path, volume=volume)
    except ValueError:  # gone, or not a sound: nothing to play
        return None


def _summary(project: Project, volume: str, name: str,
             audit: tuple[tuple[str, str, str], ...], judge: Judge) -> dict[str, Any]:  # fmt: skip
    chapter = load_chapter(project, volume, name)
    if not chapter.assembled:
        return {"chapter": Label(name), "state": Label(chapter.state), "takes": None,
                "seconds": None, "to_listen": None, "version": None,
                "revision": None, "whole": None}  # fmt: skip
    listen = listen_of(project, volume, chapter, audit, judge)
    index = relisten_of(project, volume, name)
    return {"chapter": Label(name), "state": Label(chapter.state), "takes": len(chapter.takes),
            "seconds": chapter.seconds(chapter.samples), "to_listen": listen.count,
            "version": chapter.version,
            "revision": revision_of(project, volume, chapter, audit),
            # to be heard whole (assembled for the first time, or changed almost everywhere)
            "whole": index[0] if index else None}  # fmt: skip


def _shown_remark(record: dict[str, Any]) -> dict[str, Any]:
    at, text = record.get("at"), record.get("text")
    return {"id": record["id"], "at": at if isinstance(at, str) else None,
            "text": text if isinstance(text, str) else "", "done": record["done"],
            "doubts": doubts_of(record)}  # fmt: skip


def _remarks_elsewhere(project: Project, volume: str, listed: set[str]) -> list[dict[str, Any]]:
    """The remarks on takes of ``volume`` whose chapter the tab no longer lists (not kept by
    ``chapters.toml`` any more, or no longer annotated): shown under the volume, apart, with
    the chapter and segment they named. A remark is never hidden."""
    found = []
    for record in RemarkLog(project).records():
        chapter, segment = record.get("chapter"), record.get("segment_id")
        if record.get("volume") != volume or not isinstance(chapter, str) or chapter in listed:
            continue
        found.append({**_shown_remark(record), "chapter": chapter,
                      "segment": segment if isinstance(segment, str) else None})  # fmt: skip
    return found


@route("GET", "/api/volumes/<volume>/chapters")
def get_chapters(request: Request) -> dict[str, Any]:
    volume = _known_volume(request)
    project = request.project
    _, audit = audit_of(project, volume)
    names = chapter_names(project, volume)
    judge = Judge(project, volume)
    chapters = [_summary(project, volume, name, audit, judge) for name in names]

    def view() -> dict[str, Any]:
        return {"chapters": chapters}

    def readable() -> dict[str, Any]:
        elsewhere = _remarks_elsewhere(project, volume, set(names))
        return {"chapters": chapters, "elsewhere_remarks": elsewhere}

    return views.volume_view(project, volume, readable, view, fields=FIELDS)


def _parts(chapter: Chapter) -> list[tuple[int, int] | None]:
    return line_parts([take.segments for take in chapter.takes])


def _words(take: Take, segments: dict[str, SegmentInfo]) -> dict[str, Any]:
    found = [segments.get(s) for s in take.segments]
    known = [s for s in found if s is not None]
    first = known[0] if known else None
    return {
        "text": "".join(s.text for s in known).strip() or None,
        "voice": first.voice if first else None,
        "emotion": first.family if first else None,
        "nuance": first.nuance if first else None,
        "tag": bool(known) and len(known) == len(found) and all(s.tag for s in known),
    }


def _remarks(project: Project, volume: str, chapter: Chapter) -> tuple[dict[int, list], list]:
    """The remarks on the chapter's takes, by take (``take_of_remark``), each saying whether
    its take changed since; those that fit no take of the chapter now, apart: a remark is never
    hidden."""
    by_take: dict[int, list] = {}
    others = []
    for record in RemarkLog(project).records():
        if record.get("volume") != volume or record.get("chapter") != chapter.name:
            continue
        shown = _shown_remark(record)
        index, changed = take_of_remark(chapter.takes, record)
        segment = record.get("segment_id")
        if index is None:
            others.append({**shown, "segment": segment if isinstance(segment, str) else None})
        else:
            by_take.setdefault(index, []).append({**shown, "changed": changed is True})
    return by_take, others


@route("GET", "/api/volumes/<volume>/chapters/<chapter>")
def get_chapter(request: Request) -> dict[str, Any]:
    volume = _known_volume(request)
    project = request.project
    name = _named_chapter(project, volume, request.params["chapter"])
    chapter = load_chapter(project, volume, name)
    _, audit = audit_of(project, volume)
    listen = listen_of(project, volume, chapter, audit)
    seconds = chapter.seconds(chapter.samples) if chapter.assembled else None
    revision = revision_of(project, volume, chapter, audit)

    judge = Judge(project, volume)

    def restricted() -> dict[str, Any]:
        below = 0
        for take in chapter.takes:
            record = record_of(project, take.key)
            below += record is not None and not record.accepted and not judge.accepted(
                chapter, take, record)  # fmt: skip
        return {"chapter": Label(name), "state": Label(chapter.state),
                "count": len(chapter.takes), "seconds": seconds,
                "to_listen": listen.count, "below": below,
                "version": chapter.version, "revision": revision}  # fmt: skip

    def readable() -> dict[str, Any]:
        segments = segments_of(project, volume, name)
        # a chapter not assembled (any more): its remarks fit no take, listed apart
        remarks, others = _remarks(project, volume, chapter)
        whole = relisten_of(project, volume, name)
        takes = []
        for take, part in zip(chapter.takes, _parts(chapter), strict=True):
            record = record_of(project, take.key)
            verdict = None if record is None else {
                "accepted": record.accepted, "score": record.score,
                "reasons": list(record.codes)}  # fmt: skip
            if record is not None and not record.accepted:
                readings = judge.planner.readings(chapter).get(take.key, [])
                now = judge.verdict(chapter, take, readings)
                if now is not None and now.accepted:  # as the rule stands now (quality.forced)
                    verdict = {"accepted": True, "score": now.score,
                               "reasons": [c for c in now.codes if c in REASONS]}  # fmt: skip
            takes.append({
                "index": take.index,
                "key": take.key,
                "start": chapter.seconds(take.start_sample),
                "end": chapter.seconds(take.end_sample),
                "pause": chapter.seconds(take.pause_samples),
                "segments": list(take.segments),
                "part": None if part is None else list(part),
                **_words(take, segments),
                "verdict": verdict,
                "tries": None if record is None else record.tries,
                "listen": listen.reasons.get(take.index, []),
                "remarks": remarks.get(take.index, []),
            })  # fmt: skip
        return {"chapter": name, "state": chapter.state, "seconds": seconds,
                "version": chapter.version, "revision": revision,
                "audio": _sound(request, chapter.audio, volume),
                "whole": whole[0] if whole else None, "takes": takes,
                "other_remarks": others}  # fmt: skip

    return views.volume_view(project, volume, readable, restricted, fields=FIELDS)


@route("GET", "/api/volumes/<volume>/to-listen")
def get_to_listen(request: Request) -> dict[str, Any]:
    volume = _known_volume(request)
    project = request.project
    only = request.query.get("chapter")
    if only is not None:
        _named_chapter(project, volume, only)
    state, audit = audit_of(project, volume)
    found: list[tuple[Chapter, Listen, bool | None]] = []
    judge = Judge(project, volume)
    for name in chapter_names(project, volume):
        chapter = load_chapter(project, volume, name)
        if chapter.assembled:
            index = relisten_of(project, volume, name)
            found.append((chapter, listen_of(project, volume, chapter, audit, judge),
                          index[0] if index else None))  # fmt: skip
    count = sum(listen.count for _, listen, _ in found)

    def restricted() -> dict[str, Any]:
        chapters = []
        for chapter, listen, whole in found:
            per: dict[str, int] = {}
            for reasons in listen.reasons.values():
                for reason in reasons:
                    per[reason] = per.get(reason, 0) + 1
            if listen.count or whole:
                reasons = {Label(k): per[k] for k in _ordered(set(per))}
                chapters.append({"chapter": Label(chapter.name), "count": listen.count,
                                 "whole": whole, "reasons": reasons})  # fmt: skip
        return {"count": count, "chapters": chapters}

    def readable() -> dict[str, Any]:
        entries = []
        chapters = []
        for chapter, listen, whole in found:
            if whole:
                chapters.append({"chapter": chapter.name, "whole": True})
            if only not in (None, chapter.name):
                continue
            segments = segments_of(project, volume, chapter.name)
            checks = checks_of(project, volume, chapter, listen, judge)
            whole_sound = None
            for group in listen.groups:
                sound = _sound(request, group.extract, volume)
                region = None
                if sound is None:
                    if whole_sound is None:
                        whole_sound = _sound(request, chapter.audio, volume)
                    sound = whole_sound
                    region = {"start": chapter.seconds(group.start),
                              "end": chapter.seconds(group.end)}  # fmt: skip
                first = chapter.takes[group.takes[0]]
                ids = list(dict.fromkeys(s for i in group.takes
                                         for s in chapter.takes[i].segments))  # fmt: skip
                words = _words(first, segments)
                entries.append({
                    # where "show in the chapter" leads: the first take's own start
                    "at": chapter.seconds(first.start_sample),
                    "chapter": chapter.name, "takes": group.takes, "segments": ids,
                    "reasons": group.reasons, "start": chapter.seconds(group.start),
                    "end": chapter.seconds(group.end), "audio": sound, "region": region,
                    "extract": region is None and sound is not None,
                    "text": words["text"], "voice": words["voice"],
                    # each take of the place, in chapter order: why it is to listen to
                    "checks": [checks[i] for i in group.takes],
                })  # fmt: skip
        return {"count": count, "entries": entries, "chapters": chapters, "audit": state}

    return views.volume_view(project, volume, readable, restricted, fields=FIELDS)


@route("GET", "/api/volumes/<volume>/book-time")
def get_book_time(request: Request) -> dict[str, Any]:
    from fullcast.assembly import book_time

    volume = _known_volume(request)
    project = request.project
    try:
        seconds = book_time.parse_time(request.query.get("time", ""))
        book = book_time.read_book(project, volume)
        place = book.at(seconds)
    except book_time.BookTimeError as error:
        if error.code == "bad_time":
            raise ApiError(400, "bad_time") from None
        if error.code == "past_the_end":
            raise ApiError(404, "past_the_end") from None
        raise ApiError(409, "book_not_assembled") from None

    def answer() -> dict[str, Any]:  # an id and numbers: the same past the boundary
        return {"chapter": Label(place.chapter), "take": place.take.index,
                "seconds": place.time, "at": round(place.at, 3), "inside": place.inside,
                "approximate": place.approximate, "older": book.older}  # fmt: skip

    return views.volume_view(project, volume, answer, answer, fields=FIELDS)


def _refuse_if_restricted(project: Project, volume: str) -> None:
    if project.is_restricted(volume):
        raise ApiError(403, "restricted_volume")


@route("POST", "/api/remarks")
def post_remark(request: Request) -> Reply:
    body = request.body
    needed = {"volume", "chapter", "segment", "text"}
    if not isinstance(body, dict) or not needed <= set(body) <= needed | {"take"}:
        raise ApiError(400, "bad_body")
    volume = body["volume"]
    if not isinstance(volume, str) or not views.is_volume_name(volume):
        raise ApiError(400, "bad_body")
    project = request.project
    _known(project, volume)
    _refuse_if_restricted(project, volume)
    chapter_name, segment, text = body["chapter"], body["segment"], body["text"]
    if not all(isinstance(value, str) for value in (chapter_name, segment, text)):
        raise ApiError(400, "bad_body")
    if not isinstance(body.get("take", ""), str):
        raise ApiError(400, "bad_body")
    chapter = _assembled(project, volume, chapter_name)
    if not _SEGMENT.fullmatch(segment):
        raise ApiError(404, "unknown_take")
    # the take the owner chose (the page names it: a line cut in several takes has one
    # segment for all its parts); without it, the first that starts with the segment
    starting = [t for t in chapter.takes if t.segments[0] == segment]
    key = body.get("take", starting[0].key if starting else None)
    take = next((t for t in starting if t.key == key), None)
    if take is None:
        raise ApiError(404, "unknown_take")
    if not text.strip() or len(text) > MAX_TEXT or _CONTROL.search(text):
        raise ApiError(400, "bad_remark")
    part = _parts(chapter)[take.index]
    try:
        remark = RemarkLog(project).add_on_take(volume, chapter.name, take, text, part)
    except ReviewError:
        raise ApiError(400, "bad_remark") from None

    def answer() -> dict[str, Any]:
        return {"id": remark}

    return Reply(201, views.volume_view(project, volume, answer, dict))


def waiting_takes(project: Project, volume: str, chapter: str, segment: str) -> int | None:
    """How many takes of ``chapter``, as its annotation is now, are not made, besides those
    that read ``segment``: what a retake from the page makes too (its run makes the chapter's
    missing takes). None when the chapter cannot be planned now (its run would say why). The
    plan is made in memory: nothing is written (lot 1's file hashes are not saved)."""
    from fullcast.engine.plan import PlanContext, build_plan

    try:
        plan = build_plan(project, volume, chapter, context=PlanContext.load(project, volume))
    except (FullcastError, OSError, ValueError):
        return None
    root = Path(project.root)
    keys = {t.key for t in plan if segment not in t.segment_ids}
    return sum(not cache.is_made(root, key) for key in keys)


@route("GET", "/api/volumes/<volume>/chapters/<chapter>/retake")
def get_retake_cost(request: Request) -> dict[str, Any]:
    """``?segment=<id>``: ``{"waiting": n}``, the other takes of the chapter a retake of that
    take would make too (``waiting_takes``; null: cannot be told now)."""
    volume = _known_volume(request)
    project = request.project
    _refuse_if_restricted(project, volume)
    chapter = _assembled(project, volume, request.params["chapter"])
    segment = request.query.get("segment", "")
    if not _SEGMENT.fullmatch(segment) or not any(segment in t.segments for t in chapter.takes):
        raise ApiError(404, "unknown_take")
    waiting = waiting_takes(project, volume, chapter.name, segment)

    def answer() -> dict[str, Any]:
        return {"waiting": waiting}

    return views.volume_view(project, volume, answer, answer, fields=FIELDS)


@route("POST", "/api/volumes/<volume>/retake")
def post_retake(request: Request) -> Reply:
    volume = follow._volume(request, with_text=True)
    project = request.project
    _refuse_if_restricted(project, volume)
    body = request.body
    if not isinstance(body, dict) or set(body) != {"chapter", "segment"}:
        raise ApiError(400, "bad_body")
    name, segment = body["chapter"], body["segment"]
    if not (isinstance(name, str) and isinstance(segment, str)):
        raise ApiError(400, "bad_body")
    chapter = _assembled(project, volume, name)
    if not _SEGMENT.fullmatch(segment) or not any(segment in t.segments for t in chapter.takes):
        raise ApiError(404, "unknown_take")
    argument = f"{chapter.name}/{segment}"
    if not follow.RETAKE_ARGUMENT.fullmatch(argument):  # the same rule as the job's check
        raise ApiError(404, "unknown_take")
    refused = follow.start_production(project, volume, follow.retake_arguments(argument))
    if refused is not None:
        return refused

    def answer() -> dict[str, Any]:
        return {"started": True}

    return Reply(202, views.volume_view(project, volume, answer, answer, fields=FIELDS))
