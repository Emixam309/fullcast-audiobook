"""``music/bookends.toml``: the opening, the quote and the ending of each volume, and the
chapters ``fullcast music bookends`` writes from it (skills/reference/music.md).

The owner writes the file: which track opens and which closes a volume is never chosen by the
tool. A bookend is an ordinary chapter of the volume for the voice: its text
(``text/<vol>/NN.txt``, one line said per paragraph), its annotation (one segment per line, read
line by line through ``[engine] unmerged_chapters``) and, when the volume has a
``chapters.toml``, its kept section there. The command only rewrites chapters it wrote before
(``reason = "bookend"`` in ``chapters.toml``, ``draft = "bookend"`` in the annotation); a number
the book already uses is refused. The digests of what it wrote
(``music/plans/<vol>/bookends.written.json``) tell a file retouched by hand: it is never written
over without ``force``. Then it writes the volume's bookends plan
(``music/plans/<vol>/bookends.json``, ``write_plan``): the parts the bookend mixes are made from,
and the digest of what they were made from (``from_digest``); a plan whose digest no longer
matches is stale, an error of ``fullcast music check``.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.annotation.model import (
    NARRATOR,
    Annotation,
    Segment,
    annotation_to_json,
    load_annotation,
)
from fullcast.engine.plan import chapter_annotation
from fullcast.engine.settings import PlanSettings
from fullcast.music import paths
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text, volume_number
from fullcast.text.chapters import CHAPTERS_FILE, load_chapters, volume_chapters

FORMAT = 1
KINDS = ("opening", "quote", "ending")
BOOKEND = "bookend"  # the reason of its section in chapters.toml, the draft of its annotation
DEFAULT_TITLES = {"opening": "Opening", "quote": "Epigraph", "ending": "Credits"}
_VOLUME_RE = re.compile(r"vol\d+")
_CHAPTER_RE = re.compile(r"\d+")
_TRACK_RE = re.compile(r"t\d+")
_KEYS = ("voice", "opening_chapter", "quote_chapter", "ending_chapter", "opening_track",
         "opening_vocal_free", "announce", "quote", "ending_track", "ending_vocal_free",
         "ending_early_start_s", "ending_gap_s", "titles", "credits_lines",
         "credits_closing_lines", "credits_voices_heading")  # fmt: skip
_CREDITS_KEYS = ("lines", "closing_lines", "voices_heading", "voices_per_line", "voices")


@dataclass(frozen=True)
class Credits:
    lines: tuple[str, ...] = ()
    voices: Mapping[str, str] = field(default_factory=dict)  # voice -> its credit line
    closing_lines: tuple[str, ...] = ()  # said after the voices
    voices_heading: tuple[str, ...] = ()  # said before the voices, held together with them
    voices_per_line: int = 1


@dataclass(frozen=True)
class VolumeBookends:
    voice: str
    opening_chapter: str | None
    quote_chapter: str | None
    ending_chapter: str | None
    opening_track: str | None
    opening_vocal_free: tuple[tuple[float, float], ...]
    announce: tuple[str, ...] | None  # None: the work's title and the volume
    quote: tuple[str, ...] | None  # one take per line
    ending_track: str | None
    ending_vocal_free: tuple[tuple[float, float], ...]
    ending_early_start_s: float
    titles: Mapping[str, str]
    ending_gap_s: float = 0.0  # the silence before the ending in the book
    # each replaces, for this volume, the list of [credits] of that name; None: [credits] stands
    credits_lines: tuple[str, ...] | None = None
    credits_closing_lines: tuple[str, ...] | None = None
    credits_voices_heading: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Bookends:
    credits: Credits
    volumes: Mapping[str, VolumeBookends]


# -- reading the file ---------------------------------------------------------------------------


def _line(value: object, where: str, problems: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\t" in value:
        problems.append(f"{where}: expected one line of text")
        return None
    return value.strip()


def _lines(value: object, where: str, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list of lines")
        return ()
    found = (_line(v, f"{where} {n}", problems) for n, v in enumerate(value, 1))
    return tuple(v for v in found if v is not None)


def _seconds(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _passages(value: object, where: str, problems: list[str]) -> tuple[tuple[float, float], ...]:
    """Passages without singing, ``[[start, end], ...]`` in seconds, each start before its end."""
    if value is None:
        return ()
    out = []
    for n, pair in enumerate(value if isinstance(value, list) else [None], 1):
        ok = isinstance(pair, list) and len(pair) == 2 and all(_seconds(x) for x in pair)
        if not ok or not 0 <= pair[0] < pair[1]:
            problems.append(f"{where} {n}: expected [start, end] in seconds, start before end")
            continue
        out.append((float(pair[0]), float(pair[1])))
    return tuple(out)


def _chapters(name: str, table: dict, problems: list[str]) -> dict[str, str | None]:
    chapters: dict[str, str | None] = {}
    for kind in KINDS:
        number = table.get(f"{kind}_chapter")
        if number is not None and not (isinstance(number, str) and _CHAPTER_RE.fullmatch(number)):
            problems.append(f'[{name}] {kind}_chapter: expected a chapter number, e.g. "90"')
            number = None
        chapters[kind] = number
    taken = [n for n in chapters.values() if n is not None]
    if len({int(n) for n in taken}) != len(taken):
        problems.append(f"[{name}]: two bookends share one chapter number")
    if (chapters["quote"] is None) != (table.get("quote") is None):
        problems.append(f"[{name}]: quote_chapter and quote go together")
    return chapters


def _volume(name: str, table: object, tracks: set[str] | None,
            problems: list[str]) -> VolumeBookends | None:  # fmt: skip
    if not isinstance(table, dict):
        problems.append(f"[{name}]: expected a table")
        return None
    start = len(problems)
    problems.extend(f"[{name}] {key}: unknown key" for key in table if key not in _KEYS)
    get = table.get
    chapters = _chapters(name, table, problems)
    for kind in ("opening", "ending"):
        track = get(f"{kind}_track")
        if (chapters[kind] is None) != (track is None):
            problems.append(f"[{name}]: {kind}_chapter and {kind}_track go together")
        elif track is not None and tracks is not None and track not in tracks:
            shown = track if isinstance(track, str) and _TRACK_RE.fullmatch(track) else "of that id"
            problems.append(f"[{name}] {kind}_track: no track {shown} in the catalogue")
    voice = get("voice", NARRATOR)
    if not isinstance(voice, str) or not voice:
        problems.append(f"[{name}] voice: expected a voice name")
    announce = get("announce")
    announced = None if announce is None else _lines(announce, f"[{name}] announce", problems)
    quote = get("quote")
    said = None
    if isinstance(quote, list):
        said = _lines(quote, f"[{name}] quote", problems)
        if not quote:
            problems.append(f"[{name}] quote: expected at least one line")
    elif quote is not None:
        line = _line(quote, f"[{name}] quote", problems)
        said = None if line is None else (line,)
    early, gap = get("ending_early_start_s", 0.0), get("ending_gap_s", 0.0)
    for key, seconds in (("ending_early_start_s", early), ("ending_gap_s", gap)):
        if not _seconds(seconds) or seconds < 0:
            problems.append(f"[{name}] {key}: expected seconds, 0 or more")
    own = {key: _lines(table[key], f"[{name}] {key}", problems)
           for key in ("credits_lines", "credits_closing_lines", "credits_voices_heading")
           if key in table}  # fmt: skip
    titles = get("titles", {})
    if not isinstance(titles, dict) or any(k not in KINDS or not isinstance(v, str) or not v
                                           for k, v in titles.items()):  # fmt: skip
        problems.append(f"[{name}] titles: expected opening, quote and ending titles")
    opening = _passages(get("opening_vocal_free"), f"[{name}] opening_vocal_free", problems)
    ending = _passages(get("ending_vocal_free"), f"[{name}] ending_vocal_free", problems)
    if len(problems) > start:
        return None
    return VolumeBookends(
        voice=voice, opening_chapter=chapters["opening"], quote_chapter=chapters["quote"],
        ending_chapter=chapters["ending"], opening_track=get("opening_track"),
        opening_vocal_free=opening, announce=announced, quote=said,
        ending_track=get("ending_track"), ending_vocal_free=ending,
        ending_early_start_s=float(early), titles={**DEFAULT_TITLES, **titles},
        ending_gap_s=float(gap), **own,
    )  # fmt: skip


def _credits(value: object, problems: list[str]) -> Credits:
    if not isinstance(value, dict):
        problems.append("[credits]: expected a table")
        return Credits()
    problems.extend(f"[credits] {k}: unknown key" for k in value if k not in _CREDITS_KEYS)
    lists = {key: _lines(value.get(key, []), f"[credits] {key}", problems)
             for key in ("lines", "closing_lines", "voices_heading")}  # fmt: skip
    per_line = value.get("voices_per_line", 1)
    if not isinstance(per_line, int) or isinstance(per_line, bool) or per_line < 1:
        problems.append("[credits] voices_per_line: expected a whole number, 1 or more")
        per_line = 1
    voices = value.get("voices", {})
    if not isinstance(voices, dict):
        problems.append("[credits.voices]: expected a table of voice = line")
        return Credits(**lists, voices_per_line=per_line)
    # the position, never the key: a voice may be a character of a volume not read yet
    said = {k: _line(v, f"[credits.voices] line {n}", problems)
            for n, (k, v) in enumerate(voices.items(), 1)}  # fmt: skip
    return Credits(voices={k: v for k, v in said.items() if v is not None},
                   voices_per_line=per_line, **lists)  # fmt: skip


def load_bookends(project: Project, *, check_tracks: bool = True) -> Bookends | None:
    """``music/bookends.toml`` read and checked, every fault named at once
    (``MusicError.problems``); None without the file. Without ``check_tracks`` a track missing
    from the catalogue is let through (``fullcast music check`` names it as a finding)."""
    return filememo.once(("bookends", str(project.root), str(check_tracks)),
                         lambda: _load_bookends(project, check_tracks))  # fmt: skip


def _load_bookends(project: Project, check_tracks: bool) -> Bookends | None:
    path = paths.bookends_path(project)
    try:
        data = filememo.read(
            "bookends.toml", path, lambda: tomllib.loads(path.read_text(encoding="utf-8"))
        )
    except FileNotFoundError:
        return None
    except tomllib.TOMLDecodeError as error:
        raise MusicError("{path}: not valid TOML", [str(error)], project=project,
                         path=path) from None  # fmt: skip
    problems: list[str] = []
    if data.get("format") != FORMAT:
        problems.append(f"format: expected {FORMAT}")
    tracks = {t.id for t in load_library(project).tracks} if check_tracks else None
    credits = Credits()
    volumes: dict[str, VolumeBookends] = {}
    for key, value in data.items():
        if key == "format":
            continue
        if key == "credits":
            credits = _credits(value, problems)
        elif _VOLUME_RE.fullmatch(key):
            found = _volume(key, value, tracks, problems)
            if found is not None:
                volumes[key] = found
        else:
            problems.append(f"{key}: unknown key (format, credits or a volume, e.g. vol03)")
    if problems:
        raise MusicError("{path}: {count} fault(s)", problems, project=project, path=path,
                         count=len(problems))  # fmt: skip
    return Bookends(credits, volumes)


# -- what the volume's bookends are -------------------------------------------------------------


def _part(project: Project, volume: str,
          check_tracks: bool = True) -> tuple[Bookends, VolumeBookends] | None:  # fmt: skip
    found = load_bookends(project, check_tracks=check_tracks)
    if found is None or volume not in found.volumes:
        return None
    return found, found.volumes[volume]


def _numbers(part: VolumeBookends) -> dict[str, str]:
    found = {"opening": part.opening_chapter, "quote": part.quote_chapter,
             "ending": part.ending_chapter}  # fmt: skip
    return {kind: number for kind, number in found.items() if number is not None}


def bookend_chapters(project: Project, volume: str) -> dict[str, str]:
    """``{chapter: kind}`` of the volume's bookends; empty without a part for the volume."""
    found = _part(project, volume, check_tracks=False)
    return {} if found is None else {n: k for k, n in _numbers(found[1]).items()}


def among(project: Project, volume: str, names: Sequence[str]) -> dict[str, str]:
    """``bookend_chapters``, of the chapters ``names`` and named as they are there."""
    own = {int(n): kind for n, kind in bookend_chapters(project, volume).items()}
    return {c: own[int(c)] for c in names if c.isdigit() and int(c) in own}


def text_chapters(project: Project, volume: str) -> list[str]:
    """The chapters of the book's text: those read, less the bookends."""
    own = {int(n) for n in bookend_chapters(project, volume)}
    return [c for c in volume_chapters(project, volume) if int(c) not in own]


def _speakers(project: Project, volume: str) -> Counter[str]:
    """How many segments each voice says in the text chapters."""
    said: Counter[str] = Counter()
    for chapter in text_chapters(project, volume):
        for segment in chapter_annotation(project, volume, chapter).segments:
            if segment.voice and segment.kind in ("narr", "quote") and not segment.ignore:
                said[segment.voice] += 1
    return said


def _ending_lines(project: Project, volume: str, credits: Credits,
                  part: VolumeBookends) -> tuple[list[str], list[int] | None]:  # fmt: skip
    """The lines of the ending (the credits, the heading of the voices, the voices heard, the
    closing lines), and the first and last lines of the heading and the voices, held together
    when there is a heading (``lie`` of the tool replaced); None without one."""

    def chosen(own: tuple[str, ...] | None, common: tuple[str, ...]) -> list[str]:
        return list(common if own is None else own)

    lines = chosen(part.credits_lines, credits.lines)
    said = _speakers(project, volume)
    order = list(credits.voices)
    heard = sorted((v for v in order if said[v]), key=lambda v: (-said[v], order.index(v)))
    voices: list[str] = []
    for voice in heard:
        if credits.voices[voice] not in (*lines, *voices):  # one actor for several voices
            voices.append(credits.voices[voice])
    step = credits.voices_per_line
    grouped = [" ".join(voices[i : i + step]) for i in range(0, len(voices), step)]
    heading = chosen(part.credits_voices_heading, credits.voices_heading) if grouped else []
    held = [len(lines), len(lines) + len(heading) + len(grouped) - 1] if heading else None
    closing = chosen(part.credits_closing_lines, credits.closing_lines)
    return [*lines, *heading, *grouped, *closing], held


def spoken_lines(project: Project, volume: str) -> dict[str, list[str]]:
    """The lines said in each bookend of the volume: the announce, the quote, then the
    credits with the voices heard in the text chapters, the most heard first."""
    found = _part(project, volume)
    if found is None:
        return {}
    whole, part = found
    lines: dict[str, list[str]] = {}
    if part.opening_chapter is not None:
        named = () if project.one_book else (f"Volume {volume_number(volume)}",)
        default = (project.title, *named)
        lines["opening"] = list(part.announce or default)
    if part.quote_chapter is not None and part.quote is not None:
        lines["quote"] = list(part.quote)
    if part.ending_chapter is not None:
        lines["ending"] = _ending_lines(project, volume, whole.credits, part)[0]
    return lines


def ending_gap(project: Project, volume: str) -> float:
    """``ending_gap_s`` of the volume, in seconds; 0 without a part for it."""
    found = _part(project, volume, check_tracks=False)
    return 0.0 if found is None else found[1].ending_gap_s


# -- writing the chapters -----------------------------------------------------------------------


def _section(number: str, title: str, characters: int) -> list[str]:
    return ["[[section]]", f"number = {json.dumps(number)}",
            f"title = {json.dumps(title, ensure_ascii=False)}", "kept = true",
            f"reason = {json.dumps(BOOKEND)}", f"file = {json.dumps(number + '.txt')}",
            f"characters = {characters}"]  # fmt: skip


def _with_sections(text: str, sections: dict[str, list[str]]) -> str:
    """``chapters.toml`` with each bookend section put in place of the one written before, or
    added at the end; every other line kept as it is."""
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if line.strip() == "[[section]]":
            blocks.append([])
        blocks[-1].append(line)
    left = dict(sections)
    out = list(blocks[0])
    for block in blocks[1:]:
        try:
            data = tomllib.loads("\n".join(block[1:]))
        except tomllib.TOMLDecodeError:
            data = {}
        number = str(data.get("number", ""))
        if data.get("reason") == BOOKEND and number in left:
            tail = len(block)
            while tail > 1 and not block[tail - 1].strip():
                tail -= 1
            block = left.pop(number) + block[tail:]
        out.extend(block)
    for lines in left.values():
        while out and not out[-1].strip():
            out.pop()
        out += ["", *lines]
    return "\n".join(out) + "\n"


def taken_numbers(project: Project, volume: str, numbers: list[str]) -> list[str]:
    """The numbers of ``numbers`` the book already uses: a section, a text or an annotation
    the command did not write."""
    folder = project.text_dir / volume
    prints = _written_prints(project, volume)
    taken: set[str] = set()
    if (folder / CHAPTERS_FILE).is_file():
        own = {int(n) for n in numbers}
        for entry in load_chapters(project, volume):
            if entry.number.isdigit() and int(entry.number) in own and entry.reason != BOOKEND:
                taken.add(entry.number)
    for number in numbers:
        annotation = project.annotations_dir / volume / f"{number}.json"
        ours = annotation.is_file() and load_annotation(annotation).draft == BOOKEND
        text = folder / f"{number}.txt"
        if not annotation.exists() and text.is_file():  # its annotation deleted: still ours
            ours = _text_print(_read(text)) == prints.get(number, {}).get("text")
        if not ours and (annotation.exists() or text.exists()):
            taken.add(number)
    return sorted(taken, key=int)


def _refuse_taken(project: Project, volume: str, numbers: list[str]) -> None:
    taken = taken_numbers(project, volume, numbers)
    if taken:
        shown = ", ".join(taken)
        raise MusicError(f"chapter(s) {shown} of {volume} belong to the book: choose other "
                         "numbers in music/bookends.toml", volume=volume)  # fmt: skip


def merged_numbers(project: Project, volume: str, numbers: list[str]) -> list[str]:
    """The numbers of ``numbers`` that would be read with merged lines (not in
    ``unmerged_chapters``)."""
    common = PlanSettings.for_volume(project, volume)
    return [n for n in numbers if common.merges(n)]


def _refuse_merged(project: Project, volume: str, numbers: list[str]) -> None:
    """Refuse bookends that would be read with merged lines; give the line for
    ``project.toml`` without writing it."""
    common = PlanSettings.for_volume(project, volume)
    missing = merged_numbers(project, volume, numbers)
    if not missing:
        return
    listed = sorted({*common.unmerged_chapters, *missing}, key=lambda n: (int(n), n))
    own = "unmerged_chapters" in project.volume_overrides.get(volume_number(volume) or 0, {})
    table = f'[engine.volumes."{volume}"]' if own else "[engine]"
    line = "unmerged_chapters = [" + ", ".join(json.dumps(n) for n in listed) + "]"
    raise MusicError(f"bookend chapter(s) {', '.join(missing)} of {volume} are not read line by "
                     f"line: put this line under {table} in project.toml, then run the command "
                     f"again: {line}", volume=volume)  # fmt: skip


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")  # every line end read as "\n"


def _text_print(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _written_prints(project: Project, volume: str) -> dict[str, dict[str, str]]:
    """``{chapter: {"text": digest, "annotation": digest}}`` of what the command last wrote;
    empty without the file, or when it cannot be read (nothing is then known as written)."""
    try:
        data = json.loads(_read(paths.bookends_written_path(project, volume)))
        return {str(n): dict(prints) for n, prints in data["chapters"].items()}
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write(path: Path, text: str, written: list[Path]) -> None:
    """Write ``path`` unless it already holds ``text``: a run again changes no byte."""
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        atomic_write_text(path, text)
    written.append(path)


def write_chapters(project: Project, volume: str, *,
                   force: bool = False) -> tuple[list[Path], list[Path]]:  # fmt: skip
    """Write the text and the annotation of each bookend of the volume, and its section in
    ``chapters.toml`` when the volume has one; return the files written or already right, and
    those kept. A chapter as the command wrote it is written again freely. One retouched by
    hand is kept while ``bookends.toml`` gives what it gave when it was written; otherwise (or
    when nothing is known of its writing) it is refused before any write, every file named.
    ``force`` writes over the refused chapters only: one kept stays kept."""
    found = _part(project, volume)
    if found is None:
        return [], []
    part = found[1]
    numbers = _numbers(part)
    _refuse_taken(project, volume, list(numbers.values()))
    _refuse_merged(project, volume, list(numbers.values()))
    lines = spoken_lines(project, volume)
    prints = _written_prints(project, volume)
    files: dict[Path, str] = {}
    kept: list[Path] = []
    refused: list[Path] = []
    sections: dict[str, list[str]] = {}
    for kind, number in numbers.items():
        said = lines.get(kind, [])
        if not said:
            raise MusicError(f"the {kind} of {volume} has no line to say", volume=volume)
        text = "\n\n".join(said) + "\n"
        segments = tuple(Segment(f"{n + 1:04d}", n, "narr", line, voice=part.voice,
                                 family="calm", register="narration")
                         for n, line in enumerate(said))  # fmt: skip
        annotation = Annotation(volume, number, project.language, BOOKEND, segments)
        text_path = project.text_dir / volume / f"{number}.txt"
        # the annotation first: it carries the mark that makes the number the command's
        made = {
            "annotation": (project.annotations_dir / volume / f"{number}.json",
                           annotation_to_json(annotation)),
            "text": (text_path, text),
        }  # fmt: skip
        new = {what: _text_print(content) for what, (_, content) in made.items()}
        before = prints.get(number, {})
        touched = [path for what, (path, _) in made.items() if path.is_file()
                   and _text_print(_read(path)) not in (before.get(what), new[what])]  # fmt: skip
        if touched:
            (kept if before == new else refused).extend(touched)
        files.update({path: content for path, content in made.values() if path not in kept})
        said_text = _read(text_path) if text_path in kept else text
        sections[number] = _section(number, part.titles[kind], len(said_text.rstrip("\n")))
        prints[number] = new  # a kept chapter: the digests it had
    if refused and not force:
        shown = ", ".join(paths.relative(project, p) for p in refused)  # numbers only
        raise MusicError(
            f"{shown}: differ from what music/bookends.toml gives (retouched by hand, or other "
            "settings): left as they are; run again with --force to write them over",
            volume=volume, project=project,
        )  # fmt: skip
    written: list[Path] = []
    for path, text in files.items():
        _write(path, text, written)
    # after the files: cut short before this, a file is at worst taken for a retouched one
    body = {"format": FORMAT, "volume": volume, "chapters": prints}
    _write(paths.bookends_written_path(project, volume),
           json.dumps(body, indent=2, sort_keys=True) + "\n", written)  # fmt: skip
    table = project.text_dir / volume / CHAPTERS_FILE
    if table.is_file():
        _write(table, _with_sections(table.read_text(encoding="utf-8"), sections), written)
    return written, kept


# -- the bookends plan --------------------------------------------------------------------------

_ADDED = {"closing_lines": (), "voices_heading": (), "voices_per_line": 1, "credits_lines": None,
          "credits_closing_lines": None, "credits_voices_heading": None}  # fmt: skip
PART_KINDS = ("opening", "ending", "ending_start")


@dataclass(frozen=True)
class BookendsPlan:
    """``music/plans/<vol>/bookends.json``: generated by ``fullcast music bookends``, never
    written by hand; the source of the bookend mixes (skills/reference/music.md)."""

    volume: str
    from_sha256: str
    parts: tuple[Mapping[str, Any], ...]


def _sha256(data: object) -> str:
    text = json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digested(value: Credits | VolumeBookends) -> dict[str, Any]:
    """The fields as the digest counts them: a key added since the first bookends plans only
    when it is not at its default, and a quote of one line as a string, so that a file without
    the new keys keeps its digest. ``ending_gap_s`` changes no mix: never counted."""
    data = asdict(value)
    data.pop("ending_gap_s", None)
    for key, default in _ADDED.items():
        if key in data and data[key] == default:
            del data[key]
    if data.get("quote") is not None and len(data["quote"]) == 1:
        data["quote"] = data["quote"][0]
    return data


def from_digest(project: Project, volume: str) -> str:
    """The digest of what the plan is made from: the volume's part of ``bookends.toml``,
    ``[credits]``, the chapters of the text (the bookends left out: writing them changes
    nothing) and the voices heard in them. Contents only, never a file's date."""
    found = _part(project, volume, check_tracks=False)
    whole = load_bookends(project, check_tracks=False)
    return _sha256({
        "part": None if found is None else _digested(found[1]),
        "credits": None if whole is None else _digested(whole.credits),
        "chapters": text_chapters(project, volume),
        "voices": sorted(_speakers(project, volume)),
    })  # fmt: skip


def _plan_parts(project: Project, volume: str, credits: Credits,
                part: VolumeBookends) -> list[dict[str, Any]]:  # fmt: skip
    parts: list[dict[str, Any]] = []
    for kind, chapter, track, free in (
        ("opening", part.opening_chapter, part.opening_track, part.opening_vocal_free),
        ("ending", part.ending_chapter, part.ending_track, part.ending_vocal_free),
    ):  # fmt: skip
        if chapter is not None and track is not None:
            parts.append({"chapter": chapter, "kind": kind, "track": track,
                          "vocal_free": [list(pair) for pair in free]})  # fmt: skip
            held = _ending_lines(project, volume, credits, part)[1] if kind == "ending" else None
            if held is not None:
                parts[-1]["together"] = held
    text = text_chapters(project, volume)
    if part.ending_early_start_s > 0 and part.ending_track is not None and text:
        parts.append({"chapter": text[-1], "kind": "ending_start", "track": part.ending_track,
                      "before_end_s": part.ending_early_start_s})  # fmt: skip
    return parts


def write_plan(project: Project, volume: str) -> Path:
    """Write the volume's bookends plan from ``bookends.toml``; a plan already right is left
    as it is (same bytes). ``MusicError`` when the file has no part for the volume."""
    found = _part(project, volume)
    if found is None:
        raise MusicError(f"no part for {volume} in music/bookends.toml", volume=volume)
    body = {"format": FORMAT, "volume": volume, "from_sha256": from_digest(project, volume),
            "parts": _plan_parts(project, volume, found[0].credits, found[1])}  # fmt: skip
    path = paths.bookends_plan_path(project, volume)
    _write(path, json.dumps(body, indent=2, ensure_ascii=True) + "\n", [])
    return path


def _plan_problems(data: object, volume: str) -> list[str]:
    if not isinstance(data, dict) or set(data) != {"format", "volume", "from_sha256", "parts"}:
        return ["expected format, volume, from_sha256 and parts"]
    problems = []
    if data["format"] != FORMAT:
        problems.append(f"format: expected {FORMAT}")
    if data["volume"] != volume:
        problems.append(f"volume: expected {volume}")
    if not isinstance(data["from_sha256"], str):
        problems.append("from_sha256: expected a digest")
    parts = data["parts"]
    for n, part in enumerate(parts if isinstance(parts, list) else [None], 1):
        ok = isinstance(part, dict) and part.get("kind") in PART_KINDS
        if not ok or not all(isinstance(part.get(k), str) for k in ("chapter", "track")):
            problems.append(f"parts {n}: expected chapter, kind and track")
    return problems


def load_bookends_plan(project: Project, volume: str) -> BookendsPlan | None:
    """The volume's bookends plan; None without the file; ``MusicError`` when malformed."""
    path = paths.bookends_plan_path(project, volume)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    problems = _plan_problems(data, volume)
    if problems:
        raise MusicError("{path}: not a bookends plan of this version; run fullcast music "
                         "bookends again", problems, project=project, path=path)  # fmt: skip
    return BookendsPlan(volume, data["from_sha256"], tuple(data["parts"]))


def is_stale(project: Project, volume: str) -> bool:
    """Whether the volume has a part in ``bookends.toml`` and its plan is missing or was made
    from other settings, chapters or voices."""
    if _part(project, volume, check_tracks=False) is None:
        return False
    plan = load_bookends_plan(project, volume)
    return plan is None or plan.from_sha256 != from_digest(project, volume)


def parts_of(project: Project, volume: str, chapter: str) -> tuple[Mapping[str, Any], ...]:
    """The parts of the bookends plan for ``chapter``; none when ``bookends.toml`` has no part
    for the volume (a plan left behind is no source)."""
    if _part(project, volume, check_tracks=False) is None:
        return ()
    plan = load_bookends_plan(project, volume)
    if plan is None:
        return ()
    return tuple(p for p in plan.parts if p["chapter"] == chapter)


def bookends_digest(project: Project, volume: str, chapter: str | None = None) -> str | None:
    """The digest of the volume's bookends plan (its bytes); with ``chapter``, of that
    chapter's parts only. None without a plan, or without a part for the chapter."""
    if chapter is not None:
        parts = parts_of(project, volume, chapter)
        return _sha256([dict(p) for p in parts]) if parts else None
    try:
        data = paths.bookends_plan_path(project, volume).read_bytes()
    except FileNotFoundError:
        return None
    return hashlib.sha256(data).hexdigest()
