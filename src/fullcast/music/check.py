"""``fullcast music check``: the rules of the music of a work, each with a stable code.

``RULES`` is the closed table "code -> level" of the rules written so far. A chapter's plan is
judged in two passes, once it is known to be the plan of a kept, annotated chapter of the volume
(else ``plan_without_chapter``, and nothing more). Static (always): the file is well formed,
its tracks known and of a known length, its segments known,
each cue has a reason, a full fade, a lead-in in its place, an ``at``, a reachable anchor, and
uses nothing not handled yet. Timed: the cues that pass are placed by the rendering's own
placing (``fullcast.music.placing``) on the chapter's voice. While the chapter is not
assembled, or a track it cites is not decoded, the voice or the track's length is an estimate,
and every timed finding is then a warning marked ``estimated``, whatever its level.

Past the reading boundary a finding carries codes, numbers and ids only: a cue is named by its
place in the plan (``#2``), and the detail is written to ``build/private/`` (its path is
given). A finding never names a track's title or file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from fullcast import spoilers
from fullcast.engine.plan import chapter_annotation
from fullcast.music import paths, placing
from fullcast.music.jobs import chain_of, tracks_of
from fullcast.music.library import Library, load_library
from fullcast.music.paths import MusicError
from fullcast.music.plans import Anchor, At, Cue, load_plan, planned_chapters
from fullcast.music.settings import Settings, load_settings
from fullcast.project import Project
from fullcast.text.chapters import volume_chapters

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
    "not_supported_yet": "error",
    "track_length_unknown": "error",
    "gap_short": "warning",
    "relaunch_soon": "warning",
    "moved": "warning",
    "intro_clamped": "warning",
    "coverage_low": "warning",
    "plan_without_chapter": "warning",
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
    """The catalogue and the settings, read (a fault in either is refused by its reader)."""
    paths.require_music(project)
    load_settings(project)
    load_library(project)
    return []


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


def _static(state: _Chapter, cues: Sequence[Cue], settings: Settings, library: Library,
            segments: set[str], first: str | None) -> list[int]:  # fmt: skip
    """The static rules of each cue; the indexes of the cues that pass them."""
    intro_max = settings.placing.intro_max_s
    passing = []
    tracks = {t.id: t for t in library.tracks}
    for index, cue in enumerate(cues):
        before = len(state.found)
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
        if cue.at is None:
            state.add("cue_without_at", index, cue, "no at: where the cue starts in the text")
        unsupported = []
        if cue.enter != "start":
            unsupported.append("enter other than start")
        if cue.path:
            unsupported.append("path")
        if cue.end.how in ("stop", "cross"):
            unsupported.append(f"end how {cue.end.how}")
        for what in unsupported:
            state.add("not_supported_yet", index, cue, f"{what}: not supported yet")
        if len(state.found) == before:
            passing.append(index)
    return passing


def _timed(state: _Chapter, cues: Sequence[Cue], passing: list[int], settings: Settings,
           library: Library, voice: placing.Voice, voice_estimated: bool,
           project: Project) -> None:  # fmt: skip
    """Place the cues that passed, and say what the placing says."""
    chains, placed_at, estimated = [], [], voice_estimated
    for index in passing:
        cue = cues[index]
        tracks = tracks_of(project, library, [cue.track])  # its length is known (static)
        job = {"tracks": tracks, "chains": [chain_of(cue)]}
        try:
            (chain,) = placing.chains(job, voice)
        except KeyError as missing:  # annotated, never spoken (an ignored segment)
            text = f"at: segment {missing.args[0]} is not spoken in the chapter's voice"
            state.add("segment_unknown", index, cue, text)
            continue
        except ValueError:  # the passed cues with an anchor only can raise it
            anchor = cue.anchor or Anchor(0.0, 1)
            text = (f"the track's route does not pass {anchor.pass_} time(s) by "
                    f"{anchor.track_s:g} s of {cue.track}")  # fmt: skip
            state.add("anchor_pass_missing", index, cue, text)
            continue
        cover_to = cue.cover_to
        if cover_to is not None:  # resolved as at is, though nothing is judged on it yet
            try:
                placing.instant(voice, cover_to.segment, cover_to.edge)
            except KeyError:
                text = f"cover_to: segment {cover_to.segment} is not spoken in the chapter's voice"
                state.add("segment_unknown", index, cue, text)
                continue
        estimated = estimated or bool(tracks[cue.track].get("estimated"))
        chains.append(chain)
        placed_at.append(index)
    if not chains:
        return
    rules = settings.placing
    placement = placing.place(voice, chains, placing.limits(asdict(rules)))
    texts = {
        "overlap": "starts {} before the end of the previous chain",
        "past_outro": "music {} past outro_max_s after the last sentence",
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
    if len(chains) == len(cues):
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
    segments = chapter_annotation(project, volume, chapter).segments
    spoken = [s for s in segments if not s.ignore]
    passing = _static(state, plan.cues, settings, library, {s.id for s in segments},
                      spoken[0].id if spoken else None)  # fmt: skip
    if plan.cues:
        voice, estimated = _voice(project, volume, chapter, spoken)
        _timed(state, plan.cues, passing, settings, library, voice, estimated, project)
    return _shown(project, volume, state, hidden)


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
