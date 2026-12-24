"""Rendering the mixes of a volume, chapter by chapter, in the book's order.

The answers of the page are filed first (``asking.record``), then the sources are checked
(``fullcast.music.check``): an error stops everything before any rendering. The tracks they
cite are decoded where needed. Then one worker session verifies the kept transitions the
sources cite that are to verify (``proofs.verify``: a sound that differs makes the transition
to hear again, a warning of the check), and renders each chapter
whose mix is not fresh (``mixes.is_fresh``), the worker writing the ``.part`` that
``mixes.write_mix`` renames. A splice the worker finds not as heard (``MusicRendered.refused``)
is written ``failed`` in the register and said in a warning, its transitions named by their
ids; it is played as it is and the chapter is mixed: one splice never stops a volume.
``build/control.json`` is read between two chapters.

No volume lock is taken here: ``produce`` holds it when its ``music`` step calls this, and
``fullcast music render`` takes it around its call. What is printed holds numbers, ids, codes
and project paths only.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from fullcast.music import budget, mixes, paths
from fullcast.music.paths import MusicError
from fullcast.music.sessions import SessionFactory
from fullcast.music.sheets import load_sheet
from fullcast.project import Project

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
    """The chapters to render, in the book's order: those given, else those with a plan and
    the opening and the ending."""
    from fullcast.music.jobs import bookend_part
    from fullcast.music.plans import planned_chapters
    from fullcast.text.chapters import volume_chapters

    book = volume_chapters(project, volume)
    early = mixes.early_chapter(project, volume)
    if chapters is None:
        planned = set(planned_chapters(project, volume))
        found = [c for c in book if c in planned or bookend_part(project, volume, c)
                 or c == early]  # fmt: skip
    else:
        unknown = [c for c in chapters if c not in book]
        if unknown:
            raise MusicError(f"{volume}: not a kept, annotated chapter of the volume: "
                             f"{' '.join(unknown)}", project=project, volume=volume)  # fmt: skip
        found = [c for c in book if c in set(chapters)]
    return _early_first(project, volume, found, early)


def _early_first(project: Any, volume: str, found: list[str], early: str | None) -> list[str]:
    """The last chapter of the text before the ending when the ending may go on from it: the
    ending's mix reads where the last chapter left its track. Asked without it, the ending
    brings it along when its mix is not fresh."""
    from fullcast.music.jobs import bookend_part

    ending = [c for c in found if (bookend_part(project, volume, c) or {}).get("kind") == "ending"]
    if early is None or not ending:
        return found
    if early not in found and mixes.is_fresh(project, volume, early):
        return found
    others = [c for c in found if c != early]
    index = others.index(ending[0])
    return [*others[:index], early, *others[index:]]


def _refuse_errors(project: Any, volume: str, targets: list[str], out: Callable[[str], None],
                   events: Any, warn: bool = False,
                   changed: Sequence[str] = ()) -> None:  # fmt: skip
    """Check the plans of ``targets``; an error stops everything, its lines printed; with
    ``warn``, the warnings are printed too; with ``changed``, only those of the transitions
    just found to hear again among these ids."""
    from fullcast.music.check import check_volume, has_errors

    findings = check_volume(project, volume, targets)
    if warn or changed:
        for finding in findings:
            again = (
                finding.code == "transition_to_relisten" and finding.text.split(" ")[0] in changed
            )
            if finding.level == "warning" and (warn or again):
                where = volume if finding.chapter is None else f"{volume}/{finding.chapter}"
                if finding.cue:
                    where += f" cue {finding.cue}"
                out(f"warning {finding.code} {where}: {finding.text}")
    if not has_errors(findings):
        return
    errors: dict[str, int] = {}
    for finding in findings:
        if finding.level == "error":
            where = volume if finding.chapter is None else f"{volume}/{finding.chapter}"
            if finding.cue:
                where += f" cue {finding.cue}"
            out(f"error {finding.code} {where}: {finding.text}")
            errors[finding.chapter or ""] = errors.get(finding.chapter or "", 0) + 1
    for chapter, count in errors.items():
        if chapter:  # an error of the volume (its bookends) is said by the lines above
            events.emit("music_plan_refused", volume=volume, chapter=int(chapter), errors=count)
    raise MusicError(f"{volume}: {{count}} error(s) in the plans; nothing mixed. Correct "
                     f"them, then: {_resume(volume)}; or make the book without music: "
                     f"fullcast produce {volume} --no-music", project=project, volume=volume,
                     count=sum(errors.values()))  # fmt: skip


def _to_verify(project: Any, volume: str, chapters: Sequence[str]) -> list[str]:
    """The kept transitions the plans of ``chapters`` play that are to verify."""
    from fullcast.music.jobs import cited, played_as
    from fullcast.music.proofs import to_verify
    from fullcast.music.registry import load_registry

    registry = load_registry(project)
    played: list[str] = []
    for chapter in chapters:
        cues = _cues(project, volume, chapter)
        ids = played_as(registry, cues)
        played += [ids[i] for cue in cues for i in cited(cue) if i in ids]
    return to_verify(project, list(dict.fromkeys(played))) if played else []


def _cues(project: Any, volume: str, chapter: str) -> tuple:
    """The cues of the chapter's plan; none without a plan (an opening, an ending)."""
    from fullcast.music.plans import load_plan

    plan = load_plan(project, volume, chapter)
    return plan.cues if plan is not None else ()


def _not_as_heard(project: Any, volume: str, chapter: str, ids: Sequence[str],
                  out: Callable[[str], None]) -> None:  # fmt: skip
    """The worker found these splices not as heard: ``failed`` in the register, and said; they
    are played as they are, and ``fullcast music ask`` proposes them again."""
    from fullcast.music.proofs import record_failed

    record_failed(project, ids)
    out(f"warning transition_to_relisten {volume}/{chapter}: {' '.join(ids)} no longer "
        "sound(s) as heard: played as it is; to hear again (fullcast music ask)")  # fmt: skip


def mixes_estimate(project: Any, volume: str, chapters: Sequence[str]) -> int:
    """The room the mixes of ``chapters`` would take: each chapter's voice, plus the lead-in
    and the tail the settings allow. A chapter not assembled counts for nothing."""
    from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter
    from fullcast.music.settings import load_settings

    rules = load_settings(project).placing
    seconds = 0.0
    for chapter in chapters:
        try:
            timeline = read_chapter(chapter_path(project.root, volume, chapter), project)
        except AssemblyError:
            continue
        seconds += timeline.samples / timeline.rate + rules.intro_max_s + rules.outro_max_s
    return budget.estimate_mix_bytes(seconds)


def _check_room(project: Any, volume: str, todo: list[str], out: Callable[[str], None],
                free: Callable[[Project], int]) -> None:  # fmt: skip
    """Say the room the mixes to make need; refuse when the disk has less free."""
    if not todo:
        return
    needed, left = mixes_estimate(project, volume, todo), free(project)
    out(f"{volume}: {len(todo)} chapter(s) to mix, about {budget.size_text(needed)} needed, "
        f"{budget.size_text(left)} free")  # fmt: skip
    if left < needed:
        raise MusicError(f"{volume}: not enough room for the mixes: about {{needed}} bytes "
                         f"needed, {{free}} free; make room (fullcast music clean), then: "
                         f"fullcast music render {volume}", project=project, volume=volume,
                         needed=needed, free=left)  # fmt: skip


def render_volume(
    project: Any,
    volume: str,
    chapters: Sequence[str] | None,
    *,
    open_session: SessionFactory,
    out: Callable[[str], None],
    events: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    free: Callable[[Project], int] = budget.free_bytes,
) -> RenderReport:
    """Mix the chapters of ``volume`` that have a source (module docstring)."""
    from fullcast.assembly.chapter import chapter_path, timeline_path
    from fullcast.events import EventLog
    from fullcast.music.asking import record
    from fullcast.music.decoding import ensure_decoded
    from fullcast.music.jobs import bookend_part, chapter_job
    from fullcast.music.placing import BOOKEND_KINDS
    from fullcast.worker.protocol import MusicRenderItem

    paths.require_music(project)
    events = events if events is not None else EventLog(project)
    record(project, out=out, events=events)  # an answer submitted is filed before the checks
    targets = _targets(project, volume, chapters)
    _refuse_errors(project, volume, targets, out, events)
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
    tracks = [cue.track for c in sources for cue in _cues(project, volume, c)]
    tracks += [str(part["track"]) for c in sources for part in sources[c].parts
               if part["kind"] in (*BOOKEND_KINDS, "ending_start")]  # fmt: skip
    for track in dict.fromkeys(tracks):  # a sheet refused stops here, before anything is made
        load_sheet(project, track)
    decoded = ensure_decoded(project, open_session, tracks, out=out)
    missing = [t for t in dict.fromkeys(tracks) if t not in decoded]
    if missing:
        raise MusicError(f"{volume}: {{count}} track(s) not decoded: {' '.join(missing)}",
                         project=project, volume=volume, count=len(missing))  # fmt: skip
    # decoded and assembled now: the timed rules are judged on the real instants
    _refuse_errors(project, volume, targets, out, events, warn=True)
    rendered: list[str] = []
    with contextlib.ExitStack() as stack:
        opened: list[Any] = []

        def session_() -> Any:
            if not opened:
                opened.append(stack.enter_context(open_session(project, volume)))
            return opened[0]

        checking = _to_verify(project, volume, list(sources))
        if checking:
            from fullcast.music.proofs import verify

            verify(project, session_(), checking, out=out)
            # a sound changed: said, and played as it is
            _refuse_errors(project, volume, targets, out, events, changed=checking)
        kept = [c for c in sources if mixes.is_fresh(project, volume, c)]
        todo = [c for c in sources if c not in kept]
        # the ending goes on from the last chapter: judged once that chapter is mixed again
        later = [c for c in kept if mixes.early_chapter(project, volume) in todo
                 and (bookend_part(project, volume, c) or {}).get("kind") == "ending"]  # fmt: skip
        kept = [c for c in kept if c not in later]
        todo = [c for c in sources if c in todo or c in later]
        _check_room(project, volume, todo, out, free)
        for chapter in kept:
            out(f"{volume}/{chapter}: mix unchanged")
        if todo:
            session = session_()
            for index, chapter in enumerate(todo):
                if chapter in later and mixes.is_fresh(project, volume, chapter):
                    out(f"{volume}/{chapter}: mix unchanged")
                    kept.append(chapter)
                    continue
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
                if result.data.refused:
                    _not_as_heard(project, volume, chapter, result.data.refused, out)
                    # the register changed: the mix is the one of the chapter as it now stands
                    fingerprint = mixes.chapter_print(project, volume, chapter)
                    assert fingerprint is not None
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
