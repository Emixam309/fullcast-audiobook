"""``music/music.toml``: where the tracks are, which titles may show, levels, placing, listening,
how far the plans follow a video source, who describes the tracks and whether plans take
transitions.

Written once by ``fullcast music init`` (``DEFAULT_SETTINGS``), then by the owner. A key left
out takes its default; an unknown key, a wrong value or a format other than 1 is refused, every
fault of the file named at once (``MusicError.problems``). No agent, skill or command writes
``[titles]``.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.project import Project

FORMAT = 1
COPY_MODES = ("auto", "always", "never")
FOLLOW_MODES = ("never", "key_scenes", "always")  # [source] follow
DESCRIBERS = ("owner", "ai")  # [sheets] described_by, and the same key of a sheet
_TRACK_ID_RE = re.compile(r"t\d+")
TITLES_ALL = "all"  # [titles] shown = "all": the owner lets every title show

DEFAULT_SETTINGS = """\
format = 1

# Where your tracks are, outside the project: one table per folder or file, for example
#   [[tracks]]
#   path = "D:/music/invented-album"
#   copy = "auto"    # auto | always | never: a passing copy when the container cannot mount it

[titles]                      # written by the owner, never by an agent
shown = []                    # tracks whose title may show despite the reading boundary; "all"

[sheets]
described_by = "owner"        # owner: you hear and describe each track | ai: nothing is asked

[plans]
transitions = true            # false: every track plays from its start, in one piece

[levels]
under_voice_lu = 16.0         # music under the voice, in LU below it
pause_lift_db = 5.0           # lift in the real pauses of the voice
pause_min_s = 1.5
levelling_db = [-8.0, 3.0]    # slow correction towards the track's median
song_gain_db = -6.0           # a sung track laid in the background
bookend_level_lu = 0.0        # music of an opening or ending, relative to the voice
bookend_duck_db = -10.0       # the same, under an announcement or a credit

[placing]
anchor_tolerance_s = 3.0      # allowed distance between the wanted start and the voice pause chosen
min_gap_s = 2.5               # between two tracks, unless one hands over to the next on purpose
relaunch_pause_s = 3.0        # before the same track starts again from its beginning
intro_max_s = 10.0            # music alone before the chapter's first sentence
outro_max_s = 10.0            # music after the chapter's last sentence
coverage_target = [0.60, 0.75]
coverage_warn_below = 0.50
max_loop_repeats = 1          # the same return, at most once in a row

[listen]
before_s = 10.0
after_s = 10.0

[book]
bitrate_k = 128               # stereo m4b

[library]
same_share = 0.20             # fingerprints in common for a same_as link made without you

[source]
follow = "key_scenes"         # never | key_scenes | always: uses of a video source shown
"""


@dataclass(frozen=True)
class TrackSource:
    path: str
    copy: str


@dataclass(frozen=True)
class Levels:
    under_voice_lu: float
    pause_lift_db: float
    pause_min_s: float
    levelling_db: tuple[float, float]
    song_gain_db: float
    bookend_level_lu: float
    bookend_duck_db: float


@dataclass(frozen=True)
class Placing:
    anchor_tolerance_s: float
    min_gap_s: float
    relaunch_pause_s: float
    intro_max_s: float
    outro_max_s: float
    coverage_target: tuple[float, float]
    coverage_warn_below: float
    max_loop_repeats: int


@dataclass(frozen=True)
class Listen:
    before_s: float
    after_s: float


@dataclass(frozen=True)
class Book:
    bitrate_k: int


@dataclass(frozen=True)
class LibraryRules:
    same_share: float


@dataclass(frozen=True)
class SourceUse:
    follow: str


@dataclass(frozen=True)
class SheetRules:
    described_by: str  # "ai": the agent writes the sheets, and the owner is asked for none


@dataclass(frozen=True)
class PlanRules:
    transitions: bool  # False: the plans take none, and none is proposed nor asked


@dataclass(frozen=True)
class Settings:
    tracks: tuple[TrackSource, ...]
    titles_shown: frozenset[str]
    levels: Levels
    placing: Placing
    listen: Listen
    book: Book
    library: LibraryRules
    source: SourceUse
    sheets: SheetRules
    plans: PlanRules
    titles_all: bool = False  # [titles] shown = "all": every title shows, whatever the boundary


# What each value may be: (kind, lowest, highest). "number" a finite number, "pair" two
# numbers in order, "count" an integer; None leaves that side open. "choice": one of the
# strings given in place of the lowest. "flag": true or false.
_Rule = tuple[str, Any, float | None]
_RULES: dict[str, dict[str, _Rule]] = {
    "levels": {
        "under_voice_lu": ("number", 0.0, None),
        "pause_lift_db": ("number", 0.0, None),
        "pause_min_s": ("number", 0.0, None),
        "levelling_db": ("pair", None, None),
        "song_gain_db": ("number", None, None),
        "bookend_level_lu": ("number", None, None),
        "bookend_duck_db": ("number", None, 0.0),
    },
    "placing": {
        "anchor_tolerance_s": ("number", 0.0, None),
        "min_gap_s": ("number", 0.0, None),
        "relaunch_pause_s": ("number", 0.0, None),
        "intro_max_s": ("number", 0.0, None),
        "outro_max_s": ("number", 0.0, None),
        "coverage_target": ("pair", 0.0, 1.0),
        "coverage_warn_below": ("number", 0.0, 1.0),
        "max_loop_repeats": ("count", 0, None),
    },
    "listen": {
        "before_s": ("number", 0.0, None),
        "after_s": ("number", 0.0, None),
    },
    "book": {
        "bitrate_k": ("count", 1, None),
    },
    "library": {
        "same_share": ("number", 0.0, 1.0),
    },
    "source": {
        "follow": ("choice", FOLLOW_MODES, None),
    },
    "sheets": {
        "described_by": ("choice", DESCRIBERS, None),
    },
    "plans": {
        "transitions": ("flag", None, None),
    },
}
_CLASSES = {"levels": Levels, "placing": Placing, "listen": Listen, "book": Book,
            "library": LibraryRules, "source": SourceUse,
            "sheets": SheetRules, "plans": PlanRules}  # fmt: skip
_TOP_KEYS = ("format", "tracks", "titles", *_RULES)


def _bounds(low: float | None, high: float | None) -> str:
    if low is not None and high is not None:
        return f" from {low:g} to {high:g}"
    if low is not None:
        return f" >= {low:g}"
    if high is not None:
        return f" <= {high:g}"
    return ""


def _is_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int | float) and math.isfinite(value)


def _value(rule: _Rule, value: object) -> tuple[Any, str | None]:
    """The value read under ``rule``, or None and what was expected."""
    kind, low, high = rule

    def inside(number: float) -> bool:
        return (low is None or number >= low) and (high is None or number <= high)

    if kind == "choice":
        if value not in low:
            return None, f"expected one of {', '.join(low)}"
        return value, None
    if kind == "flag":
        return (value, None) if isinstance(value, bool) else (None, "expected true or false")
    if kind == "count":
        if isinstance(value, bool) or not isinstance(value, int) or not inside(value):
            return None, f"expected an integer{_bounds(low, high)}"
        return value, None
    if kind == "number":
        if not _is_number(value) or not inside(value):  # type: ignore[arg-type]
            return None, f"expected a number{_bounds(low, high)}"
        return float(value), None  # type: ignore[arg-type]
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(_is_number(v) and inside(v) for v in value)
        or value[0] > value[1]
    ):
        return None, f"expected two numbers{_bounds(low, high)}, the first not above the second"
    return (float(value[0]), float(value[1])), None


def _defaults() -> dict[str, Any]:
    return tomllib.loads(DEFAULT_SETTINGS)


def _unknown(table: dict[str, Any], allowed: tuple[str, ...] | Any, where: str) -> list[str]:
    return [
        f"{where} {key}: unknown key; allowed: {', '.join(allowed)}"
        for key in table
        if key not in allowed
    ]


def _tracks(value: object, problems: list[str]) -> tuple[TrackSource, ...]:
    if not isinstance(value, list) or not all(isinstance(t, dict) for t in value):
        problems.append("tracks: expected [[tracks]] tables")
        return ()
    found = []
    for number, table in enumerate(value, 1):
        where = f"[[tracks]] {number}"
        problems.extend(_unknown(table, ("path", "copy"), where))
        path = table.get("path")
        copy = table.get("copy", "auto")
        if not isinstance(path, str) or not path.strip():
            problems.append(f"{where} path: expected a folder or a file (a non-empty string)")
        if copy not in COPY_MODES:
            problems.append(f"{where} copy: expected one of {', '.join(COPY_MODES)}")
        if isinstance(path, str) and copy in COPY_MODES:
            found.append(TrackSource(path=path, copy=copy))
    return tuple(found)


def _titles(value: object, problems: list[str]) -> frozenset[str]:
    if not isinstance(value, dict):
        problems.append("[titles]: expected a table")
        return frozenset()
    problems.extend(_unknown(value, ("shown",), "[titles]"))
    shown = value.get("shown", [])
    if shown == TITLES_ALL:
        return frozenset()
    if not isinstance(shown, list) or not all(
        isinstance(t, str) and _TRACK_ID_RE.fullmatch(t) for t in shown
    ):
        problems.append('[titles] shown: expected "all" or a list of track ids such as t0012')
        return frozenset()
    return frozenset(shown)


def _section(name: str, value: object, problems: list[str]) -> Any:
    rules = _RULES[name]
    default = _defaults()[name]
    if not isinstance(value, dict):
        problems.append(f"[{name}]: expected a table")
        value = {}
    problems.extend(_unknown(value, tuple(rules), f"[{name}]"))
    read: dict[str, Any] = {}
    for key, rule in rules.items():
        found, expected = _value(rule, value.get(key, default[key]))
        if expected is not None:
            problems.append(f"[{name}] {key}: {expected}")
            found, _ = _value(rule, default[key])
        read[key] = found
    return _CLASSES[name](**read)


def _parse(data: dict[str, Any], problems: list[str]) -> Settings:
    """Read the parsed TOML, appending every fault to ``problems``."""
    if type(data.get("format")) is not int or data["format"] != FORMAT:  # 1.0, true: refused
        problems.append(f"format: expected format = {FORMAT}")
    problems.extend(_unknown(data, _TOP_KEYS, "top level"))
    return Settings(
        tracks=_tracks(data.get("tracks", []), problems),
        titles_shown=_titles(data.get("titles", {}), problems),
        **{name: _section(name, data.get(name, {}), problems) for name in _RULES},
        titles_all=_titles_all(data.get("titles", {})),
    )


def _titles_all(value: object) -> bool:
    return isinstance(value, dict) and value.get("shown") == TITLES_ALL


def asks_descriptions(project: Project, settings: Settings) -> bool:
    """Whether the owner is asked what the tracks are: not where the AI describes them, nor in
    a folder of music only, where a sheet is there only if they want one."""
    return settings.sheets.described_by == "owner" and not project.music_only


def load_settings(project: Project) -> Settings:
    """``music/music.toml`` read and checked; ``MusicError`` names every fault."""
    path = paths.settings_path(project)
    return filememo.read("music settings", path, lambda: _settings_at(project, path))


def _settings_at(project: Project, path: Path) -> Settings:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        try:
            paths.require_music(project)  # raises the one message of a project without music
        except MusicError as refused:
            raise refused from None
        raise
    except UnicodeDecodeError:
        raise MusicError("{path}: not UTF-8 text", project=project, path=path) from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise MusicError(
            "{path}: not valid TOML", [str(error)], project=project, path=path
        ) from None
    problems: list[str] = []
    settings = _parse(data, problems)
    if problems:
        raise MusicError(
            "{path}: {count} problem(s)", problems, project=project, path=path,
            count=len(problems),
        )  # fmt: skip
    return settings


def settings_digest(settings: Settings) -> str:
    """SHA-256 of the canonical JSON of the parts that change a rendering: levels, placing,
    listening and the book, never the tracks nor the titles."""
    body = {
        name: asdict(getattr(settings, name)) for name in ("levels", "placing", "listen", "book")
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
