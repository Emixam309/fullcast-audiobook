"""``fullcast generate <vol> [chapters] [--voices A,B] [--rehash]``: make the missing takes.

1. The plan of the chapters (every need of the volume checked first, ``engine.commands``).
2. What is missing: one take per key, not stored whole (``engine.cache``). Nothing missing:
   nothing starts, not even a container.
3. One worker session for the whole volume (``session.WorkerSession``): every line, all its
   seeds, judged in the worker; the best take of each line stored under its key before its
   result comes back. A line's verdicts go to the event log (``quality.report``) and feed
   the safety stop, over every step group.
4. A summary: lines kept under the threshold, refusals by reason, seconds of audio, time,
   speed.

An interrupted run (Ctrl+C, ``fullcast stop``, a crash) loses only the lines in progress:
the next run makes what is still missing. ``fullcast pause`` frees the GPU and waits.
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.model import NARRATOR
from fullcast.casting.cast import Cast
from fullcast.engine import cache
from fullcast.engine.commands import plan_volume, volume_chapters
from fullcast.engine.settings import PlanSettings
from fullcast.engine.take import Take
from fullcast.events import EventLog
from fullcast.languages import get_language
from fullcast.project import Project
from fullcast.quality.report import not_transcribed, record_take
from fullcast.quality.verdict import SafetyStop
from fullcast.quality.voice_centre import reference_files
from fullcast.quality.voice_history import VolumeBounds
from fullcast.spoilers import FullcastError
from fullcast.worker import protocol

SessionFactory = Callable[..., AbstractContextManager[Any]]


class GenerateError(FullcastError):
    pass


@dataclass(frozen=True)
class VolumeFiles:
    voices: dict[str, list[Path]]
    loras: list[str]
    references: list[tuple[Path, str]]
    outside: list[Path]


@dataclass
class Summary:
    """What one run made. Numbers and reason codes only: safe for any volume."""

    planned: int = 0  # distinct takes of the chapters asked
    missing: int = 0  # of those, not made before this run
    made: int = 0
    below_threshold: int = 0
    tags_alone: int = 0
    tries: int = 0
    audio_s: float = 0.0
    wall_s: float = 0.0
    refusals: Counter = field(default_factory=Counter)
    # refused tries never transcribed (refused on their sound or voice): their word codes
    # are not among the refusals
    not_transcribed: int = 0
    errors: Counter = field(default_factory=Counter)
    already_made: int = 0  # found made by the worker (another run made them meanwhile)

    def lines(self) -> list[str]:
        out = [
            f"{self.made} of {self.missing} missing takes made ({self.planned} in the plan); "
            f"{self.below_threshold} of the takes made kept under the threshold"
        ]
        if self.made:
            minutes = self.wall_s / 60
            out.append(
                f"{self.audio_s:.0f} s of audio in {self.wall_s:.0f} s "
                f"({self.audio_s / max(self.wall_s, 1e-9):.2f} s of audio per second, "
                f"{self.made / max(minutes, 1e-9):.1f} takes per minute, "
                f"{self.tries / self.made:.2f} tries per take)"
            )
        if self.already_made:
            out.append(f"{self.already_made} takes were made meanwhile by another run")
        if self.tags_alone:
            out.append(f"{self.tags_alone} speech tags spoken alone (their carrier never cut)")
        if self.refusals:
            shown = ", ".join(f"{code} {n}" for code, n in self.refusals.most_common())
            out.append(f"refused tries: {shown}")
        if self.not_transcribed:
            out.append(
                f"{self.not_transcribed} refused tries were never transcribed (refused on their "
                "sound or voice and unable to be kept: their word codes are not counted)"
            )
        if self.errors:
            shown = ", ".join(f"{code} {n}" for code, n in self.errors.most_common())
            out.append(f"failed takes: {shown}")
        return out


def chapter_names(project: Project, volume: str, asked: Iterable[str]) -> list[str] | None:
    """The annotated chapters matching ``asked`` (``3`` finds ``03``); None: all."""
    asked = list(asked)
    if not asked:
        return None
    known = volume_chapters(project, volume)
    out = []
    for value in asked:
        found = [c for c in known if c == value or (value.isdigit() and int(c) == int(value))]
        if not found:
            if not value.isdigit():
                raise GenerateError("a chapter is given by its number")
            raise GenerateError(
                "{where}: no chapter {chapter} to read (not annotated, or kept = false in "
                "chapters.toml)", where=Path(volume), volume=volume,
                chapter=int(value), project=project,
            )  # fmt: skip
        out += [c for c in found if c not in out]
    return out


def worker_take(take: Take, settings: PlanSettings) -> protocol.Take:
    return protocol.Take(
        id=take.key,
        text=take.text,
        output=(cache.TAKES_DIR / f"{take.key}.wav").as_posix(),
        reference=take.ref,
        reference_text=take.ref_text,
        seeds=tuple(settings.seeds),
        steps=take.steps,
        cfg=take.cfg,
        lora=take.lora,
        fallback_seeds=tuple(settings.fallback_seeds),
        retake=take.retake,
        original=take.original,
        carrier=take.carrier,
        tag_text=take.tag_text,
        is_shout=take.is_shout,
        voice=take.voice,
        voice_peaks=take.voice != NARRATOR,
        ref_sha=take.ref_sha,
        lora_sha=take.lora_sha,
    )


def _volume_files(project: Project, volume: str, takes: list[Take]) -> VolumeFiles:
    """What the session needs from the start for the whole volume (``takes``: every take of
    its plan): each voice's references (the drift check reads them all), every LoRA folder,
    the references the planned takes use with their planned hash (encoded at the first
    request, so that the engine never stops between groups to encode one), and the paths
    outside the project. A reference no planned take uses is not encoded: a later request
    that needs it encodes it then. (Every reference of the cast was sent before: 309 encoded
    in 83 s on a real volume whose takes used a quarter of them.)"""
    cast = Cast.load(project, volume)
    root = Path(project.root)
    voices: dict[str, list[Path]] = {}
    for name in sorted(cast.voices):
        voices[name] = reference_files(cast, name)
    references = {root / t.ref: t.ref_sha for t in takes}
    loras = sorted({t.lora for t in takes if t.lora})
    drift = [f for files in voices.values() for f in files]
    paths = [root / p for p in loras] + list(references) + drift
    resolved = {p.resolve() for p in paths}
    outside = sorted(p for p in resolved if not p.is_relative_to(root.resolve()))
    return VolumeFiles(voices, loras, sorted(references.items()), outside)


def generate(
    project: Project,
    volume: str,
    chapters: Iterable[str] = (),
    voices: Iterable[str] = (),
    *,
    rehash: bool = False,
    session: SessionFactory | None = None,
    clock: Callable[[], float] = time.monotonic,
    summary: Summary | None = None,
) -> Summary:
    """Make the missing takes of ``volume`` (module docstring). ``session(project, volume,
    outside=...)`` opens the worker session (``WorkerSession`` by default). ``summary`` is
    filled as takes come, so that it holds what was made when the run stops on an error."""
    plans = plan_volume(project, volume, chapter_names(project, volume, chapters), rehash=rehash)
    takes = [t for plan in plans for t in plan]
    wanted = set(voices)
    if wanted:
        unknown = wanted - {t.voice for t in takes}
        if unknown:
            raise GenerateError(
                "{where}: {count} voice(s) asked have no take in these chapters",
                {"voices": sorted(unknown)}, where=Path(volume), volume=volume,
                project=project, count=len(unknown),
            )  # fmt: skip
        takes = [t for t in takes if t.voice in wanted]
    every = [t for plan in plans for t in plan]
    return make_takes(
        project, volume, takes, plan_takes=every, session=session, clock=clock, summary=summary
    )


def make_takes(
    project: Project,
    volume: str,
    takes: list[Take],
    *,
    plan_takes: list[Take],
    session: SessionFactory | None = None,
    clock: Callable[[], float] = time.monotonic,
    summary: Summary | None = None,
    command: str = "generate",
) -> Summary:
    """Make the takes of ``takes`` not stored yet, in one worker session (steps 2 to 4 of
    the module docstring). ``plan_takes``: every take of the volume's plan, whose references
    and LoRAs the session is given from the start. Used by ``generate`` and ``produce``, and
    by ``fullcast audition`` (a few lines of the volume, ``command="audition"``): one way to
    make a take.

    ``generate_end`` records, besides the whole time (``seconds``: the container, the wait
    for the GPU and the engine start included), what an estimate of a later run can rest
    on: ``command``; ``start_seconds``, from holding the GPU to the first take made (the
    engine start and the first takes); ``steady_seconds`` and ``steady_audio_seconds``, from
    the first take made to the last, and the audio of the takes after the first
    (``steady_takes``). Both times leave out the session's idle time (a pause, a game, the
    GPU lock taken back after either: ``WorkerSession.idle_seconds``), recorded apart as
    ``idle_seconds``."""
    summary = summary if summary is not None else Summary()
    summary.planned = len({t.key for t in takes})
    todo = cache.missing_takes(project.root, takes)
    summary.missing = len(todo)
    if not todo:
        return summary
    settings = PlanSettings.for_volume(project, volume)
    language = get_language(project.language)
    files = _volume_files(project, volume, plan_takes)
    bounds = VolumeBounds(project, volume).limits(t.voice for t in todo)
    events = EventLog(project)
    safety = SafetyStop()
    events.emit("generate_start", volume=volume, takes=len(todo))
    if session is None:
        from fullcast.session import WorkerSession

        session = WorkerSession
    started = clock()
    pace = _Pace()
    try:
        with session(project, volume, outside=files.outside) as worker:
            hold = getattr(worker, "hold_gpu", None)
            if hold is not None:
                # another run of this volume may have made takes while this one waited
                hold()
                todo = cache.missing_takes(project.root, todo)
                summary.missing = len(todo)
                if not todo:
                    return summary
            pace.idle = lambda: float(getattr(worker, "idle_seconds", 0.0))
            pace.hold(clock())
            sources = {t.key: t for t in todo}
            results = worker.synthesize(
                [worker_take(t, settings) for t in todo], language=language.code,
                voices=files.voices, loras=files.loras, references=files.references,
                bounds=bounds,
            )  # fmt: skip
            for result in results:
                take = sources[result.item]
                words = len(language.tokens(take.original))
                if not result.ok:
                    summary.errors[result.error_code or "failed"] += 1
                    events.emit("take_failed", volume=volume, code=spoilers.Label(
                        result.error_code or "failed"), details=result.error)  # fmt: skip
                    # not a refusal (no verdict), never blamed on a voice: a stop of its own
                    if safety.add_failed(failure_kind(result.error_code, result.error),
                                         result.error):  # fmt: skip
                        raise safety.error(volume, project)
                    continue
                if result.data.already_made:
                    summary.already_made += 1
                    continue
                _count(summary, result.data)
                pace.made(clock(), result.data.duration_s)
                record_take(events, volume, result.data.tries, result.data.verdict)
                if safety.add_line(result.data.verdict, words, take.voice, bool(take.carrier)):
                    raise safety.error(volume, project)
    finally:
        summary.wall_s = round(clock() - started, 1)
        events.emit(
            "generate_end", volume=volume, made=summary.made, errors=sum(summary.errors.values()),
            seconds=summary.wall_s, audio_seconds=round(summary.audio_s, 1),
            command=spoilers.Label(command), **pace.fields(),
        )  # fmt: skip
    return summary


# What a failed take's message says failed, as the worker writes it (scheduler.py)
_FAILURE_KINDS = {"judging failed": "judging_failed", "generation failed": "generation_failed"}


def failure_kind(code: str | None, message: str | None) -> str:
    """A code for what made a take fail: the worker's message prefix when it is a known
    one (the message itself may hold story text), else the item's error code."""
    head = (message or "").split(":", 1)[0].strip()
    return _FAILURE_KINDS.get(head, code or "failed")


@dataclass
class _Pace:
    """When the GPU was held, and when the takes came (``make_takes``), in working time:
    the clock less the session's idle time (``idle``: a pause, a game, the GPU lock taken
    back after either), which is never generation."""

    idle: Callable[[], float] = lambda: 0.0
    held: float | None = None
    first: float | None = None
    last: float | None = None
    idle_held: float = 0.0
    idle_last: float = 0.0
    steady_audio: float = 0.0
    steady_takes: int = 0

    def hold(self, now: float) -> None:
        self.idle_held = self.idle_last = self.idle()
        self.held = now - self.idle_held

    def made(self, now: float, audio: float) -> None:
        self.idle_last = self.idle()
        working = now - self.idle_last
        if self.first is None:
            self.first = working
        else:
            self.steady_audio += audio
            self.steady_takes += 1
        self.last = working

    def fields(self) -> dict[str, float | int]:
        if self.held is None or self.first is None or self.last is None:
            return {}
        return {
            "start_seconds": round(self.first - self.held, 1),
            "steady_seconds": round(self.last - self.first, 1),
            "steady_audio_seconds": round(self.steady_audio, 1),
            "steady_takes": self.steady_takes,
            "idle_seconds": round(self.idle_last - self.idle_held, 1),
        }


def _count(summary: Summary, output: protocol.TakeOutput) -> None:
    summary.made += 1
    summary.tries += output.attempts
    summary.audio_s += output.duration_s
    summary.tags_alone += output.tag_alone
    if output.verdict is not None and not output.verdict.accepted:
        summary.below_threshold += 1
    for verdict in output.tries:
        for reason in verdict.refusals:
            summary.refusals[reason.code] += 1
        summary.not_transcribed += not_transcribed(verdict)


def _run(args: argparse.Namespace) -> int:
    project = Project.load(args.project) if args.project else Project.find()
    voices = [v.strip() for v in (args.voices or "").split(",") if v.strip()]
    summary = Summary()
    try:
        generate(project, args.volume, args.chapters, voices, rehash=args.rehash, summary=summary)
    except KeyboardInterrupt:
        print("interrupted: the takes already made are kept; run the same command to go on")
        raise
    finally:
        if summary.missing:
            for line in summary.lines():
                print(line)
    if not summary.missing:
        print(f"{args.volume}: nothing to make ({summary.planned} takes, all made)")
    if summary.errors:
        print(
            f"error: {sum(summary.errors.values())} takes failed; their messages are in the "
            "event log (fullcast status); fix the cause and run the same command again"
        )
        return 1
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast generate``."""
    parser = subparsers.add_parser("generate", help="make the missing takes of a volume")
    parser.add_argument("volume", help="volume name, e.g. vol03")
    parser.add_argument("chapters", nargs="*", help="chapter numbers (default: all)")
    parser.add_argument("--voices", help="only these voices, comma-separated")
    parser.add_argument("--project", help="project folder (default: found from here)")
    parser.add_argument("--rehash", action="store_true", help="read every reference and LoRA again")
    parser.set_defaults(handler=_run)
