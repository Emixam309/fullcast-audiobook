"""Tracks that are the same recording, and relations proposed between tracks
(skills/reference/music.md).

``music add`` fingerprints the sound of each track it reads (``music_fingerprint``); the worker
reports, for each, the known tracks that share at least ``SHARE_MIN`` of its fingerprint at a
constant offset. A fingerprint match never merges two tracks: only a file identical to the byte
joins a track's ``files`` (its SHA-256, at import). ``relation`` judges a match:

- **"same"**: a share of at least ``SHARE_MIN``, an offset under ``OFFSET_MAX_S``, and lengths
  equal within ``SECONDS_TOLERANCE``. At or above ``[library] same_share`` the same sound is
  taken as proven: the two tracks compared get a ``same_as`` link, from the more recent to the
  older; each keeps its id. Below it, a ``same_as`` relation is only proposed: a pair under
  ``same_share`` may be the same recording or a related version, which only the owner can tell.
- **"excerpt"** (a short version, an edit, an excerpt) is only proposed, as ``excerpt_of``.

A second measure, the chroma of the first minute (``music_fingerprint``), finds the same
recording in two editions the fingerprints miss: a pair the worker reports (``MusicChromaMatch``)
whose lengths are equal within ``SECONDS_TOLERANCE`` is only ever **proposed** as ``same_as``
(``measure: "chroma"``), never linked: a computed likeness is a candidate for the owner. The
track kept is the one a plan already uses, else the older; the other points to it.

Proposals go to ``build/music/similar.json``, never to ``music/``; they have no effect until
the owner writes them in a sheet, and nothing is deduced from two of them. A pair a sheet names
in ``distinct_from`` is never linked nor proposed again, and a ``same_as`` link it refuses is
removed. A pair the owner already declared (``same_as``, ``excerpt_of``) is not proposed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Library, Track, group, update_library
from fullcast.music.sheets import Sheet, load_sheets
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

# Both thresholds were measured on a real library of about 300 tracks: unrelated recordings never
# share more than 0.3 % of their fingerprints, while the same recording from two editions shares
# most often between 20 and 100 %. So a pair is proposed from 5 % and linked alone from 20 %.
SHARE_MIN = 0.05  # share of common fingerprints at a constant offset
OFFSET_MAX_S = 0.5  # the same recording starts at the same place
SECONDS_TOLERANCE = 2.0  # and lasts as long, within this
SIMILAR_FORMAT = 1


def similar_path(project: Project) -> Path:
    return project.root / paths.BUILD_DIR / "similar.json"


def relation(share: float, offset_s: float, seconds_a: float, seconds_b: float) -> str | None:
    """``"same"`` (the same recording), ``"excerpt"`` (related, to propose) or None."""
    if share < SHARE_MIN:
        return None
    if abs(offset_s) < OFFSET_MAX_S and abs(seconds_a - seconds_b) <= SECONDS_TOLERANCE:
        return "same"
    return "excerpt"


def _refused(sheets: Mapping[str, Sheet], one: str, other: str) -> bool:
    return (other in getattr(sheets.get(one), "distinct_from", ())
            or one in getattr(sheets.get(other), "distinct_from", ()))  # fmt: skip


def _declared(sheets: Mapping[str, Sheet], one: str, other: str) -> bool:
    """Whether the owner already said what the pair is (same recording or excerpt)."""
    for a, b in ((one, other), (other, one)):
        sheet = sheets.get(a)
        if sheet is not None and (b in sheet.same_as or sheet.excerpt_of == b):
            return True
    return False


def _number(track_id: str) -> int:
    return int(track_id[1:])


def _in_plans(project: Project) -> set[str]:
    """The tracks the chapter plans already use (a plan that cannot be read counts for none)."""
    from fullcast.music.paths import MusicError
    from fullcast.music.plans import load_plan, planned_chapters

    root = paths.music_dir(project) / "plans"
    used: set[str] = set()
    for volume in sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else ():
        for chapter in planned_chapters(project, volume):
            try:
                plan = load_plan(project, volume, chapter)
            except MusicError:  # fullcast music check names its faults
                continue
            if plan is not None:
                used.update(cue.track for cue in plan.cues)
    return used


def load_similar(project: Project) -> list[dict[str, Any]]:
    """The relations proposed so far; none without a file."""
    path = similar_path(project)
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("relations", []))


def apply(
    project: Project,
    results: Mapping[str, Sequence[Any]],
    *,
    same_share: float,
    chroma: Mapping[str, Sequence[Any]] | None = None,
) -> dict[str, int]:
    """Act on the matches of fingerprinted tracks (``MusicMatch`` by track id): link the same
    recordings proven (share of at least ``same_share``, the ``[library]`` setting), propose
    the rest (see the module docstring); then propose the pairs of ``chroma``
    (``MusicChromaMatch`` by track id) not yet linked, proposed, declared nor refused. Also
    removes the ``same_as`` links a sheet refuses, and the proposals refused or declared
    since. Returns the counts: ``linked``, ``unlinked``, ``proposed`` (new), ``pending``."""
    sheets = load_sheets(project)
    used = _in_plans(project) if chroma else set()
    counts = {"linked": 0, "unlinked": 0, "proposed": 0, "pending": 0}
    proposals: list[dict[str, Any]] = []

    def change(library: Library) -> Library:
        tracks: dict[str, Track] = {t.id: t for t in library.tracks}
        proposals.clear()
        counts["linked"] = counts["unlinked"] = 0
        for track_id, track in tracks.items():  # links refused since
            if track.same_as is not None and _refused(sheets, track_id, track.same_as):
                tracks[track_id] = replace(track, same_as=None)
                counts["unlinked"] += 1
        for item, matches in results.items():
            for match in matches:
                other = match.other
                if item not in tracks or other not in tracks or other == item:
                    continue
                if _refused(sheets, item, other):
                    continue
                a, b = tracks[item], tracks[other]
                if a.seconds is None or b.seconds is None:
                    continue
                kind = relation(match.share, match.offset_s, a.seconds, b.seconds)
                if kind is None or _declared(sheets, item, other):
                    continue
                newer, older = sorted((item, other), key=_number, reverse=True)
                if kind == "same" and match.share >= same_share:
                    if older in group(Library(tuple(tracks.values()), library.next), newer):
                        continue  # linked already (a track read again for its chroma)
                    if _link(tracks, library.next, newer, older):
                        counts["linked"] += 1
                        continue
                if kind == "same":
                    proposals.append({"kind": "same_as", "track": newer, "of": older,
                                      "measure": "fingerprint", "share": match.share,
                                      "offset_s": match.offset_s})  # fmt: skip
                    continue
                if a.seconds <= b.seconds:
                    short, long, offset = item, other, match.offset_s
                else:
                    short, long, offset = other, item, -match.offset_s
                proposals.append({"kind": "excerpt_of", "track": short, "of": long,
                                  "measure": "fingerprint", "share": match.share,
                                  "offset_s": offset})  # fmt: skip
        for item, close in (chroma or {}).items():
            for found in close:
                proposal = _chroma_proposal(tracks, sheets, used, item, found)
                if proposal is not None:
                    proposals.append(proposal)
        return Library(tuple(tracks.values()), library.next)

    library = update_library(project, change)
    counts.update(_write_similar(project, library, sheets, proposals))
    return counts


def _chroma_proposal(
    tracks: Mapping[str, Track], sheets: Mapping[str, Sheet], used: set[str], item: str, found: Any
) -> dict[str, Any] | None:
    """A ``same_as`` proposal for a chroma pair of equal lengths, else None. The track kept
    (``of``) is the one a plan uses, else the older (the earlier tool's choice)."""
    other = found.other
    if item not in tracks or other not in tracks or other == item:
        return None
    if _refused(sheets, item, other) or _declared(sheets, item, other):
        return None
    a, b = tracks[item].seconds, tracks[other].seconds
    if a is None or b is None or abs(a - b) > SECONDS_TOLERANCE:
        return None
    older, newer = sorted((item, other), key=_number)
    kept = older if (older in used) >= (newer in used) else newer
    return {"kind": "same_as", "track": newer if kept == older else older, "of": kept,
            "measure": "chroma", "correlation": round(found.correlation, 2)}  # fmt: skip


def _link(tracks: dict[str, Track], next_number: int, newer: str, older: str) -> bool:
    """Link the two tracks compared, from the newer to the older (else the other way when the
    newer already has a link: a track holds one ``same_as``). False when both hold one."""
    if older in group(Library(tuple(tracks.values()), next_number), newer):
        return True
    for one, other in ((newer, older), (older, newer)):
        if tracks[one].same_as is None:
            tracks[one] = replace(tracks[one], same_as=other)
            return True
    return False


def _write_similar(
    project: Project, library: Library, sheets: Mapping[str, Sheet], new: list[dict[str, Any]]
) -> dict[str, int]:
    """Keep the proposals still open, add the new ones; write only when that changes."""
    known = {t.id for t in library.tracks}
    old = load_similar(project)
    kept: dict[tuple[str, str], dict[str, Any]] = {}
    for relation_ in [*old, *new]:
        one, other = relation_["track"], relation_["of"]
        if one not in known or other not in known or _refused(sheets, one, other):
            continue
        if _declared(sheets, one, other) or other in group(library, one, sheets):
            continue
        kept.setdefault(tuple(sorted((one, other))), relation_)  # type: ignore[arg-type]
    before = {tuple(sorted((r["track"], r["of"]))) for r in old}
    relations = sorted(kept.values(), key=lambda r: (r["track"], r["of"]))
    if relations != old:
        data = {"format": SIMILAR_FORMAT, "relations": relations}
        path = similar_path(project)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(data, indent=2) + "\n")
    return {"proposed": len(set(kept) - before), "pending": len(relations)}
