"""The owner's pinned choices, ``music/pins.json``: a track the owner chose for a scene.

``fullcast music pin`` writes one when the owner picks the track of a segment; the
planner reads them in the chapter dossiers, and a plan that does not lay that track on that
segment is refused. A pin holds ids and the owner's note, never a title.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date

from fullcast.music import paths
from fullcast.music.lock import music_lock
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
_TOP_KEYS = ("format", "pins")
_PIN_KEYS = ("id", "volume", "chapter", "segment", "track", "note", "date")
_ID_RE = re.compile(r"p(\d{3,})")
_SHOWN_RE = re.compile(r"[0-9A-Za-z_-]{1,16}")


def _shown(ident: str) -> str:
    """An id as typed, when it looks like one; else no text of it."""
    return ident if _SHOWN_RE.fullmatch(ident) else "of that id"


@dataclass(frozen=True)
class Pin:
    id: str
    volume: str
    chapter: str
    segment: str
    track: str
    note: str
    date: str


def _parse(data: object, problems: list[str]) -> list[Pin]:
    if not isinstance(data, dict):
        problems.append("expected an object")
        return []
    unknown = sorted(set(data) - set(_TOP_KEYS))
    if unknown:
        problems.append(f"unknown keys: {', '.join(unknown)}")
    if data.get("format") != FORMAT or isinstance(data.get("format"), bool):
        problems.append(f"format: expected the integer {FORMAT}")
    entries = data.get("pins", [])
    if not isinstance(entries, list):
        problems.append("pins: expected a list")
        return []
    found = []
    for number, entry in enumerate(entries, 1):
        where = f"pins[{number}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: expected an object")
            continue
        extra = sorted(set(entry) - set(_PIN_KEYS))
        missing = [k for k in _PIN_KEYS if k not in entry]
        if extra:
            problems.append(f"{where}: unknown keys: {', '.join(extra)}")
        if missing:
            problems.append(f"{where}: missing keys: {', '.join(missing)}")
        if extra or missing:
            continue
        if not all(isinstance(entry[k], str) for k in _PIN_KEYS):
            problems.append(f"{where}: every value is a text")
            continue
        if not _ID_RE.fullmatch(entry["id"]):
            problems.append(f"{where}: id: expected p and a number, e.g. p001")
            continue
        found.append(Pin(**{k: entry[k] for k in _PIN_KEYS}))
    return found


def load_pins(project: Project) -> list[Pin]:
    """The pins of ``music/pins.json`` (none without the file); ``MusicError`` names every
    fault of the file."""
    path = paths.pins_path(project)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        paths.require_music(project)
        return []
    try:
        data = json.loads(text)
    except ValueError as error:
        raise MusicError(
            "{path}: not valid JSON", [str(error)], project=project, path=path
        ) from None
    problems: list[str] = []
    pins = _parse(data, problems)
    if problems:
        raise MusicError("{path}: {count} problem(s)", problems, project=project, path=path,
                         count=len(problems))  # fmt: skip
    return pins


def add_pin(project: Project, volume: str, chapter: str, segment: str, track: str,
            note: str = "") -> Pin:  # fmt: skip
    """Pin ``track`` on ``segment`` of ``chapter`` of ``volume``, under the music lock. An
    unknown chapter, segment or track is refused, and nothing is written."""
    from fullcast.engine.plan import chapter_annotation
    from fullcast.music.library import load_library
    from fullcast.text.chapters import volume_chapters

    with music_lock(project):
        pins = load_pins(project)
        load_library(project).get(track)  # refuses an unknown track by its id
        if chapter not in volume_chapters(project, volume):
            raise MusicError(f"chapter {_shown(chapter)} is not an annotated chapter of the "
                             "volume", volume=volume, project=project)  # fmt: skip
        ids = {s.id for s in chapter_annotation(project, volume, chapter).segments}
        if segment not in ids:
            raise MusicError(f"segment {_shown(segment)} is not in chapter {chapter}",
                             volume=volume, project=project)  # fmt: skip
        top = max((int(_ID_RE.fullmatch(p.id).group(1)) for p in pins), default=0)  # type: ignore[union-attr]
        pin = Pin(f"p{top + 1:03d}", volume, chapter, segment, track, note,
                  date.today().isoformat())  # fmt: skip
        data = {"format": FORMAT, "pins": [asdict(p) for p in (*pins, pin)]}
        atomic_write_text(paths.pins_path(project),
                          json.dumps(data, ensure_ascii=False, indent=2) + "\n")  # fmt: skip
        return pin
