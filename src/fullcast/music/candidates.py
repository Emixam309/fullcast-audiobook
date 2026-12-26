"""``fullcast music candidates``: transitions the structure of tracks suggests, as proposals.

For each track named, the worker (``music_candidates``, without the GPU) reads its decoding and
its analysis and proposes loops, jumps, entries and stops (skills/reference/music.md, "Candidates").
The host writes them to the register as ``proposed``, one ``add_proposed`` per origin; nothing near
an entry already there comes back, whatever that entry's state: a refusal is never proposed
again, ``--again`` included.

What a track was last passed under is kept in ``build/music/candidates.json`` (``{"format": 1,
"tracks": {id: {"pcm_sha256", "analysis_sha256"}}}``, derived state, made again without loss):
a track is passed again only when its decoding or its analysis changed, or with ``again``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1


def state_path(project: Project) -> Path:
    return project.root / paths.BUILD_DIR / "candidates.json"


def _load_state(project: Project) -> dict[str, dict[str, str]]:
    """The tracks already passed; an empty table when the file is missing or not as written."""
    try:
        data = json.loads(state_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return {}
    tracks = data.get("tracks")
    return dict(tracks) if isinstance(tracks, dict) else {}


def _write_state(project: Project, tracks: dict[str, dict[str, str]]) -> None:
    path = state_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"format": FORMAT, "tracks": tracks}, indent=1, sort_keys=True) + "\n"
    atomic_write_text(path, text)


def _spec(project: Project, track: str, decoded: Any, analysis_text: str, registry: Any,
          library: Any, sheets: dict) -> str:  # fmt: skip
    from fullcast.music.library import group
    from fullcast.music.sheets import load_sheet

    sheet = load_sheet(project, track)
    same = group(library, track, sheets=sheets)  # a track and its duplicates: one sound
    mine = [e for e in registry.entries if e.track in same and e.to_track is None]
    spec = {
        "track": track,
        "decoded": paths.relative(project, paths.decoded_path(project, track)),
        "pcm_sha256": decoded.pcm_sha256,
        "analysis": json.loads(analysis_text),
        "forbidden_arrivals": [list(r) for r in sheet.forbidden_arrivals],
        "forward_only": sheet.forward_only,
        "taken": [
            {"kind": e.kind, "from": e.from_, "to": e.to, "to_track": e.to_track, "state": e.state}
            for e in mine
        ],  # fmt: skip
        "kept_loops": [[e.to, e.from_] for e in mine if e.kind == "loop" and e.state == "kept"],
    }
    return json.dumps(spec)


def track_spec(project: Project, track: str) -> dict:
    """What the worker reads of ``track`` to propose or keep a candidate (the ``spec`` of
    ``music_candidates`` as an object): its decoding, the analysis of it, the rules of its sheet
    and the register's entries of its group. ``MusicError`` when it has no decoding or no
    analysis of its decoding in place."""
    from fullcast.music.analysis import is_current, load_analysis
    from fullcast.music.library import load_library
    from fullcast.music.registry import load_registry
    from fullcast.music.sheets import load_sheets

    library = load_library(project)
    decoded = library.get(track).decoded
    if decoded is None or not paths.decoded_path(project, track).is_file():
        raise MusicError("{count} track without its decoding", project=project, count=1)
    try:
        analysis = load_analysis(project, track)
    except MusicError:
        analysis = None
    if analysis is None or not is_current(analysis, library.get(track)):
        raise MusicError("{count} track without an analysis of its decoding", project=project,
                         count=1)  # fmt: skip
    text = paths.analysis_path(project, track).read_text(encoding="utf-8")
    spec = _spec(project, track, decoded, text, load_registry(project), library,
                 load_sheets(project))  # fmt: skip
    return json.loads(spec)


def to_registry(candidate: Any, track: str) -> Any:
    """A worker's ``MusicCandidate`` of ``track`` as a ``registry.Candidate``."""
    from fullcast.music.registry import Candidate, Fade

    c = candidate
    return Candidate(
        kind=c.kind, track=track, to_track=None, from_=c.from_sample, to=c.to_sample,
        fade=Fade(c.fade_samples, c.shape), to_ending=c.to_ending, pre_roll=c.pre_roll,
        silence_after_s=c.silence_after_s, bars=c.bars, on_articulation=c.on_articulation,
        grid=c.grid,
    )  # fmt: skip


def propose_from_sources(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
    said: set[str] | None = None,
) -> dict[str, int]:
    """The edits the video sources of the project make with ``tracks``, confirmed on their
    media items, added to the register as ``proposed``, origin ``source``; the number added by
    track. One edit is one candidate across sources (points within ``SAME_EDIT_S``), and an
    edit within ``SAME_EDIT_S`` of an entry of the register for the track's group, whatever
    its state, is left out: another measure of a refused edit never comes back. Without an
    media item ready (``media_source.available``), nothing changes. ``said``: the tracks already
    named as without an analysis."""
    from fullcast.music import media_source
    from fullcast.music.library import group, load_library
    from fullcast.music.recognize import confirmed_edits, same_edit
    from fullcast.music.registry import add_proposed, load_registry
    from fullcast.music.sheets import load_sheets

    if not media_source.available(project):
        return {}
    found: dict[str, list[Any]] = {}
    said = set() if said is None else said
    for source in dict.fromkeys(e.source for e in media_source.media_items(project)):
        with open_session(project, NO_VOLUME) as session:
            measured = confirmed_edits(project, session, source, tracks, out=out, said=said)
        for track, candidates in measured.items():
            mine = found.setdefault(track, [])
            mine += [c for c in candidates if not any(same_edit(c, m) for m in mine)]
    library, sheets = load_library(project), load_sheets(project)
    entries = load_registry(project).entries
    added: dict[str, int] = {}
    for track, candidates in found.items():
        same = group(library, track, sheets=sheets)
        held = [e for e in entries if e.track in same and e.to_track is None]
        fresh = [c for c in candidates if not any(same_edit(c, e) for e in held)]
        added[track] = len(add_proposed(project, fresh, origin="source")) if fresh else 0
    return added


def propose_for(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    again: bool = False,
    out: Callable[[str], Any],
    said: set[str] | None = None,
) -> dict[str, int]:
    """Propose the candidates of ``tracks`` (decoded first when needed); the number of entries
    added by track passed. A track without an analysis of its decoding in place is said and
    left; a track unchanged since its last pass is left unless ``again``. Lines carry track
    ids, codes and numbers only (a worker's text only for a track whose titles may show).
    A track named as without an analysis is added to ``said``."""
    from fullcast.music.analysis import is_current, load_analysis
    from fullcast.music.decoding import ensure_decoded
    from fullcast.music.labels import detail_open
    from fullcast.music.library import load_library
    from fullcast.music.registry import Candidate, add_proposed, load_registry
    from fullcast.music.settings import load_settings
    from fullcast.music.sheets import load_sheets
    from fullcast.worker.protocol import MusicCandidatesItem

    paths.require_music(project)
    settings = load_settings(project)
    library = load_library(project)
    wanted = list(dict.fromkeys(tracks))
    for track in wanted:
        library.get(track)  # an unknown id is refused before anything runs
    decoded = ensure_decoded(project, open_session, wanted, out=out)
    library = load_library(project)
    registry = load_registry(project)
    sheets = load_sheets(project)
    state = _load_state(project)
    items, keys = [], {}
    unchanged = 0
    for track in wanted:
        if track not in decoded:
            continue
        try:
            analysis = load_analysis(project, track)
        except MusicError:
            analysis = None
        if analysis is None or not is_current(analysis, library.get(track)):
            out(f"{track}: no analysis of its decoding in place; run fullcast music analyze "
                f"{track}")  # fmt: skip
            if said is not None:
                said.add(track)
            continue
        text = paths.analysis_path(project, track).read_text(encoding="utf-8")
        key = {"pcm_sha256": decoded[track].pcm_sha256,
               "analysis_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}  # fmt: skip
        if not again and state.get(track) == key:
            unchanged += 1
            continue
        keys[track] = key
        spec = _spec(project, track, decoded[track], text, registry, library, sheets)
        items.append(MusicCandidatesItem(track, spec))
    if unchanged:
        out(f"{unchanged} track(s) unchanged since their last pass (--again to pass them again)")
    if not items:
        return {}
    with open_session(project, NO_VOLUME) as session:
        results = list(session.music_candidates(items))
    added: dict[str, int] = {}
    failed: dict[str, list[str]] = {}
    for result in results:
        if not result.ok:
            failed.setdefault(result.error_code, []).append(result.item)
            if detail_open(project, settings, result.item) and result.error:
                out(f"{result.item}: {result.error}")
            continue
        by_origin: dict[str, list[Candidate]] = {}
        for c in result.data.candidates:
            by_origin.setdefault(c.origin, []).append(to_registry(c, result.item))
        count = 0
        for origin, found in by_origin.items():
            count += len(add_proposed(project, found, origin=origin))
        added[result.item] = count
        state[result.item] = keys[result.item]
        _write_state(project, state)
    for code, ids in sorted(failed.items()):
        out(f"{code}: {len(ids)} track(s) without candidates ({', '.join(ids)})")
    return added
