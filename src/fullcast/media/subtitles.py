"""Reading subtitle tracks (ASS, SRT, VTT) into cues with their speakers (skills/reference/media.md,
"Subtitles").

A subtitle file is text of the work: it is extracted under ``build/private/`` in its own
format (``subtitle_path``), and its cues are kept there too (``cues.json``). A malformed file
raises ``ValueError`` saying where (a line number and a field), never what: wrapped by
``guard.guarded``, it becomes the media item's error without any text of the work.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.config import ROLES, MediaItemRef, SubtitleTrack
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

CUES_NAME = "cues.json"
CUES_FORMAT = 1
SUBTITLES_DIR = "subtitles"

# The codec ffprobe gives -> the extension of the extracted file.
EXTENSIONS = {"ass": "ass", "ssa": "ass", "subrip": "srt", "webvtt": "vtt"}

_ASS_TIME = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})\.(\d{1,3})")
_SRT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")
_VTT_TIME = re.compile(r"(?:(\d+):)?(\d{2}):(\d{2})\.(\d{3})")
_ASS_TAG = re.compile(r"\{[^}]*\}")
_ASS_BREAK = re.compile(r"\\[Nnh]")
_ASS_DRAWING = re.compile(r"\\p(\d+)")
_ASS_OVERLAY = re.compile(r"\\(?:pos|move)\(|\\(?:kf|ko|k|K)\d")
_HTML_TAG = re.compile(r"<[^>]*>")
_VOICE_TAG = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]*)>")
_NOISE = re.compile(r"\[[^\]]*\]")
_FINAL_PARENTHESIS = re.compile(r"^(.*?)\s*\(([^()]*)\)$")
_SPACES = re.compile(r"\s+")
_VTT_SKIPPED = ("NOTE", "STYLE", "REGION")


@dataclass(frozen=True)
class Cue:
    """One line of a subtitle track. ``id`` is ``<role>-<track rank>-<cue rank on 5 digits>``;
    ``speakers`` is empty when the track names nobody, several names for a shared line.
    ``overlay`` marks an ASS line laid out on the picture (placed or karaoke): a sign or a
    song, most likely not speech."""

    id: str
    role: str
    start: float
    end: float
    speakers: tuple[str, ...]
    text: str
    note: str = ""
    overlay: bool = False


# -- speaker names -----------------------------------------------------------------------------


def speaker_names(raw: str, separators: tuple[str, ...]) -> tuple[tuple[str, ...], str]:
    """The speakers a subtitle name holds, and its note: the separators split a shared line,
    each name is trimmed and its final parenthesis goes to the note; nothing else is merged."""
    parts = [raw]
    for separator in separators:
        parts = [piece for part in parts for piece in part.split(separator)]
    names: list[str] = []
    notes: list[str] = []
    for part in parts:
        name = part.strip()
        match = _FINAL_PARENTHESIS.match(name)
        if match:
            name = match.group(1).strip()
            if match.group(2).strip():
                notes.append(match.group(2).strip())
        if name:
            names.append(name)
    return tuple(names), "; ".join(notes)


def same_speaker(a: str, b: str) -> bool:
    """Two subtitle names are one speaker when they match, case and edge spaces ignored."""
    return a.strip().casefold() == b.strip().casefold()


def strip_noise_tags(text: str) -> str:
    """The text of a ``dub_text`` line without its bracketed sounds (``[door slams]``)."""
    return _clean(_NOISE.sub(" ", text))


def _clean(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


# -- times -------------------------------------------------------------------------------------


def _seconds(pattern: re.Pattern[str], text: str, line: int, field: str) -> float:
    match = pattern.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"line {line}: {field}")
    hours, minutes, seconds, fraction = match.groups()
    whole = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    return round(whole + int(fraction) / 10 ** len(fraction), 3)


def _ranked(track: SubtitleTrack, rank: int, rows: list[tuple]) -> list[Cue]:
    """Cues ordered by their start (file order kept on a tie); empty lines and lines that end
    before they start, or as they start, left out."""
    rows = sorted((r for r in rows if r[3] and r[1] > r[0]), key=lambda r: r[0])
    return [
        Cue(f"{track.role}-{rank}-{n:05d}", track.role, start, end, names, text, note, overlay)
        for n, (start, end, names, text, note, overlay) in enumerate(rows, start=1)
    ]


# -- ASS ---------------------------------------------------------------------------------------


def _ass_text(raw: str) -> tuple[str, bool]:
    """The text of an ASS line without its tags and drawings (what follows ``\\p1`` up to the
    next ``\\p0``), and whether a tag lays it out (``\\pos``, ``\\move``, karaoke)."""
    kept: list[str] = []
    drawing = False
    overlay = False
    position = 0
    for tag in _ASS_TAG.finditer(raw):
        if not drawing:
            kept.append(raw[position : tag.start()])
        levels = _ASS_DRAWING.findall(tag.group())
        if levels:
            drawing = int(levels[-1]) > 0
        overlay = overlay or _ASS_OVERLAY.search(tag.group()) is not None
        position = tag.end()
    if not drawing:
        kept.append(raw[position:])
    return _clean(_ASS_BREAK.sub(" ", "".join(kept))), overlay


def parse_ass(text: str, track: SubtitleTrack, rank: int) -> list[Cue]:
    """The ``Dialogue`` lines of the ``[Events]`` section: the speaker from the ``Name``
    field, ``{...}`` tags and drawings removed from the text, ``\\N`` changed to a space."""
    rows: list[tuple] = []
    section = ""
    fields: list[str] | None = None
    for number, line in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.lower()
            continue
        if section != "[events]" or ":" not in stripped:
            continue
        kind, _, value = stripped.partition(":")
        kind = kind.strip().lower()
        if kind == "format":
            fields = [f.strip().lower() for f in value.split(",")]
            if not {"start", "end", "text"} <= set(fields):
                raise ValueError(f"line {number}: Format")
            continue
        if kind != "dialogue":
            continue
        if fields is None:
            raise ValueError(f"line {number}: Format")
        values = [v.strip() for v in value.split(",", len(fields) - 1)]
        if len(values) != len(fields):
            raise ValueError(f"line {number}: Dialogue")
        row = dict(zip(fields, values, strict=True))
        start = _seconds(_ASS_TIME, row["start"], number, "Start")
        end = _seconds(_ASS_TIME, row["end"], number, "End")
        names, note = speaker_names(row.get("name", row.get("actor", "")), track.speaker_separators)
        body, overlay = _ass_text(row["text"])
        rows.append((start, end, names, body, note, overlay))
    return _ranked(track, rank, rows)


# -- SRT and VTT -------------------------------------------------------------------------------


def _blocks(lines: list[str]) -> list[tuple[int, list[str]]]:
    """Groups of non-blank lines, each with the number of its first line."""
    blocks: list[tuple[int, list[str]]] = []
    current: list[str] = []
    first = 0
    for number, line in enumerate(lines, start=1):
        if line.strip():
            if not current:
                first = number
            current.append(line)
        elif current:
            blocks.append((first, current))
            current = []
    if current:
        blocks.append((first, current))
    return blocks


def _timed_blocks(
    blocks: list[tuple[int, list[str]]], pattern: re.Pattern[str]
) -> list[tuple[float, float, list[str]]]:
    """Each cue: its two times and its text lines. A block without a timing line (on its first
    or second line) after a cue is the rest of that cue's text, cut by a blank line; before
    any cue, it is refused."""
    cues: list[tuple[float, float, list[str]]] = []
    for first, block in blocks:
        offset = next((i for i in (0, 1) if i < len(block) and "-->" in block[i]), None)
        if offset is None:
            if not cues:
                raise ValueError(f"line {first}: timing")
            cues[-1][2].extend(block)
            continue
        left, _, right = block[offset].partition("-->")
        parts = right.split()
        number = first + offset
        start = _seconds(pattern, left, number, "timing")
        end = _seconds(pattern, parts[0] if parts else "", number, "timing")
        cues.append((start, end, list(block[offset + 1 :])))
    return cues


def _markup(text: str) -> str:
    return _clean(html.unescape(_HTML_TAG.sub("", _ASS_TAG.sub("", text))))


def parse_srt(text: str, track: SubtitleTrack, rank: int) -> list[Cue]:
    """SRT names nobody; its tags (``<i>``, ``{\\an8}``) are removed."""
    blocks = _blocks(text.lstrip("\ufeff").splitlines())
    rows = [
        (start, end, (), _markup(" ".join(body)), "", False)
        for start, end, body in _timed_blocks(blocks, _SRT_TIME)
    ]
    return _ranked(track, rank, rows)


def _vtt_skipped(block: list[str]) -> bool:
    words = block[0].split(None, 1)
    return bool(words) and words[0] in _VTT_SKIPPED and "-->" not in block[0]


def parse_vtt(text: str, track: SubtitleTrack, rank: int) -> list[Cue]:
    """VTT names a speaker only by its ``<v Name>`` tag; every tag is removed from the text."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or not lines[0].startswith("WEBVTT"):
        raise ValueError("line 1: WEBVTT")
    blocks = [(first, block) for first, block in _blocks(lines)[1:] if not _vtt_skipped(block)]
    rows: list[tuple] = []
    for start, end, lines_of_cue in _timed_blocks(blocks, _VTT_TIME):
        body = " ".join(lines_of_cue)
        names: list[str] = []
        notes: list[str] = []
        for raw in _VOICE_TAG.findall(body):
            found, found_note = speaker_names(html.unescape(raw), track.speaker_separators)
            names.extend(n for n in found if not any(same_speaker(n, m) for m in names))
            if found_note:
                notes.append(found_note)
        rows.append((start, end, tuple(names), _markup(body), "; ".join(notes), False))
    return _ranked(track, rank, rows)


_PARSERS = {".ass": parse_ass, ".ssa": parse_ass, ".srt": parse_srt, ".vtt": parse_vtt}


def _decode(data: bytes) -> str:
    """UTF-8 with or without its BOM, or UTF-16 with its BOM; anything else is a
    ``UnicodeError``."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def parse_file(path: Path, track: SubtitleTrack, rank: int) -> list[Cue]:
    """The cues of an extracted subtitle file, its format read from its extension."""
    parser = _PARSERS.get(path.suffix.lower())
    if parser is None:
        raise ValueError("subtitle_format")
    return parser(_decode(path.read_bytes()), track, rank)


# -- files -------------------------------------------------------------------------------------


def subtitle_path(project: Project, ref: MediaItemRef, role: str, rank: int, codec: str) -> Path:
    """Where the subtitle track of rank ``rank`` is extracted, in its own format."""
    extension = EXTENSIONS.get(codec)
    if extension is None:
        raise ValueError("subtitle_format")
    if role not in ROLES:
        raise ValueError("subtitle_role")
    folder = paths.private_media_item_dir(project, ref) / SUBTITLES_DIR
    return folder / f"{role}-{int(rank)}.{extension}"


def cues_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.private_media_item_dir(project, ref) / CUES_NAME


def write_cues(project: Project, ref: MediaItemRef, cues: list[Cue]) -> None:
    """``cues.json`` of the media item, under ``build/private/``."""
    rows = [{**asdict(cue), "speakers": list(cue.speakers)} for cue in cues]
    body = {"format": CUES_FORMAT, "cues": rows}
    atomic_write_text(cues_path(project, ref), json.dumps(body, ensure_ascii=False, indent=2))


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError(CUES_NAME)
    return value


def read_cues(project: Project, ref: MediaItemRef) -> list[Cue]:
    """The cues kept for the media item; an empty list when ``cues.json`` is missing. A file
    that cannot be read raises ``ValueError`` naming only the file's kind."""
    path = cues_path(project, ref)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["format"] != CUES_FORMAT:
            raise ValueError
        return [
            Cue(
                id=str(row["id"]),
                role=str(row["role"]),
                start=float(row["start"]),
                end=float(row["end"]),
                speakers=tuple(str(name) for name in row["speakers"]),
                text=str(row["text"]),
                note=str(row.get("note", "")),
                overlay=_flag(row.get("overlay", False)),
            )
            for row in data["cues"]
        ]
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError(CUES_NAME) from None
