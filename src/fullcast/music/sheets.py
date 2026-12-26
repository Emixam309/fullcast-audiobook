"""``music/sheets/<track>.json``: what a track is and what it is for, in the owner's words.

A sheet is written by the owner, or by the plugin's agent on the owner's word; or, where
``[sheets] described_by`` of ``music.toml`` is ``ai``, by the agent from what the tool measures
and the file's own labels, and then marked ``described_by: "ai"``: not heard by the owner. The
tool never writes one, never repairs one, never removes one. Every field may be left out: a
track without a sheet reads as an empty sheet (``vocals`` ``unknown``). This module reads a
sheet and refuses a malformed one, every fault named at once (``MusicError.problems``); whether
it agrees with the catalogue (known tracks, ranges inside the track) is the library check's work
(``fullcast.music.check.check_library``). A problem names a place and a key and never quotes a
value of the file, but an unknown key is named as written. The text of a sheet counts as a
title: it shows under the same rule (``fullcast.music.labels``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from fullcast import filememo
from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.settings import DESCRIBERS
from fullcast.project import Project

FORMAT = 1
VOCALS = ("none", "sung", "choir", "unknown")
ENERGY = (1, 3)  # the lowest and the highest energy
_TRACK_RE = re.compile(r"t\d+")
_KEYS = ("format", "description", "mood", "energy", "vocals", "use_for", "avoid_for", "theme_of",
         "reserved_for", "forbidden_arrivals", "forward_only", "same_theme_as", "excerpt_of",
         "distinct_from", "same_as", "grid", "notes", "described_by")  # fmt: skip
_GRID_KEYS = ("from_s", "to_s", "bpm", "downbeat_s", "beats_per_bar")
_TEXTS = ("description", "reserved_for", "notes")
_WORD_LISTS = ("mood", "use_for", "avoid_for", "theme_of")
_TRACK_LISTS = ("same_theme_as", "distinct_from", "same_as")


@dataclass(frozen=True)
class GridSpan:
    """A span of the track with its own bars: from ``from_s`` to ``to_s``, at ``bpm``, a bar
    starting at ``downbeat_s``, of ``beats_per_bar`` beats. Made by hand; it wins over the
    analysis."""

    from_s: float
    to_s: float
    bpm: float
    downbeat_s: float
    beats_per_bar: int


@dataclass(frozen=True)
class Sheet:
    description: str = ""
    mood: tuple[str, ...] = ()
    energy: int | None = None
    vocals: str = "unknown"
    use_for: tuple[str, ...] = ()
    avoid_for: tuple[str, ...] = ()
    theme_of: tuple[str, ...] = ()
    reserved_for: str = ""
    forbidden_arrivals: tuple[tuple[float, float], ...] = ()
    forward_only: bool = False
    same_theme_as: tuple[str, ...] = ()
    excerpt_of: str = ""
    distinct_from: tuple[str, ...] = ()
    same_as: tuple[str, ...] = ()  # the same recording, as the owner knows it
    grid: tuple[GridSpan, ...] = ()
    notes: str = ""
    described_by: str = "owner"  # "ai": not in the owner's words, not heard by them


def _number(value: object) -> bool:
    return (isinstance(value, int | float) and not isinstance(value, bool)
            and math.isfinite(value))  # fmt: skip


def _strings(value: object, key: str, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        problems.append(f"{key}: expected a list of non-empty strings")
        return ()
    return tuple(value)


def _track_ids(value: object, key: str, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(
        isinstance(v, str) and _TRACK_RE.fullmatch(v) for v in value
    ):
        problems.append(f"{key}: expected a list of track ids such as t0012")
        return ()
    return tuple(value)


def _arrivals(value: object, problems: list[str]) -> tuple[tuple[float, float], ...]:
    if not isinstance(value, list):
        problems.append("forbidden_arrivals: expected a list of ranges [from_s, to_s]")
        return ()
    found = []
    for number, pair in enumerate(value):
        if not (isinstance(pair, list) and len(pair) == 2 and all(_number(v) for v in pair)
                and 0 <= pair[0] <= pair[1]):  # fmt: skip
            problems.append(f"forbidden_arrivals[{number}]: expected [from_s, to_s], seconds "
                            "with 0 <= from_s <= to_s")  # fmt: skip
            continue
        found.append((float(pair[0]), float(pair[1])))
    return tuple(found)


def _grid(value: object, problems: list[str]) -> tuple[GridSpan, ...]:
    if not isinstance(value, list):
        problems.append("grid: expected a list of tables {from_s, to_s, bpm, downbeat_s, "
                        "beats_per_bar}")  # fmt: skip
        return ()
    found = []
    for number, table in enumerate(value):
        where = f"grid[{number}]"
        if not isinstance(table, dict):
            problems.append(f"{where}: expected a table")
            continue
        bad = len(problems)
        problems.extend(f"{where} {key}: unknown key; allowed: {', '.join(_GRID_KEYS)}"
                        for key in table if key not in _GRID_KEYS)  # fmt: skip
        for key in ("from_s", "to_s", "downbeat_s"):
            if not (_number(table.get(key)) and table[key] >= 0):
                problems.append(f"{where} {key}: expected a number of seconds >= 0")
        if not (_number(table.get("bpm")) and table["bpm"] > 0):
            problems.append(f"{where} bpm: expected a number > 0")
        per_bar = table.get("beats_per_bar")
        if isinstance(per_bar, bool) or not isinstance(per_bar, int) or per_bar < 1:
            problems.append(f"{where} beats_per_bar: expected an integer >= 1")
        if len(problems) > bad:
            continue
        if not table["from_s"] < table["to_s"]:
            problems.append(f"{where}: expected from_s < to_s")
            continue
        if not table["from_s"] <= table["downbeat_s"] < table["to_s"]:
            problems.append(f"{where} downbeat_s: expected inside [from_s, to_s)")
            continue
        found.append(GridSpan(float(table["from_s"]), float(table["to_s"]), float(table["bpm"]),
                              float(table["downbeat_s"]), per_bar))  # fmt: skip
    return tuple(found)


def parse_sheet(data: object, problems: list[str]) -> Sheet:
    """The sheet held by ``data`` (a parsed JSON value); each fault added to ``problems``."""
    if not isinstance(data, dict):
        problems.append("expected a JSON object")
        return Sheet()
    problems.extend(f"{key}: unknown key; allowed: {', '.join(_KEYS)}"
                    for key in data if key not in _KEYS)  # fmt: skip
    if type(data.get("format")) is not int or data["format"] != FORMAT:  # 1.0, true: refused
        problems.append(f"format: expected {FORMAT}")
    fields: dict[str, object] = {}
    for key in _TEXTS:
        if key in data:
            if isinstance(data[key], str):
                fields[key] = data[key]
            else:
                problems.append(f"{key}: expected a string")
    for key in _WORD_LISTS:
        if key in data:
            fields[key] = _strings(data[key], key, problems)
    for key in _TRACK_LISTS:
        if key in data:
            fields[key] = _track_ids(data[key], key, problems)
    both = set(fields.get("same_as", ())) & set(fields.get("distinct_from", ()))  # type: ignore[arg-type]
    if both:
        problems.append(f"same_as and distinct_from: {len(both)} track(s) named in both")
    if "excerpt_of" in data:
        if isinstance(data["excerpt_of"], str) and _TRACK_RE.fullmatch(data["excerpt_of"]):
            fields["excerpt_of"] = data["excerpt_of"]
        else:
            problems.append("excerpt_of: expected a track id such as t0012")
    if "energy" in data:
        energy = data["energy"]
        if (
            isinstance(energy, bool)
            or not isinstance(energy, int)
            or not (ENERGY[0] <= energy <= ENERGY[1])
        ):
            problems.append(f"energy: expected an integer from {ENERGY[0]} to {ENERGY[1]}")
        else:
            fields["energy"] = energy
    if "vocals" in data:
        if data["vocals"] in VOCALS:
            fields["vocals"] = data["vocals"]
        else:
            problems.append(f"vocals: expected one of {', '.join(VOCALS)}")
    if "described_by" in data:
        if data["described_by"] in DESCRIBERS:
            fields["described_by"] = data["described_by"]
        else:
            problems.append(f"described_by: expected one of {', '.join(DESCRIBERS)}")
    if "forward_only" in data:
        if isinstance(data["forward_only"], bool):
            fields["forward_only"] = data["forward_only"]
        else:
            problems.append("forward_only: expected true or false")
    if "forbidden_arrivals" in data:
        fields["forbidden_arrivals"] = _arrivals(data["forbidden_arrivals"], problems)
    if "grid" in data:
        fields["grid"] = _grid(data["grid"], problems)
    return Sheet(**fields)  # type: ignore[arg-type]


def read_sheet(path: Path) -> tuple[Sheet | None, list[str]]:
    """The sheet at ``path`` and the faults of its file: ``(None, [])`` without a file,
    ``(None, problems)`` for a file refused."""
    return filememo.read("music sheet", path, lambda: _read_sheet(path))


def _read_sheet(path: Path) -> tuple[Sheet | None, list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, []
    except UnicodeDecodeError:
        return None, ["not UTF-8 text"]
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, [f"not valid JSON: {error}"]
    problems: list[str] = []
    sheet = parse_sheet(data, problems)
    return (None, problems) if problems else (sheet, [])


def _refused(project: Project, path: Path, problems: list[str]) -> MusicError:
    return MusicError("{path}: {count} problem(s)", problems, project=project, path=path,
                      count=len(problems))  # fmt: skip


def load_sheet(project: Project, track: str) -> Sheet:
    """The sheet of ``track``; an empty sheet when it has none. ``MusicError`` names every
    fault of the file. A project without ``music/`` is refused (``paths.require_music``)."""
    paths.require_music(project)
    path = paths.sheet_path(project, track)
    sheet, problems = read_sheet(path)
    if problems:
        raise _refused(project, path, problems)
    return sheet if sheet is not None else Sheet()


def sheet_files(project: Project) -> list[Path]:
    """Every file of ``music/sheets/`` ending in ``.json``, by name."""
    folder = paths.sheet_path(project, "t0").parent
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def load_sheets(project: Project) -> dict[str, Sheet]:
    """Every sheet of ``music/sheets/``, by the stem of its file (a track id). ``MusicError``
    for the first file refused."""
    paths.require_music(project)
    found = {}
    for path in sheet_files(project):
        sheet, problems = read_sheet(path)
        if problems:
            raise _refused(project, path, problems)
        assert sheet is not None
        found[path.stem] = sheet
    return found


def sheet_digest(sheet: Sheet) -> str:
    """SHA-256 of the fields of ``sheet`` that change the mix: ``vocals`` only (a sung track
    gets ``song_gain_db``). The text of a sheet changes no mix."""
    body = json.dumps({"vocals": sheet.vocals}, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
