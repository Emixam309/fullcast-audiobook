"""Hints on tracks: what can be measured without a new model, a lead to check by ear
(docs/music.md).

``build/music/hints/<track>.json`` holds, for the decoding it names: ``energy``, how strong the
track is (loudness and attacks per second); ``sung``, whether it is probably sung (from the
proposal of ``music analyze --vocals`` of the same decoding, else null); ``twins``, the tracks
whose first minute has a close chroma, hence perhaps the same melody (null while the track has
no chroma). The worker measures (``music_hints``); nothing is ever written under ``music/``:
a sheet holds the owner's words only, and a computed likeness is a candidate, never a finding.

The file holds raw measures. ``twins`` gives the pairs still open: a pair the owner already
spoke of in either sheet, or of one group of the same recording, is left out there.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Library, group, load_library
from fullcast.music.recognize import chroma_path
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.music.sheets import Sheet, load_sheets
from fullcast.music.vocals import load_proposal
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
# Words heard on the separated voice from which a track is probably sung: Whisper invents a few
# words on music alone, a song has many more. Provisional.
WORDS_MIN = 5


def hints_path(project: Project, track: str) -> Path:
    return project.root / paths.BUILD_DIR / "hints" / f"{track}.json"


def _read(project: Project, track: str) -> dict | None:
    path = hints_path(project, track)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _write(project: Project, hints: dict) -> None:
    atomic_write_text(hints_path(project, hints["track"]), json.dumps(hints, indent=1) + "\n")


def load_hints(project: Project, track: str) -> dict | None:
    """The hints of ``track``; None without them or when they are of another decoding."""
    decoded = load_library(project).get(track).decoded
    hints = _read(project, track)
    if hints is None or decoded is None or hints["pcm_sha256"] != decoded.pcm_sha256:
        return None
    return hints


def _named(sheets: Mapping[str, Sheet], track: str) -> set[str]:
    """The tracks the sheet of ``track`` says something of, as a pair."""
    sheet = sheets.get(track)
    if sheet is None:
        return set()
    return {*sheet.same_theme_as, *sheet.same_as, *sheet.distinct_from, sheet.excerpt_of}


def twins(project: Project, track: str) -> list[dict[str, Any]]:
    """The pairs of ``track`` still to hear, as ``{"track", "correlation"}``, closest first."""
    hints = load_hints(project, track)
    if hints is None or not hints["twins"]:
        return []
    library, sheets = load_library(project), load_sheets(project)
    closed = group(library, track, sheets=sheets) | _named(sheets, track)
    known = {t.id for t in library.tracks}
    return [t for t in hints["twins"] if t["track"] in known and t["track"] not in closed
            and track not in _named(sheets, t["track"])]  # fmt: skip


def sung_hint(project: Project, track: str, pcm_sha256: str) -> dict | None:
    """``sung`` from the vocals proposal of this decoding; None without one."""
    proposal = load_proposal(project, track)
    if proposal is None or proposal.get("pcm_sha256") != pcm_sha256:
        return None
    words = proposal.get("words")
    count = None if words is None else words["count"]
    # a track without a voice is known not to be sung; a sung one waits for its words
    probable = False if not proposal["sung"] else None if count is None else count >= WORDS_MIN
    return {"probable": probable, "voice_share": proposal["voice_share"], "words": count,
            "language": None if words is None else words["language"]}  # fmt: skip


def measure(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
) -> None:
    """Write the hints of those of ``tracks`` that are decoded (no decoding is made for them).
    A track is measured when it has no hints, its decoding changed, or its chroma came after
    them; ``sung`` is composed again at each run. Ids and numbers only are printed."""
    library = load_library(project)
    asked = list(dict.fromkeys(tracks))
    decoded = {}
    for track in asked:
        found = library.get(track).decoded
        if found is not None and paths.decoded_path(project, track).is_file():
            decoded[track] = found.pcm_sha256
    todo = {}
    for track, pcm in decoded.items():
        old = _read(project, track)
        if (old is None or old["pcm_sha256"] != pcm
                or (old["twins"] is None and chroma_path(project, track).is_file())):  # fmt: skip
            todo[track] = pcm
        elif old["sung"] != (sung := sung_hint(project, track, pcm)):
            _write(project, {**old, "sung": sung})
    done = _measure(project, open_session, library, todo, out) if todo else 0
    out(f"hints: {done} track(s) measured, {len(asked) - done} up to date or not measured")


def _measure(
    project: Project,
    open_session: SessionFactory,
    library: Library,
    todo: Mapping[str, str],
    out: Callable[[str], Any],
) -> int:
    """Measure the tracks of ``todo`` (their ``pcm_sha256``) in one session; how many were."""
    from fullcast.worker.protocol import MusicHintsItem, MusicKnown

    items = []
    for track, pcm in todo.items():
        chroma = chroma_path(project, track)
        items.append(MusicHintsItem(track, str(paths.decoded_path(project, track)), pcm,
                                    str(chroma) if chroma.is_file() else ""))  # fmt: skip
    known = [MusicKnown(t.id, str(chroma_path(project, t.id))) for t in library.tracks
             if t.id not in todo and chroma_path(project, t.id).is_file()]  # fmt: skip
    measured = {}
    with open_session(project, NO_VOLUME) as session:
        for result in session.music_hints(items, known):
            if not result.ok:
                out(f"{result.item}: no hints ({result.error_code})")
                continue
            data = result.data
            close = None if data.twins is None else [
                {"track": m.other, "correlation": m.correlation} for m in data.twins
            ]  # fmt: skip
            pcm = todo[result.item]
            sung = sung_hint(project, result.item, pcm)
            measured[result.item] = close
            _write(project, {"format": FORMAT, "track": result.item, "pcm_sha256": pcm,
                             "energy": {"lufs": data.lufs, "attacks_per_s": data.attacks_per_s},
                             "sung": sung, "twins": close})  # fmt: skip
    for track, close in measured.items():
        for twin in close or ():
            if twin["track"] not in measured:
                _add_twin(project, twin["track"], track, twin["correlation"])
    return len(measured)


def _add_twin(project: Project, track: str, other: str, correlation: float) -> None:
    """Write the pair on the side of ``track`` too, when its hints hold a list of twins."""
    hints = _read(project, track)
    if hints is None or hints["twins"] is None:
        return  # measured with its chroma later, it finds ``other`` then
    found = [t for t in hints["twins"] if t["track"] != other]
    found.append({"track": other, "correlation": correlation})
    found.sort(key=lambda t: (-t["correlation"], t["track"]))
    _write(project, {**hints, "twins": found})
