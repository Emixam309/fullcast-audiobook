"""Rendering the mixes of a volume, chapter by chapter, in the book's order.

The sources are checked first (``fullcast.music.check``): an error stops everything before
any rendering. The tracks they cite are decoded where needed. Then one worker session renders
each chapter whose mix is not fresh (``mixes.is_fresh``), the worker writing the ``.part``
that ``mixes.write_mix`` renames. ``build/control.json`` is read between two chapters.

No volume lock is taken here: ``produce`` holds it when its ``music`` step calls this, and
``fullcast music render`` takes it around its call. What is printed holds numbers, ids, codes
and project paths only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from fullcast.music import mixes, paths
from fullcast.music.paths import MusicError
from fullcast.music.sessions import SessionFactory

PAUSE_POLL = 1.0  # seconds between two reads of build/control.json while paused


@dataclass(frozen=True)
class RenderReport:
    rendered: tuple[str, ...]
    kept: tuple[str, ...]


def _resume(volume: str) -> str:
    return f"fullcast music check --volume {volume}, then fullcast music render {volume}"


def _wait_for_control(project: Any, sleep: Callable[[float], None]) -> None:
    """Honour build/control.json: wait while paused, stop when asked."""
    from fullcast.events import read_control
    from fullcast.session import StopRequested

    while (command := read_control(project)) == "pause":
        sleep(PAUSE_POLL)
    if command == "stop":
        raise StopRequested("stopped as asked in {path}", path=project.control_path)


def _targets(project: Any, volume: str, chapters: Sequence[str] | None) -> list[str]:
    """The chapters to render, in the book's order: those given, else those with a plan."""
    from fullcast.music.plans import planned_chapters
    from fullcast.text.chapters import volume_chapters

    book = volume_chapters(project, volume)
    if chapters is None:
        planned = set(planned_chapters(project, volume))
        return [c for c in book if c in planned]
    unknown = [c for c in chapters if c not in book]
    if unknown:
        raise MusicError(f"{volume}: not a kept, annotated chapter of the volume: "
                         f"{' '.join(unknown)}", project=project, volume=volume)  # fmt: skip
    return [c for c in book if c in set(chapters)]


def render_volume(
    project: Any,
    volume: str,
    chapters: Sequence[str] | None,
    *,
    open_session: SessionFactory,
    out: Callable[[str], None],
    events: Any = None,
    sleep: Callable[[float], None] = time.sleep,
) -> RenderReport:
    """Mix the chapters of ``volume`` that have a source (module docstring)."""
    from fullcast.assembly.chapter import chapter_path, timeline_path
    from fullcast.events import EventLog
    from fullcast.music.check import check_volume, has_errors
    from fullcast.music.decoding import ensure_decoded
    from fullcast.music.jobs import chapter_job
    from fullcast.music.plans import load_plan
    from fullcast.worker.protocol import MusicRenderItem

    paths.require_music(project)
    events = events if events is not None else EventLog(project)
    targets = _targets(project, volume, chapters)
    findings = check_volume(project, volume, targets)
    if has_errors(findings):
        errors: dict[str, int] = {}
        for finding in findings:
            if finding.level == "error":
                where = f"{volume}/{finding.chapter}"
                if finding.cue:
                    where += f" cue {finding.cue}"
                out(f"error {finding.code} {where}: {finding.text}")
                errors[finding.chapter or ""] = errors.get(finding.chapter or "", 0) + 1
        for chapter, count in errors.items():
            events.emit("music_plan_refused", volume=volume, chapter=int(chapter), errors=count)
        raise MusicError(f"{volume}: {{count}} error(s) in the plans; nothing mixed. Correct "
                         f"them, then: {_resume(volume)}; or make the book without music: "
                         f"fullcast produce {volume} --no-music", project=project, volume=volume,
                         count=sum(errors.values()))  # fmt: skip
    sources = mixes.volume_sources(project, volume, targets)
    if not sources:
        out(f"{volume}: no chapter has a plan with cues: nothing to mix")
        return RenderReport((), ())
    for chapter in sources:
        audio = chapter_path(project.root, volume, chapter)
        if not (audio.is_file() and timeline_path(audio).is_file()):
            raise MusicError(f"{{path}}: chapter {chapter} is not assembled; assemble it, "
                             f"then: fullcast music render {volume}", project=project,
                             volume=volume, path=audio)  # fmt: skip
    tracks = [cue.track for c in sources for cue in load_plan(project, volume, c).cues]
    decoded = ensure_decoded(project, open_session, tracks, out=out)
    missing = [t for t in dict.fromkeys(tracks) if t not in decoded]
    if missing:
        raise MusicError(f"{volume}: {{count}} track(s) not decoded: {' '.join(missing)}",
                         project=project, volume=volume, count=len(missing))  # fmt: skip
    kept = [c for c in sources if mixes.is_fresh(project, volume, c)]
    todo = [c for c in sources if c not in kept]
    for chapter in kept:
        out(f"{volume}/{chapter}: mix unchanged")
    rendered: list[str] = []
    if todo:
        with open_session(project, volume) as session:
            for index, chapter in enumerate(todo):
                if index:
                    _wait_for_control(project, sleep)
                part = mixes.part_path(project, volume, chapter)
                part.unlink(missing_ok=True)  # left by an interrupted rendering
                job = chapter_job(project, volume, chapter)
                fingerprint = mixes.chapter_print(project, volume, chapter)
                assert fingerprint is not None
                item = MusicRenderItem(chapter, json.dumps(job), paths.relative(project, part))
                results = list(session.music_render([item]))
                if not results:  # cancelled: the next run renders it
                    break
                result = results[0]
                if not result.ok:
                    raise MusicError(f"{volume}/{chapter}: not mixed ({result.error_code}); "
                                     f"then: fullcast music render {volume}",
                                     project=project, volume=volume)  # fmt: skip
                info = mixes.write_mix(project, volume, chapter, result.data, fingerprint)
                events.emit("music_chapter_done", volume=volume, chapter=int(chapter),
                            cues=len(info.cues), coverage=info.coverage,
                            warnings=len(info.warnings))  # fmt: skip
                line = (f"{volume}/{chapter}: mixed, {len(info.cues)} cue(s), coverage "
                        f"{info.coverage:.0%}")  # fmt: skip
                if info.warnings:
                    line += f", warnings: {' '.join(info.warnings)}"
                mix = paths.relative(project, paths.mix_path(project, volume, chapter))
                out(f"{line} -> {mix}")
                rendered.append(chapter)
    return RenderReport(tuple(rendered), tuple(kept))
