"""``fullcast music check``: the rules of the music of a work, each with a stable code.

``RULES`` is the closed table "code -> level" of the rules written so far. A chapter's plan is
judged in two passes, once it is known to be the plan of a kept, annotated chapter of the volume
(else ``plan_without_chapter``, and nothing more). Static (always): the file is well formed,
its tracks known and of a known length, its segments known,
each cue has a reason, a full fade, a lead-in in its place, an ``at`` (unless it enters by a
crossing), a reachable anchor, and the transitions it cites are kept, of its track, of the right
kind, in an order the track can play, and placed as heard (``registry.status``). Timed: the
chains of the cues that pass (cues joined by crossings) are placed by the rendering's own
placing (``fullcast.music.placing``) on the chapter's voice; two cues of one chain overlap by
the fade of their crossing, which is no ``overlap``. While the chapter is not
assembled, or a track it cites is not decoded, the voice or the track's length is an estimate,
and every timed finding is then a warning marked ``estimated``, whatever its level.

Past the reading boundary a finding carries codes, numbers and ids only: a cue is named by its
place in the plan (``#2``), and the detail is written to ``build/private/`` (its path is
given). A finding names a track's file or the text of its sheet only when that track's titles
may show (``labels.detail_open``); never a track's title.

The library's warnings that concern one track each (``LISTED``: a missing sheet, a decoding
gone from the disk, a stale or degraded analysis) come as one finding per code, with their
number and the path of a file under ``build/music/check/`` that lists the track ids; errors
stay one finding per fault.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.engine.plan import chapter_annotation
from fullcast.music import paths, placing
from fullcast.music.jobs import chain_of, cited, grouped, played_as, tracks_of, transition_of
from fullcast.music.library import Library, Track, load_library
from fullcast.music.paths import MusicError
from fullcast.music.plans import Anchor, At, Cue, load_plan, planned_chapters
from fullcast.music.registry import Registry, Transition, current, load_registry, status
from fullcast.music.settings import Settings, load_settings
from fullcast.project import Project
from fullcast.text.chapters import volume_chapters

_TRACK_RE = re.compile(r"t\d+")
RULES: dict[str, str] = {
    "plan_invalid": "error",
    "track_unknown": "error",
    "segment_unknown": "error",
    "why_empty": "error",
    "fade_incomplete": "error",
    "lead_in_misplaced": "error",
    "cue_without_at": "error",
    "anchor_pass_missing": "error",
    "overlap": "error",
    "past_outro": "error",
    "track_length_unknown": "error",
    "gap_short": "warning",
    "relaunch_soon": "warning",
    "moved": "warning",
    "intro_clamped": "warning",
    "coverage_low": "warning",
    "plan_without_chapter": "warning",
    "file_missing": "error",
    "file_changed": "error",
    "sheet_orphan": "error",
    "sheet_invalid": "error",
    "sheet_arrivals_outside": "error",
    "sheet_track_unknown": "error",
    "sheet_grid_invalid": "error",
    "decoded_missing": "warning",
    "sheet_missing": "warning",
    "analysis_stale": "warning",
    "analysis_degraded": "warning",
    "registry_track_unknown": "error",
    "registry_point_outside": "error",
    "registry_supersedes_unknown": "error",
    "transition_unknown": "error",
    "transition_other_track": "error",
    "transition_not_kept": "error",
    "transition_to_relisten": "error",
    "path_kind": "error",
    "path_impossible": "error",
    "loop_repeats": "error",
    "enter_invalid": "error",
    "stop_invalid": "error",
    "cross_invalid": "error",
    "cross_entry_placed": "error",
    "reopened_refused": "error",
    "transition_to_verify": "warning",
    "transition_superseded": "warning",
    "grid_degraded": "warning",
    "answer_pending": "warning",
}
# library warnings said once per code, their track ids listed under build/music/check/
LISTED = {
    "decoded_missing": "decoding(s) not on the disk; decoded again when first needed",
    "sheet_missing": "track(s) without a sheet (music/sheets/<track>.json)",
    "analysis_stale": "analysis(es) of another decoding; run fullcast music analyze",
    "analysis_degraded": "analysis(es) made without the beats model (degraded): unreliable bars",
}
TIMED = frozenset(
    (
        "overlap",
        "past_outro",
        "gap_short",
        "relaunch_soon",
        "moved",
        "intro_clamped",
        "coverage_low",
    )  # fmt: skip
)


@dataclass(frozen=True)
class Finding:
    level: str  # error or warning
    code: str
    chapter: str | None
    cue: str | None
    text: str
    estimated: bool = False


def _finding(code: str, chapter: str | None, cue: str | None, text: str,
             estimated: bool = False) -> Finding:  # fmt: skip
    """The one way a finding is made: its level is its rule's, a warning when estimated."""
    if code not in RULES:
        raise ValueError(f"no rule {code!r} in RULES")
    estimated = estimated and code in TIMED
    return Finding("warning" if estimated else RULES[code], code, chapter, cue, text, estimated)


def has_errors(findings: Sequence[Finding]) -> bool:
    return any(f.level == "error" for f in findings)


def check_library(project: Project) -> list[Finding]:
    """The catalogue, its files and decodings, and the sheets (a fault of the settings or of
    the catalogue is refused by its reader). A track's file path and the text of its sheet
    count as its title: past the reading boundary they show only for the tracks of
    ``[titles] shown``; for the others a finding carries codes, ids, numbers and project paths,
    and the detail goes to ``build/private/``."""
    from fullcast.music.analysis import is_current, load_analysis
    from fullcast.music.labels import detail_open
    from fullcast.music.sheets import read_sheet, sheet_files

    paths.require_music(project)
    settings = load_settings(project)
    library = load_library(project)
    tracks = {t.id: t for t in library.tracks}
    found: list[Finding] = []
    private: list[dict[str, str]] = []
    listed: dict[str, list[str]] = {code: [] for code in LISTED}

    def add(code: str, track: str, text: str, detail: str = "") -> None:
        if detail and detail_open(project, settings, track):
            text = f"{text}: {detail}"
        elif detail:
            private.append({"code": code, "track": track, "detail": detail})
            text = f"{text} [details: {{private}}]"
        found.append(_finding(code, None, None, text))

    for track in library.tracks:
        first = track.files[0]
        try:
            size = Path(first.path).stat().st_size
        except OSError:
            add("file_missing", track.id, f"{track.id}: files[0] is gone", first.path)
        else:
            if size != first.size:
                add("file_changed", track.id, f"{track.id}: files[0] is {size} bytes, the "
                    f"catalogue says {first.size}; run fullcast music add", first.path)  # fmt: skip
        decoded = paths.decoded_path(project, track.id)
        if track.decoded is not None and not decoded.is_file():
            listed["decoded_missing"].append(track.id)
        try:
            analysis = load_analysis(project, track.id)
        except MusicError:  # a file refused: made again by the next analyze
            analysis = None
            listed["analysis_stale"].append(track.id)
        if analysis is not None and not is_current(analysis, track):
            listed["analysis_stale"].append(track.id)
        elif analysis is not None and analysis.analyzer.mode == "degraded":
            listed["analysis_degraded"].append(track.id)
    sheets = {path.stem: path for path in sheet_files(project)}
    read: dict[str, Any] = {}
    for stem, path in sheets.items():
        where = paths.relative(project, path) if _TRACK_RE.fullmatch(stem) else "a sheet"
        if stem not in tracks:
            add("sheet_orphan", stem, f"{where}: no such track in the catalogue",
                paths.relative(project, path))  # fmt: skip
        sheet, problems = read_sheet(path)
        if sheet is None:
            add("sheet_invalid", stem, f"{where}: {len(problems)} problem(s)",
                "; ".join(problems))  # fmt: skip
            continue
        read[stem] = sheet
        track = tracks.get(stem)
        for key in ("same_theme_as", "distinct_from", "excerpt_of", "same_as"):
            value = getattr(sheet, key)
            for other in (value,) if isinstance(value, str) else value:
                if other and other not in tracks:
                    add("sheet_track_unknown", stem,
                        f"{where}: {key} names {other}, not in the catalogue")  # fmt: skip
        length = _length(track) if track is not None else None
        if length is None:
            continue
        for number, (_, end) in enumerate(sheet.forbidden_arrivals):
            if end > length:
                add("sheet_arrivals_outside", stem, f"{where}: forbidden_arrivals[{number}] "
                    f"ends at {end:g} s, past the track's end ({length:.1f} s)")  # fmt: skip
        spans = sorted(enumerate(sheet.grid), key=lambda pair: pair[1].from_s)
        for (_, before), (number, span) in zip(spans, spans[1:], strict=False):
            if span.from_s < before.to_s:
                add("sheet_grid_invalid", stem, f"{where}: grid[{number}] starts at "
                    f"{span.from_s:g} s, before the end of the span before it "
                    f"({before.to_s:g} s)")  # fmt: skip
        for number, span in enumerate(sheet.grid):
            if span.to_s > length:
                add("sheet_grid_invalid", stem, f"{where}: grid[{number}] ends at "
                    f"{span.to_s:g} s, past the track's end ({length:.1f} s)")  # fmt: skip
    for stem, sheet in read.items():  # the owner's same_as against the other's distinct_from
        for other in sheet.same_as:
            if other in read and stem in read[other].distinct_from:
                where = paths.relative(project, sheets[stem])
                add("sheet_invalid", stem, f"{where}: same_as names {other}, whose sheet has "
                    f"{stem} in distinct_from")  # fmt: skip
    for track in library.tracks:
        if track.id not in sheets:
            listed["sheet_missing"].append(track.id)
    found += _registry_findings(project, library)
    for code, ids in listed.items():
        path = project.root / paths.BUILD_DIR / "check" / f"{code}.txt"
        if not ids:
            path.unlink(missing_ok=True)  # a list of an earlier check, now empty
        else:
            spoilers.atomic_write_text(path, "".join(f"{t}\n" for t in ids))
            found.append(_finding(code, None, None, f"{len(ids)} {LISTED[code]}; the list: "
                                  f"{paths.relative(project, path)}"))  # fmt: skip
    if private:
        where = spoilers.write_private(project, None, {"library": private})
        found = [replace(f, text=f.text.replace("{private}", where)) for f in found]
    return found


def _registry_findings(project: Project, library: Library) -> list[Finding]:
    """The register against the catalogue: each entry's tracks known, its points inside their
    decodings, the entry it supersedes known. Ids and numbers only. A register that cannot be
    read is refused by its reader."""
    from fullcast.music.registry import load_registry

    registry = load_registry(project)
    tracks = {t.id: t for t in library.tracks}
    ids = {e.id for e in registry.entries}
    found = []
    for entry in registry.entries:
        named = [t for t in (entry.track, entry.to_track) if t is not None]
        unknown = [t for t in named if t not in tracks]
        for track_id in unknown:
            text = f"{entry.id}: track {track_id} is not in the catalogue"
            found.append(_finding("registry_track_unknown", None, None, text))
        if not unknown:
            a, b = tracks[entry.track].decoded, tracks[entry.to_track or entry.track].decoded
            for name, point, decoded, low in (("from", entry.from_, a, 1), ("to", entry.to, b, 0)):
                if point is None or decoded is None:
                    continue
                high = decoded.samples if name == "from" else decoded.samples - 1
                if not low <= point <= high:
                    found.append(_finding("registry_point_outside", None, None,
                                          f"{entry.id}: {name} {point} is outside the decoding "
                                          f"({decoded.samples} samples)"))  # fmt: skip
        if entry.supersedes is not None and entry.supersedes not in ids:
            found.append(_finding("registry_supersedes_unknown", None, None,
                                  f"{entry.id}: supersedes {entry.supersedes}, not in the "
                                  "register"))  # fmt: skip
    return found


def _length(track: Track) -> float | None:
    """The track's length in seconds: decoded, else probed; None when not known."""
    if track.decoded is not None:
        return track.decoded.samples / placing.RATE
    return track.seconds


def check_volume(
    project: Project, volume: str, chapters: Sequence[str] | None = None
) -> list[Finding]:
    """Every chapter of ``volume`` that has a plan (or ``chapters``), in order."""
    paths.require_music(project)
    project.volume_settings(volume)  # validates the name
    found: list[Finding] = []
    for chapter in planned_chapters(project, volume) if chapters is None else chapters:
        found.extend(check_chapter(project, volume, chapter))
    return found


def _seconds(samples: int) -> str:
    return f"{samples / placing.RATE:.1f} s"


@dataclass
class _Chapter:
    """One chapter being checked: findings with the cue's place in the plan, and the detail."""

    chapter: str
    found: list[tuple[Finding, int | None]]

    def add(self, code: str, index: int | None, cue: Cue | None, text: str,
            estimated: bool = False) -> None:  # fmt: skip
        self.found.append((_finding(code, self.chapter, cue.id if cue else None, text,
                                    estimated), index))  # fmt: skip


def _voice(project: Project, volume: str, chapter: str,
           spoken: Sequence[Any]) -> tuple[placing.Voice, bool]:  # fmt: skip
    """The chapter's voice as assembled, else estimated from its text (and True)."""
    from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter
    from fullcast.engine.commands import speech_rate

    try:
        timeline = read_chapter(chapter_path(project.root, volume, chapter), project)
    except AssemblyError:
        pairs = [(s.id, len(s.text)) for s in spoken]
        return placing.estimated_voice(pairs, speech_rate(project)), True
    return placing.voice_of(timeline), False


def _errors(state: _Chapter) -> int:
    return sum(finding.level == "error" for finding, _ in state.found)


def _entered_by_crossing(cue: Cue, registry: Registry) -> bool:
    return any(e.id == cue.enter and e.kind == "cross" for e in registry.entries)


def _static(state: _Chapter, cues: Sequence[Cue], settings: Settings, library: Library,
            registry: Registry, segments: set[str], first: str | None) -> list[int]:  # fmt: skip
    """The static rules of each cue; the indexes of the cues that pass them (a warning does
    not stop a cue)."""
    intro_max = settings.placing.intro_max_s
    passing = []
    tracks = {t.id: t for t in library.tracks}
    for index, cue in enumerate(cues):
        before = _errors(state)
        crossed = _entered_by_crossing(cue, registry)
        track = tracks.get(cue.track)
        if track is None:
            state.add("track_unknown", index, cue, f"track {cue.track} is not in the catalogue")
        elif track.decoded is None and track.seconds is None:
            state.add("track_length_unknown", index, cue,
                      f"track {cue.track}: its length is not known (neither decoded nor "
                      "probed); run fullcast music add to probe it")  # fmt: skip
        for name, at in (("at", cue.at), ("cover_to", cue.cover_to)):
            if at is not None and at.segment not in segments:
                text = f"{name}: segment {at.segment} is not in the chapter's annotation"
                state.add("segment_unknown", index, cue, text)
        if not cue.why.strip():
            state.add("why_empty", index, cue, "why is empty")
        if cue.end.how == "fade" and (cue.end.fade_s is None or not (cue.end.reason or "").strip()):
            state.add("fade_incomplete", index, cue, "a fade needs fade_s and its reason")
        if cue.lead_in_s is not None and (
            cue.at != At(first or "", "start") or cue.anchor is not None
            or cue.lead_in_s > intro_max
        ):  # fmt: skip
            state.add("lead_in_misplaced", index, cue,
                      "lead_in_s only on a cue at the start of the first segment, without "
                      f"anchor, at most intro_max_s ({intro_max:g} s)")  # fmt: skip
        if cue.at is None and not crossed:
            state.add("cue_without_at", index, cue, "no at: where the cue starts in the text")
        if crossed and (cue.at is not None or cue.anchor is not None
                        or cue.lead_in_s is not None):  # fmt: skip
            state.add("cross_entry_placed", index, cue,
                      "a cue entering by a crossing follows the one before: no at, anchor nor "
                      "lead_in_s")  # fmt: skip
        _transitions(state, index, cues, registry, library, settings.placing.max_loop_repeats)
        if _errors(state) == before:
            passing.append(index)
    return passing


def _transitions(state: _Chapter, index: int, cues: Sequence[Cue], registry: Registry,
                 library: Library, max_repeats: int) -> None:  # fmt: skip
    """The rules of the transitions cue ``index`` cites: each in the register, of its track,
    kept and placed as heard; its entry, path and end each of the right kind; its path one the
    track can play."""
    cue = cues[index]
    before = cues[index - 1] if index else None
    after = cues[index + 1] if index + 1 < len(cues) else None
    played: dict[str, Transition] = {}
    for ident in dict.fromkeys(cited(cue)):
        entry = _known(state, index, cue, registry, library, ident)
        if entry is not None:
            played[ident] = entry
    end = cue.end
    if end.how in ("stop", "cross") and not end.transition:
        code = "stop_invalid" if end.how == "stop" else "cross_invalid"
        state.add(code, index, cue, f"end how {end.how} names no transition")
    at = 0  # the sample of the track reached
    if cue.enter != "start" and cue.enter in played:
        entry = played[cue.enter]
        crossing = entry.kind == "cross"
        if crossing and entry.to_track != cue.track:
            _other_track(state, index, cue, entry, entry.to_track)
        elif not crossing and entry.track != cue.track:
            _other_track(state, index, cue, entry)
        elif entry.kind not in ("entry", "cross") or crossing and not (
            before is not None and before.end.how == "cross"
            and before.end.transition is not None
            and played_id(registry, before.end.transition) == entry.id
        ):  # fmt: skip
            state.add("enter_invalid", index, cue,
                      f"enter {entry.id}: not a kept entry of {cue.track} nor the crossing the "
                      "cue before ends by")  # fmt: skip
        at = entry.to or 0
    repeats, last = 0, None
    for ident in cue.path:
        entry = played.get(ident)
        if entry is None:
            continue
        if entry.track != cue.track:
            _other_track(state, index, cue, entry)
            continue
        if entry.kind not in ("loop", "jump"):
            state.add("path_kind", index, cue,
                      f"path {entry.id}: a {entry.kind}; a path takes loops and jumps")  # fmt: skip
            continue
        if entry.from_ is not None and entry.from_ <= at:
            state.add("path_impossible", index, cue,
                      f"path {entry.id} leaves from {_seconds(entry.from_)}, not after the "
                      f"position reached ({_seconds(at)})")  # fmt: skip
        repeats = repeats + 1 if entry.id == last and entry.kind == "loop" else 1
        last = entry.id
        if entry.kind == "loop" and repeats == max_repeats + 1:
            state.add("loop_repeats", index, cue,
                      f"path takes {entry.id} more than max_loop_repeats ({max_repeats}) times "
                      "in a row: a longer return, or a later start")  # fmt: skip
        at = entry.to or 0
    entry = played.get(end.transition or "") if end.how in ("stop", "cross") else None
    if entry is None:
        return
    if entry.track != cue.track:
        _other_track(state, index, cue, entry)
    elif end.how == "stop" and entry.kind != "stop":
        state.add("stop_invalid", index, cue, f"end {entry.id}: a {entry.kind}, not a stop")
    elif end.how == "cross" and (
        entry.kind != "cross" or after is None or after.track != entry.to_track
        or after.enter == "start" or played_id(registry, after.enter) != entry.id
    ):  # fmt: skip
        state.add("cross_invalid", index, cue,
                  f"end {entry.id}: not a crossing of {cue.track} the next cue enters by, on "
                  "its to_track")  # fmt: skip
    elif entry.from_ is not None and entry.from_ <= at:
        state.add("path_impossible", index, cue,
                  f"end {entry.id} leaves from {_seconds(entry.from_)}, not after the position "
                  f"reached ({_seconds(at)})")  # fmt: skip


def played_id(registry: Registry, ident: str) -> str | None:
    """The id of the entry ``ident`` is played as; None when it is not in the register."""
    try:
        return current(registry, ident).id
    except MusicError:
        return None


def _other_track(state: _Chapter, index: int, cue: Cue, entry: Transition,
                 track: str | None = None) -> None:  # fmt: skip
    state.add("transition_other_track", index, cue,
              f"{entry.id} leads to {track}, not to {cue.track}" if track is not None
              else f"{entry.id} is a transition of {entry.track}, not of {cue.track}")  # fmt: skip


def _known(state: _Chapter, index: int, cue: Cue, registry: Registry, library: Library,
           ident: str) -> Transition | None:  # fmt: skip
    """The entry cue ``index`` plays for ``ident`` when it may be placed (errors and warnings
    said here); None when it may not be judged further."""
    try:
        cited_entry = registry.get(ident)
    except MusicError:
        state.add("transition_unknown", index, cue, f"{_id(ident)} is not in the register")
        return None
    entry = current(registry, ident)
    if entry.id != cited_entry.id:
        state.add("transition_superseded", index, cue,
                  f"{ident} was heard again and kept at the same points: {entry.id} is played; "
                  f"write {entry.id} in the plan")  # fmt: skip
    if any(e.supersedes == entry.id and e.state == "refused" for e in registry.entries):
        state.add(
            "reopened_refused",
            index,
            cue,
            f"{entry.id} was heard again and refused: choose another transition",
        )
        return None
    if entry.state != "kept":
        state.add("transition_not_kept", index, cue, f"{entry.id} is {entry.state}, not kept")
        return None
    seen = status(entry, library)
    if seen == "to_relisten":
        state.add(
            "transition_to_relisten",
            index,
            cue,
            f"{entry.id} no longer sounds as heard: hear it again (fullcast music ask)",
        )
    elif seen == "to_verify":
        state.add("transition_to_verify", index, cue,
                  f"{entry.id} is to verify against its sound heard (fullcast music check "
                  "--sounds, or the rendering, does it)")  # fmt: skip
    if entry.grid == "degraded":
        state.add(
            "grid_degraded",
            index,
            cue,
            f"{entry.id} was found on a degraded grid: its bars are unreliable",
        )
    return entry


def _id(ident: str) -> str:
    return ident if re.fullmatch(r"x\d{5}", ident) else "a transition id"


def _timed(state: _Chapter, cues: Sequence[Cue], passing: list[int], settings: Settings,
           library: Library, registry: Registry, voice: placing.Voice, voice_estimated: bool,
           project: Project) -> None:  # fmt: skip
    """Place the chains whose cues all passed, and say what the placing says."""
    chains, placed_at, estimated = [], [], voice_estimated
    ids = played_as(registry, cues)
    whole = [group for group in grouped(cues) if all(i in passing for i in group)]
    for group in whole:
        index, cue = group[0], cues[group[0]]
        members = [cues[i] for i in group]
        tracks = tracks_of(project, library, [c.track for c in members])  # lengths known
        played = {ids[i] for c in members for i in cited(c)}
        job = {"tracks": tracks, "chains": [chain_of(members, ids)],
               "transitions": {i: transition_of(registry.get(i)) for i in played}}  # fmt: skip
        try:
            (chain,) = placing.chains(job, voice)
        except KeyError as missing:  # annotated, never spoken (an ignored segment)
            text = f"at: segment {missing.args[0]} is not spoken in the chapter's voice"
            state.add("segment_unknown", index, cue, text)
            continue
        except ValueError:  # judged on the route really played: a loop passes twice
            anchor = cue.anchor or Anchor(0.0, 1)
            text = (f"the track's route does not pass {anchor.pass_} time(s) by "
                    f"{anchor.track_s:g} s of {cue.track}")  # fmt: skip
            state.add("anchor_pass_missing", index, cue, text)
            continue
        unspoken = False
        for number, member in zip(group, members, strict=True):
            cover_to = member.cover_to
            if cover_to is None:  # resolved as at is, though nothing is judged on it yet
                continue
            try:
                placing.instant(voice, cover_to.segment, cover_to.edge)
            except KeyError:
                text = f"cover_to: segment {cover_to.segment} is not spoken in the chapter's voice"
                state.add("segment_unknown", number, member, text)
                unspoken = True
        if unspoken:
            continue
        estimated = estimated or any(t.get("estimated") for t in tracks.values())
        chains.append(chain)
        placed_at.append(index)
    if not chains:
        return
    rules = settings.placing
    placement = placing.place(voice, chains, placing.limits(asdict(rules)))
    texts = {
        "overlap": "starts {} before the end of the previous chain",
        "past_outro": "music {} past outro_max_s after the last sentence: the rendering never "
        "ends it by itself; give the cue its end (a fade, a stop, or a jump to_ending in its "
        "path, docs/music.md)",
        "gap_short": "starts {} after the previous chain" + f" (min_gap_s {rules.min_gap_s:g} s)",
        "relaunch_soon": "the same track starts again {} after it ended"
        + f" (relaunch_pause_s {rules.relaunch_pause_s:g} s)",
        "moved": "start moved {} from the one wanted"
        + f" (anchor_tolerance_s {rules.anchor_tolerance_s:g} s)",
        "intro_clamped": "start wanted {} before the lead-in allows"
        + f" (intro_max_s {rules.intro_max_s:g} s): the anchor is missed",
    }
    for note in placement.notes:
        if note.code == "take_edge":  # a note of the placing, not a finding
            continue
        index = placed_at[note.chain]
        state.add(note.code, index, cues[index], texts[note.code].format(_seconds(note.samples)),
                  estimated)  # fmt: skip
    if len(chains) == len(grouped(cues)):
        share = placing.coverage(voice, placement)
        low, high = rules.coverage_target
        if share < rules.coverage_warn_below:
            state.add("coverage_low", None, None,
                      f"music under {share:.0%} of the voice; the target is {low:.0%} to "
                      f"{high:.0%} (coverage_warn_below {rules.coverage_warn_below:.0%})",
                      estimated)  # fmt: skip


def check_chapter(project: Project, volume: str, chapter: str) -> list[Finding]:
    """The findings of the plan of ``chapter`` of ``volume`` (none without a plan)."""
    paths.require_music(project)
    project.volume_settings(volume)  # validates the name
    settings = load_settings(project)
    state = _Chapter(chapter, [])
    hidden = spoilers.is_hidden(project, volume)
    if not paths.plan_path(project, volume, chapter).is_file():
        return []
    if chapter not in volume_chapters(project, volume):  # never mixed: not checked further
        state.add("plan_without_chapter", None, None,
                  f"chapter {chapter} is not a kept, annotated chapter of {volume}: its plan "
                  "is never mixed")  # fmt: skip
        return _shown(project, volume, state, hidden)
    try:
        plan = load_plan(project, volume, chapter)
    except MusicError as error:
        detail = "; ".join(error.problems)
        state.add("plan_invalid", None, None, f"{error}: {detail}" if detail else str(error))
        return _shown(project, volume, state, hidden, problems=max(1, len(error.problems)))
    if plan is None:
        return []
    library = load_library(project)
    registry = load_registry(project)
    segments = chapter_annotation(project, volume, chapter).segments
    spoken = [s for s in segments if not s.ignore]
    passing = _static(state, plan.cues, settings, library, registry, {s.id for s in segments},
                      spoken[0].id if spoken else None)  # fmt: skip
    _pending(state, plan.cues, registry, project)
    if plan.cues:
        voice, estimated = _voice(project, volume, chapter, spoken)
        _timed(state, plan.cues, passing, settings, library, registry, voice, estimated,
               project)  # fmt: skip
    return _shown(project, volume, state, hidden)


def related(registry: Registry, ids: Sequence[str]) -> set[str]:
    """``ids``, the entries they are played as, and every entry that hears one of them again
    (``supersedes``), step by step."""
    found = set(ids)
    for ident in ids:
        played = played_id(registry, ident)
        if played is not None:
            found.add(played)
    while True:
        more = {e.id for e in registry.entries if e.supersedes in found} - found
        if not more:
            return found
        found |= more


def _pending(state: _Chapter, cues: Sequence[Cue], registry: Registry, project: Project) -> None:
    """An answer of the page submitted and not filed yet that bears on a transition the plan
    cites, or on one that hears it again."""
    from fullcast.music.asking import pending

    concerned = related(registry, [i for cue in cues for i in cited(cue)])
    for request_id, ids in pending(project).items():
        touched = sorted(set(ids) & concerned)
        if touched:
            state.add("answer_pending", None, None,
                      f"{request_id}: an answer on {' '.join(touched)} is not filed yet "
                      "(fullcast music record files it)")  # fmt: skip


def _shown(project: Project, volume: str, state: _Chapter, hidden: bool,
           problems: int = 0) -> list[Finding]:  # fmt: skip
    """The findings as they may show: as found for a volume read; else cues by their place,
    an invalid plan by its count of problems, and the detail in ``build/private/``."""
    found = [finding for finding, _ in state.found]
    if not hidden or not found:
        return found
    detail = [{"level": f.level, "code": f.code, "cue": f.cue, "text": f.text,
               "estimated": f.estimated} for f in found]  # fmt: skip
    where = spoilers.write_private(
        project, volume, {"chapter": f"{volume}/{state.chapter}", "findings": detail}
    )
    shown = []
    for finding, index in state.found:
        text = finding.text
        if finding.code == "plan_invalid":
            text = f"{problems} problem(s)"
        elif finding.code == "segment_unknown":  # the segment named may be any text
            text = f"{text.split(':')[0]}: a segment not in the chapter's annotation or voice"
        cue = None if index is None else f"#{index + 1}"
        shown.append(replace(finding, cue=cue, text=f"{text} [details: {where}]"))
    return shown
