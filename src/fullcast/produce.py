"""``fullcast produce <vol>``: a volume from its checked annotations to its m4b, resumable.
Several volumes named: ``produce_queue`` runs this command once for each, in a child process.

Steps, in order (``STEPS``), each the code of the command that does it alone:

=========  ===========================================================================
check      ``fullcast check`` on the whole volume (annotations, lexicon, voices; a main
           voice not approved after listening is an error there): any error stops.
plan       the takes of every chapter (``fullcast plan``); kept in ``build/produce/``.
generate   the missing takes (``fullcast generate``), in a worker session.
audit      words said wrong (``fullcast audit``); details as ``fullcast audit`` writes them.
retakes    one pass: a retake of each line the audit found that produce never asked
           before, made in the same worker session, then the audit again (reported only).
assemble   each chapter from its takes (``fullcast assemble``), on the host, several at once;
           a chapter whose takes, pauses and files did not change is left alone.
relisten   the extracts to listen to again, per chapter, the same way.
music      the chapter mixes of the volume's music plans (``fullcast music render``); without
           a ``music/`` folder or a plan with cues, one line and nothing done.
m4b        the chapters as one m4b (``assembly.m4b``), encoded in the worker without the
           GPU; an earlier, different book is archived, never overwritten. Stereo, each chapter
           with a plan by its mix, as soon as one has (the ``mix`` mode); else mono, as before
           the music (the ``voice`` mode).
copy       the book copied to ``[project] output_dir``, a different copy there archived.
=========  ===========================================================================

**The GPU.** One worker session serves the generation and the retake pass, and stays open
between them: its engines (synthesis and check models) and the GPU lock are kept through the
audit, which reads stored transcripts in seconds, so that the retakes it asks for start at
once (an engine and the check models started again cost about a minute for three lines).
Other GPU jobs wait those seconds longer. The GPU is released as soon as the audit asks for
no retake, after the retake pass, at a pause, or on any error; the session is closed before
the assembly. The encoding starts its own worker, which never takes the GPU. A pause asked
between steps or chapters waits with the GPU released.

**Resuming.** After a step has run on the whole volume, ``build/produce/<vol>.json``
(``produce_state``) keeps a fingerprint of what that step reads and writes, never of the step
before it: small files by content, takes, chapters and books by size and modification time.
A step whose fingerprint did not change is skipped and says so. A step that runs again and
leaves the same output (a plan with the same takes) makes no later step stale, so a change
that does not change the sound (``read_up_to``, another volume's cast) re-runs only the check
and the plan. The assembly and the extracts keep a fingerprint per chapter: only the
chapters whose takes or files changed are made again. A finished volume run again reads only
file sizes and times and a few small files: no plan, no session, no container.

**The retake pass asks each line once.** The lines it asked are kept in the state file
before anything is made, in a partial run too: run again, interrupted or not, it never asks
them a second time.

**Partial runs** (``--chapters``, ``--voices``) record no step and never make a book: the m4b
needs the whole volume; they leave the volume's audit file alone. They keep the chapters'
fingerprints as a whole run does: a chapter whose takes and files did not change is not
assembled again, nor are its extracts. ``--chapters`` stops after
the extracts, ``--voices`` after the retake pass. ``--until`` stops after the step named.
``--no-music`` leaves the music step out (nothing recorded nor forgotten for it) and makes
the book of the voice alone; it is not a partial run.
``--retake <chapter>/<segment>`` asks a retake before the steps
(``engine.retakes.request_retake``). ``--no-auto-retakes``: the retake pass asks nothing and
only says how many lines the audit found wrong (the page's retake: no automatic retake may
replace the take the owner asked for). ``--dry-run`` makes and writes nothing.

**Stop and pause** (``build/control.json``) are honoured between steps and chapters, and
inside the worker. A stop left by an earlier run is cleared at the start, and said; a stop
while the status says another command is running is not: produce refuses to start. One
``produce`` per volume at a time (``build/produce/<vol>.lock``, ``produce_state.VolumeLock``:
a lock left by a run that was killed is cleared, and said). A failing step stops the chain
with its cause; the command prints the step and the command to resume.

Visible output past ``read_up_to`` (screen, state, status, events) holds numbers, step names,
segment ids and paths only (``fullcast.spoilers``).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fullcast
from fullcast import spoilers
from fullcast.awake import KeepAwake
from fullcast.events import (
    EventLog,
    Status,
    _still_running,
    read_control,
    read_events,
    read_status,
    write_control,
)
from fullcast.produce_state import STATE_DIR, Print, ProduceError, State, VolumeLock
from fullcast.project import Project
from fullcast.spoilers import FullcastError, Label, atomic_write_text

__all__ = ["STEPS", "Options", "Outcome", "ProduceError", "Progress", "produce"]

STEPS = (
    "check",
    "plan",
    "generate",
    "audit",
    "retakes",
    "assemble",
    "relisten",
    "music",
    "m4b",
    "copy",
)
PAUSE_POLL = 2.0
PLAN_FORMAT = 2
# the status of a command at work: a stop then is meant for it, not left over
ACTIVE_STATES = ("running", "waiting_gpu", "paused", "paused_game")

SessionFactory = Callable[..., Any]


def is_produce_step(step: str | None) -> bool:
    """Whether a status step was written by ``produce`` (``produce.generate:synthesize``)."""
    return step is not None and (step == "produce" or step.startswith("produce."))


@dataclass
class Options:
    chapters: tuple[str, ...] = ()
    voices: tuple[str, ...] = ()
    retakes: tuple[str, ...] = ()  # "<chapter>/<segment id>"
    until: str | None = None
    dry_run: bool = False
    auto_retakes: bool = True  # False: the retake pass asks nothing (--no-auto-retakes)
    no_music: bool = False  # the music step left out, the book of the voice alone (--no-music)

    @property
    def partial(self) -> bool:
        return bool(self.chapters or self.voices)


@dataclass
class Progress:
    """The step running, still set when a step fails; whether the --retake were asked."""

    step: str | None = None
    retakes_asked: bool = False


@dataclass(frozen=True)
class StepReport:
    name: str
    ran: bool
    seconds: float | None = None  # working time: the wait below left out
    note: str = ""
    waited: float = 0.0  # waiting for the GPU lock, a pause or a game


@dataclass
class Outcome:
    steps: list[StepReport] = field(default_factory=list)
    book: Path | None = None
    library: Path | None = None


# -- one run -------------------------------------------------------------------------------


class _Worker:
    """The worker session of the generation and the retake pass: opened by the first take to
    make, then given to every later call, closed before the assembly."""

    def __init__(self, ctx: _Run) -> None:
        self.ctx = ctx
        self.session: Any = None
        self._manager: Any = None

    def factory(self, project: Project, volume: str, outside: Iterable[Any] = ()) -> Any:
        if self.session is None:
            manager = self.ctx.open_session(project, volume, outside=outside)
            self.session = manager.__enter__()
            self._manager = manager
            self.ctx.set_stage()
        return contextlib.nullcontext(self.session)

    def release_gpu(self) -> None:
        """The GPU back to other jobs; the container stays for a retake pass."""
        release = getattr(self.session, "release_gpu", None)
        if release is not None:
            release()

    def close(self, error: BaseException | None = None) -> None:
        manager, self._manager, self.session = self._manager, None, None
        if manager is None:
            return
        if error is None:
            manager.__exit__(None, None, None)
        else:
            manager.__exit__(type(error), error, error.__traceback__)


class _Run:
    def __init__(self, project: Project, volume: str, options: Options, *,
                 open_session: SessionFactory, out: Callable[[str], None],
                 clock: Callable[[], float], sleep: Callable[[float], None],
                 progress: Progress) -> None:  # fmt: skip
        self.project = project
        self.volume = volume
        self.options = options
        self._open_session = open_session
        self.out = out
        self.clock = clock
        self.sleep = sleep
        self.progress = progress
        self.root = Path(project.root)
        self.state = State.load(self.root, volume)
        self.events = EventLog(project)
        self.worker = _Worker(self)
        self.audit_report: Any = None
        self._plans: list[Any] | None = None
        self.book: Path | None = None
        self.library: Path | None = None
        self._memo: dict[str, Any] = {}
        # every worker session opened, and produce's own pauses: their waiting time is left
        # out of the step times (``waited``)
        self._sessions: list[Any] = []
        self._paused = 0.0

    @contextlib.contextmanager
    def open_session(self, project: Project, volume: str, outside: Iterable[Any] = ()) -> Any:
        """A worker session, kept to read its waiting time (``idle_seconds``) later."""
        with self._open_session(project, volume, outside=outside) as session:
            self._sessions.append(session)
            yield session

    def waited(self) -> float:
        """Seconds spent waiting so far: the sessions' idle time (the GPU lock, a pause, a
        game) and produce's own pauses between chapters."""
        idle = sum(float(getattr(s, "idle_seconds", 0.0) or 0.0) for s in self._sessions)
        return idle + self._paused

    def fp(self, step: str) -> str | None:
        """The fingerprint of ``step`` now (cached until files change)."""
        return self.memo(f"step:{step}", lambda: FINGERPRINTS[step](self))

    def memo(self, name: str, compute: Callable[[], Any]) -> Any:
        if name not in self._memo:
            self._memo[name] = compute()
        return self._memo[name]

    def files_changed(self) -> None:
        self._memo.clear()

    # -- shared helpers --------------------------------------------------------------------

    @property
    def plan_file(self) -> Path:
        return self.root / STATE_DIR / f"{self.volume}.plan.json"

    def chapter_subset(self) -> list[str] | None:
        from fullcast.engine.generate import chapter_names

        return chapter_names(self.project, self.volume, self.options.chapters)

    def plans(self, *, again: bool = False) -> list[Any]:
        if self._plans is None or again:
            from fullcast.engine.commands import plan_volume

            self._plans = plan_volume(self.project, self.volume, self.chapter_subset())
        return self._plans

    def wanted(self, takes: Iterable[Any]) -> list[Any]:
        voices = set(self.options.voices)
        return [t for t in takes if not voices or t.voice in voices]

    def write_plan(self) -> None:
        """Keys, segment ids and pauses of every take, by chapter: what the generation and
        the assembly read. Rewritten the same, it changes no later fingerprint."""
        if self.options.partial:
            return
        chapters = [chapter_entry(p) for p in self.plans()]
        body = json.dumps({"format": PLAN_FORMAT, "chapters": chapters}) + "\n"
        try:
            if self.plan_file.read_text(encoding="utf-8") == body:
                return  # the same: left as it is
        except OSError:
            pass
        atomic_write_text(self.plan_file, body)

    def planned(self) -> list[dict[str, Any]] | None:
        """The recorded plan, by chapter; None when there is none."""

        def read() -> list[dict[str, Any]] | None:
            try:
                data = json.loads(self.plan_file.read_text(encoding="utf-8"))
                if data.get("format") != PLAN_FORMAT:
                    return None
                return [{"chapter": str(c["chapter"]), "takes": c["takes"]}
                        for c in data["chapters"]]  # fmt: skip
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return None

        return self.memo("planned", read)

    def checkpoint(self) -> None:
        """Honour build/control.json between steps and chapters; a pause frees the GPU."""
        from fullcast.session import StopRequested

        command = read_control(self.project)
        if command == "pause":
            self.worker.release_gpu()
            self.events.emit("paused", volume=self.volume)
            self.status("paused")
            paused = self.clock()
            try:
                while (command := read_control(self.project)) == "pause":
                    self.sleep(PAUSE_POLL)
            finally:
                self._paused += self.clock() - paused
            self.events.emit("resumed", volume=self.volume)
            self.status("running", STEPS.index(self.progress.step) if self.progress.step else 0)
        if command == "stop":
            self.status("stopped")
            raise StopRequested("stopped as asked in {path}", path=self.project.control_path)

    def status(self, state: str, done: int = 0) -> None:
        step = self.progress.step
        self.events.write_status(Status(
            state=state, step=f"produce.{step}" if step else "produce", volume=self.volume,
            done=done, total=len(STEPS),
        ))  # fmt: skip

    def set_stage(self) -> None:
        if self.worker.session is not None and self.progress.step:
            self.worker.session.stage = f"produce.{self.progress.step}"

    def make(self, takes: list[Any], every: list[Any]) -> Any:
        """Make the missing takes of ``takes`` in the shared worker session."""
        from fullcast.engine.generate import Summary, make_takes

        summary = Summary()
        make_takes(self.project, self.volume, takes, plan_takes=every,
                   session=self.worker.factory, summary=summary)  # fmt: skip
        return summary

    def audit(self) -> tuple[Any, Path | None]:
        """Audit the takes planned; the details are written for a whole-volume run only (a
        partial one would replace the volume's file with a part of it)."""
        from fullcast.quality.audit import audit_volume
        from fullcast.quality.audit_command import details, write_details

        report = audit_volume(self.project, self.volume, self.plans())
        self.audit_report = report
        if self.options.partial:
            return report, None
        path = write_details(self.project, self.volume, details(self.project, report))
        self.state.audit_file = spoilers.public_path(self.project, path)
        self.state.audit_counts = audit_counts(report)
        return report, path


# -- fingerprints: what each step reads and writes -----------------------------------------


def _sources(ctx: _Run) -> str:
    """What the check and the plan read: project files, the volume's annotations and texts,
    the references (transcripts by content, audio and LoRA files by size and time)."""
    from fullcast.casting.cast import Cast
    from fullcast.engine.settings import ENGINE_IDENTITY, KEY_VERSION, SEED_RULE_VERSION

    def compute() -> str:
        root = ctx.root
        p = Print(root, "sources", fullcast.__version__, KEY_VERSION, SEED_RULE_VERSION,
                  ENGINE_IDENTITY)  # fmt: skip
        for path in sorted(root.iterdir()):
            if path.is_file() and path.suffix in (".toml", ".json", ".tsv"):
                p.content(path)
        p.tree(ctx.project.annotations_dir / ctx.volume, p.content)
        p.tree(ctx.project.text_dir / ctx.volume, p.content)
        try:
            cast = Cast.load(ctx.project, ctx.volume)
        except FullcastError:
            p.add("cast unreadable")
            return p.digest()
        for _name, voice in sorted(cast.voices.items()):
            for _key, relative in sorted(voice.refs.items()):
                ref = cast.ref_path(relative)
                p.stat(ref)
                p.content(ref.with_suffix(".txt"))
            lora = cast.lora_path(voice)
            if lora is not None:
                p.tree(lora, p.stat)
        return p.digest()

    return ctx.memo("sources", compute)


def _take_files(ctx: _Run, keys: Iterable[str], p: Print) -> None:
    from fullcast.engine import cache
    from fullcast.quality.transcript import transcript_path

    for key in keys:
        audio = cache.take_audio(ctx.root, key)
        p.stat(audio)
        p.stat(transcript_path(audio))


def _all_keys(planned: list[dict[str, Any]]) -> list[str]:
    return sorted({take[0] for chapter in planned for take in chapter["takes"]})


def _retakes_file(ctx: _Run) -> Path:
    from fullcast.engine.retakes import Retakes

    return Retakes.path_for(ctx.project, ctx.volume)


def _chapter_audio(ctx: _Run, chapter: str) -> tuple[Path, Path]:
    from fullcast.assembly.chapter import chapter_path, timeline_path

    audio = chapter_path(ctx.root, ctx.volume, chapter)
    return audio, timeline_path(audio)


def _fp_check(ctx: _Run) -> str | None:
    return _sources(ctx)


def _fp_plan(ctx: _Run) -> str | None:
    p = Print(ctx.root, "plan", _sources(ctx))
    p.content(_retakes_file(ctx))
    p.content(ctx.plan_file)
    return p.digest()


def _takes_print(ctx: _Run) -> str | None:
    """The plan kept and every take of it (the generation's input and output)."""
    planned = ctx.planned()
    if planned is None:
        return None

    def compute() -> str:
        p = Print(ctx.root, "takes")
        p.content(ctx.plan_file)
        _take_files(ctx, _all_keys(planned), p)
        return p.digest()

    return ctx.memo("takes", compute)


def _fp_generate(ctx: _Run) -> str | None:
    takes = _takes_print(ctx)
    return None if takes is None else Print(ctx.root, "generate", takes).digest()


def _fp_audit(ctx: _Run) -> str | None:
    takes = _takes_print(ctx)
    if takes is None or ctx.state.audit_file is None:
        return None
    p = Print(ctx.root, "audit-places", takes)
    p.content(ctx.root / ctx.state.audit_file)
    return p.digest()


def _fp_retakes(ctx: _Run) -> str | None:
    if ctx.state.audit_file is None:
        return None
    # what the pass asks depends on these too: a run without automatic retakes, and the lines
    # whose take the owner asked for
    p = Print(ctx.root, "retakes", [sorted(ctx.state.auto_retaken), ctx.options.auto_retakes,
                                    sorted(ctx.state.owner_retaken.items())])  # fmt: skip
    p.content(ctx.root / ctx.state.audit_file)
    p.content(_retakes_file(ctx))
    return p.digest()


def chapter_print(ctx: _Run, chapter: dict[str, Any]) -> str:
    """What the assembly of one chapter reads and writes: its takes with their segment ids
    and pauses, their files, the chapter and its timeline."""
    p = Print(ctx.root, "chapter", chapter["chapter"], chapter["takes"])
    _take_files(ctx, sorted({take[0] for take in chapter["takes"]}), p)
    for path in _chapter_audio(ctx, chapter["chapter"]):
        p.stat(path)
    return p.digest()


def extracts_print(ctx: _Run, chapter: str) -> str:
    """What the extracts of one chapter read and write: the chapter, its timeline, and every
    file of its extracts folder."""
    from fullcast.assembly.relisten import RELISTEN_DIR

    p = Print(ctx.root, "extracts", chapter)
    for path in _chapter_audio(ctx, chapter):
        p.stat(path)
    p.tree(ctx.root / RELISTEN_DIR / ctx.volume / chapter, p.stat)
    return p.digest()


def _fp_assemble(ctx: _Run) -> str | None:
    planned = ctx.planned()
    if planned is None:
        return None
    return Print(ctx.root, "assemble", [chapter_print(ctx, c) for c in planned]).digest()


def _fp_relisten(ctx: _Run) -> str | None:
    planned = ctx.planned()
    if planned is None:
        return None
    prints = [extracts_print(ctx, c["chapter"]) for c in planned]
    return Print(ctx.root, "relisten", prints).digest()


def _fp_m4b(ctx: _Run) -> str | None:
    from fullcast.assembly import m4b

    planned = ctx.planned()
    if planned is None:
        return None
    mode = book_mode(ctx)
    chapters = book_chapters(ctx)
    cover = m4b.find_cover(ctx.project, ctx.volume)
    tags = [(t.key, t.value) for t in m4b.book_tags(ctx.project, ctx.volume)]
    titles = m4b.chapter_titles(ctx.project, ctx.volume, chapters)
    own = _bookends_of(ctx)
    if mode == "mix" and own:
        titles.update({c: t for c, t in _bookend_titles(ctx).items() if c in titles})
    p = Print(ctx.root, "m4b", m4b.GAP_SECONDS, m4b.LOUDNESS_LUFS, m4b.PEAK_DB,
              m4b.BITRATE_K, ctx.project.language, tags, titles)  # fmt: skip
    for chapter in chapters:
        for path in _chapter_audio(ctx, chapter):
            p.stat(path)
    p.add(cover is not None)
    if cover is not None:
        p.stat(cover)
    p.stat(m4b.book_path(ctx.project, ctx.volume))
    if mode == "voice":
        return p.digest()  # the arguments of a book without music, unchanged
    from fullcast.music import mixes, paths
    from fullcast.music.settings import load_settings

    taken = _mix_sources(ctx) or {}
    p.add(["mix", m4b.GAP_SECONDS, 2, m4b.STEREO_RATE, load_settings(ctx.project).book.bitrate_k])
    if own:  # by value: the book's order, the gap at each boundary, the chapters measured
        p.add(["bookends", chapters, _book_gaps(ctx, chapters), _book_order(ctx, "voice")])
    for chapter in chapters:
        fresh = chapter in taken and mixes.is_fresh(ctx.project, ctx.volume, chapter)
        p.add([chapter, "mix" if fresh else ("stale" if chapter in taken else "voice")])
        if chapter in taken:
            p.stat(paths.mix_path(ctx.project, ctx.volume, chapter))
            p.stat(paths.mix_info_path(ctx.project, ctx.volume, chapter))
    return p.digest()


def _mix_sources(ctx: _Run) -> list[str] | None:
    """The chapters of the plan kept that have a music source, in the book's order; None
    without a ``music/`` folder or a plan kept, or when a plan cannot be read."""
    from fullcast.music import mixes, paths
    from fullcast.music.paths import MusicError

    planned = ctx.planned()
    if planned is None or not paths.has_music(ctx.project):
        return None

    def read() -> list[str] | None:
        try:
            chapters = [c["chapter"] for c in planned]
            return list(mixes.volume_sources(ctx.project, ctx.volume, chapters))
        except MusicError:
            return None

    return ctx.memo("mix-sources", read)


def _bookends_of(ctx: _Run) -> dict[str, str]:
    """``{chapter: kind}`` of the volume's bookends among its planned chapters (named as the
    plan names them); empty without a part for the volume in ``music/bookends.toml``."""
    from fullcast.music import bookends

    def read() -> dict[str, str]:
        own = {
            int(n): kind for n, kind in bookends.bookend_chapters(ctx.project, ctx.volume).items()
        }
        return {c: own[int(c)] for c in _planned_names(ctx) if c.isdigit() and int(c) in own}

    return ctx.memo("bookends", read)


def _planned_names(ctx: _Run) -> list[str]:
    planned = ctx.planned()
    if planned is not None:
        return [c["chapter"] for c in planned]
    return [p.chapter for p in ctx.plans()]


def _book_order(ctx: _Run, mode: str) -> list[str]:
    chapters = _planned_names(ctx)
    own = _bookends_of(ctx)
    if not own:
        return chapters
    text = [c for c in chapters if c not in own]
    if mode == "voice":
        return text  # an announcement is never read without its music (docs/music.md)
    first = {kind: c for c, kind in own.items()}
    head = [first[k] for k in ("opening", "quote") if k in first]
    return head + text + ([first["ending"]] if "ending" in first else [])


def book_chapters(ctx: _Run) -> list[str]:
    """The chapters of the book, in its order. ``mix`` mode: opening, quote, the chapters of
    the text, ending, whatever their numbers; ``voice`` mode: the chapters of the text only,
    the bookends left out; without bookends for the volume: every chapter, in order."""
    return _book_order(ctx, book_mode(ctx))


def _bookend_titles(ctx: _Run) -> dict[str, str]:
    from fullcast.music import bookends

    found = bookends.load_bookends(ctx.project, check_tracks=False)
    part = None if found is None else found.volumes.get(ctx.volume)
    if part is None:
        return {}
    return {c: part.titles[kind] for c, kind in _bookends_of(ctx).items()}


def _book_gaps(ctx: _Run, chapters: list[str]) -> dict[str, float]:
    from fullcast.music import mixes

    return {c: mixes.gap_before(ctx.project, ctx.volume, c) for c in chapters[1:]}


def book_mode(ctx: _Run) -> str:
    """``"voice"`` when no chapter of the volume has a music source, or with --no-music;
    else ``"mix"``."""
    if ctx.options.no_music:
        return "voice"
    from fullcast.music import paths

    if paths.has_music(ctx.project) and ctx.planned() is not None and _mix_sources(ctx) is None:
        return "mix"  # a plan that cannot be read: the music step refuses it, never the voice
    return "mix" if _mix_sources(ctx) else "voice"


def _fp_music(ctx: _Run) -> str | None:
    from fullcast.music import mixes, paths

    if not paths.has_music(ctx.project):
        return Print(ctx.root, "music", "none").digest()
    if ctx.planned() is None:
        return None
    sources = _mix_sources(ctx)
    if sources is None:
        return None  # a plan that cannot be read: the step runs, and says why
    if not sources:
        return Print(ctx.root, "music", "none").digest()
    p = Print(ctx.root, "music", [[c, mixes.chapter_print(ctx.project, ctx.volume, c)]
                                  for c in sources])  # fmt: skip
    if _bookends_of(ctx):  # a stale bookends plan: the step runs again, and its check refuses
        from fullcast.music import bookends

        p.add(["bookends-stale", bookends.is_stale(ctx.project, ctx.volume)])
    for chapter in sources:
        p.stat(paths.mix_path(ctx.project, ctx.volume, chapter))
        p.stat(paths.mix_info_path(ctx.project, ctx.volume, chapter))
    return p.digest()


def _fp_copy(ctx: _Run) -> str | None:
    from fullcast.assembly import m4b

    dest = m4b.library_path(ctx.project, ctx.volume)
    p = Print(ctx.root, "copy", None if dest is None else str(dest))
    p.stat(m4b.book_path(ctx.project, ctx.volume))
    if dest is not None:
        p.stat(dest)
    return p.digest()


FINGERPRINTS: dict[str, Callable[[_Run], str | None]] = {
    "check": _fp_check,
    "plan": _fp_plan,
    "generate": _fp_generate,
    "audit": _fp_audit,
    "retakes": _fp_retakes,
    "assemble": _fp_assemble,
    "relisten": _fp_relisten,
    "music": _fp_music,
    "m4b": _fp_m4b,
    "copy": _fp_copy,
}


# -- the steps -----------------------------------------------------------------------------


def _check(ctx: _Run) -> None:
    from fullcast.annotation.check_command import render
    from fullcast.annotation.checks import check_volume

    report = check_volume(ctx.project, ctx.volume)  # the whole volume, approvals included
    for line in render(ctx.project, report):
        ctx.out(f"check: {line}")
    if report.errors:
        raise ProduceError(
            "{where}: {count} error(s) in the checks; fix them (fullcast check), then resume",
            project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
            count=len(report.errors),
        )  # fmt: skip


def _plan(ctx: _Run) -> None:
    from fullcast.engine.commands import speech_rate, summary

    plans = ctx.plans(again=True)
    ctx.write_plan()
    found = summary(ctx.project, plans, speech_rate(ctx.project))
    ctx.out(
        f"plan: {len(plans)} chapter(s), {found['takes']} take(s) ({found['distinct']} "
        f"distinct, {found['made']} already made), about {found['minutes']} min of audio"
    )


def _generate(ctx: _Run) -> None:
    every = [t for plan in ctx.plans() for t in plan]
    takes = ctx.wanted(every)
    if ctx.options.voices and not takes:
        raise ProduceError(
            "{where}: no take of these chapters is read by the voices asked",
            project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
        )  # fmt: skip
    made = ctx.make(takes, every)
    # the session and the GPU stay through the audit (seconds) for the retakes it asks for:
    # released by the retake step, a pause, an error, or the assembly
    if not made.missing:
        ctx.out(f"generate: nothing to make ({made.planned} takes, all made)")
    for line in made.lines() if made.missing else []:
        ctx.out(f"generate: {line}")
    if made.errors:
        raise ProduceError(
            "{where}: {count} take(s) failed; their messages are in the event log (fullcast "
            "status)", project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
            count=sum(made.errors.values()),
        )  # fmt: skip


def _shown(ctx: _Run, path: Path | None) -> str:
    if path is None:
        return "not written (a partial run)"
    return spoilers.public_path(ctx.project, path)


def audit_counts(report: Any) -> dict[str, int]:
    """What every line of produce says of an audit, one definition for all, as its details
    file holds them: its warnings, its takes to retake (one entry per take: a line cut into
    two takes found wrong is two) and its speech tags spoken alone."""
    takes = len(report.retakes)
    return {"warnings": len(report.warnings), "retakes": takes, "alone": len(report.to_listen)}


def _audit(ctx: _Run) -> None:
    report, path = ctx.audit()
    counts = audit_counts(report)
    ctx.out(
        f"audit: {report.audited} takes audited ({report.not_made} not made, "
        f"{report.without_words} without word times); {counts['retakes']} take(s) to "
        f"retake, {counts['warnings']} warning(s), {counts['alone']} speech tag(s) "
        f"spoken alone; details: {_shown(ctx, path)}"
    )
    if report.not_made and not ctx.options.voices:
        raise ProduceError("{where}: {count} take(s) not made: the audit is incomplete",
                           project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
                           count=report.not_made)  # fmt: skip


def _retakes(ctx: _Run) -> None:
    from fullcast.quality.audit_command import ask_lines

    _compare_retakes(ctx, [t for plan in ctx.plans() for t in plan])
    report = ctx.audit_report
    if report is None:  # the audit step was up to date: read it again, write nothing
        from fullcast.quality.audit import audit_volume

        report = audit_volume(ctx.project, ctx.volume, ctx.plans())
    found = [r for r in report.retakes if not ctx.options.voices or r.voice in ctx.options.voices]
    lines = list(dict.fromkeys(r.line_key for r in found))
    if not ctx.options.auto_retakes:  # the owner's retake alone: what is found is said only
        ctx.worker.release_gpu()
        ctx.out(f"retakes: {len(lines)} line(s) found wrong, none asked (--no-auto-retakes)")
        return
    # a take the owner asked for is his choice: its line is never retaken automatically while
    # that take is the one in place (a new plan of the line gives it another key)
    from fullcast.engine.retakes import Retakes

    numbers = Retakes.load(ctx.project, ctx.volume)
    owned = [line for line in lines
             if ctx.state.owner_retaken.get(line, -1) == numbers.number(line)]  # fmt: skip
    if owned:
        ctx.out(f"retakes: {len(owned)} line(s) found wrong keep the take you asked for "
                "(--retake); not asked again")  # fmt: skip
        lines = [line for line in lines if line not in owned]
    asked = [line for line in lines if line not in ctx.state.auto_retaken]
    if not asked:
        ctx.worker.release_gpu()  # kept for a retake pass that has nothing to make
        ctx.out(f"retakes: nothing to ask ({len(lines)} line(s) found wrong, each asked once "
                "already by produce)" if lines else "retakes: no line found wrong")  # fmt: skip
        return
    ask_lines(ctx.project, ctx.volume, asked, compare={r.line_key: r.key for r in found})
    # kept before anything is made, partial run or not: a line is never asked twice
    ctx.state.auto_retaken += asked
    ctx.state.save()
    _make_retakes(ctx, len(asked))


def _compare_retakes(ctx: _Run, every: list[Any]) -> None:
    """Keep the earlier take of a line when its automatic retake did not do better.

    What asked for the retake decides: the audit. ``ask_lines`` noted, for each line it
    asked again, its earlier retake number and the take the audit found wrong (``pending``).
    Once the retake has a verdict, both are audited: a retake the audit no longer finds wrong
    always replaces; when both are still found wrong, the one whose findings weigh less
    stays, and the take check's score only breaks a tie. The earlier take is still in the
    cache, so going back to it makes nothing again; the number tried is remembered so that
    a later retake gets new seeds. A retake asked by the owner (``--retake``, ``fullcast
    audit --retake``) is never noted, so it always replaces. Run after the retake pass and at
    the next run (a stop may come between)."""
    from fullcast.engine import cache
    from fullcast.engine.retakes import Retakes
    from fullcast.languages import project_language
    from fullcast.quality.audit import RETAKE_WEIGHT, audit_take
    from fullcast.quality.transcript import read_take_record
    from fullcast.text.lexicon import Lexicon

    if not Retakes.load(ctx.project, ctx.volume).pending:
        return
    language, lexicon = project_language(ctx.project), Lexicon.load(ctx.project)

    def weight(take: Any, record: Any) -> float:
        """What the audit finds wrong in ``record``, heard for ``take``'s text. A take it hears
        no word in cannot be judged: the worst finding, never the best."""
        if not record.transcript.words:
            return math.inf
        found = audit_take(take, record.transcript, language, lexicon, "")
        return sum(f.weight for f in found)

    heavier = tie = 0
    changed = False
    with Retakes.locked(ctx.project, ctx.volume):
        numbers = Retakes.load(ctx.project, ctx.volume)
        by_line: dict[str, Any] = {}
        for take in ctx.wanted(every):
            if take.line_key in numbers.pending and take.retake == numbers.number(take.line_key):
                by_line.setdefault(take.line_key, take)  # one key per line key
        for line, take in by_line.items():
            new = read_take_record(cache.take_audio(ctx.root, take.key))
            if new is None or new.verdict is None:
                continue  # not made yet: compared at the next run
            number, key = numbers.pending.pop(line)
            changed = True
            earlier = read_take_record(cache.take_audio(ctx.root, key))
            if earlier is None or earlier.verdict is None:
                continue  # the earlier take is gone: the retake stays
            new_weight = weight(take, new)
            if new_weight < RETAKE_WEIGHT:
                continue  # no longer found wrong: the retake replaces
            old_weight = weight(take, earlier)
            if old_weight < new_weight:
                heavier += 1
            elif old_weight == new_weight and earlier.verdict.score > new.verdict.score:
                tie += 1
            else:
                continue
            numbers.tried[line] = take.retake
            numbers.numbers[line] = number
        if changed:
            numbers.save()
    if heavier or tie:
        ctx.out(f"retakes: {heavier + tie} line(s) keep their earlier take: their retake is "
                f"found wrong too ({heavier} with a heavier finding, {tie} as heavy and scored "
                "lower)")  # fmt: skip
        ctx.plans(again=True)
        ctx.write_plan()
        ctx.audit()
    if changed and not ctx.options.partial:
        # the retakes file changed: what the plan reads, recorded as it is now
        ctx.files_changed()
        for step in ("plan", "generate", "audit"):
            ctx.state.record(step, ctx.fp(step), None)


def _make_retakes(ctx: _Run, asked: int) -> None:
    every = [t for plan in ctx.plans(again=True) for t in plan]
    ctx.write_plan()
    made = ctx.make(ctx.wanted(every), every)
    ctx.worker.release_gpu()
    if made.errors:
        raise ProduceError("{where}: {count} retake(s) failed; see the event log",
                           project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
                           count=sum(made.errors.values()))  # fmt: skip
    _compare_retakes(ctx, every)
    report, path = ctx.audit()
    # the audit made again after the pass replaces the file the audit step wrote: its counts
    counts = audit_counts(report)
    ctx.out(
        f"retakes: {asked} line(s) asked again, {made.made} take(s) made; {counts['retakes']} "
        f"take(s) still found wrong, {counts['warnings']} warning(s), "
        f"{counts['alone']} speech tag(s) spoken alone (the audit again; details: "
        f"{_shown(ctx, path)})"
    )
    if not ctx.options.partial:
        ctx.files_changed()
        for step in ("plan", "generate", "audit"):  # as they are after the pass
            ctx.state.record(step, ctx.fp(step), None)


def chapter_entry(plan: Any) -> dict[str, Any]:
    """One chapter of the plan file (``write_plan``): its takes' keys, segment ids and pauses,
    as JSON gives them back."""
    takes = [[t.key, list(t.segment_ids), round(t.pause_before, 6)] for t in plan]
    return json.loads(json.dumps({"chapter": plan.chapter, "takes": takes}))


def _chapters_planned(ctx: _Run) -> list[tuple[Any, dict[str, Any] | None]]:
    """Each chapter's plan with its entry: the recorded one, or in a partial run (which
    writes no plan file) the same made from the plan in memory, so that a chapter that did
    not change is left alone there too. None: a chapter missing from the recorded plan."""
    if ctx.options.partial:
        return [(plan, chapter_entry(plan)) for plan in ctx.plans()]
    entries = {c["chapter"]: c for c in ctx.planned() or []}
    return [(plan, entries.get(plan.chapter)) for plan in ctx.plans()]


def _assemble(ctx: _Run) -> None:
    """The chapters whose takes or files changed, several at once (``assembly.parallel``)."""
    from fullcast.assembly.commands import summary_line
    from fullcast.assembly.parallel import assemble_chapters

    todo, entries = [], {}
    for plan, entry in _chapters_planned(ctx):
        record = ctx.state.chapter(plan.chapter)
        if entry is not None and record.get("assembled") == chapter_print(ctx, entry):
            ctx.out(f"assemble: {ctx.volume}/{plan.chapter}: unchanged")
            continue
        todo.append(plan)
        entries[plan.chapter] = entry
    for audio in assemble_chapters(todo, ctx.root, project=ctx.project, relisten=False,
                                   before=ctx.checkpoint):  # fmt: skip
        ctx.out(f"assemble: {summary_line(audio, ctx.project)}")
        entry = entries[audio.timeline.chapter]
        if entry is not None:
            ctx.state.chapter(audio.timeline.chapter)["assembled"] = chapter_print(ctx, entry)
            ctx.state.save()  # a crash later keeps this chapter
    if not ctx.options.partial:
        ctx.audit()
        ctx.files_changed()
        for step in ("audit", "retakes"):
            ctx.state.record(step, ctx.fp(step), None)


def _relisten(ctx: _Run) -> None:
    from fullcast.assembly.chapter import relisten_chapter
    from fullcast.assembly.commands import summary_line

    for plan, entry in _chapters_planned(ctx):
        ctx.checkpoint()
        record = ctx.state.chapter(plan.chapter)
        if entry is not None and record.get("extracts") == extracts_print(ctx, plan.chapter):
            continue
        shown, states = relisten_chapter(plan, ctx.root, project=ctx.project)
        ctx.out(f"relisten: {summary_line(shown, ctx.project)}")
        below = {k for k, s in states.items() if not s.verdict.accepted}
        ids = [i for t in plan if t.key in below for i in t.segment_ids]
        record["below"] = list(dict.fromkeys(ids))
        # takes as placed in the chapter: a line and its speech tag are two takes of one id
        record["below_takes"] = sum(1 for t in plan if t.key in below)
        if entry is not None:
            record["extracts"] = extracts_print(ctx, plan.chapter)
        ctx.state.save()


def _music(ctx: _Run) -> None:
    from fullcast.music import mixes, paths
    from fullcast.music.render import render_volume

    if not paths.has_music(ctx.project):
        ctx.out("music: no music/ folder; the book is made of the voice alone")
        return
    chapters = ctx.chapter_subset()
    render_volume(ctx.project, ctx.volume, chapters, open_session=ctx.open_session,
                  out=lambda line: ctx.out(f"music: {line}"), events=ctx.events,
                  sleep=ctx.sleep)  # fmt: skip
    names = chapters if chapters is not None else [p.chapter for p in ctx.plans()]
    sources = mixes.volume_sources(ctx.project, ctx.volume, names)
    stale = [c for c in sources if not mixes.is_fresh(ctx.project, ctx.volume, c)]
    if stale:  # a rendering cancelled: the step is not done
        raise ProduceError(
            "{where}: {count} chapter(s) with a music plan have no mix up to date; run produce "
            "again, or produce with --no-music", project=ctx.project, volume=ctx.volume,
            where=Path(ctx.volume), count=len(stale),
        )  # fmt: skip


def _book_mixes(ctx: _Run) -> dict[str, Any] | None:
    """The mix of each chapter with a source (the ``mix`` mode), all of them up to date;
    None in the ``voice`` mode."""
    from fullcast.assembly import m4b
    from fullcast.music import mixes, paths

    if book_mode(ctx) == "voice":
        return None
    sources = _mix_sources(ctx)
    fresh = [c for c in sources or [] if mixes.is_fresh(ctx.project, ctx.volume, c)]
    stale = [c for c in sources or [] if c not in fresh]
    if sources is None or stale:
        raise ProduceError(
            "{where}: {count} chapter(s) with a music plan have no mix up to date; run the "
            "music step again, or produce with --no-music", project=ctx.project,
            volume=ctx.volume, where=Path(ctx.volume), count=len(stale) or 1,
        )  # fmt: skip
    found = {}
    for chapter in sources:
        info = mixes.read_mix(ctx.project, ctx.volume, chapter)
        assert info is not None
        found[chapter] = m4b.MixEntry(paths.mix_path(ctx.project, ctx.volume, chapter),
                                      info.samples)  # fmt: skip
    return found


def _m4b(ctx: _Run) -> None:
    from fullcast.assembly import m4b

    found = _book_mixes(ctx)
    by_name = {p.chapter: p for p in ctx.plans()}
    order = book_chapters(ctx)
    plans = [by_name[c] for c in order if c in by_name]
    own = _bookends_of(ctx)
    if found is None:
        item = m4b.book_item(ctx.project, ctx.volume, plans)
    else:
        from fullcast.music.settings import load_settings

        extra: dict[str, Any] = {}
        if own:
            extra = {"titles": _bookend_titles(ctx), "gaps": _book_gaps(ctx, order),
                     "measure": _book_order(ctx, "voice")}  # fmt: skip
        item = m4b.book_item(ctx.project, ctx.volume, plans, mixes=found,
                             bitrate_k=load_settings(ctx.project).book.bitrate_k,
                             **extra)  # fmt: skip
    cover = m4b.find_cover(ctx.project, ctx.volume)
    if cover is None:
        where = spoilers.public_path(ctx.project, Path(ctx.project.root) / m4b.COVERS_DIR)
        ctx.out(f"m4b: no cover (put one at {where}/{ctx.volume}.jpg or .png)")
    with ctx.open_session(ctx.project, ctx.volume) as session:
        if hasattr(session, "stage"):
            session.stage = "produce.m4b"
        results = list(session.encode_m4b([item]))
    (result,) = results
    if not result.ok:
        from fullcast.worker.protocol import ERROR_CODES

        code = result.error_code if result.error_code in ERROR_CODES else "failed"
        raise ProduceError(
            f"{{where}}: the encoding failed ({code})", details=result.error,
            project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
        )  # fmt: skip
    final = m4b.book_path(ctx.project, ctx.volume)
    archived = m4b.install(m4b.part_path(ctx.project, ctx.volume), final)
    ctx.book = final
    data = result.data
    note = ""
    if archived is not None:
        note = f"; the earlier book archived as {spoilers.public_path(ctx.project, archived)}"
    ctx.out(
        f"m4b: {len(plans)} chapter(s), {data.seconds / 3600:.2f} h, "
        f"{data.size / 1e6:.1f} MB, loudness {data.measured_lufs} LUFS + {data.gain_db} dB -> "
        f"{spoilers.public_path(ctx.project, final)}{note}"
    )
    if found is None and own:
        ctx.out(f"m4b: {len(own)} bookend chapter(s) left out of the book: without music, "
                "an opening, a quote or credits are not read")  # fmt: skip
    if found is not None:
        ctx.out(f"m4b: stereo, {len(found)} chapter(s) with music; the voice is at the target "
                "loudness, so the book measures about 3 dB above it")  # fmt: skip


def _copy(ctx: _Run) -> None:
    from fullcast.assembly import m4b

    if ctx.project.output_dir is None:
        ctx.out("copy: no output_dir in project.toml; the book stays in build/m4b/")
        return
    book = m4b.book_path(ctx.project, ctx.volume)
    dest, archived = m4b.copy_to_library(ctx.project, ctx.volume, book)
    ctx.library = dest
    note = f" (the copy there before archived as {archived})" if archived else ""
    ctx.out(f"copy: {dest}{note}")


RUNNERS: dict[str, Callable[[_Run], None]] = {
    "check": _check,
    "plan": _plan,
    "generate": _generate,
    "audit": _audit,
    "retakes": _retakes,
    "assemble": _assemble,
    "relisten": _relisten,
    "music": _music,
    "m4b": _m4b,
    "copy": _copy,
}


# -- the chain -----------------------------------------------------------------------------


def _steps(options: Options) -> tuple[list[str], list[str]]:
    """The steps of this run, and the notes on those left out."""
    notes = []
    last = len(STEPS)
    if options.voices:
        last = STEPS.index("assemble")
        notes.append("--voices: stops after the retake pass (the chapters need every voice)")
    elif options.chapters:
        last = STEPS.index("m4b")
        notes.append("--chapters: the m4b needs the whole volume; it is not made")
    if options.until is not None:
        last = min(last, STEPS.index(options.until) + 1)
    steps = list(STEPS[:last])
    if options.no_music and "music" in steps:
        steps.remove("music")
        notes.append("--no-music: the music step is left out; the book is made of the voice "
                     "alone")  # fmt: skip
    return steps, notes


def _clear_leftover_stop(ctx: _Run) -> None:
    """A stop of an earlier run is cleared; a stop meant for a command at work is not. A
    status left at work by a produce of this volume is not one: this run holds its lock."""
    if read_control(ctx.project) != "stop":
        return
    where = spoilers.public_path(ctx.project, ctx.project.control_path)
    status = read_status(ctx.project)
    ours = status is not None and status.volume == ctx.volume and is_produce_step(status.step)
    if (
        status is not None
        and status.state in ACTIVE_STATES
        and not ours
        and _still_running(ctx.project, status) is not False
    ):
        raise ProduceError(
            "{path} asks to stop while another command is at work (fullcast status); start "
            "produce once it has stopped, or write {{\"command\": \"run\"}} there",
            project=ctx.project, path=ctx.project.control_path,
        )  # fmt: skip
    write_control(ctx.project, "run")
    ctx.out(f"note: a stop left in {where} by an earlier run was cleared")


def _ask_retakes(ctx: _Run) -> None:
    """Each ``--retake <chapter>/<segment>``, asked once before the steps: once asked, the
    command to resume does not repeat it."""
    from fullcast.engine.generate import chapter_names
    from fullcast.engine.retakes import request_retake

    batch = []
    for asked in ctx.options.retakes:
        given, _, segment = asked.partition("/")
        if not given or not segment:
            raise ProduceError("--retake expects <chapter>/<segment id>, such as 07/0042")
        found = chapter_names(ctx.project, ctx.volume, [given]) or []
        if len(found) != 1:
            raise ProduceError(
                "{where}: --retake names {count} chapters; give the chapter as its file is "
                "named", project=ctx.project, volume=ctx.volume, where=Path(ctx.volume),
                count=len(found),
            )  # fmt: skip
        request_retake(ctx.project, ctx.volume, found[0], segment, validate_only=True)
        batch.append((found[0], segment))
    from fullcast.engine.retakes import Retakes

    for chapter, segment in batch:
        changed = request_retake(ctx.project, ctx.volume, chapter, segment)
        count = sum(len(takes) for takes in changed.values())
        # the owner's choice, recorded: no later run retakes these lines automatically
        numbers = Retakes.load(ctx.project, ctx.volume)
        for take in (t for takes in changed.values() for t in takes):
            ctx.state.owner_retaken[take.line_key] = numbers.number(take.line_key)
        ctx.state.save()
        # chapter numbers and segment ids are not story text
        ctx.out(f"retake asked: {ctx.volume}/{chapter} segment {segment}, {count} take(s) to "
                "make again")  # fmt: skip
    ctx.progress.retakes_asked = True


def check_options(options: Options) -> None:
    """Refuse the options that do not go together, whatever the volume."""
    if options.until is not None and options.until not in STEPS:
        raise ProduceError("unknown step for --until; the steps are: " + ", ".join(STEPS))
    if options.no_music and options.until == "music":
        raise ProduceError("--no-music leaves the music step out: it cannot be --until")


def produce(
    project: Project,
    volume: str,
    options: Options | None = None,
    *,
    session: SessionFactory | None = None,
    out: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    progress: Progress | None = None,
) -> Outcome:
    """Run the steps of ``volume`` (module docstring). ``session(project, volume,
    outside=...)`` opens a worker session (``WorkerSession`` by default). Raises the error of
    a failing step; ``progress.step`` then names it."""
    options = options or Options()
    progress = progress if progress is not None else Progress()
    project.volume_settings(volume)  # checks the name
    check_options(options)
    ctx = _Run(project, volume, options, open_session=session or _default_session(), out=out,
               clock=clock, sleep=sleep, progress=progress)  # fmt: skip
    ctx.chapter_subset()
    steps, notes = _steps(options)
    for note in notes:
        out(f"note: {note}")
    if options.dry_run:
        return _dry_run(ctx, steps)
    with VolumeLock(ctx.root, volume).held(project, out):
        return _chain(ctx, steps)


def _chain(ctx: _Run, steps: list[str]) -> Outcome:
    volume, options, progress = ctx.volume, ctx.options, ctx.progress
    _clear_leftover_stop(ctx)
    ctx.events.emit("produce_start", volume=volume)
    if options.no_music:
        ctx.events.emit("music_skipped", volume=volume)
    outcome = Outcome()
    try:
        if options.retakes:
            _ask_retakes(ctx)
        for index, name in enumerate(steps):
            progress.step = name
            if name == "assemble":
                ctx.worker.close()  # the GPU is free from the assembly on
            ctx.checkpoint()
            fresh = None if options.partial else ctx.fp(name)
            if fresh is not None and fresh == ctx.state.fingerprint(name):
                outcome.steps.append(StepReport(name, False, None, "inputs unchanged"))
                ctx.events.emit("produce_step", volume=volume, step=Label(name), ran=False)
                continue
            if not options.partial:
                ctx.state.forget(name)
                ctx.state.save()
            ctx.status("running", index)
            ctx.set_stage()
            waited_before = ctx.waited()
            started = ctx.clock()
            try:
                RUNNERS[name](ctx)
            finally:
                ctx.files_changed()
            # the wait for the GPU lock, a pause or a game is not the step's work
            waited = max(ctx.waited() - waited_before, 0.0)
            seconds = max(ctx.clock() - started - waited, 0.0)
            outcome.steps.append(StepReport(name, True, seconds, waited=waited))
            ctx.events.emit("produce_step", volume=volume, step=Label(name), ran=True,
                            seconds=round(seconds, 1),
                            waited_seconds=round(waited, 1))  # fmt: skip
            if not options.partial:
                ctx.state.record(name, ctx.fp(name), seconds, waited)
                ctx.state.save()
    except BaseException as error:
        from fullcast.session import StopRequested

        try:
            ctx.worker.close(error)
        except Exception:  # noqa: BLE001 - never hide the error that stopped the chain
            ctx.events.emit("worker_close_failed", volume=volume)
        stopped = isinstance(error, StopRequested | KeyboardInterrupt)
        ctx.status("stopped" if stopped else "failed")
        ctx.events.emit("produce_end", volume=volume, step=Label(progress.step or "start"),
                        ok=False)  # fmt: skip
        raise
    ctx.worker.close()
    progress.step = None
    outcome.book, outcome.library = ctx.book, ctx.library
    _report(ctx, outcome)
    ctx.status("finished", len(steps))
    ctx.events.emit("produce_end", volume=volume, ok=True)
    return outcome


def _report(ctx: _Run, outcome: Outcome) -> None:
    from fullcast.casting.cast import Cast
    from fullcast.casting.needs import fallback_lines
    from fullcast.engine.plan import chapter_annotation

    ctx.out(f"{ctx.volume}: report")
    for step in outcome.steps:
        if step.ran and step.waited >= 0.05:
            ctx.out(f"  {step.name}: {step.seconds:.1f} s of work, {step.waited:.1f} s waiting "
                    "(GPU lock, pause or game)")  # fmt: skip
        elif step.ran:
            ctx.out(f"  {step.name}: {step.seconds:.1f} s")
        else:
            ctx.out(f"  {step.name}: skipped (inputs unchanged)")
    try:
        names = ctx.chapter_subset()
        if names is None:
            from fullcast.engine.commands import volume_chapters

            names = volume_chapters(ctx.project, ctx.volume)
    except FullcastError:
        return
    records = {n: ctx.state.chapters.get(n, {}) for n in names}
    below = {f"{ctx.volume}/{n}": ", ".join(r.get("below", []))
             for n, r in records.items() if r.get("below")}  # fmt: skip
    # a state written before takes were counted: its segment ids
    count = sum(r.get("below_takes", len(r.get("below", []))) for r in records.values())
    ctx.out("  " + spoilers.redact(
        ctx.project, ctx.volume, "{count} take(s) of the chapters kept below the threshold, "
        "whichever run made them (segment ids by chapter; their extracts are in {where})",
        below or None, count=count, where=Path("build") / "relisten" / ctx.volume,
    ))  # fmt: skip
    report = ctx.audit_report
    audited = audit_counts(report) if report is not None else ctx.state.audit_counts
    if audited:
        # a partial run writes no audit file: the one named would be another run's
        shown = ctx.state.audit_file and not ctx.options.partial
        where = f"; details: {ctx.state.audit_file}" if shown else ""
        ctx.out(
            f"  audit: {audited['warnings']} warning(s), {audited['retakes']} take(s) still "
            f"found wrong, {audited['alone']} speech tag(s) spoken alone to listen to{where}"
        )
    try:
        annotations = [chapter_annotation(ctx.project, ctx.volume, n) for n in names]
        counts = fallback_lines(annotations, Cast.load(ctx.project, ctx.volume))
    except FullcastError:
        return
    ctx.out("  " + spoilers.redact(
        ctx.project, ctx.volume, "{volume}: {count} line(s) read with a fallback written in "
        "cast.json, by voice", dict(sorted(counts.items())) or None,
        volume=Path(ctx.volume), count=sum(counts.values()),
    ))  # fmt: skip


def _dry_run(ctx: _Run, steps: list[str]) -> Outcome:
    import dataclasses as dc

    from fullcast.engine import cache
    from fullcast.engine.commands import speech_rate, summary

    out = ctx.out
    out(f"{ctx.volume}: dry run; nothing is made or written")
    if ctx.options.retakes:
        out(f"note: {len(ctx.options.retakes)} --retake not asked in a dry run")
    if ctx.options.partial:
        out("would run every step asked (a partial run records nothing)")
    else:
        first = next((n for n in steps if ctx.fp(n) is None
                      or ctx.fp(n) != ctx.state.fingerprint(n)), None)  # fmt: skip
        out(f"would run from step {first}" if first else "nothing would run: every step is "
            "up to date")  # fmt: skip
    plans = ctx.plans()
    seen: set[str] = set()
    missing_plans = []
    for plan in plans:
        todo = []
        for take in ctx.wanted(plan):
            if take.key not in seen and not cache.is_made(ctx.root, take.key):
                todo.append(take)
            seen.add(take.key)
        missing_plans.append(dc.replace(plan, takes=tuple(todo), skipped=()))
    found = summary(ctx.project, missing_plans, speech_rate(ctx.project))
    out(f"{found['distinct']} takes to make, about {found['minutes']} min of audio")
    if found["distinct"]:
        out(_estimate(ctx, found["minutes"] * 60))
    return Outcome([StepReport(n, False, None, "dry run") for n in steps])


# The time estimate of --dry-run. It rests only on earlier generations of the volume's own
# kind (fullcast generate or produce, never an audition) of at least ESTIMATE_MIN_TAKES takes,
# timed from their first take made, less the session's idle time (pauses, games, the GPU
# taken back): the wait for the GPU, a pause and the engine start are not generation
# time. Without one, a range is said from DEFAULT_SPEEDS, which bracket what the
# engine made on one machine (about 1.8 s of audio per second at full pace, 0.7 counting
# its start), and ENGINE_START_SECONDS (about 40 s measured to the first take).
ESTIMATE_MIN_TAKES = 10
DEFAULT_SPEEDS = (0.5, 2.0)  # s of audio per second
ENGINE_START_SECONDS = 40.0


def _comparable(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for event in events:
        if event.get("kind") != "generate_end" or event.get("command") != "generate":
            continue
        try:
            takes = int(event["steady_takes"])
            seconds = float(event["steady_seconds"])
            audio = float(event["steady_audio_seconds"])
            float(event["start_seconds"])
        except (KeyError, TypeError, ValueError):
            continue  # an older event, without the times the estimate needs
        if takes + 1 >= ESTIMATE_MIN_TAKES and seconds > 0 and audio > 0:  # + the first
            found.append(event)
    return found


def _estimate(ctx: _Run, audio: float) -> str:
    """The line saying how long the generation would take, and what that rests on."""
    import statistics

    runs = _comparable(read_events(ctx.project))
    if not runs:
        slow, fast = DEFAULT_SPEEDS
        low = (ENGINE_START_SECONDS + audio / fast) / 60
        high = (ENGINE_START_SECONDS + audio / slow) / 60
        return (
            f"no comparable earlier generation in this project (fullcast generate or produce, "
            f"{ESTIMATE_MIN_TAKES} takes or more; auditions do not count): between {low:.0f} "
            f"and {high:.0f} min of generation, at {slow} to {fast} s of audio per second after "
            f"an engine start of about {ENGINE_START_SECONDS:.0f} s; any GPU wait not counted"
        )
    speed = sum(float(e["steady_audio_seconds"]) for e in runs) / sum(
        float(e["steady_seconds"]) for e in runs
    )
    start = statistics.median(float(e["start_seconds"]) for e in runs)
    minutes = (start + audio / speed) / 60
    takes = sum(int(e["steady_takes"]) + 1 for e in runs)  # made: the first one too
    return (
        f"about {minutes:.0f} min of generation: an engine start of about {start:.0f} s, then "
        f"{audio / 60:.1f} min of audio at {speed:.2f} s of audio per second, measured on "
        f"{len(runs)} earlier generation(s) of this project ({takes} takes, timed from their "
        "first take, their pauses and GPU waits left out); any GPU wait not counted"
    )


def _default_session() -> SessionFactory:
    from fullcast.session import WorkerSession

    return WorkerSession


# -- the command ---------------------------------------------------------------------------


def resume_command(args: argparse.Namespace, *, retakes: bool = False) -> str:
    """The command that resumes this run: the same without --dry-run, and without --retake
    once they were asked (``retakes`` False)."""
    volumes = [args.volume] if isinstance(args.volume, str) else args.volume
    parts = ["fullcast", "produce", *volumes]
    if args.chapters:
        parts += ["--chapters", args.chapters]
    if args.voices:
        parts += ["--voices", args.voices]
    for asked in (args.retake or []) if retakes else []:
        parts += ["--retake", asked]
    if getattr(args, "no_auto_retakes", False):
        parts += ["--no-auto-retakes"]
    if getattr(args, "no_music", False):
        parts += ["--no-music"]
    if args.until:
        parts += ["--until", args.until]
    if args.project:
        parts += ["--project", str(args.project)]
    return subprocess.list2cmdline(parts) if sys.platform == "win32" else shlex.join(parts)


def _split(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


def _run(args: argparse.Namespace) -> int:
    with KeepAwake():  # to the very end: the last steps of a night make no use of the GPU
        return _command(args)


def _command(args: argparse.Namespace) -> int:
    project = Project.load(args.project) if args.project else Project.find()
    options = Options(chapters=_split(args.chapters), voices=_split(args.voices),
                      retakes=tuple(args.retake or ()), until=args.until,
                      dry_run=args.dry_run,
                      auto_retakes=not args.no_auto_retakes,
                      no_music=args.no_music)  # fmt: skip
    if len(args.volume) > 1:
        from fullcast import produce_queue

        return produce_queue.run(project, args, options)
    progress = Progress()
    try:
        produce(project, args.volume[0], options, progress=progress)
    except BaseException as error:
        step = progress.step or "start"
        again = resume_command(args, retakes=not progress.retakes_asked)
        if isinstance(error, FullcastError):
            print(f"error: {error.render()}", end="; ", file=sys.stderr)
        print(f"produce stopped at step {step}; resume with: {again}", file=sys.stderr)
        if isinstance(error, FullcastError):
            return 1
        raise
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast produce``."""
    parser = subparsers.add_parser(
        "produce", help="volumes from their checked annotations to their m4b (resumable)"
    )
    parser.add_argument("volume", nargs="+",
                        help="volume name, e.g. vol03; several: one after the other, the next "
                        "generating while the one before is finished")  # fmt: skip
    parser.add_argument("--project", help="project folder (default: found from here)")
    parser.add_argument("--chapters", help="only these chapters, comma-separated (no m4b)")
    parser.add_argument("--voices", help="only these voices, comma-separated (no assembly)")
    parser.add_argument("--retake", action="append", metavar="CHAPTER/SEGMENT",
                        help="ask a retake of a line first, e.g. 07/0042 (repeatable)")  # fmt: skip
    parser.add_argument("--no-auto-retakes", action="store_true",
                        help="the retake pass asks no retake; it only says what the audit "
                        "found")  # fmt: skip
    parser.add_argument("--no-music", action="store_true",
                        help="leave the music step out; the book is made of the voice "
                        "alone")  # fmt: skip
    parser.add_argument("--until", choices=STEPS, help="stop after this step")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would run and the takes to make; make nothing")  # fmt: skip
    parser.set_defaults(handler=_run)
