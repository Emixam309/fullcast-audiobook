"""Hearing transitions: ``ask`` makes their listening sounds and the requests of the page,
``record`` files the owner's answers in the register.

``ask`` takes every ``proposed`` entry of the register that no request still open holds (a
transition whose last check failed is first proposed again, ``registry.reopen``), decodes the
tracks it needs, has the worker make each listening sound (``music_splice``, in the form of
``proofs.form_of``) under ``build/music/listen/``, and makes one request of kind ``transition``
per track, its transitions in the order of the track. The request copies each sound under
``review/requests/<id>/media/``; the register then gets, in one write, the sound heard
(``listen``), the request and the item of each entry, and the waiting sounds are removed. A
point skipped and asked again keeps the sound it was first heard by.

``record`` reads the submitted answers only (``answer.json``, never a draft), writes the state
of each answered entry, its remark and defects, and for a kept one its first check, dated from
the decodings and the geometry of the sound heard: if either changed since, the transition is
at once to verify. It then closes the request. A skipped point stays ``proposed``. Run twice,
it changes nothing. Nothing under ``review/requests/`` is ever removed: the sound heard there
is the proof of the decision.

Both print ids and numbers only: a request past the reading boundary, or on no volume while
one is set, is anonymous, and no request holds a title (only track ids).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from fullcast import filememo, spoilers
from fullcast.music import paths, placing, sessions
from fullcast.music.labels import detail_open
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.music.proofs import splice_spec
from fullcast.music.registry import (
    Registry,
    Transition,
    load_registry,
    reopen,
    status,
    update_registry,
)
from fullcast.music.sessions import SessionFactory
from fullcast.music.settings import load_settings
from fullcast.project import Project

DEFECTS = ("rhythm breaks", "a note carries over", "wrong place", "too abrupt")
QUESTION = "Keep this transition?"
RATE = 48000  # samples per second of the canonical decoding

_GRID_WORDS = {
    "full": "full (beats model)",
    "manual": "manual (grid of the sheet)",
    "degraded": "degraded (no beats model or no pulse): bars unreliable",
    "none": "none (no analysis of the decoding in place): bars unknown",
}


@dataclass(frozen=True)
class Recorded:
    kept: int
    refused: int
    skipped: int


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _clock(sample: int) -> str:
    minutes, seconds = divmod(sample / RATE, 60)
    return f"{int(minutes)}:{seconds:06.3f}"


def _start(entry: Transition) -> int:
    return entry.from_ if entry.from_ is not None else (entry.to or 0)


def _tempo(project: Project, track_id: str) -> float | None:
    from fullcast.music.analysis import load_analysis

    try:
        analysis = load_analysis(project, track_id)
    except MusicError:
        return None
    return analysis.bpm if analysis is not None and analysis.bpm > 0 else None


def facts_of(project: Project, entry: Transition) -> list[dict[str, str]]:
    """What the owner sees beside the sound: numbers and fixed words only. The bars, the
    articulations and the grid inform; none of them is a verdict."""
    kind = entry.kind + (" to the ending" if entry.to_ending else "")
    if entry.to_track:
        kind += f", {entry.track} to {entry.to_track}"
    points = " → ".join("" if p is None else _clock(p) for p in (entry.from_, entry.to)).strip()
    fade = "cut" if entry.fade.samples == 0 else (
        f"{entry.fade.samples * 1000 / RATE:g} ms {entry.fade.shape}")  # fmt: skip
    facts = [{"label": "Kind", "value": kind}, {"label": "From → to", "value": points},
             {"label": "Fade", "value": fade}]  # fmt: skip
    reliable = entry.grid in ("full", "manual")
    if entry.kind in ("loop", "jump") and None not in (entry.from_, entry.to):
        seconds = f"{abs(entry.from_ - entry.to) / RATE:.2f} s"
        if entry.bars is None:
            length = f"{seconds}, bars unknown"
        elif reliable:
            parity = "even" if entry.bars % 2 == 0 else "odd"
            length = f"{entry.bars} bars ({parity}), {seconds}"
        else:
            length = f"{entry.bars} bars (grid unreliable), {seconds}"
        facts.append({"label": "Length", "value": length})
    on = ("yes" if entry.on_articulation else "no") if entry.grid != "none" else "not measured"
    facts.append({"label": "On an articulation", "value": on})
    facts.append({"label": "Grid", "value": _GRID_WORDS[entry.grid]})
    if entry.kind == "cross" and entry.to_track:
        a, b = _tempo(project, entry.track), _tempo(project, entry.to_track)
        if a is None or b is None:
            tempo = "unknown (a track not analysed)"
        else:
            tempo = f"{a:g} → {b:g} bpm, {abs(b - a) / a * 100:.1f} % apart"
        facts.append({"label": "Tempo", "value": tempo})
    facts.append({"label": "Origin", "value": entry.origin})
    if entry.supersedes:
        facts.append({"label": "Heard again", "value": f"hears {entry.supersedes} again"})
    return facts


def _held(project: Project) -> set[str]:
    """The transitions of every request of kind ``transition`` not closed yet."""
    from fullcast.review.requests import RequestStore

    store = RequestStore(project)
    held: set[str] = set()
    for request_id in store.ids():
        request = store.load(request_id)
        if request.kind == "transition" and store.state(request) != "closed":
            held.update(i.transition for i in request.items if i.transition)
    return held


def _reopen_failed(project: Project, tracks: set[str] | None,
                   out: Callable[[str], None]) -> None:  # fmt: skip
    """Propose again every kept transition whose last check failed (``to_relisten``), once:
    one heard again already, whatever its state, is not proposed a second time."""
    registry, library = load_registry(project), load_library(project)
    cited = {e.supersedes for e in registry.entries if e.supersedes}
    for entry in registry.entries:
        if tracks is not None and not {entry.track, entry.to_track} & tracks:
            continue
        if entry.id not in cited and status(entry, library) == "to_relisten":
            made = reopen(project, entry.id)
            out(f"{made}: {entry.id} proposed again (its sound changed since it was heard)")


def _wanted(registry: Registry, held: set[str], tracks: set[str] | None) -> list[Transition]:
    return [e for e in registry.entries
            if e.state == "proposed" and e.id not in held
            and (tracks is None or {e.track, e.to_track} & tracks)]  # fmt: skip


def _make_sounds(project: Project, open_session: SessionFactory, entries: list[Transition],
                 out: Callable[[str], None]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """The listening sound of each entry under ``build/music/listen/``: its ``listen`` record
    (``media`` still the waiting sound). The lock of ``music/`` is never held here."""
    from fullcast.music.decoding import ensure_decoded
    from fullcast.worker.protocol import MusicSpliceItem

    needed = [t for e in entries for t in (e.track, e.to_track) if t is not None]
    decoded = ensure_decoded(project, open_session, needed, out=out) if needed else {}
    items, specs = [], {}
    for entry in entries:
        if any(t not in decoded for t in (entry.track, entry.to_track) if t is not None):
            out(f"{entry.id}: not asked (not_decoded)")
            continue
        spec = splice_spec(project, entry, "listen")
        specs[entry.id] = json.loads(spec)
        output = paths.listen_dir(project) / f"{entry.id}.flac"
        items.append(MusicSpliceItem(entry.id, spec, str(output)))
    made: dict[str, dict[str, Any]] = {}
    if not items:
        return made
    settings = load_settings(project)
    by_id = {e.id: e for e in entries}
    with open_session(project, sessions.NO_VOLUME) as session:
        for result in session.music_splice(items):
            entry, spec = by_id[result.item], specs[result.item]
            if not result.ok:
                line = f"{entry.id}: no sound made ({result.error_code})"
                if result.error and all(detail_open(project, settings, t)
                                        for t in spec["tracks"]):  # fmt: skip
                    line += f": {result.error}"
                out(line)
                continue
            made[entry.id] = {
                "media": paths.relative(project, paths.listen_dir(project) / f"{entry.id}.flac"),
                "pcm_sha256": result.data.pcm_sha256, "form": spec["form"],
                "splices": list(result.data.splices), "before_s": spec["before_s"],
                "after_s": spec["after_s"], "geometry": placing.GEOMETRY,
                "pcm": {t: v["pcm_sha256"] for t, v in spec["tracks"].items()},
            }  # fmt: skip
    return made


def _item(project: Project, entry: Transition, heard: dict[str, Any]) -> dict[str, Any]:
    label = entry.track + (f" → {entry.to_track}" if entry.to_track else "")
    return {
        "id": entry.id, "question": QUESTION, "transition": entry.id,
        "splices": [s / RATE for s in heard["splices"]] or [0.0],
        "variants": [{"label": label, "audio": heard["media"]}],
        "facts": facts_of(project, entry), "defects": list(DEFECTS),
    }  # fmt: skip


def ask(project: Project, open_session: SessionFactory, tracks: Sequence[str] | None = None, *,
        volume: str | None = None, out: Callable[[str], None]) -> list[str]:  # fmt: skip
    """Make the listening sounds and the ``transition`` requests (module docstring); the ids of
    the requests made, one per track."""
    from fullcast.review.requests import RequestStore

    paths.require_music(project)
    library = load_library(project)
    wanted_tracks = None
    if tracks:
        wanted_tracks = {library.get(t).id for t in tracks}  # refuses an unknown id first
    _reopen_failed(project, wanted_tracks, out)
    entries = _wanted(load_registry(project), _held(project), wanted_tracks)
    if not entries:
        out("nothing to ask: no proposed transition outside an open request")
        return []
    fresh = [e for e in entries if e.listen is None]
    made = _make_sounds(project, open_session, fresh, out)
    heard = {e.id: e.listen for e in entries if e.listen is not None}
    heard.update(made)
    anonymous = spoilers.is_hidden(project, volume)
    store = RequestStore(project)
    groups: dict[str, list[Transition]] = {}
    for entry in sorted(entries, key=lambda e: (e.track, _start(e), e.id)):
        if entry.id in heard:
            groups.setdefault(entry.track, []).append(entry)
    written: dict[str, dict[str, Any]] = {}
    requests = []
    for track_id, group in groups.items():
        items = [_item(project, e, heard[e.id]) for e in group]
        spec: dict[str, Any] = {"kind": "transition", "title": f"Transitions of {track_id}",
                                "anonymous": anonymous, "items": items}  # fmt: skip
        if volume is not None:
            spec["volume"] = volume
        request_id = store.create(spec)
        requests.append(request_id)
        request = store.load(request_id)
        for item in request.items:
            media = PurePosixPath(*paths.relative(project, store.base).split("/"), request_id,
                                  "media", item.variants[0].file)  # fmt: skip
            written[item.transition] = {"request": request_id, "item": item.id,
                                        "media": str(media)}  # fmt: skip
        out(f"{request_id}: {len(group)} transition(s) of {track_id} to hear")

    def take_in(registry: Registry) -> Registry:
        entries = []
        for entry in registry.entries:
            done = written.get(entry.id)
            if done is not None and entry.state == "proposed":
                listen = entry.listen
                if listen is None:
                    listen = {**made[entry.id], "media": done["media"]}
                entry = replace(entry, request=done["request"], item=done["item"], listen=listen)
            entries.append(entry)
        return Registry(tuple(entries), registry.next)

    if written:
        update_registry(project, take_in)
    for ident in made:  # copied under their requests now
        Path(paths.listen_dir(project) / f"{ident}.flac").unlink(missing_ok=True)
    return requests


# -- the answers ---------------------------------------------------------------------------------


def _decided(entry: Transition, answer: dict[str, Any], request_id: str, item_id: str,
             at: str) -> Transition:  # fmt: skip
    chosen = answer.get("chosen") or []
    state = "kept" if chosen == ["keep"] else "refused"
    defects = tuple(d for labels in (answer.get("defects") or {}).values() for d in labels)
    remark = answer.get("remark") or None
    verified = None
    if state == "kept" and entry.listen is not None:
        verified = {"pcm": entry.listen["pcm"], "geometry": entry.listen["geometry"],
                    "at": _now(), "how": "same", "max_diff": 0, "residual_db": None}  # fmt: skip
    return replace(entry, state=state, decided_at=at, request=request_id, item=item_id,
                   remark=remark, defects=tuple(dict.fromkeys(defects)),
                   verified=verified)  # fmt: skip


def record(project: Project, request_id: str | None = None, *, out: Callable[[str], None],
           events: Any = None) -> Recorded:  # fmt: skip
    """File the submitted answers of the ``transition`` requests (``request_id`` only, else
    every one answered and not closed yet) in the register, then close each request: one write
    of the register per request. Ids and numbers only through ``out``."""
    from fullcast.review.requests import RequestStore

    paths.require_music(project)
    store = RequestStore(project)
    ids = [request_id] if request_id is not None else store.ids()
    kept = refused = skipped = 0
    for rid in ids:
        request = store.load(rid)
        if request.kind != "transition":
            if request_id is not None:
                raise MusicError(f"{rid} is not a transition request")
            continue
        if store.state(request) != "answered":
            if request_id is not None:
                out(f"{rid}: {store.state(request)}, nothing to record")
            continue
        answer = store.answer_ungated(rid) or {}
        at = answer.get("submitted_at") or _now()
        answers = answer.get("items") or {}
        counts = {"kept": 0, "refused": 0, "skipped": 0}

        late: list[str] = []

        def take_in(registry: Registry, rid: str = rid, request: Any = request,
                    answers: dict = answers, at: str = at, counts: dict = counts,
                    late: list = late) -> Registry:  # fmt: skip
            counts.update(kept=0, refused=0, skipped=0)
            late.clear()
            by_id = {i.transition: i.id for i in request.items}
            entries = []
            for entry in registry.entries:
                item_id = by_id.get(entry.id)
                given = answers.get(item_id) if item_id is not None else None
                if given is None:
                    entries.append(entry)
                    continue
                if given.get("skipped"):
                    counts["skipped"] += 1
                    entries.append(entry)
                    continue
                if entry.state != "proposed":
                    late.append(entry.id)
                    entries.append(entry)
                    continue
                entry = _decided(entry, given, rid, item_id, at)
                counts[entry.state] += 1
                entries.append(entry)
            return Registry(tuple(entries), registry.next)

        known = {e.id for e in load_registry(project).entries}
        for item in request.items:
            if item.transition not in known:
                out(f"{rid}: {item.transition} is not in the register; its answer is not "
                    "recorded")  # fmt: skip
        update_registry(project, take_in)
        store.close(rid)
        for ident in late:
            out(f"{rid}: {ident} was already decided; its answer here is not recorded")
        out(f"{rid}: {counts['kept']} kept, {counts['refused']} refused, {counts['skipped']} "
            "skipped (asked again)")  # fmt: skip
        kept, refused, skipped = (kept + counts["kept"], refused + counts["refused"],
                                  skipped + counts["skipped"])  # fmt: skip
    done = Recorded(kept, refused, skipped)
    if kept or refused or skipped:
        from fullcast.events import EventLog

        events = events if events is not None else EventLog(project)
        events.emit("music_answers_recorded", kept=kept, refused=refused, skipped=skipped)
    return done


def pending(project: Project) -> dict[str, tuple[str, ...]]:
    """The ``transition`` requests answered in the page and not filed yet (``answer.json``
    there, the request not closed): for each, the transitions it bears on. ``record`` files
    them; until then a chapter citing one of them is not fresh (``mixes.chapter_print``)."""
    return filememo.once(("pending answers", str(project.root)), lambda: _pending(project))


def _pending(project: Project) -> dict[str, tuple[str, ...]]:
    from fullcast.review.requests import RequestStore

    store = RequestStore(project)
    found: dict[str, tuple[str, ...]] = {}
    for request_id in store.ids():
        request = store.load(request_id)
        if request.kind == "transition" and store.state(request) == "answered":
            found[request_id] = tuple(i.transition for i in request.items if i.transition)
    return found
