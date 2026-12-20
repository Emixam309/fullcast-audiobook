"""The music of a source's episodes, found by fingerprints (docs/music.md, "Recognize").

First the fingerprints of the catalogue's tracks that have none
(``build/music/fingerprints/<id>.npy``, ``music_fingerprint``: it may read original files
outside the project, hence a session factory and passing copies, as ``music add`` does). Then,
for each episode asked, the worker's ``music_recognize`` searches its track without voices
(``media_source.rest_track``) for those tracks and writes the passages it hears to
``build/music/sources/<source>/<episode>.cues.json``. An episode with no up-to-date track
without voices is skipped and named, with the command that prepares it.

What is printed holds numbers, codes and identifiers only (episode codes, track ids): never a
title, a file name or a worker's error text (it may hold a path), so it may be printed for an
episode past the reading boundary.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import media_source, paths
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.music.settings import load_settings
from fullcast.music.staging import each_batch, mode_of
from fullcast.project import Project


def fingerprint_path(project: Project, track: str) -> Path:
    return project.root / paths.BUILD_DIR / "fingerprints" / f"{track}.npy"


def cues_path(project: Project, source: str, episode: str) -> Path:
    return paths.sources_dir(project) / source / f"{episode}.cues.json"


def load_cues(project: Project, source: str, episode: str) -> list[dict]:
    """The passages found in an episode; empty when it was never searched."""
    path = cues_path(project, source, episode)
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("cues", []))


def _fingerprint_missing(
    project: Project, open_session: SessionFactory, out: Callable[[str], Any]
) -> dict[str, Path]:
    """Fingerprint the tracks that have none; return the fingerprint of every track that has
    one now, by track id."""
    from fullcast.worker.protocol import MusicFingerprintItem

    tracks = [t for t in load_library(project).tracks if t.same_as is None]
    missing = {Path(t.files[0].path): t.id for t in tracks
               if not fingerprint_path(project, t.id).is_file()}  # fmt: skip
    if missing:
        out(f"fingerprints: {len(missing)} track(s) to fingerprint")

        def work(session: Any, chosen: dict[Path, Path]) -> dict[Path, Any]:
            by_id = {missing[origin]: origin for origin in chosen}
            items = [
                MusicFingerprintItem(tid, str(chosen[origin]), str(fingerprint_path(project, tid)))
                for tid, origin in by_id.items()
            ]
            return {by_id[r.item]: r for r in session.music_fingerprint(items)}

        results = each_batch(project, list(missing), mode_of(load_settings(project)),
                             open_session, work)  # fmt: skip
        for origin, result in results.items():
            if not result.ok:
                out(f"fingerprint of {missing[origin]} failed: {result.error_code}")
    return {t.id: fingerprint_path(project, t.id) for t in tracks
            if fingerprint_path(project, t.id).is_file()}  # fmt: skip


def recognize(
    project: Project,
    open_session: SessionFactory,
    source: str,
    episodes: Sequence[str] | None = None,
    *,
    out: Callable[[str], Any],
) -> dict[str, int]:
    """Search the episodes of ``source`` (all, or the codes in ``episodes``) for the tracks of
    the catalogue; return the number of passages found by episode searched."""
    from fullcast.worker.protocol import MusicKnown, MusicRecognizeItem

    paths.require_music(project)
    found = media_source.episodes(project, source)
    if episodes:
        codes = {e.code for e in found}
        unknown = [c for c in episodes if c not in codes]
        if unknown:
            raise MusicError(f"no episode {', '.join(unknown)} in source {source}")
        found = [e for e in found if e.code in set(episodes)]
    prints = _fingerprint_missing(project, open_session, out)
    if not prints:
        raise MusicError("no track to look for: add tracks first (fullcast music add)")
    items, skipped = [], []
    for episode in found:
        track = media_source.rest_track(project, episode)
        if track is None:
            skipped.append(episode.code)
            continue
        output = cues_path(project, source, episode.code)
        items.append(MusicRecognizeItem(episode.code, str(track), str(output)))
    if skipped:
        out(f"skipped, no up-to-date track without voices: {', '.join(skipped)}; "
            f"run `fullcast media prepare {source} {','.join(skipped)}` first")  # fmt: skip
    counts: dict[str, int] = {}
    if not items:
        return counts
    known = [MusicKnown(tid, str(path)) for tid, path in sorted(prints.items())]
    with open_session(project, NO_VOLUME) as session:
        for result in session.music_recognize(items, known):
            if not result.ok:
                out(f"{result.item}: failed ({result.error_code})")
                continue
            counts[result.item] = result.data.cues
            cues = load_cues(project, source, result.item)
            minutes = sum(float(c["end"]) - float(c["start"]) for c in cues) / 60
            out(f"{result.item}: {result.data.cues} passage(s), {minutes:.1f} min")
    return counts
