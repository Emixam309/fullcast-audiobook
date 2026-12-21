"""The form of a track: ``music/analysis/<track>.json`` (docs/music.md, "Analysis").

``fullcast music analyze`` decodes the tracks that need it, asks the worker for their beats and
downbeats (``music_beats``, the beats model, with the GPU) unless a sheet's ``grid`` gives
them, then for their form (``music_analyze``, without the GPU). The worker writes each
analysis under ``build/music/analysis/``; the host reads it with the strict reader below and
only then writes it, atomically, to ``music/analysis/``: the worker never writes in
``music/``, and an analysis that is not well formed never enters it.

Where the beats come from is the analysis's ``mode``: ``manual`` (the sheet's grid, which wins
and is never written over), ``full`` (the model), ``degraded`` (a fallback without downbeats:
unreliable bars, said everywhere). A track is analysed again when its decoding, its grid, its
beats file or the analyzer's version changed; else it is left as it is.

The grid and beats-file helpers here are plain Python: the worker uses the same ones, so that
the host can tell whether an analysis still matches its inputs.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Track
from fullcast.music.paths import MusicError
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
ANALYZER = ("fullcast-form", 1)  # name and version, counted by the host and the worker
RATE = 48000  # samples per second of the canonical decoding
MODES = ("full", "manual", "degraded")
SECTION_KINDS = ("settle", "ambient", "rise", "loud", "fall", "stop", "silence", "end")
ARTICULATION_KINDS = ("section", "phrase", "novelty", "entry")
# why an analysis is degraded: the beats model was not run or is not in the image
# (``no_model``), or it ran and found no beats or no downbeats: a track without a pulse
# (``no_beats``)
DEGRADED_REASONS = ("no_model", "no_beats")
# The owner's rule for the points a transition may start or land on: a section or phrase
# start, or any articulation of at least this novelty. ``show`` marks them; it filters nothing.
TRANSITION_KINDS = ("section", "phrase")
TRANSITION_NOVELTY = 0.3
_KEYS = ("format", "track", "pcm_sha256", "analyzer", "bpm", "beats", "downbeats", "sections",
         "silences", "articulations", "repeats", "key_moment", "uniform")  # fmt: skip
_SECTION_KEYS = ("start", "end", "kind", "level_db", "slope_db_10s", "brightness")
_ARTICULATION_KEYS = ("at", "kind", "confirmed", "novelty")
_REPEAT_KEYS = ("a", "b", "bars", "score", "gap_db")
_TRACK_RE = re.compile(r"t\d+")
_SHA_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Analyzer:
    name: str
    version: int
    mode: str


@dataclass(frozen=True)
class Analysis:
    """A track's form; every instant in samples of its canonical decoding."""

    track: str
    pcm_sha256: str
    analyzer: Analyzer
    bpm: float
    beats: tuple[int, ...]
    downbeats: tuple[int, ...]
    sections: tuple[dict, ...]
    silences: tuple[tuple[int, int], ...]
    articulations: tuple[dict, ...]
    repeats: tuple[dict, ...]
    key_moment: dict | None
    uniform: bool
    degraded: str = ""  # mode degraded: one of DEGRADED_REASONS ("" in older files)


# -- beats shared with the worker -------------------------------------------------------------


def grid_beats(spans: Sequence[Any], rate: int = RATE) -> tuple[list[int], list[int], float]:
    """Beats and downbeats (samples) of a hand-made grid, and its tempo (that of its longest
    span). Each span ``{from_s, to_s, bpm, downbeat_s, beats_per_bar}`` puts a beat every
    ``60 / bpm`` s through ``downbeat_s``, from ``from_s`` to before ``to_s``, and a downbeat
    every ``beats_per_bar`` beats from ``downbeat_s``."""
    beats: set[int] = set()
    downbeats: set[int] = set()
    longest, bpm = -1.0, 0.0
    for span in sorted(spans, key=lambda s: s.from_s):
        period = 60.0 / span.bpm
        first = math.ceil((span.from_s - span.downbeat_s) / period - 1e-9)
        k = first
        while (at := span.downbeat_s + k * period) < span.to_s - 1e-9:
            sample = round(at * rate)
            beats.add(sample)
            if k % span.beats_per_bar == 0:
                downbeats.add(sample)
            k += 1
        if span.to_s - span.from_s > longest:
            longest, bpm = span.to_s - span.from_s, float(span.bpm)
    return sorted(beats), sorted(downbeats), bpm


@dataclass(frozen=True)
class BeatsFile:
    """What the beats model gave for a decoding (seconds). Not ``usable`` without beats or
    without downbeats: a track without a pulse, analysed ``degraded`` (``no_beats``)."""

    beats: tuple[float, ...]
    downbeats: tuple[float, ...]
    bpm: float

    @property
    def usable(self) -> bool:
        return bool(self.beats) and bool(self.downbeats)


def read_beats_file(path: Path, pcm_sha256: str) -> BeatsFile | None:
    """The beats file at ``path`` (``music_beats``) when it was measured on the decoding of
    ``pcm_sha256``; None when it is missing, unreadable, or of another decoding."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("pcm_sha256") != pcm_sha256:
            return None
        beats = tuple(float(t) for t in data["beats"])
        downbeats = tuple(float(t) for t in data["downbeats"])
        found = BeatsFile(beats, downbeats, float(data["bpm"]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return found


def to_samples(seconds: Sequence[float], rate: int = RATE) -> list[int]:
    """Instants in seconds as samples, each once, in order."""
    return sorted({max(0, round(t * rate)) for t in seconds})


# -- the strict reader ------------------------------------------------------------------------


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _objects(data: dict, key: str, keys: tuple[str, ...], check: Callable[[dict], bool],
             problems: list[str]) -> tuple[dict, ...]:  # fmt: skip
    value = data.get(key)
    if not isinstance(value, list):
        problems.append(f"{key}: expected a list")
        return ()
    for number, entry in enumerate(value):
        if not isinstance(entry, dict) or set(entry) != set(keys) or not check(entry):
            problems.append(f"{key}[{number}]: expected {{{', '.join(keys)}}} of the right types")
    return tuple(value)


def parse_analysis(data: object, problems: list[str]) -> Analysis | None:
    """The analysis of ``data``, every fault named in ``problems`` (None when there is one)."""
    if not isinstance(data, dict):
        problems.append("expected an object")
        return None
    unknown = sorted(set(data) - set(_KEYS) - {"degraded"})
    missing = [k for k in _KEYS if k not in data]
    if unknown:
        problems.append(f"unknown keys: {', '.join(unknown)}")
    if missing:
        problems.append(f"missing keys: {', '.join(missing)}")
    if missing:
        return None
    if not (isinstance(data["format"], int) and not isinstance(data["format"], bool)
            and data["format"] == FORMAT):  # fmt: skip
        problems.append(f"format: expected the integer {FORMAT}")
    if not isinstance(data["track"], str) or not _TRACK_RE.fullmatch(data["track"]):
        problems.append("track: expected a track id")
    if not isinstance(data["pcm_sha256"], str) or not _SHA_RE.fullmatch(data["pcm_sha256"]):
        problems.append("pcm_sha256: expected 64 lowercase hexadecimal digits")
    analyzer = data["analyzer"]
    if (
        not isinstance(analyzer, dict)
        or set(analyzer) != {"name", "version", "mode"}
        or not isinstance(analyzer["name"], str)
        or not _int(analyzer["version"])
        or analyzer["mode"] not in MODES
    ):
        problems.append(f"analyzer: expected {{name, version, mode}}, mode one of {MODES}")
        analyzer = None
    if not _number(data["bpm"]) or data["bpm"] < 0:
        problems.append("bpm: expected a number, 0 or more")
    for key in ("beats", "downbeats"):
        if not isinstance(data[key], list) or not all(_int(x) for x in data[key]):
            problems.append(f"{key}: expected a list of samples")
    sections = _objects(data, "sections", _SECTION_KEYS, lambda x: (
        _int(x["start"]) and _int(x["end"]) and x["kind"] in SECTION_KINDS
        and all(_number(x[k]) for k in ("level_db", "slope_db_10s", "brightness"))
    ), problems)  # fmt: skip
    silences = data["silences"]
    if not isinstance(silences, list) or not all(
        isinstance(s, list) and len(s) == 2 and _int(s[0]) and _int(s[1]) for s in silences
    ):
        problems.append("silences: expected a list of [start, end] in samples")
        silences = []
    articulations = _objects(data, "articulations", _ARTICULATION_KEYS, lambda x: (
        _int(x["at"]) and x["kind"] in ARTICULATION_KINDS and isinstance(x["confirmed"], bool)
        and _number(x["novelty"])
    ), problems)  # fmt: skip
    repeats = _objects(data, "repeats", _REPEAT_KEYS, lambda x: (
        _int(x["a"]) and _int(x["b"]) and _int(x["bars"]) and _number(x["score"])
        and _number(x["gap_db"])
    ), problems)  # fmt: skip
    key = data["key_moment"]
    if key is not None and not (
        isinstance(key, dict) and set(key) == {"at", "reason"} and _int(key["at"])
        and isinstance(key["reason"], str)
    ):  # fmt: skip
        problems.append("key_moment: expected null or {at, reason}")
    if not isinstance(data["uniform"], bool):
        problems.append("uniform: expected true or false")
    reason = data.get("degraded", "")  # absent from the files written before it
    if "degraded" in data and (
        reason not in DEGRADED_REASONS or not isinstance(analyzer, dict)
        or analyzer.get("mode") != "degraded"
    ):  # fmt: skip
        problems.append(f"degraded: expected one of {DEGRADED_REASONS}, in mode degraded only")
    if problems or analyzer is None:
        return None
    return Analysis(
        data["track"], data["pcm_sha256"],
        Analyzer(analyzer["name"], analyzer["version"], analyzer["mode"]),
        float(data["bpm"]), tuple(data["beats"]), tuple(data["downbeats"]), sections,
        tuple((a, b) for a, b in silences), articulations, repeats, key, data["uniform"],
        reason,
    )  # fmt: skip


def read_analysis(path: Path) -> tuple[Analysis | None, list[str]]:
    """The analysis at ``path`` and the faults of its file: ``(None, [])`` without a file."""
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
    found = parse_analysis(data, problems)
    return (None, problems) if problems else (found, [])


def load_analysis(project: Project, track: str) -> Analysis | None:
    """The analysis of ``track`` in ``music/analysis/``; None when it has none. ``MusicError``
    names every fault of the file."""
    path = paths.analysis_path(project, track)
    found, problems = read_analysis(path)
    if problems:
        raise MusicError("{path}: {count} problem(s)", problems, project=project, path=path,
                         count=len(problems))  # fmt: skip
    return found


def is_current(analysis: Analysis, track: Track) -> bool:
    """Whether ``analysis`` speaks of the decoding in place (same ``pcm_sha256``)."""
    return track.decoded is not None and analysis.pcm_sha256 == track.decoded.pcm_sha256


# -- the command ------------------------------------------------------------------------------


def _beats_of(project: Project, track: Track) -> BeatsFile | None:
    """The track's beats file, when it was measured on the decoding in place."""
    if track.decoded is None:
        return None
    return read_beats_file(paths.beats_path(project, track.id), track.decoded.pcm_sha256)


def _current(project: Project, track: Track) -> Analysis | None:
    """The track's analysis when it speaks of the decoding in place, by this analyzer."""
    try:
        found = load_analysis(project, track.id)
    except MusicError:
        return None
    if found is None or not is_current(found, track):
        return None
    return found if (found.analyzer.name, found.analyzer.version) == ANALYZER else None


def _full(project: Project, track: Track) -> bool:
    """Whether the track has a full analysis of the decoding in place (any analyzer)."""
    try:
        found = load_analysis(project, track.id)
    except MusicError:
        return False
    return found is not None and is_current(found, track) and found.analyzer.mode == "full"


def _up_to_date(project: Project, track: Track, grid: Sequence[Any], gpu: bool) -> bool:
    """Whether the analysis in ``music/analysis/`` still matches the decoding, the grid, the
    beats file and the analyzer; with ``gpu``, an analysis degraded for want of the model is
    not (the track is measured again)."""
    found = _current(project, track)
    if found is None:
        return False
    mode = found.analyzer.mode
    if grid:
        beats, downbeats, _ = grid_beats(grid)
        return mode == "manual" and (found.beats, found.downbeats) == (
            tuple(beats), tuple(downbeats))  # fmt: skip
    measured = _beats_of(project, track)
    if measured is not None and measured.usable:
        return mode == "full" and (found.beats, found.downbeats) == (
            tuple(to_samples(measured.beats)), tuple(to_samples(measured.downbeats)))  # fmt: skip
    if measured is not None or found.degraded == "no_beats":  # the model found no pulse
        return mode == "degraded"
    if mode == "full":  # it carries its own beats: a beats file gone changes nothing
        return True
    return mode == "degraded" and not gpu


def _said(project: Project, settings: Any, result: Any) -> str:
    from fullcast.music.labels import detail_open

    line = f"{result.item}: {result.error_code}"
    if detail_open(project, settings, result.item) and result.error:
        line += f": {result.error}"
    return line


def analyze_tracks(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    gpu: bool,
    out: Callable[[str], Any],
    events: Any = None,
) -> dict[str, str]:
    """Analyse ``tracks`` whose analysis is missing or out of date; return the mode obtained
    by track analysed (a track left as it is, or that failed, is not in it).

    Without ``gpu`` the beats model is not run. When the image has no beats model
    (``not_implemented``) the line of the worker is said and the analysis goes on,
    ``degraded``. Any other failure of the beats request stops here (``MusicError``, the
    worker's line), before any analysis is written: there is no silent fallback."""
    from fullcast.events import EventLog
    from fullcast.music.decoding import ensure_decoded
    from fullcast.music.library import load_library
    from fullcast.music.settings import load_settings
    from fullcast.music.sheets import load_sheet
    from fullcast.session import WorkerRequestError
    from fullcast.worker.protocol import MusicAnalyzeItem, MusicBeatsItem, MusicGridSpan

    paths.require_music(project)
    settings = load_settings(project)
    library = load_library(project)
    wanted = list(dict.fromkeys(tracks))
    grids = {t: load_sheet(project, library.get(t).id).grid for t in wanted}
    decoded = ensure_decoded(project, open_session, wanted, out=out)
    library = load_library(project)
    todo = [t for t in wanted if t in decoded
            and not _up_to_date(project, library.get(t), grids[t], gpu)]  # fmt: skip
    if not todo:
        return {}
    relative = lambda path: paths.relative(project, path)  # noqa: E731
    measure = [t for t in todo if gpu and not grids[t] and _beats_of(project, library.get(t))
               is None]  # fmt: skip
    done: dict[str, str] = {}
    with open_session(project, NO_VOLUME) as session:
        if measure:
            out(f"beats: {len(measure)} track(s) to measure with the beats model")
            items = [
                MusicBeatsItem(
                    t,
                    relative(paths.decoded_path(project, t)),
                    relative(paths.beats_path(project, t)),
                    decoded[t].pcm_sha256,
                )
                for t in measure
            ]
            try:
                failed = [r for r in session.music_beats(items) if not r.ok]
            except WorkerRequestError as error:
                # the worker's line speaks of the model, never of a track: it is shown
                said = str(error.details or error)
                if error.code != "not_implemented":
                    out(f"the beats model failed: {said}")
                    raise MusicError(
                        "the beats model failed ({count} track(s) asked): nothing was "
                        "analysed; run again once fixed, or with --no-gpu to analyse without it",
                        project=project, count=len(measure),
                    ) from None  # fmt: skip
                out(f"beats model unavailable: {said}; analysing without it (degraded)")
                failed = []
            for result in failed:
                out(f"{_said(project, settings, result)}; not analysed")
                todo.remove(result.item)
            session.release_gpu()
        items, kept = [], 0
        for t in todo:
            beats = paths.beats_path(project, t)
            measured = _beats_of(project, library.get(t))
            if not grids[t] and measured is None and _full(project, library.get(t)):
                kept += 1  # never a full analysis replaced by a degraded one
                continue
            spans = tuple(MusicGridSpan(s.from_s, s.to_s, s.bpm, s.downbeat_s, s.beats_per_bar)
                          for s in grids[t])  # fmt: skip
            items.append(MusicAnalyzeItem(
                t, relative(paths.decoded_path(project, t)), decoded[t].pcm_sha256,
                relative(paths.build_analysis_path(project, t)),
                relative(beats) if measured is not None else "", spans,
            ))  # fmt: skip
        results = list(session.music_analyze(items)) if items else []
    if kept:
        out(f"{kept} full analysis(es) left as they are: without the beats model they would "
            "only be degraded")  # fmt: skip
    for result in results:
        if not result.ok:
            out(f"{_said(project, settings, result)}; not analysed")
            continue
        written = paths.build_analysis_path(project, result.item)
        found, problems = read_analysis(written)
        if (
            found is None
            or found.track != result.item
            or (found.pcm_sha256 != decoded[result.item].pcm_sha256)
        ):
            out(f"{result.item}: the worker's analysis was refused "
                f"({len(problems) or 1} problem(s)); not analysed")  # fmt: skip
            continue
        atomic_write_text(paths.analysis_path(project, result.item), written.read_text("utf-8"))
        mode = found.analyzer.mode
        done[result.item] = mode
        note = ": bars measured without the beats model, unreliable" if mode == "degraded" else ""
        out(f"{result.item}: analysed ({mode}){note}")
    events = events if events is not None else EventLog(project)
    degraded = sum(mode == "degraded" for mode in done.values())
    events.emit("music_analyzed", tracks=len(done), degraded=degraded)
    return done
