"""Hints on tracks: what can be measured without a new model, a lead to check by ear
(skills/reference/music.md).

``build/music/hints/<track>.json`` holds, for the decoding it names: ``energy``, how strong the
track is (loudness and attacks per second); ``sung``, whether it is probably sung (from the
proposal of ``music analyze --vocals`` of the same decoding, else null); ``instruments``, what
``music analyze --instruments`` heard in it (``instruments.py``, else null); ``twins``, the tracks
whose first minute has a close chroma, hence perhaps the same melody (null while the track has
no chroma); ``variants``, the tracks holding its melody in another key, on other instruments
or at another moment (``music analyze --variants``, null until then). The worker measures
(``music_hints``, ``music_variants``); nothing is ever written under ``music/``:
a sheet holds the owner's words only, and a computed likeness is a candidate, never a finding.

The file holds raw measures. ``twins`` and ``variants`` give the pairs still open, between
recordings: the tracks of one recording (``same_as``, in the library or a sheet) count once, with
their best measure. A pair of one recording is left out there, as is one the owner already spoke
of in either sheet, about any copy on either side. ``ask`` says which pairs are to ask: every
twin, and the variants from ``VARIANT_ASK``; the others are only leads to read.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.instruments import load_prints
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
# Score from which a variant is asked of the owner; under it, a lead to read. Provisional.
VARIANT_ASK = 0.6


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


def _open(project: Project, track: str, key: str, measure: str) -> list[dict[str, Any]]:
    """The pairs of ``track`` under ``key`` still to hear, one per other recording: its entry of
    highest ``measure`` (the smallest id on a tie), highest first."""
    hints = load_hints(project, track)
    if hints is None or not hints.get(key):
        return []
    library, sheets = load_library(project), load_sheets(project)
    known = {t.id for t in library.tracks}
    own = group(library, track, sheets=sheets)
    spoken = set().union(*(_named(sheets, t) for t in own))
    found, seen = [], set(own)
    for entry in sorted(hints[key], key=lambda e: (-e[measure], e["track"])):
        if entry["track"] not in known or entry["track"] in seen:
            continue
        others = group(library, entry["track"], sheets=sheets)
        seen |= others
        if spoken & others or any(own & _named(sheets, t) for t in others):
            continue
        found.append(entry)
    return found


def twins(project: Project, track: str) -> list[dict[str, Any]]:
    """The twins of ``track`` still to hear, as ``{"track", "correlation", "ask"}``, closest
    first."""
    return [{**t, "ask": True} for t in _open(project, track, "twins", "correlation")]


def variants(project: Project, track: str) -> list[dict[str, Any]]:
    """The variants of ``track`` still to hear, as ``{"track", "score", "transposition",
    "at_s", "other_at_s", "ask"}``, highest score first."""
    found = _open(project, track, "variants", "score")
    return [{**v, "ask": v["score"] >= VARIANT_ASK} for v in found]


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


def instruments_hint(project: Project, track: str) -> list | None:
    """``instruments`` from the prints of this decoding; None without them."""
    found = load_prints(project, track)
    return None if found is None else found["instruments"]


def measure(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
) -> None:
    """Write the hints of those of ``tracks`` that are decoded (no decoding is made for them).
    A track is measured when it has no hints, its decoding changed, or its chroma came after
    them; ``sung`` and ``instruments`` are composed again at each run. Ids and numbers only are
    printed."""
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
        else:
            new = {"variants": None, **old, "sung": sung_hint(project, track, pcm),
                   "instruments": instruments_hint(project, track)}  # fmt: skip
            if new != old:
                _write(project, new)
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
            old = _read(project, result.item)
            kept = old.get("variants") if old and old["pcm_sha256"] == pcm else None
            _write(project, {"format": FORMAT, "track": result.item, "pcm_sha256": pcm,
                             "energy": {"lufs": data.lufs, "attacks_per_s": data.attacks_per_s},
                             "sung": sung, "instruments": instruments_hint(project, result.item),
                             "twins": close, "variants": kept})  # fmt: skip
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


def melody_path(project: Project, track: str) -> Path:
    return project.root / paths.BUILD_DIR / "melody" / f"{track}.npy"


def _melody_kept(project: Project, track: str, pcm: str) -> bool:
    path = melody_path(project, track)
    tie = path.with_suffix(".json")
    return (path.is_file() and tie.is_file()
            and json.loads(tie.read_text(encoding="utf-8"))["pcm_sha256"] == pcm)  # fmt: skip


def measure_variants(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
) -> None:
    """Seek the melody of those of ``tracks`` not yet sought for their decoding, among the
    others already sought and each other. It adds to the hints, so ``measure`` comes first.
    Each result is written as it comes: a stop keeps them. Ids and numbers only are printed."""
    from fullcast.worker.protocol import MusicKnown, MusicVariantsItem

    library = load_library(project)
    asked = list(dict.fromkeys(tracks))
    hinted, done = {}, []  # the tracks with hints of their decoding; those already sought
    for track in library.tracks:
        hints = _read(project, track.id)
        if hints is None or not track.decoded or hints["pcm_sha256"] != track.decoded.pcm_sha256:
            continue
        hinted[track.id] = track.decoded.pcm_sha256
        if hints.get("variants") is not None and _melody_kept(project, track.id, hinted[track.id]):
            done.append(track.id)
    todo = [
        t
        for t in asked
        if t in hinted and t not in done and paths.decoded_path(project, t).is_file()
    ]
    measured = 0
    if todo:

        def kept_at(track: str) -> str:
            return paths.relative(project, melody_path(project, track))

        items = [MusicVariantsItem(t, paths.relative(project, paths.decoded_path(project, t)),
                                   hinted[t], kept_at(t)) for t in todo]  # fmt: skip
        known = [MusicKnown(t, kept_at(t)) for t in done + todo]
        others = set(done)
        with open_session(project, NO_VOLUME) as session:
            for result in session.music_variants(items, known):
                if not result.ok:
                    out(f"{result.item}: variants not measured ({result.error_code})")
                    continue
                _write_variants(project, result.item, result.data.matches, others)
                others.add(result.item)
                measured += 1
    out(f"variants: {measured} track(s) measured, "
        f"{len(asked) - measured} up to date or not measured")  # fmt: skip


def _write_variants(project: Project, track: str, matches: Sequence, others: set[str]) -> None:
    """Write what was found of ``track`` among ``others``, on both sides; its own hints last,
    since they say it was sought."""
    own, mirrored = [], {}
    for m in matches:
        if m.other not in others:
            continue
        own.append({"track": m.other, "score": m.score, "transposition": m.transposition,
                    "at_s": m.at_s, "other_at_s": m.other_at_s})  # fmt: skip
        # seen from the other side: as far below, and six semitones are both ways
        mirrored[m.other] = {"track": track, "score": m.score,
                             "transposition": 6 if m.transposition == 6 else -m.transposition,
                             "at_s": m.other_at_s, "other_at_s": m.at_s}  # fmt: skip

    def ranked(found: list) -> list:
        return sorted(found, key=lambda v: (-v["score"], v["track"]))

    for other in sorted(others):
        hints = _read(project, other)
        found = [v for v in hints["variants"] if v["track"] != track]
        found = ranked(found + [mirrored[other]] if other in mirrored else found)
        if found != hints["variants"]:
            _write(project, {**hints, "variants": found})
    _write(project, {**_read(project, track), "variants": ranked(own)})
