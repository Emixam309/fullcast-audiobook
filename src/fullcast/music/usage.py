"""The uses of a track seen in a video source: ``music/usage/<track>.json``
(skills/reference/music.md).

Written by the ``cue-describer`` agent from the context of a media item
(``recognize.write_context``), never by a command: each use is tied to the volume of its
media item, with what the agent says of the scene. ``uses_for`` gives the planner of a volume the
uses of that volume and the ones before it, never of a later one. The text of these files
(``who``, ``summary``) is never shown: no command prints it, the digest that cites it lives
in ``build/private/``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import volume_number

FORMAT = 1
CONFIDENCES = ("high", "medium", "low")


@dataclass(frozen=True)
class Use:
    volume: str
    source: str
    media_item: str
    start: float
    end: float
    track_from: float
    scene_kind: str
    mood: str
    intensity: str
    fight: bool
    who: tuple[str, ...]
    summary: str
    confidence: str


_KEYS = tuple(f.name for f in fields(Use))


def usage_path(project: Project, track: str) -> Path:
    return paths.music_dir(project) / "usage" / f"{track}.json"


def _use(raw: object, where: str, problems: list[str]) -> Use | None:
    if not isinstance(raw, dict):
        problems.append(f"{where}: expected a table")
        return None
    problems.extend(f"{where} {key}: unknown key" for key in raw if key not in _KEYS)
    missing = [key for key in _KEYS if key not in raw]
    problems.extend(f"{where} {key}: missing" for key in missing)
    if missing:
        return None
    if raw["confidence"] not in CONFIDENCES:
        problems.append(f"{where} confidence: expected one of {', '.join(CONFIDENCES)}")
        return None
    try:
        return Use(str(raw["volume"]), str(raw["source"]), str(raw["media_item"]),
                   float(raw["start"]), float(raw["end"]), float(raw["track_from"]),
                   str(raw["scene_kind"]), str(raw["mood"]), str(raw["intensity"]),
                   bool(raw["fight"]), tuple(str(n) for n in raw["who"] or ()),
                   str(raw["summary"]), str(raw["confidence"]))  # fmt: skip
    except (TypeError, ValueError):
        problems.append(f"{where}: a number expected for start, end and track_from")
        return None


def load_usage(project: Project, track: str) -> list[Use]:
    """The uses of ``track``; empty when it has none. A fault is named by key and place,
    never by a value (the file holds text of the work)."""
    path = usage_path(project, track)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise MusicError("{path}: expected format = 1", project=project, path=path)
    problems.extend(f"top level {key}: unknown key" for key in data
                    if key not in ("format", "track", "uses"))  # fmt: skip
    if data.get("track") != track:
        problems.append("track: not the id of the file's name")
    found = [_use(raw, f"uses {n}", problems) for n, raw in enumerate(data.get("uses", []), 1)]
    if problems:
        raise MusicError("{path}: {count} problem(s)", problems, project=project, path=path,
                         count=len(problems))  # fmt: skip
    return [u for u in found if u is not None]


def uses_for(project: Project, volume: str) -> dict[str, list[Use]]:
    """Track id -> its uses whose volume does not lie past ``volume``; a use whose volume is
    not comparable is left out."""
    target = volume_number(volume)
    folder = paths.music_dir(project) / "usage"
    found: dict[str, list[Use]] = {}
    if target is None or not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.json")):
        mine = [u for u in load_usage(project, path.stem)
                if (n := volume_number(u.volume)) is not None and n <= target]  # fmt: skip
        if mine:
            found[path.stem] = mine
    return found
