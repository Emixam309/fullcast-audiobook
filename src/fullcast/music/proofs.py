"""The sound heard and the proof that a kept transition still sounds as heard.

A transition's listening sound (``form_of``) is made by the worker (``music_splice``) from the
very geometry of the rendering, without any gain. Once the owner has kept the transition, its
sound heard (``listen``: the file under ``review/``, the digest of its samples, the decodings
and the geometry it was made from) is its proof. A kept transition is placed when it is
verified for the decodings in place and the geometry in use; otherwise it is to verify
(``to_verify``), and ``verify`` makes its sound again and compares it with the sound heard:

1. the same samples: ``same``;
2. at most one 16-bit unit apart: ``rounding``;
3. only when a decoding changed: a residual at least 60 dB under the signal over the whole
   sound, every splice at the sample it was heard at: ``tolerance``;
4. otherwise the check fails: ``failed`` is written and the transition is to hear again. Its
   decision is left as it is: it stays ``kept``, and nothing of it is removed.

Without the file heard (a request folder removed by hand), only ``same`` is possible, by the
digest of the sound made again. A check writes ``verified`` or ``failed`` only, in one write of
the register, and never touches the sound heard.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fullcast.music import paths, placing
from fullcast.music.library import Library, load_library
from fullcast.music.paths import MusicError
from fullcast.music.registry import (
    HOWS,
    Registry,
    Transition,
    load_registry,
    status,
    update_registry,
)
from fullcast.music.settings import load_settings
from fullcast.project import Project

# The window of a ``loop3`` sound, as the owner heard repeats: 3 s before the loop's start, the
# loop taken three times, 6 s past its end. The other forms take ``[listen]`` of the settings.
LOOP3_BEFORE_S = 3.0
LOOP3_AFTER_S = 6.0
FAILED_REASON = "the sound made again differs from the sound heard"


def form_of(entry: Transition) -> str:
    """The form of a transition's listening sound: ``loop3`` for a loop found by a repeat,
    ``splice`` for any other loop, a jump or a crossing, ``entry`` and ``stop`` for theirs."""
    if entry.kind in ("entry", "stop"):
        return entry.kind
    if entry.kind == "loop" and entry.origin == "repeats":
        return "loop3"
    return "splice"


def _tracks_of(entry: Transition) -> list[str]:
    return [entry.track] + ([entry.to_track] if entry.to_track else [])


def _decodings(project: Project, library: Library, entry: Transition) -> dict[str, dict]:
    found = {}
    for track_id in _tracks_of(entry):
        decoded = library.get(track_id).decoded
        if decoded is None:
            raise MusicError(f"{entry.id}: track {track_id} is not decoded")
        where = paths.relative(project, paths.decoded_path(project, track_id))
        found[track_id] = {"decoded": where, "pcm_sha256": decoded.pcm_sha256}
    return found


def _window(project: Project, form: str) -> tuple[float, float]:
    if form == "loop3":
        return LOOP3_BEFORE_S, LOOP3_AFTER_S
    listen = load_settings(project).listen
    return listen.before_s, listen.after_s


def splice_spec(project: Project, entry: Transition, mode: str, **more: Any) -> str:
    """The JSON text of the ``music_splice`` work of ``entry``: ``listen`` (its listening sound,
    in ``form_of`` and the window of the settings unless ``more`` gives ``form``, ``before_s``,
    ``after_s``) or ``verify`` (against its sound heard, ``listen``). The decodings in place and
    their digests come from the catalogue; ``more`` is added last. ``MusicError`` for a track
    not decoded, or a check of a transition without its sound heard."""
    if mode not in ("listen", "verify"):
        raise MusicError(f"mode {mode!r}: expected listen or verify")
    library = load_library(project)
    tracks = _decodings(project, library, entry)
    spec: dict[str, Any] = {
        "mode": mode, "tracks": tracks,
        "transition": {"id": entry.id, "kind": entry.kind, "track": entry.track,
                       "to_track": entry.to_track, "from": entry.from_, "to": entry.to,
                       "fade": {"samples": entry.fade.samples, "shape": entry.fade.shape}},
    }  # fmt: skip
    if mode == "listen":
        form = more.get("form", form_of(entry))
        before, after = _window(project, form)
        spec.update(form=form, before_s=before, after_s=after)
    else:
        heard = entry.listen
        if heard is None:
            raise MusicError(f"{entry.id}: no sound heard to check it against")
        spec["proof"] = {key: heard[key] for key in ("media", "pcm_sha256", "form", "splices",
                                                     "before_s", "after_s")}  # fmt: skip
        pcm = heard.get("pcm") or {}
        spec["decode_changed"] = any(pcm.get(t) != tracks[t]["pcm_sha256"] for t in tracks)
    spec.update(more)
    return json.dumps(spec, ensure_ascii=False, sort_keys=True)


def to_verify(project: Project, ids: Sequence[str] | None = None) -> list[str]:
    """The kept transitions (of ``ids``, else of the whole register) whose last check does not
    cover the decodings in place or the geometry in use (``registry.status``), and that have a
    sound heard to be checked against: one kept without it (an imported decision) is played as
    it is, and the check of the plans says so (``transition_to_verify``)."""
    registry, library = load_registry(project), load_library(project)
    entries = registry.entries if ids is None else [registry.get(i) for i in ids]
    return [e.id for e in entries
            if e.listen is not None and status(e, library) == "to_verify"]  # fmt: skip


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def verify(project: Project, session: Any, ids: Sequence[str], *,
           out: Callable[[str], None]) -> dict[str, str]:  # fmt: skip
    """Check each kept transition of ``ids`` against its sound heard, through ``music_splice``
    in the open ``session`` (it reads the project only). The verdict of each: ``same``,
    ``rounding`` or ``tolerance`` (written to ``verified``), ``failed`` (written to ``failed``:
    the transition is to hear again, its decision left as it is), or the code of a check that
    could not run (``not_decoded``, a worker error code: nothing written). One write of the
    register; how many passed by tolerance is said through ``out``."""
    from fullcast.worker.protocol import MusicSpliceItem

    registry, library = load_registry(project), load_library(project)
    verdicts: dict[str, str] = {}
    items = []
    for ident in dict.fromkeys(ids):
        entry = registry.get(ident)
        if entry.state != "kept" or entry.listen is None:
            raise MusicError(f"{ident}: only a kept transition with its sound heard is checked")
        try:
            items.append(MusicSpliceItem(ident, splice_spec(project, entry, "verify")))
        except MusicError:
            verdicts[ident] = "not_decoded"
            out(f"{ident}: not checked (not_decoded): fullcast music analyze decodes its tracks")
    checks: dict[str, dict] = {}
    for result in session.music_splice(items) if items else ():
        ident = result.item
        if not result.ok:
            verdicts[ident] = result.error_code or "failed"
            out(f"{ident}: not checked ({verdicts[ident]})")
            continue
        data = result.data
        how = data.how if data.how in HOWS else "failed"
        verdicts[ident] = how
        entry = registry.get(ident)
        checks[ident] = {
            "pcm": {t: library.get(t).decoded.pcm_sha256 for t in _tracks_of(entry)},
            "geometry": placing.GEOMETRY, "at": _now(),
            "how": how if how != "failed" else None, "max_diff": data.max_diff,
            "residual_db": data.residual_db,
        }  # fmt: skip
        if how == "failed":
            checks[ident]["reason"] = FAILED_REASON
            out(f"{ident}: to hear again: its sound differs from the one heard (largest "
                f"difference {data.max_diff})")  # fmt: skip
    if checks:
        update_registry(project, lambda registry: _with_checks(registry, checks))
    tolerated = sorted(i for i, how in verdicts.items() if how == "tolerance")
    if tolerated:
        out(f"{len(tolerated)} transition(s) passed by tolerance (a decoding changed, the "
            f"residual 60 dB or more under the sound): {' '.join(tolerated)}")  # fmt: skip
    return verdicts


def _with_checks(registry: Registry, checks: dict[str, dict]) -> Registry:
    entries = []
    for entry in registry.entries:
        check = checks.get(entry.id)
        if check is None:
            entries.append(entry)
        elif "reason" in check:
            entries.append(replace(entry, failed=check))
        else:  # a success clears an earlier failure: no tie on the second of ``at``
            entries.append(replace(entry, verified=check, failed=None))
    return Registry(tuple(entries), registry.next)


def record_failed(project: Project, ids: Sequence[str]) -> None:
    """Write ``failed`` for ``ids``: the rendering found their splice no longer as heard
    (``MusicRendered.refused``). One write; their decision and sound heard are left as they
    are, and each is to hear again."""
    library = load_library(project)
    registry = load_registry(project)
    checks = {}
    for ident in dict.fromkeys(ids):
        entry = registry.get(ident)
        pcm = {t: d.pcm_sha256 for t in _tracks_of(entry)
               if (d := library.get(t).decoded) is not None}  # fmt: skip
        checks[ident] = {"pcm": pcm, "geometry": placing.GEOMETRY, "at": _now(), "how": None,
                         "max_diff": None, "residual_db": None,
                         "reason": "the rendering found its splice not as heard"}  # fmt: skip
    if checks:
        update_registry(project, lambda registry: _with_checks(registry, checks))
