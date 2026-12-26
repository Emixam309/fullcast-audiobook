"""Instruments heard and nearest tracks, by the AudioSet model: leads to check by ear
(skills/reference/music.md).

``build/music/prints/<track>.json`` (written by the worker, ``music_instruments``, with the
windows' prints in ``<track>.npy``) holds, for the decoding and the model revision it names:
the instruments heard and the track's print. The nearest tracks are computed when read, so
that they follow the library; nothing is written under ``music/``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Library, group, load_library
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.music.sheets import load_sheets
from fullcast.project import Project

MODEL = "instruments"
# The pinned revision of the engine image's registry (docker/pinned_models.py; a test keeps
# them equal): prints of another one are measured again.
REVISION = "f826b80d28226b62986cc218e5cec390b1096902"
NEIGHBOURS = 5
PRINTS_MIN = 3  # under this, centring says nothing: no neighbour


def prints_path(project: Project, track: str, suffix: str = "json") -> Path:
    return project.root / paths.BUILD_DIR / "prints" / f"{track}.{suffix}"


def load_prints(project: Project, track: str, library: Library | None = None) -> dict | None:
    """What was measured of ``track``; None without it, or when it is of another decoding or
    another model."""
    decoded = (library or load_library(project)).get(track).decoded
    path = prints_path(project, track)
    if decoded is None or not path.is_file():
        return None
    found = json.loads(path.read_text(encoding="utf-8"))
    current = {"name": MODEL, "revision": REVISION}
    if found["pcm_sha256"] != decoded.pcm_sha256 or found["model"] != current:
        return None
    return found


def neighbours(project: Project, track: str) -> list[dict[str, Any]]:
    """The tracks whose print is closest to that of ``track``, as ``{"track", "cosine"}``,
    closest first. Each print is first centred on the mean of all the stored ones (without it
    everything looks alike). Tracks of the same recording group (they say nothing) and pairs a
    sheet calls distinct are left out."""
    library, sheets = load_library(project), load_sheets(project)
    stored = {t.id: found["print"] for t in library.tracks
              if (found := load_prints(project, t.id, library)) and found["print"]}  # fmt: skip
    if track not in stored or len(stored) < PRINTS_MIN:
        return []
    mean = [sum(column) / len(stored) for column in zip(*stored.values(), strict=True)]

    def unit(vector: list[float]) -> list[float]:
        centred = [x - m for x, m in zip(vector, mean, strict=True)]
        norm = math.hypot(*centred) or 1.0
        return [x / norm for x in centred]

    out = set(group(library, track, sheets=sheets))
    out |= set(getattr(sheets.get(track), "distinct_from", ()))
    out |= {other for other, sheet in sheets.items() if track in sheet.distinct_from}
    own = unit(stored[track])
    close = sorted((-sum(a * b for a, b in zip(own, unit(vector), strict=True)), other)
                   for other, vector in stored.items() if other not in out)  # fmt: skip
    return [{"track": other, "cosine": round(-c, 4)} for c, other in close[:NEIGHBOURS]]


def measure_instruments(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
) -> bool:
    """Measure those of ``tracks`` without prints of their decoding and of this model; False
    when the engine image has no instruments model. Ids and numbers only are printed."""
    from fullcast.music.decoding import ensure_decoded
    from fullcast.session import WorkerRequestError
    from fullcast.worker.protocol import MusicInstrumentsItem

    paths.require_music(project)
    library = load_library(project)
    wanted = [library.get(t).id for t in dict.fromkeys(tracks)]
    decoded = ensure_decoded(project, open_session, wanted, out=out)
    library = load_library(project)
    todo = [t for t in wanted if t in decoded and load_prints(project, t, library) is None]
    relative = lambda path: paths.relative(project, path)  # noqa: E731
    done = 0
    if todo:
        items = [MusicInstrumentsItem(t, relative(paths.decoded_path(project, t)),
                                      decoded[t].pcm_sha256, relative(prints_path(project, t)),
                                      relative(prints_path(project, t, "npy")))
                 for t in todo]  # fmt: skip
        try:
            with open_session(project, NO_VOLUME) as session:
                for result in session.music_instruments(items):
                    if result.ok:
                        done += 1
                    else:
                        out(f"{result.item}: instruments not measured ({result.error_code})")
        except WorkerRequestError as error:
            if error.code != "not_implemented":
                raise
            out(str(error.details or error))  # the worker's line speaks of the model only
            return False
    out(f"instruments: {done} track(s) measured, {len(wanted) - done} up to date or not measured")
    return True
