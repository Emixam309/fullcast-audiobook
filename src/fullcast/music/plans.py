"""``music/plans/<vol>/<CC>.json``: the music of one chapter, written by the agent.

A plan names its cues in order: which track, where in the text it starts (``at``), how it ends,
and why. This module reads the file and refuses a malformed one, every fault named at once
(``MusicError.problems``); whether the plan holds together (known tracks and segments, a
reason, a fade with its length) is the check's work (``fullcast.music.check``). A problem names
a place and a key and never quotes a value of the file, but the key may be the file's own: an
unknown key is named as written. A plan of a volume past the reading boundary is never shown:
its problems go to ``build/private/`` (``MusicError.render``, ``check``). A value of any type
is named as a problem, never raised as a ``TypeError``.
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
from fullcast.project import Project

FORMAT = 1
EDGES = ("start", "end")
END_HOWS = ("track_end", "stop", "cross", "fade")
_TRACK_RE = re.compile(r"t\d+")
_TOP_KEYS = ("format", "volume", "chapter", "notes", "cues", "needs")
_CUE_KEYS = ("id", "track", "at", "lead_in_s", "anchor", "enter", "path", "cover_to", "end",
             "gain_db", "relay", "reserved_use", "why")  # fmt: skip
_AT_KEYS = ("segment", "edge")
_ANCHOR_KEYS = ("track_s", "pass")
_END_KEYS = ("how", "transition", "fade_s", "until_s", "reason", "shape")
# The shapes of a cue's own fade-out (``end.how = "fade"``), those of the geometry; ``ramp``, the
# straight line, is the one the owner heard at the ends of the mixes: the default.
FADE_SHAPES = ("linear", "power", "ramp", "sqrt")
FADE_SHAPE = "ramp"
_NEED_KEYS = ("cue", "track", "missing_s", "reason")


@dataclass(frozen=True)
class At:
    """A segment of the annotation (its ``id``) and its edge, ``start`` or ``end``."""

    segment: str
    edge: str


@dataclass(frozen=True)
class Anchor:
    """The instant ``track_s`` of the track, at its ``pass_``-th passage, falls on ``at``."""

    track_s: float
    pass_: int


@dataclass(frozen=True)
class End:
    how: str
    transition: str | None
    fade_s: float | None
    reason: str | None
    shape: str = FADE_SHAPE
    until_s: float | None = None  # a fade's end in the track; None: the track's end


@dataclass(frozen=True)
class Cue:
    id: str
    track: str
    at: At | None
    lead_in_s: float | None
    anchor: Anchor | None
    enter: str
    path: tuple[str, ...]
    cover_to: At | None
    end: End
    gain_db: float
    relay: bool
    reserved_use: str | None
    why: str


@dataclass(frozen=True)
class Need:
    cue: str
    track: str
    missing_s: float
    reason: str


@dataclass(frozen=True)
class Plan:
    volume: str
    chapter: str
    notes: str
    cues: tuple[Cue, ...]
    needs: tuple[Need, ...]


def _unknown(table: dict, allowed: tuple[str, ...], where: str) -> list[str]:
    return [f"{where} {key}: unknown key; allowed: {', '.join(allowed)}"
            for key in table if key not in allowed]  # fmt: skip


def _number(value: object) -> bool:
    return (isinstance(value, int | float) and not isinstance(value, bool)
            and math.isfinite(value))  # fmt: skip


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _at(value: object, where: str, problems: list[str]) -> At | None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table {{segment, edge}}")
        return None
    problems.extend(_unknown(value, _AT_KEYS, where))
    bad = len(problems)
    if not _text(value.get("segment")):
        problems.append(f"{where} segment: expected the id of a segment of the annotation")
    if value.get("edge") not in EDGES:
        problems.append(f"{where} edge: expected one of {', '.join(EDGES)}")
    return At(value["segment"], value["edge"]) if len(problems) == bad else None


def _anchor(value: object, where: str, problems: list[str]) -> Anchor | None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table {{track_s, pass}}")
        return None
    problems.extend(_unknown(value, _ANCHOR_KEYS, where))
    bad = len(problems)
    track_s, passage = value.get("track_s"), value.get("pass", 1)
    if not (_number(track_s) and track_s >= 0):
        problems.append(f"{where} track_s: expected a number of seconds >= 0")
    if isinstance(passage, bool) or not isinstance(passage, int) or passage < 1:
        problems.append(f"{where} pass: expected an integer >= 1")
    return Anchor(float(track_s), passage) if len(problems) == bad else None  # type: ignore[arg-type]


def _end(value: object, where: str, problems: list[str]) -> End | None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table {{how, …}}")
        return None
    problems.extend(_unknown(value, _END_KEYS, where))
    bad = len(problems)
    if value.get("how") not in END_HOWS:
        problems.append(f"{where} how: expected one of {', '.join(END_HOWS)}")
    transition, fade_s, reason = value.get("transition"), value.get("fade_s"), value.get("reason")
    if transition is not None and not _text(transition):
        problems.append(f"{where} transition: expected the id of a transition")
    if fade_s is not None and not (_number(fade_s) and fade_s > 0):
        problems.append(f"{where} fade_s: expected a number of seconds > 0")
    until_s = value.get("until_s")
    if until_s is not None and not (_number(until_s) and until_s > 0):
        problems.append(f"{where} until_s: expected a number of seconds > 0")
    elif until_s is not None and value.get("how") != "fade":
        problems.append(f'{where} until_s: only with how "fade"')
    if reason is not None and not isinstance(reason, str):
        problems.append(f"{where} reason: expected a string")
    shape = value.get("shape", FADE_SHAPE)
    if shape not in FADE_SHAPES:
        problems.append(f"{where} shape: expected one of {', '.join(FADE_SHAPES)}")
    if len(problems) > bad:
        return None
    return End(value["how"], transition, None if fade_s is None else float(fade_s), reason, shape,
               None if until_s is None else float(until_s))  # fmt: skip


def _cue(table: dict, where: str, problems: list[str]) -> Cue | None:
    problems.extend(_unknown(table, _CUE_KEYS, where))
    bad = len(problems)
    if not _text(table.get("id")):
        problems.append(f"{where} id: expected a non-empty label")
    if not (isinstance(table.get("track"), str) and _TRACK_RE.fullmatch(table["track"])):
        problems.append(f"{where} track: expected a track id such as t0012")
    at = _at(table["at"], f"{where} at", problems) if "at" in table else None
    cover_to = (
        _at(table["cover_to"], f"{where} cover_to", problems) if "cover_to" in table else None
    )
    anchor = _anchor(table["anchor"], f"{where} anchor", problems) if "anchor" in table else None
    lead_in_s = table.get("lead_in_s")
    if lead_in_s is not None and not (_number(lead_in_s) and lead_in_s >= 0):
        problems.append(f"{where} lead_in_s: expected a number of seconds >= 0")
    enter = table.get("enter", "start")
    if not _text(enter):
        problems.append(f"{where} enter: expected start or the id of a transition")
    path = table.get("path", [])
    if not isinstance(path, list) or not all(_text(p) for p in path):
        problems.append(f"{where} path: expected a list of transition ids")
    if "end" not in table:
        problems.append(f"{where} end: missing; expected a table {{how, …}}")
        end = None
    else:
        end = _end(table["end"], f"{where} end", problems)
    gain_db = table.get("gain_db", 0.0)
    if not (_number(gain_db) and gain_db <= 0):
        problems.append(f"{where} gain_db: expected a number of decibels <= 0")
    relay = table.get("relay", False)
    if not isinstance(relay, bool):
        problems.append(f"{where} relay: expected true or false")
    reserved_use = table.get("reserved_use")
    if reserved_use is not None and not isinstance(reserved_use, str):
        problems.append(f"{where} reserved_use: expected a string")
    why = table.get("why", "")
    if not isinstance(why, str):
        problems.append(f"{where} why: expected a string")
    if len(problems) > bad or end is None:
        return None
    return Cue(
        id=table["id"], track=table["track"], at=at,
        lead_in_s=None if lead_in_s is None else float(lead_in_s), anchor=anchor, enter=enter,
        path=tuple(path), cover_to=cover_to, end=end, gain_db=float(gain_db), relay=relay,
        reserved_use=reserved_use, why=why,
    )  # fmt: skip


def _need(table: object, where: str, cue_ids: set[str], problems: list[str]) -> Need | None:
    if not isinstance(table, dict):
        problems.append(f"{where}: expected a table")
        return None
    problems.extend(_unknown(table, _NEED_KEYS, where))
    bad = len(problems)
    if not (isinstance(table.get("cue"), str) and table["cue"] in cue_ids):
        problems.append(f"{where} cue: expected the id of a cue of the plan")
    if not (isinstance(table.get("track"), str) and _TRACK_RE.fullmatch(table["track"])):
        problems.append(f"{where} track: expected a track id such as t0012")
    if not (_number(table.get("missing_s")) and table["missing_s"] >= 0):
        problems.append(f"{where} missing_s: expected a number of seconds >= 0")
    if not _text(table.get("reason")):
        problems.append(f"{where} reason: expected a non-empty string")
    if len(problems) > bad:
        return None
    return Need(table["cue"], table["track"], float(table["missing_s"]), table["reason"])


def _parse(data: object, volume: str, chapter: str, problems: list[str]) -> Plan:
    if not isinstance(data, dict):
        problems.append("expected a JSON object")
        return Plan(volume, chapter, "", (), ())
    problems.extend(_unknown(data, _TOP_KEYS, "top level"))
    if type(data.get("format")) is not int or data["format"] != FORMAT:  # 1.0, true: refused
        problems.append(f"format: expected {FORMAT}")
    if data.get("volume") != volume:
        problems.append("volume: expected the volume of the plan's folder")
    if data.get("chapter") != chapter:
        problems.append("chapter: expected the chapter of the plan's file name")
    notes = data.get("notes", "")
    if not isinstance(notes, str):
        problems.append("notes: expected a string")
        notes = ""
    tables = data.get("cues")
    if not isinstance(tables, list):
        problems.append("cues: expected a list (empty: no music in this chapter, on purpose)")
        tables = []
    cues, seen = [], set()
    for number, table in enumerate(tables):
        where = f"cues[{number}]"
        if not isinstance(table, dict):
            problems.append(f"{where}: expected a table")
            continue
        if isinstance(table.get("id"), str):
            if table["id"] in seen:
                problems.append(f"{where} id: given twice in the plan")
            seen.add(table["id"])
        found = _cue(table, where, problems)
        if found is not None:
            cues.append(found)
    needs_data = data.get("needs", [])
    if not isinstance(needs_data, list):
        problems.append("needs: expected a list")
        needs_data = []
    needs = [_need(t, f"needs[{n}]", seen, problems) for n, t in enumerate(needs_data)]
    return Plan(volume, chapter, notes, tuple(cues), tuple(n for n in needs if n is not None))


def load_plan(project: Project, volume: str, chapter: str) -> Plan | None:
    """The plan of ``chapter``, None when there is none; ``MusicError`` names every fault of
    the file. A project without ``music/`` is refused (``paths.require_music``)."""
    paths.require_music(project)
    path = paths.plan_path(project, volume, chapter)
    return filememo.read("music plan", path, lambda: _plan_at(project, volume, chapter, path))


def _plan_at(project: Project, volume: str, chapter: str, path: Path) -> Plan | None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise MusicError(
            "{path}: not UTF-8 text", volume=volume, project=project, path=path
        ) from None
    try:
        data = json.loads(text)
    except ValueError as error:
        raise MusicError(
            "{path}: not valid JSON", [str(error)], volume=volume, project=project, path=path
        ) from None
    problems: list[str] = []
    plan = _parse(data, volume, chapter, problems)
    if problems:
        raise MusicError(
            "{path}: {count} problem(s)", problems, volume=volume, project=project, path=path,
            count=len(problems),
        )  # fmt: skip
    return plan


def plan_digest(project: Project, volume: str, chapter: str) -> str | None:
    """SHA-256 of the bytes of the plan's file; None when there is none."""
    try:
        data = paths.plan_path(project, volume, chapter).read_bytes()
    except FileNotFoundError:
        return None
    return hashlib.sha256(data).hexdigest()


def planned_chapters(project: Project, volume: str) -> list[str]:
    """The chapters of ``volume`` that have a plan, in number order (the plan of the
    openings and endings, ``bookends.json``, is not a chapter's)."""
    folder = paths.plan_path(project, volume, "00").parent
    found = [p.stem for p in folder.glob("*.json") if p.stem.isdigit()] if folder.is_dir() else []
    return sorted(found, key=lambda n: (int(n), n))
