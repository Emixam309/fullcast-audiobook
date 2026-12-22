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

Two passes. The strict pass (the default) keeps, in each window, the track that stands out:
its passages are uses. The tolerant pass (``tolerant``) keeps every track that holds two
windows at one offset, for a track kept low under the dialogue or covered by another; a passage
of it with too few votes, or on a moment a strict passage of the episode covers, is left out; on the
episode's whole track (``full_mix``) it also hears sung tracks that the removal of the voices
wipes out. Its passages are hints only: ``ask_confirmations`` has the owner hear each one
(the episode's passage and the track's), ``record_confirmations`` files the answers, and only
the strict passages and the confirmed tolerant ones are uses (``usages``).

No pass loses an answer: a pass replaces only its own passages (the tolerant pass, those of
its band); a passage found again (same track, same pass and band, offset within
``SAME_OFFSET_S``, overlapping) keeps its ``confirmed``, ``request`` and ``item``; a passage
answered (``confirmed`` true or false) or asked (``request`` set, its answer perhaps given but
not filed yet) and not found again is kept as it is. Requests and their answers are never
removed.

After each pass, and after the answers are filed, each episode attached to a volume gets its
context for the ``cue-describer`` agent (``write_context``):
``build/private/music/sources/<source>/<episode>.md``, every use with the subtitle lines
around it. It holds the text of the work, hence ``build/private/``; it is never printed.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.music import media_source, paths
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.music.settings import load_settings
from fullcast.music.staging import each_batch, mode_of
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

BANDS = ("rest", "full_mix")  # what an episode is searched on: without its voices, or whole
SAME_OFFSET_S = 1.0  # a passage found again: same track, offset within this, overlapping
NOT_THIS_TRACK = "not this track"
QUESTION = "Is this track playing here?"
CONTEXT_MARGIN_S = 5.0  # lines taken before and after a use: what brings it, what follows


def fingerprint_path(project: Project, track: str) -> Path:
    return project.root / paths.BUILD_DIR / "fingerprints" / f"{track}.npy"


def chroma_path(project: Project, track: str) -> Path:
    """The chroma of the track's first minute, beside its fingerprint (``music_fingerprint``)."""
    return project.root / paths.BUILD_DIR / "fingerprints" / f"{track}.chroma.npy"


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


def _band_of(cue: dict) -> str:
    return str(cue.get("band", "rest"))


def _same_passage(a: dict, b: dict) -> bool:
    shift_a = float(a["track_offset"]) - float(a["start"])
    shift_b = float(b["track_offset"]) - float(b["start"])
    overlap = float(a["start"]) < float(b["end"]) and float(b["start"]) < float(a["end"])
    return a["track"] == b["track"] and abs(shift_a - shift_b) < SAME_OFFSET_S and overlap


def merge_cues(old: list[dict], new: list[dict], pass_: str, band: str) -> list[dict]:
    """The cues of an episode after a pass (module docstring): ``new`` replaces the passages
    of ``old`` of the same pass (and band), keeping the answers."""
    mine = [c for c in old if c.get("pass") == pass_ and _band_of(c) == band]
    others = [c for c in old if not (c.get("pass") == pass_ and _band_of(c) == band)]
    matched: set[int] = set()
    merged = []
    for cue in new:
        cue = {**cue, "pass": pass_, "band": band, "confirmed": None}
        for n, before in enumerate(mine):
            if n not in matched and _same_passage(cue, before):
                matched.add(n)
                for key in ("confirmed", "request", "item"):
                    if key in before:
                        cue[key] = before[key]
                break
        merged.append(cue)
    kept = [c for n, c in enumerate(mine) if n not in matched
            and (c.get("confirmed") is not None or c.get("request"))]  # fmt: skip
    return sorted(others + merged + kept, key=lambda c: (float(c["start"]), c["track"]))


def write_cues(project: Project, source: str, episode: str, cues: list[dict]) -> None:
    document = {"format": 1, "source": source, "episode": episode, "cues": cues}
    path = cues_path(project, source, episode)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(document, indent=1) + "\n")


def recognize(
    project: Project,
    open_session: SessionFactory,
    source: str,
    episodes: Sequence[str] | None = None,
    *,
    tolerant: bool = False,
    full_mix: bool = False,
    out: Callable[[str], Any],
) -> dict[str, int]:
    """Search the episodes of ``source`` (all, or the codes in ``episodes``) for the tracks of
    the catalogue, by the strict pass or the ``tolerant`` one (on the episode's whole track
    with ``full_mix``); return the number of passages found by episode searched."""
    from fullcast.worker.protocol import MusicKnown, MusicRecognizeItem

    paths.require_music(project)
    if full_mix and not tolerant:
        raise MusicError("--full-mix is for the tolerant pass: add --tolerant")
    band = "full_mix" if full_mix else "rest"
    pass_ = "tolerant" if tolerant else "strict"
    found = media_source.episodes(project, source)
    if episodes:
        chosen = set(media_source.episode_codes(project, source, episodes))
        found = [e for e in found if e.code in chosen]
    prints = _fingerprint_missing(project, open_session, out)
    if not prints:
        raise MusicError("no track to look for: add tracks first (fullcast music add)")
    items, skipped = [], []
    for episode in found:
        track = band_track(project, episode, band)
        if track is None:
            skipped.append(episode.code)
            continue
        output = _fresh_path(project, source, episode.code)
        items.append(MusicRecognizeItem(episode.code, str(track), str(output)))
    if skipped:
        what = "whole track kept" if full_mix else "up-to-date track without voices"
        out(f"skipped, no {what}: {', '.join(skipped)}; "
            f"run `fullcast media prepare {source} {','.join(skipped)}` first")  # fmt: skip
    counts: dict[str, int] = {}
    if not items:
        return counts
    known = [MusicKnown(tid, str(path)) for tid, path in sorted(prints.items())]
    with open_session(project, NO_VOLUME) as session:
        for result in session.music_recognize(items, known, tolerant):
            fresh = _fresh_path(project, source, result.item)
            if not result.ok:
                out(f"{result.item}: failed ({result.error_code})")
                fresh.unlink(missing_ok=True)
                continue
            document = json.loads(fresh.read_text(encoding="utf-8"))
            new = document.get("cues", [])
            fresh.unlink(missing_ok=True)
            old = load_cues(project, source, result.item)
            left_out = ""
            if tolerant:
                unexplained = _off_strict(new, old)
                left_out = (f"; left out: {len(new) - len(unexplained)} on a strict passage, "
                            f"{document.get('left_out_votes', 0)} with too few votes")  # fmt: skip
                new = unexplained
            cues = merge_cues(old, new, pass_, band)
            write_cues(project, source, result.item, cues)
            write_context(project, source, result.item)
            counts[result.item] = len(new)
            minutes = sum(float(c["end"]) - float(c["start"]) for c in new) / 60
            out(f"{result.item}: {len(new)} passage(s), {minutes:.1f} min{left_out}")
    return counts


def _off_strict(new: list[dict], cues: list[dict]) -> list[dict]:
    """The tolerant passages of ``new`` on no moment of a strict passage of ``cues``: the strict
    pass explains that moment. One that only partly overlaps goes whole: the tolerant pass has no
    shortest duration to keep the part outside by."""
    strict = [(float(c["start"]), float(c["end"])) for c in cues if c.get("pass") == "strict"]

    def covered(cue: dict) -> bool:
        return any(float(cue["start"]) < b and a < float(cue["end"]) for a, b in strict)

    return [c for c in new if not covered(c)]


def _fresh_path(project: Project, source: str, episode: str) -> Path:
    """Where the worker writes a pass's cues, before they are merged into the episode's."""
    return cues_path(project, source, episode).with_name(f"{episode}.cues.new.json")


def band_track(project: Project, episode: media_source.Episode, band: str) -> Path | None:
    if band == "full_mix":
        return media_source.full_mix(project, episode)
    return media_source.rest_track(project, episode)


def usages(project: Project, source: str, episode: str) -> list[dict]:
    """The passages of an episode that are uses: the strict ones and the tolerant ones the
    owner confirmed. A tolerant passage not confirmed is a hint, never a use."""
    return [c for c in load_cues(project, source, episode)
            if c.get("pass") == "strict" or c.get("confirmed") is True]  # fmt: skip


# -- the context of each use, for the cue-describer agent ---------------------------------------


def context_path(project: Project, source: str, episode: str) -> Path:
    return project.root / "build" / "private" / "music" / "sources" / source / f"{episode}.md"


def _line(line: media_source.Line, marked: bool) -> str:
    who = ", ".join(line.speakers) or "?"
    role = f" [{line.role}]" if marked else ""
    return f"  - {_clock(line.start)}{role} {who}: {line.text}"


def write_context(project: Project, source: str, episode: str,
                  volume: str | None = None) -> Path | None:  # fmt: skip
    """Write the context of the uses of ``episode`` for work on ``volume`` (default: the
    episode's own volume); return its path, or None when the episode has no volume or is not
    admitted for ``volume`` (then nothing is written)."""
    (found,) = [e for e in media_source.episodes(project, source) if e.code == episode]
    volume = volume or found.volume
    if volume is None or found.volume is None or not media_source.admitted(project, found, volume):
        return None
    lines = media_source.lines(project, found, for_volume=volume)
    marked = len({line.role for line in lines}) > 1
    spoken = [x for x in lines if x.role == "dub_text"] or lines
    text = [f"# Uses of the tracks in {source} {episode}", "",
            f"Episode of {found.volume}; lines within {CONTEXT_MARGIN_S:g} s before and after "
            "each use. A `speakers` line names who speaks; its text may be that of another "
            "version. A `dub_text` line is what is said in the language of the book.",
            ""]  # fmt: skip
    uses = usages(project, source, episode)
    for cue in uses:
        a, b = float(cue["start"]), float(cue["end"])
        during = [x for x in lines if x.end > a and x.start < b]
        around = [x for x in lines if x.end > a - CONTEXT_MARGIN_S
                  and x.start < b + CONTEXT_MARGIN_S and x not in during]  # fmt: skip
        who = Counter(n for x in during for n in x.speakers)
        talk = sum(min(b, x.end) - max(a, x.start) for x in spoken if x.end > a and x.start < b)
        said = " ".join(x.text for x in during)
        how = "strict pass" if cue.get("pass") == "strict" else "tolerant pass, confirmed by ear"
        text += [f"## {cue['track']} at {_clock(a)}-{_clock(b)} ({b - a:.1f} s)", "",
                 f"- start {a:.1f}, end {b:.1f}, track_from {float(cue['track_offset']):.1f}"
                 f" ({how})",
                 "- who speaks: " + (", ".join(f"{n} {k}" for n, k in who.most_common())
                                     or "nobody named"),
                 f"- share of speech: {min(1.0, talk / max(b - a, 1e-6)):.2f}; "
                 f"exclamations {said.count('!')}, questions {said.count('?')}",
                 "- during:", *([_line(x, marked) for x in during] or ["  - no line"]),
                 "- before and after:",
                 *([_line(x, marked) for x in around] or ["  - no line"]), ""]  # fmt: skip
    if not uses:
        text.append("No use in this episode.")
    path = context_path(project, source, episode)
    atomic_write_text(path, "\n".join(text) + "\n")
    return path


# -- confirmations by ear -----------------------------------------------------------------------


def _listen_dir(project: Project, source: str) -> Path:
    return paths.sources_dir(project) / source / "listen"


def _clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def ask_confirmations(
    project: Project, open_session: SessionFactory, source: str, *, out: Callable[[str], Any]
) -> list[str]:
    """One ``listen`` request per episode of ``source`` whose tolerant passages wait for the
    owner, outside any request still open: per passage the episode's passage and the track's,
    to be answered with no choice, the defect ``not this track`` if it is not. Returns the ids
    of the requests made. A request of an episode past the reading boundary is anonymous."""
    from fullcast.music.decoding import ensure_decoded
    from fullcast.review.requests import RequestStore
    from fullcast.worker.protocol import MusicExcerptItem

    paths.require_music(project)
    store = RequestStore(project)
    open_ids = {r for r in store.ids() if store.state(store.load(r)) != "closed"}
    wanted: dict[str, tuple[media_source.Episode, list[int]]] = {}
    for episode in media_source.episodes(project, source):
        cues = load_cues(project, source, episode.code)
        waiting = [n for n, c in enumerate(cues)
                   if c.get("pass") == "tolerant" and c.get("confirmed") is None
                   and c.get("request") not in open_ids]  # fmt: skip
        if waiting:
            wanted[episode.code] = (episode, waiting)
    if not wanted:
        out("nothing to confirm: no tolerant passage waits outside an open request")
        return []
    tracks = {load_cues(project, source, code)[n]["track"]
              for code, (_, ns) in wanted.items() for n in ns}  # fmt: skip
    decoded = ensure_decoded(project, open_session, sorted(tracks), out=out)
    items, sounds = [], {}
    folder = _listen_dir(project, source)
    for code, (episode, ns) in wanted.items():
        cues = load_cues(project, source, code)
        for n in ns:
            cue = cues[n]
            band = band_track(project, episode, _band_of(cue))
            if band is None or cue["track"] not in decoded:
                out(f"{code}: passage at {_clock(float(cue['start']))} not asked (no sound)")
                continue
            d = decoded[cue["track"]]
            length = float(cue["end"]) - float(cue["start"])
            begin = float(cue["track_offset"])
            end = min(begin + length, d.samples / d.rate)
            here, there = folder / f"{code}-{n}-episode.flac", folder / f"{code}-{n}-track.flac"
            items.append(MusicExcerptItem(f"{code}-{n}-e", str(band), str(here),
                                          float(cue["start"]), float(cue["end"])))  # fmt: skip
            items.append(MusicExcerptItem(f"{code}-{n}-t",
                                          str(paths.decoded_path(project, cue["track"])),
                                          str(there), begin, end))  # fmt: skip
            sounds[(code, n)] = (here, there)
    made: set[str] = set()
    if items:
        with open_session(project, NO_VOLUME) as session:
            for result in session.music_excerpt(items):
                if result.ok:
                    made.add(result.item)
                else:
                    out(f"{result.item}: no sound made ({result.error_code})")
    requests = []
    for code, (episode, ns) in wanted.items():
        asked = [n for n in ns if f"{code}-{n}-e" in made and f"{code}-{n}-t" in made]
        if not asked:
            continue
        cues = load_cues(project, source, code)
        request_items = []
        for k, n in enumerate(asked, 1):
            cue = cues[n]
            here, there = sounds[(code, n)]
            request_items.append({
                "id": f"p{k}", "question": QUESTION, "select": "none",
                "facts": [{"label": "episode", "value": f"{code} at {_clock(float(cue['start']))}"},
                          {"label": "track", "value": f"{cue['track']} at "
                                                      f"{_clock(float(cue['track_offset']))}"},
                          {"label": "heard on", "value": _band_of(cue)},
                          {"label": "votes", "value": str(cue.get("votes", ""))}],
                "variants": [{"label": "episode", "audio": here.as_posix()},
                             {"label": "track", "audio": there.as_posix()}],
                "defects": [NOT_THIS_TRACK],
            })  # fmt: skip
        spec: dict[str, Any] = {"kind": "listen", "title": f"Tracks heard in {code}",
                                "anonymous": spoilers.is_hidden(project, episode.volume),
                                "items": request_items}  # fmt: skip
        if episode.volume is not None:
            spec["volume"] = episode.volume
        request_id = store.create(spec)
        requests.append(request_id)
        for k, n in enumerate(asked, 1):
            cues[n] = {**cues[n], "request": request_id, "item": f"p{k}"}
        write_cues(project, source, code, cues)
        out(f"{request_id}: {len(asked)} passage(s) of {code} to hear")
    for here, there in sounds.values():  # copied under their requests now
        here.unlink(missing_ok=True)
        there.unlink(missing_ok=True)
    return requests


def record_confirmations(project: Project, *, out: Callable[[str], Any]) -> dict[str, int]:
    """File the submitted answers of the confirmation requests: a passage answered without
    the defect ``not this track`` is confirmed, with it refused; a skipped one waits. Each
    request filed is closed (never removed). Returns the counts."""
    from fullcast.review.requests import RequestStore

    paths.require_music(project)
    store = RequestStore(project)
    counts = {"confirmed": 0, "refused": 0, "waiting": 0}
    answers: dict[str, dict | None] = {}
    filed: set[str] = set()
    root = paths.sources_dir(project)
    for path in sorted(root.glob("*/*.cues.json")) if root.is_dir() else []:
        source, episode = path.parent.name, path.name[: -len(".cues.json")]
        cues = load_cues(project, source, episode)
        changed = False
        for n, cue in enumerate(cues):
            request_id = cue.get("request")
            if cue.get("pass") != "tolerant" or cue.get("confirmed") is not None or not request_id:
                continue
            if request_id not in answers:
                known = request_id in store.ids()
                answered = known and (store.folder(request_id) / "answer.json").is_file()
                answers[request_id] = store.answer_ungated(request_id) if answered else None
            answer = answers[request_id]
            if answer is None:
                continue
            filed.add(request_id)
            entry = answer.get("items", {}).get(cue.get("item"), {})
            if not entry or entry.get("skipped"):
                counts["waiting"] += 1
                continue
            refused = any(NOT_THIS_TRACK in labels
                          for labels in (entry.get("defects") or {}).values())  # fmt: skip
            cues[n] = {**cue, "confirmed": not refused}
            counts["refused" if refused else "confirmed"] += 1
            changed = True
        if changed:
            write_cues(project, source, episode, cues)
            write_context(project, source, episode)
    for request_id in sorted(filed):
        store.close(request_id)
    if any(counts.values()):
        out(f"confirmations: {counts['confirmed']} confirmed, {counts['refused']} refused, "
            f"{counts['waiting']} still to hear")  # fmt: skip
    return counts


# -- the edits a source makes with a track (docs/music.md, "Edits of a source") ------------------

PLAY_GAP_S = 2.0  # two passages of one track this close, its offset going on, are one playing
PLAY_SHIFT_S = 3.0  # how far the offset may drift within one playing (window resolution)
EDIT_GAP_S = 1.5  # a playing that follows another this close is an edit of the first
JUMP_MIN_S = 3.0  # a jump smaller than this is the windows' imprecision, not an edit
ENTRY_MIN_S = 3.0  # a playing starting this far into its track is an entry
SAME_EDIT_S = 1.0  # two edits of one track whose points are this close are the same edit


def _playings(cues: list[dict], same: Callable[[str], str]) -> list[dict]:
    """The uses joined into continuous playings: one track whose offset goes on with the
    episode's time (``same`` gives the one id of a group of the same recording)."""
    playings: list[dict] = []
    for start, end, track, offset in sorted(
        (float(c["start"]), float(c["end"]), same(str(c["track"])), float(c["track_offset"]))
        for c in cues
    ):
        for p in playings:
            going_on = abs(offset - (p["offset"] + start - p["start"])) <= PLAY_SHIFT_S
            if p["track"] == track and start - p["end"] <= PLAY_GAP_S and going_on:
                p["end"] = max(p["end"], end)
                break
        else:
            playings.append({"track": track, "start": start, "end": end, "offset": offset})
    playings.sort(key=lambda p: p["start"])
    for p in playings:
        p["offset_end"] = p["offset"] + p["end"] - p["start"]
    return playings


def source_edits(project: Project, source: str, episode: str,
                 same: Callable[[str], str] | None = None) -> list[dict]:  # fmt: skip
    """The edits an episode makes with a track, from its uses: ``{"track", "kind", "at_s",
    "until_s", "from", "to"}`` (seconds, at the windows' resolution). ``loop`` or ``jump``: the
    same track goes on elsewhere (back or forward) right after; ``entry``: a track starts
    elsewhere than at its start. Never a cross: two tracks in a row are not an edit of one."""
    same = same or (lambda track: track)
    playings = _playings(usages(project, source, episode), same)
    edits: list[dict] = []
    follows: set[tuple[str, float]] = set()
    for a, b in zip(playings, playings[1:], strict=False):
        if b["start"] - a["end"] > EDIT_GAP_S or a["track"] != b["track"]:
            continue
        follows.add((b["track"], b["start"]))
        if abs(b["offset"] - a["offset_end"]) > JUMP_MIN_S:
            kind = "loop" if b["offset"] < a["offset_end"] else "jump"
            edits.append({"track": a["track"], "kind": kind, "at_s": b["start"],
                          "until_s": a["end"], "from": round(a["offset_end"], 1),
                          "to": round(b["offset"], 1)})  # fmt: skip
    for p in playings:
        if p["offset"] > ENTRY_MIN_S and (p["track"], p["start"]) not in follows:
            edits.append({"track": p["track"], "kind": "entry", "at_s": p["start"],
                          "until_s": p["start"], "from": None,
                          "to": round(p["offset"], 1)})  # fmt: skip
    return edits


def same_edit(one: Any, other: Any) -> bool:
    """Two edits of one kind whose points are within ``SAME_EDIT_S`` (candidates or register
    entries)."""
    from fullcast.music.analysis import RATE

    def close(x: int | None, y: int | None) -> bool:
        return (x is None and y is None) or (
            x is not None and y is not None and abs(x - y) < SAME_EDIT_S * RATE
        )

    return one.kind == other.kind and close(one.from_, other.from_) and close(one.to, other.to)


def confirmed_edits(
    project: Project,
    session: Any,
    source: str,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
    said: set[str] | None = None,
) -> dict[str, list[Any]]:
    """The edits the episodes of ``source`` make with ``tracks`` (or a track of their group),
    measured by ``music_align`` on the episodes' tracks without voices; by track, the
    candidates the worker kept (``candidates.to_registry``), one per edit seen in several
    episodes. A track without a decoding or an analysis is skipped and named; an episode
    without its track without voices is counted, as is a confirmed edit the rules leave out.
    ``said``: the tracks already named as without an analysis, not named again (added to).
    Lines carry codes, ids and numbers only."""
    from fullcast.music.candidates import to_registry, track_spec
    from fullcast.music.library import group
    from fullcast.music.sheets import load_sheets
    from fullcast.worker.protocol import MusicAlignItem

    library = load_library(project)
    sheets = load_sheets(project)
    specs: dict[str, dict] = {}
    said = set() if said is None else said
    for track in dict.fromkeys(tracks):
        try:
            specs[track] = track_spec(project, track)
        except MusicError:
            if track not in said:
                said.add(track)
                out(f"{track}: no analysis of its decoding in place; run fullcast music analyze "
                    f"{track}")  # fmt: skip
    groups = {track: group(library, track, sheets=sheets) for track in specs}
    owner = {other: track for track, ids in groups.items() for other in ids}
    one = lambda track: owner.get(track, track)  # noqa: E731
    items: list[MusicAlignItem] = []
    of_item: dict[str, str] = {}
    unready: list[str] = []
    for episode in media_source.episodes(project, source):
        rest = media_source.rest_track(project, episode)
        if rest is None:
            unready.append(episode.code)
            continue
        for k, edit in enumerate(source_edits(project, source, episode.code, one)):
            if edit["track"] not in specs:
                continue
            key = f"{episode.code}:{k}"
            spec = {**edit, "track": specs[edit["track"]],
                    "episode": paths.relative(project, rest)}  # fmt: skip
            items.append(MusicAlignItem(key, json.dumps(spec)))
            of_item[key] = edit["track"]
    if unready:
        out(f"{source}: {len(unready)} episode(s) without their track without voices "
            f"({', '.join(unready)})")  # fmt: skip
    found: dict[str, list[tuple[float, Any]]] = {track: [] for track in specs}
    failed: Counter[str] = Counter()
    confirmed = ambiguous = left_out = 0
    for result in session.music_align(items) if items else ():
        if not result.ok:
            failed[result.error_code] += 1
            continue
        confirmed += result.data.confirmed
        ambiguous += result.data.ambiguous
        left_out += result.data.confirmed and not result.data.candidates
        track = of_item[result.item]
        for c in result.data.candidates:
            found[track].append((result.data.quality, to_registry(c, track)))
    for code, count in sorted(failed.items()):
        out(f"{code}: {count} edit(s) not measured")
    if items:
        rest_out = f", {left_out} confirmed left out by the rules" if left_out else ""
        out(f"{source}: {len(items)} edit(s) found, {confirmed} confirmed, {ambiguous} "
            f"ambiguous{rest_out}")  # fmt: skip
    kept: dict[str, list[Any]] = {}
    for track, pairs in found.items():
        merged: list[Any] = []
        for _, candidate in sorted(pairs, key=lambda pair: -pair[0]):  # the best measured first
            if not any(same_edit(candidate, m) for m in merged):
                merged.append(candidate)
        kept[track] = merged
    return kept
