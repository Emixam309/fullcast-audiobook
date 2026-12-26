"""What the planner agent reads for a volume: the chapter dossiers and the digest of the sheets.

``write_brief`` writes under ``build/private/music/<vol>/`` (the text of the book and the
owner's words: never shown past the reading boundary):

- ``<CC>.md``, a chapter's dossier: each segment with its id, voice, text, instant and length
  (as assembled, else estimated from the text and marked so), the pauses of the voice where
  music may start, the segments that do not open their take, the chapter's pins and the plan
  already written;
- ``tracks.md``, the digest of the sheets: one track per id, never by title nor file name;
  its sheet, length, form, kept transitions and those to hear again, where its group is
  already laid, the ``same_theme_as`` pairs and the tracks without a sheet; and, as
  ``[source] follow`` says (``never``: none, ``key_scenes``: those of high confidence,
  ``always``: all), its uses seen in a video source (``usage.uses_for``: never of a later
  volume), and the scenes of the source linked to this volume's text with their proposed
  anchors (``scenes.load_scenes``; ``key_scenes``: from ``scenes.KEY_MIN`` of likeness);
- ``batches.json``, the chapters in batches of about an hour of text, in order.

Where the plans take no transitions (``[plans] transitions = false``), the digest says so and
gives none: neither those kept, nor those to hear again, nor the pairs to cross.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.music import paths, placing
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text, volume_number

FORMAT = 1
BATCH_HOURS = 1.0  # the planner writes the plans of about an hour of text at a time


@dataclass(frozen=True)
class BriefReport:
    folder: Path
    chapters: tuple[str, ...]
    tracks: int
    batches: tuple[tuple[str, ...], ...]


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _seconds(samples: int) -> float:
    return samples / placing.RATE


def _voice(project: Project, volume: str, chapter: str) -> tuple[Any, placing.Voice, bool]:
    """The chapter's segments, its voice as assembled, else estimated (and True)."""
    from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter
    from fullcast.engine.commands import speech_rate
    from fullcast.engine.plan import chapter_annotation

    segments = chapter_annotation(project, volume, chapter).segments
    try:
        timeline = read_chapter(chapter_path(project.root, volume, chapter), project)
    except AssemblyError:
        pairs = [(s.id, len(s.text)) for s in segments if not s.ignore]
        return segments, placing.estimated_voice(pairs, speech_rate(project)), True
    return segments, placing.voice_of(timeline), False


def batches(project: Project, volume: str, chapters: Sequence[str], *,
            hours: float = BATCH_HOURS) -> list[list[str]]:  # fmt: skip
    """``chapters`` in batches of about ``hours`` of voice each, in order: a chapter joins the
    batch when that brings it nearer the length wanted, else it opens the next one."""
    wanted = hours * 3600
    found: list[list[str]] = []
    total = 0.0
    for chapter in chapters:
        length = _seconds(_voice(project, volume, chapter)[1].samples)
        if found and abs(total + length - wanted) <= abs(total - wanted):
            found[-1].append(chapter)
            total += length
        else:
            found.append([chapter])
            total = length
    return found


# -- a chapter's dossier ------------------------------------------------------------------------


def _dossier(project: Project, volume: str, chapter: str, pins: Sequence[Any]) -> str:
    segments, voice, estimated = _voice(project, volume, chapter)
    take_of = {}
    for index, take in enumerate(voice.takes):
        for segment in take.segments:
            take_of[segment] = index
    how = ("estimated: the chapter is not assembled, instants guessed from the length of its "
           "text" if estimated else "as assembled")  # fmt: skip
    lines = [f"# {volume} {chapter}", "",
             f"Voice: {_clock(_seconds(voice.samples))} ({how}).",
             f"A pause is a silence of the voice of at least "
             f"{_seconds(placing.MIN_PAUSE):g} s between two takes: music may start there.",
             ""]  # fmt: skip
    mine = [p for p in pins if p.volume == volume and p.chapter == chapter]
    lines.append("## Pinned choices (the owner's: the plan lays this track on this segment)")
    lines.append("")
    lines += [f"- {p.id}: segment {p.segment}, track {p.track}"
              f"{f' ({p.note})' if p.note else ''}" for p in mine] or ["- none"]  # fmt: skip
    lines += ["", "## Segments", "",
              "id | start | length | voice | text  (start and length are those of the take)",
              ""]  # fmt: skip
    previous = None
    for segment in segments:
        if segment.ignore:
            lines.append(f"{segment.id} | not said | | | {segment.text.strip()}")
            continue
        index = take_of.get(segment.id)
        if index is None:
            lines.append(f"{segment.id} | not in the voice | | {segment.voice or '?'} | "
                         f"{segment.text.strip()}")  # fmt: skip
            continue
        take = voice.takes[index]
        if previous is not None and index != previous:
            gap = take.start - voice.takes[previous].end
            if gap >= placing.MIN_PAUSE:
                lines.append(f"  -- pause {_seconds(gap):.2f} s --")
        mark = "" if take.segments[0] == segment.id else " (does not open its take)"
        lines.append(f"{segment.id} | {_clock(_seconds(take.start))}{mark} | "
                     f"{_seconds(take.end - take.start):.1f} s | {segment.voice or '?'} | "
                     f"{segment.text.strip()}")  # fmt: skip
        previous = index
    plan = paths.plan_path(project, volume, chapter)
    lines += ["", "## Plan already written", ""]
    if plan.is_file():
        lines += ["```json", plan.read_text(encoding="utf-8").strip(), "```"]
    else:
        lines.append("none")
    return "\n".join(lines) + "\n"


# -- the digest of the sheets -------------------------------------------------------------------


def _laid(project: Project, volume: str) -> dict[str, list[str]]:
    """Track id -> ``vol03/07`` of every plan of ``volume`` and of the volumes before it."""
    from fullcast.music.plans import load_plan, planned_chapters

    number = volume_number(volume) or 0
    root = paths.plan_path(project, volume, "00").parent.parent
    names = [p.name for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    earlier = [n for n in names if (volume_number(n) if volume_number(n) is not None
                                    else number + 1) <= number]  # fmt: skip
    found: dict[str, list[str]] = {}
    for name in sorted(earlier, key=lambda n: volume_number(n) or 0):
        for chapter in planned_chapters(project, name):
            try:
                plan = load_plan(project, name, chapter)
            except MusicError:  # fullcast music check names its faults
                continue
            for cue in plan.cues if plan else ():
                found.setdefault(cue.track, []).append(f"{name}/{chapter}")
    return found


def _form(analysis: Any) -> list[str]:
    if analysis is None:
        return ["- form: not analysed"]
    s = analysis.sections
    lines = [f"- form: mode {analysis.analyzer.mode}, bpm {analysis.bpm:g}, uniform: "
             f"{'yes' if analysis.uniform else 'no'}, key moment: "
             + (f"{_seconds(analysis.key_moment['at']):.1f} s ({analysis.key_moment['reason']})"
                if analysis.key_moment else "none")]  # fmt: skip
    lines.append("  - sections: " + "; ".join(
        f"{_seconds(x['start']):.1f}-{_seconds(x['end']):.1f} s {x['kind']} {x['level_db']:.0f} dB"
        for x in s) if s else "  - sections: none")  # fmt: skip
    if analysis.segments:
        lines.append("  - segments: " + "; ".join(
            f"{_seconds(x['start']):.1f}-{_seconds(x['end']):.1f} s {x['label']}"
            for x in analysis.segments))  # fmt: skip
    return lines


def _transition(entry: Any) -> str:
    points = " -> ".join(f"{_seconds(p):.3f} s" for p in (entry.from_, entry.to) if p is not None)
    other = f" to {entry.to_track}" if entry.to_track else ""
    bars = f", {entry.bars} bars" if entry.bars is not None else ""
    return f"{entry.id} {entry.kind}{other} {points}{bars}, grid {entry.grid}"


def _uses(project: Project, volume: str) -> dict[str, list[Any]]:
    """The uses of a video source the digest shows, by track, as ``[source] follow`` says."""
    from fullcast.music.settings import load_settings
    from fullcast.music.usage import uses_for

    follow = load_settings(project).source.follow
    if follow == "never":
        return {}
    found = uses_for(project, volume)
    if follow == "key_scenes":
        found = {t: [u for u in us if u.confidence == "high"] for t, us in found.items()}
    return {t: us for t, us in found.items() if us}


def _use_line(use: Any) -> str:
    return (f"  - {use.volume} {use.source} {use.media_item} {_clock(use.start)}-{_clock(use.end)}"
            f" (track from {use.track_from:.1f} s): {use.scene_kind}; mood {use.mood}; "
            f"intensity {use.intensity}; fight {'yes' if use.fight else 'no'}; "
            f"who {', '.join(use.who) or 'nobody named'}; {use.summary} "
            f"(confidence {use.confidence})")  # fmt: skip


def _scenes(project: Project, volume: str) -> dict[str, list[dict]]:
    """The scenes of the source linked to this volume's text, by track, as ``[source] follow``
    says (``key_scenes``: from ``scenes.KEY_MIN`` of likeness); never another volume's."""
    from fullcast.music.scenes import KEY_MIN, load_scenes
    from fullcast.music.settings import load_settings

    follow = load_settings(project).source.follow
    found: dict[str, list[dict]] = {}
    if follow == "never":
        return found
    for scene in load_scenes(project):
        if scene.get("volume") != volume:
            continue
        if any(key not in scene for key in _SCENE_KEYS):
            continue  # kept for a field of the owner's, without the tool's own keys
        if follow == "key_scenes" and float(scene.get("confidence") or 0) < KEY_MIN:
            continue
        found.setdefault(str(scene.get("track")), []).append(scene)
    return found


_SCENE_KEYS = ("chapter", "from_segment", "to_segment", "source", "media_item", "start", "end",
               "track_from", "confidence")  # fmt: skip


def _scene_line(scene: dict) -> str:
    anchors = "; ".join(f"{float(a['track_s']):.1f} s ~ segment {a['segment']}"
                        for a in scene.get("anchors") or ())  # fmt: skip
    return (f"  - chapter {scene['chapter']}, segments {scene['from_segment']}-"
            f"{scene['to_segment']}: {scene['source']} {scene['media_item']} "
            f"{_clock(float(scene['start']))}-{_clock(float(scene['end']))} (track from "
            f"{float(scene['track_from']):.1f} s, likeness {float(scene['confidence']):.2f}); "
            f"proposed anchors: {anchors or 'none'}")  # fmt: skip


def _digest(project: Project, volume: str) -> tuple[str, int]:
    from fullcast.music.analysis import load_analysis
    from fullcast.music.library import group, load_library
    from fullcast.music.registry import load_registry, status
    from fullcast.music.settings import load_settings
    from fullcast.music.sheets import load_sheets

    transitions = load_settings(project).plans.transitions
    library = load_library(project)
    sheets = load_sheets(project)
    registry = load_registry(project)
    laid = _laid(project, volume)
    uses = _uses(project, volume)
    scenes = _scenes(project, volume)
    lines = [f"# Tracks for {volume}", "",
             "Tracks by id only: choose on the sheet and the energy, never on a name.",
             ""]  # fmt: skip
    if not transitions:
        lines += ["No transitions in the plans of this work ([plans] transitions = false): every "
                  "track plays from its start, in one piece, and ends by itself or by a fade.",
                  ""]  # fmt: skip
    for track in library.tracks:
        sheet = sheets.get(track.id)
        members = group(library, track.id, sheets)
        seconds = track.seconds
        if seconds is None and track.decoded is not None:
            seconds = _seconds(track.decoded.samples)
        length = f"{seconds:.0f} s" if seconds is not None else "unknown"
        lines.append(f"## {track.id} ({length})")
        others = sorted(members - {track.id})
        if others:
            lines.append(f"- same recording as: {', '.join(others)}")
        if sheet is None:
            lines.append("- sheet: none")
        else:
            if sheet.described_by == "ai":
                lines.append("- described by: the AI, from measures and labels (not heard by the "
                             "owner)")  # fmt: skip
            fields = {"description": sheet.description, "mood": ", ".join(sheet.mood),
                      "energy": sheet.energy, "vocals": sheet.vocals,
                      "use for": "; ".join(sheet.use_for),
                      "avoid for": "; ".join(sheet.avoid_for),
                      "theme of": ", ".join(sheet.theme_of), "reserved for": sheet.reserved_for,
                      "forbidden arrivals": ", ".join(f"{a:g}-{b:g} s"
                                                      for a, b in sheet.forbidden_arrivals),
                      "forward only": "yes" if sheet.forward_only else "",
                      "excerpt of": sheet.excerpt_of}  # fmt: skip
            lines += [f"- {key}: {value}" for key, value in fields.items() if value]
        lines += _form(load_analysis(project, track.id))
        if transitions:
            mine = [e for e in registry.entries if track.id in (e.track, e.to_track)]
            kept = [e for e in mine if status(e, library) in ("ok", "to_verify")]
            again = [e for e in mine if status(e, library) == "to_relisten"]
            lines.append("- kept transitions: " + ("; ".join(
                _transition(e) + (" (to verify)" if status(e, library) == "to_verify" else "")
                for e in kept) or "none: played whole from its start"))  # fmt: skip
            if again:
                lines.append("- to hear again (not usable): " + "; ".join(e.id for e in again))
        here = sorted({w for m in members for w in laid.get(m, ()) if w.startswith(f"{volume}/")})
        before = sorted({w for m in members for w in laid.get(m, ())} - set(here))
        if here or before:
            lines.append(f"- already laid: in this volume {', '.join(here) or 'nowhere'}; "
                         f"before it {', '.join(before) or 'nowhere'}")  # fmt: skip
        if uses.get(track.id):
            lines.append("- seen in the source:")
            lines += [_use_line(u) for u in uses[track.id]]
        if scenes.get(track.id):
            lines.append("- scenes of the source in this volume's text (proposed: a lead, "
                         "never an order; an anchor reads track instant ~ segment):")  # fmt: skip
            lines += [_scene_line(s) for s in scenes[track.id]]
        lines.append("")
    if transitions:
        pairs = sorted({tuple(sorted((stem, other))) for stem, sheet in sheets.items()
                        for other in sheet.same_theme_as if other != stem})  # fmt: skip
        lines += ["## Same theme: crosses to propose by hand", ""]
        lines += [f"- {a} and {b}" for a, b in pairs] or ["- none"]
        lines.append("")
    without = [t.id for t in library.tracks if t.id not in sheets]
    lines += ["## Tracks without a sheet", "", ", ".join(without) or "none", ""]
    return "\n".join(lines), len(library.tracks)


def write_brief(project: Project, volume: str,
                chapters: Sequence[str] | None = None) -> BriefReport:  # fmt: skip
    """Write the dossiers of ``chapters`` (default: every chapter of the volume), the digest
    and the batches under ``build/private/music/<vol>/``; what was there before is removed."""
    from fullcast.music.pins import load_pins
    from fullcast.text.chapters import volume_chapters

    paths.require_music(project)
    known = volume_chapters(project, volume)
    chosen = list(chapters) if chapters else known
    unknown = [c for c in chosen if c not in known]
    if unknown:
        raise MusicError("{count} chapter(s) asked are not annotated chapters of the volume",
                         volume=volume, project=project, count=len(unknown))  # fmt: skip
    pins = load_pins(project)
    folder = paths.private_dir(project, volume)
    if folder.is_dir():
        shutil.rmtree(folder)  # made again from the files of the work: nothing of the owner's
    for chapter in chosen:
        atomic_write_text(folder / f"{chapter}.md", _dossier(project, volume, chapter, pins))
    digest, tracks = _digest(project, volume)
    atomic_write_text(folder / "tracks.md", digest)
    found = batches(project, volume, chosen)
    text = json.dumps({"format": FORMAT, "batches": found}, indent=2) + "\n"
    atomic_write_text(folder / "batches.json", text)
    return BriefReport(folder, tuple(chosen), tracks, tuple(tuple(b) for b in found))
