"""A worker session: one container and its engines serve a whole volume.

On Windows the worker can run without Docker (``fullcast.native``): "container" below is then
the worker's process and all those it started, and nothing needs mounting.

::

    with WorkerSession(project, "vol03") as session:
        for result in session.synthesize(takes):
            ...                                  # each take as soon as it is done
        with session.gpu_released():
            assemble_chapters()                  # CPU only: other GPU jobs may run meanwhile
        for result in session.transcribe(files):
            ...

What the session takes care of:

- **One GPU job at a time.** The GPU lock (``fullcast.gpu``) is taken before the first GPU
  request and held until ``gpu_released``, a pause, or the end of the session.
- **Ops without the GPU** (``OpSpec.gpu`` False: ``cut_audio``, ``encode_m4b``) start the
  worker if needed but never take the lock, never wait for it, and run inside
  ``gpu_released``; a GPU released before stays released. The worker loads no model for
  them, so a ``loading`` phase is not given the longer ``load_timeout``, and the GPU guard
  does not pause them. Everything else holds: the stall limit, stop, pause, a clean end, events. A
  pause during such an op frees the GPU if the session still held it from an earlier GPU
  request, then waits like any pause; with no lock held it only waits.
- **Results one by one.** Each method is a generator of ``ItemResult``; a crash loses only
  the items in progress. Items left unanswered are sent again after a restart.
- **Step counts.** Takes are grouped by diffusion step count; the worker restarts its
  engine between groups, in the same container, and keeps it between two requests of the
  same count (a generation, then its retakes).
- **A stalled engine.** No progress for ``hang_timeout`` (10 min) while work is pending (a
  longer ``load_timeout`` while an engine loads): the container is removed and a new one
  carries on with fewer sequences at a time (at most ``Timings.reduced_sequences``, 4, and
  always fewer than before). A second stall ends the session with ``WorkerHang``.
- **Files outside the project** are mounted one by one, read-only. Give the outside files of
  a whole volume at the start (``outside=``): a path first seen later needs a new mount, so
  the worker restarts. A missing input file fails its own item (``missing_file``), never the
  whole call.
- **Pause and stop** (``build/control.json``), honoured between items: pause finishes the
  items in progress, frees the GPU and waits; stop finishes them and raises
  ``StopRequested`` with every result already given out. During the ``starting`` phase
  (references encoded, the speech engine started: nothing can be interrupted, nothing is
  being made) the worker is removed at once instead, and started again when work resumes.
- **The GPU guard** (``fullcast.gpu_activity``; the machine's switch, ``fullcast guard
  on|off``, or while it was never set a project's ``[gpu] pause_for_games``): another program
  using the GPU (a game) acts like a pause; work resumes after it has been quiet for a while
  (120 s by default). The time is counted as waiting. A guard that cannot see says so once
  (event ``guard_blind``, ``guard`` in the status) and never pauses.
- **A clean end in every case.** On leaving the ``with`` block, normally or by an exception
  (Ctrl+C included), the worker and its container are gone and the lock is free. If the
  host process is killed, the worker sees its input close (or the heartbeat stop) and
  exits; ``--rm`` removes the container.

Worker messages may contain story text: they only ever reach the user through ``details``
(``fullcast.spoilers``). The worker log lives in ``build/private/`` for that reason.
"""

from __future__ import annotations

import dataclasses
import itertools
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any

from fullcast import gpu, machine
from fullcast.container import EXITED, ContainerLauncher, Launcher, WorkerProcess
from fullcast.events import EventLog, Status, read_control
from fullcast.gpu_activity import (
    GB,
    Decision,
    Monitor,
    legacy_notice,
    unreadable_settings_line,
)
from fullcast.native import default_launcher
from fullcast.project import Project
from fullcast.spoilers import FullcastError, Label, is_label
from fullcast.worker import protocol as media_protocol
from fullcast.worker.main import STOP_BOUND
from fullcast.worker.protocol import (
    ERROR_CODES,
    OPS,
    PROTOCOL_VERSION,
    AlignItem,
    AlignParams,
    CutItem,
    CutParams,
    EmbedParams,
    EncodeItem,
    EncodeParams,
    EngineConfig,
    MusicAnalyzeItem,
    MusicAnalyzeParams,
    MusicBeatsItem,
    MusicBeatsParams,
    MusicCandidatesItem,
    MusicCandidatesParams,
    MusicDecodeItem,
    MusicDecodeParams,
    MusicFingerprintItem,
    MusicFingerprintParams,
    MusicHintsItem,
    MusicHintsParams,
    MusicInstrumentsItem,
    MusicInstrumentsParams,
    MusicKnown,
    MusicMoodRef,
    MusicMoodsItem,
    MusicMoodsParams,
    MusicProbeItem,
    MusicProbeParams,
    MusicRecognizeItem,
    MusicRecognizeParams,
    MusicRenderItem,
    MusicRenderParams,
    MusicSpliceItem,
    MusicSpliceParams,
    MusicStructureItem,
    MusicStructureParams,
    MusicVariantsItem,
    MusicVariantsParams,
    OpSpec,
    ProbeOutput,
    ProbeParams,
    ProtocolError,
    Reference,
    SynthesizeParams,
    Take,
    TranscribeParams,
    Voice,
    from_dict,
    to_dict,
)

PathLike = str | PurePath


# -- errors --------------------------------------------------------------------------------


class WorkerError(FullcastError):
    """The worker failed. ``details`` holds what it said, which may contain story text."""


class WorkerStartError(WorkerError):
    pass


class WorkerCrashed(WorkerError):
    pass


class WorkerHang(WorkerError):
    pass


class WorkerRequestError(WorkerError):
    """The worker refused or failed a whole request; ``code`` says why."""

    def __init__(self, message: str, /, code: str = "failed", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.code = code


class StopRequested(FullcastError):
    """``build/control.json`` asked to stop. Every result already given out stands."""


class SessionMisuse(FullcastError):
    """A call the session cannot honour as made (GPU work while the GPU is released...)."""


# -- settings and results ------------------------------------------------------------------


@dataclass(frozen=True)
class Timings:
    """Every delay of the session, in seconds. Tests shrink them."""

    start_timeout: float = 300.0  # container start and Python imports, until "ready"
    hang_timeout: float = 600.0  # no progress while work is pending: the engine has stalled
    load_timeout: float = 1800.0  # the same while an engine loads its models
    heartbeat_interval: float = 5.0
    worker_heartbeat_timeout: float = 60.0  # the worker exits after this long without the host
    tick: float = 0.5  # how often the session looks at control.json, the guard and the clock
    control_poll: float = 2.0
    release_timeout: float = 120.0
    shutdown_timeout: float = STOP_BOUND
    status_interval: float = 1.0
    # max_sequences after a stall: at most this, and always fewer than before (at least 1)
    reduced_sequences: int = 4


@dataclass(frozen=True)
class ItemResult:
    """One item of a request: ``data`` (the op's result class) or an error.

    ``source`` is the object the caller passed (a ``Take``, a file path...). ``error`` is the
    worker's message and may contain story text: show it only through ``details``.
    """

    item: str
    source: Any
    data: Any = None
    error_code: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error_code is None


class _Counts:
    def __init__(self, total: int) -> None:
        self.total = total
        self.done = 0
        self.errors = 0


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _code(value: object) -> str:
    return value if isinstance(value, str) and value in ERROR_CODES else "failed"


# -- the session ---------------------------------------------------------------------------


class WorkerSession:
    """See the module docstring. Use it as a context manager; not thread-safe."""

    def __init__(
        self,
        project: Project,
        volume: str,
        *,
        launcher: Launcher | None = None,
        lock: gpu.GpuLock | None = None,
        guard: Monitor | None = None,
        timings: Timings | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        outside: Iterable[PathLike] = (),
    ) -> None:
        self.project = project
        self.volume = volume
        self.settings = project.volume_settings(volume)  # also checks the volume name
        self.launcher = launcher if launcher is not None else default_launcher(project)
        self.lock = lock if lock is not None else gpu.GpuLock.for_settings(project.gpu)
        self.timings = timings or Timings()
        self.events = EventLog(project)
        self.stopped = False
        # seconds spent waiting, not working: a pause, a game, the GPU lock taken (back);
        # a caller timing the work leaves them out (``engine.generate.make_takes``)
        self.idle_seconds = 0.0
        # a label of the caller's step (``produce.generate``), put before the op in the status
        self.stage: str | None = None
        self.max_sequences = self.settings.max_sequences
        logs = project.private_dir if project.read_up_to is not None else project.build_dir
        self.log_path = logs / "logs" / f"worker-{volume}-{_stamp()}.log"
        # the GPU guard: the machine's switch and thresholds are read at each of its readings
        self.guard = guard if guard is not None else Monitor(project.gpu)
        self._guard_state: str | None = None  # clear, busy or blind; None while it is off
        self._guard_blind: str | None = None  # the reason already reported
        self._clock = clock
        self._sleep = sleep
        self._worker: WorkerProcess | None = None
        self._external: list[Path] = []
        self._mounts_changed = False
        self._released_depth = 0
        self._hang_restarts = 0
        self._engine_steps: int | None = None  # step count of the last synthesis request
        self._in_request = False
        self._draining: str | None = None  # an abandoned request still running in the worker
        self._ids = itertools.count(1)
        self._closed = False
        self._last_status = -1e9
        self._old_signals: dict[int, Any] = {}
        found = []
        for value in outside:  # mounted from the first start; a missing one fails its items later
            path = self._absolute(value)
            inside = path.is_relative_to(project.root)
            if path.exists() and not inside and path not in found:
                found.append(path)
        # a path inside a folder already given goes through that folder's mount: one mount
        # per folder, not one per file (a long command line, slow starts)
        self._external = [
            p for p in found if not any(p != f and p.is_relative_to(f) for f in found)
        ]

    # -- context ---------------------------------------------------------------------------

    def __enter__(self) -> WorkerSession:
        self._catch_signals()
        self.events.emit("session_start", volume=self.volume)
        if legacy_notice(self.project.gpu):
            self.events.emit("guard_project_keys", volume=self.volume)
            _print_legacy_notice(self.project)
        path = machine.settings_path()
        line = unreadable_settings_line(machine.guard_settings(path), path)
        if line is not None:  # guarded with the default rule meanwhile (``guard_active``)
            self.events.emit("guard_settings_unreadable", volume=self.volume)
            print(f"note: {line}", file=sys.stderr)
        note = getattr(self.launcher, "note", None)
        if note is not None:
            print(f"note: {note}", file=sys.stderr)
        return self

    def __exit__(self, exc_type: type | None, exc: BaseException | None, tb: object) -> None:
        try:
            self.close(fast=exc_type is not None and not issubclass(exc_type, StopRequested))
        finally:
            self._restore_signals()

    def close(self, *, fast: bool = False) -> None:
        """End the worker (``fast``: kill it at once) and free the GPU lock. Idempotent."""
        if self._closed:
            return
        self._closed = True
        try:
            if fast:
                self._kill_worker()
            else:
                self._shutdown_worker()
        finally:
            try:
                self._kill_worker()  # whatever happened above, nothing is left behind
            finally:
                self.lock.release()  # even if a second interrupt cuts the line above
            self.events.emit("session_end", volume=self.volume, stopped=self.stopped)
            self._status("stopped" if self.stopped else "idle", force=True)

    # -- GPU work --------------------------------------------------------------------------

    def synthesize(
        self,
        takes: Iterable[Take],
        *,
        language: str = "en",
        voices: Mapping[str, Sequence[PathLike]] | None = None,
        loras: Iterable[PathLike] = (),
        references: Iterable[tuple[PathLike, str]] = (),
        bounds: Mapping[str, tuple[float, str]] | None = None,
    ) -> Iterator[ItemResult]:
        """Synthesize ``takes`` (one line each, all its seeds), grouped by step count. Yields
        one result per take, in completion order.

        Groups run largest first, so that a problem shows early, except that the step count
        of the engine already running goes first: within one call each step count starts
        its engine once, and a next call (retakes) begins with the engine still running.
        The engine also restarts when a request brings references never encoded, or LoRAs
        it has no slot for: give the volume's at the first call. Inside a group, takes of
        one LoRA and one reference follow each other (the engine's prefix cache keeps the
        reference's blocks).

        ``voices`` maps a voice to its reference files (the drift check); ``loras`` lists
        every LoRA folder of the volume, so that the engine has a slot for each from its
        start; ``references`` gives (file, planned hash) of every reference the volume's
        planned takes use, encoded with the first request (another is encoded when a
        request first needs it, stopping the synthesis engine for it). ``bounds``: for a
        voice judged by a drift bound of its own, that bound and the print of the references
        it was computed for (``VolumeBounds.limits``). Path fields may be host paths
        (absolute or project-relative); outputs must be inside the project.
        """
        groups: dict[int, list[Take]] = {}
        sources: dict[str, Any] = {}
        missing: list[ItemResult] = []
        for take in takes:
            if take.id in sources:
                raise SessionMisuse("two takes share one id; ids must be unique per call")
            sources[take.id] = take
            try:
                converted = self._take_for_worker(take)
            except _MissingFile as exc:
                missing.append(_missing(take.id, take, exc))
                continue
            groups.setdefault(take.steps, []).append(converted)
        yield from missing
        shared = self._voices_for_worker(voices or {}, bounds or {})
        folders = []
        for folder in loras:
            try:
                folders.append(self._path_for_worker(folder))
            except _MissingFile:
                continue  # a take using it fails on its own
        given = set()
        for path, sha in references:
            try:
                given.add(Reference(self._path_for_worker(path), sha))
            except _MissingFile:
                continue  # a take using it fails on its own
        given |= {Reference(t.reference, t.ref_sha) for g in groups.values() for t in g}
        every = tuple(sorted(given, key=lambda r: (r.path, r.sha)))
        order = sorted(groups, key=lambda steps: (steps != self._engine_steps, -len(groups[steps])))
        for steps in order:
            group = sorted(groups[steps], key=lambda t: (t.lora or "", t.reference))
            engine = EngineConfig(steps, self.max_sequences, tuple(folders),
                                  self.settings.batch_voice_windows,
                                  self.settings.plausible_word,
                                  self.project.spoken_numbers)  # fmt: skip
            params = SynthesizeParams(engine, tuple(group), language, shared, every)
            self._engine_steps = steps
            yield from self._run("synthesize", params, sources)

    def transcribe(
        self,
        files: Iterable[PathLike],
        language: str | None = None,
        word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Iterator[ItemResult]:
        """Transcribe audio files (results carry ``Transcript``); ``detect_language`` also
        fills the transcript's language probabilities."""
        names, sources, missing = self._files_for_worker(files)
        yield from missing
        if names:
            params = TranscribeParams(tuple(names), language, word_timestamps, detect_language)
            yield from self._run("transcribe", params, sources)

    def align_text(
        self, items: Iterable[AlignItem], language: str | None = None
    ) -> Iterator[ItemResult]:
        """Time each word of a known text in its audio (results carry ``Alignment``)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, audio=audio))
        if converted:
            yield from self._run("align_text", AlignParams(tuple(converted), language), sources)

    def embed(self, files: Iterable[PathLike]) -> Iterator[ItemResult]:
        """Speaker embedding of each file (results carry ``Embedding``)."""
        names, sources, missing = self._files_for_worker(files)
        yield from missing
        if names:
            yield from self._run("embed", EmbedParams(tuple(names)), sources)

    def cut_audio(self, items: Iterable[CutItem]) -> Iterator[ItemResult]:
        """Write windows of recordings as mono WAV files inside the project (results carry
        ``CutAudio``). Sources may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        if converted:
            yield from self._run("cut_audio", CutParams(tuple(converted)), sources)

    def encode_m4b(self, items: Iterable[EncodeItem]) -> Iterator[ItemResult]:
        """Encode books as m4b files inside the project (results carry ``Encoded``), without
        the GPU. Inputs and the cover may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                inputs = tuple(self._path_for_worker(p) for p in item.inputs)
                cover = None if item.cover is None else self._path_for_worker(item.cover)
                measure = tuple(self._path_for_worker(p) for p in item.measure_inputs)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            work = self._path_for_worker(item.work, writable=True)
            converted.append(dataclasses.replace(item, inputs=inputs, cover=cover,
                                                 output=output, work=work,
                                                 measure_inputs=measure))  # fmt: skip
        if converted:
            yield from self._run("encode_m4b", EncodeParams(tuple(converted)), sources)

    def probe(
        self, megabytes: int = 256, use_gpu: bool = True, seconds: float = 0.0
    ) -> ProbeOutput:
        """Diagnostic: hold ``megabytes`` on the GPU in the worker until the GPU is released."""
        params = ProbeParams(megabytes=megabytes, gpu=use_gpu, seconds=seconds)
        for result in self._run("probe", params, {"probe": params}):
            if not result.ok:
                raise WorkerRequestError(
                    "the probe failed", details=result.error, project=self.project
                )
            return result.data
        raise WorkerError("the probe gave no result")  # unreachable: _run yields or raises

    # -- releasing the GPU -----------------------------------------------------------------

    def release_gpu(self) -> None:
        """Stop the worker's engines and free the GPU lock; the container stays.

        Use it before a long step that does not need the GPU, so that another job may use
        it. Costs an engine start on the next GPU call (about 40 s for synthesis), plus the
        wait if another job took the GPU meanwhile. Prefer ``gpu_released``.
        """
        self._check_idle()
        self._release()

    @contextmanager
    def gpu_released(self) -> Iterator[None]:
        """Run a block without the GPU; any GPU call inside it raises ``SessionMisuse`` (an
        op without the GPU, such as ``cut_audio``, runs).

        The GPU is taken again, lazily, by the next GPU call after the block.
        """
        self._check_idle()
        self._release()
        self._released_depth += 1
        try:
            yield
        finally:
            self._released_depth -= 1

    # -- the request loop ------------------------------------------------------------------

    def _check_idle(self) -> None:
        """One request at a time: results of another request must be read or closed first."""
        if self._in_request:
            raise SessionMisuse(
                "another request of this session is still running; read all its results "
                "(or close its generator) before starting a new one or releasing the GPU"
            )

    def _run(self, op: str, params: Any, sources: Mapping[str, Any]) -> Iterator[ItemResult]:
        spec = OPS[op]
        if self._closed:
            raise SessionMisuse("the session is closed")
        self._check_idle()
        pending = {spec.key(item): item for item in spec.items(params)}
        counts = _Counts(len(pending))
        while pending:
            self._honour_control()
            self._ensure_worker(gpu=spec.gpu)
            request = spec.with_items(params, list(pending.values()))
            if isinstance(request, SynthesizeParams):
                engine = dataclasses.replace(request.engine, max_sequences=self.max_sequences)
                request = dataclasses.replace(request, engine=engine)
            request_id = f"r{next(self._ids)}"
            assert self._worker is not None
            if not self._worker.send("request", id=request_id, op=op, params=to_dict(request)):
                self._crashed(len(pending))
            self._status("running", op, counts, force=True)
            self._in_request = True
            try:
                outcome = yield from self._stream(spec, request_id, pending, sources, counts)
            finally:
                self._in_request = False
            if outcome == "done":
                if pending:
                    self._kill_worker()
                    raise WorkerError(
                        "the worker ended a request with {left} items unanswered; log: {log}",
                        left=len(pending),
                        log=self.log_path,
                        project=self.project,
                    )
                return
            if outcome == "hang":
                self._stalled(len(pending))
            elif outcome == "pause":
                self._release()
                self._wait_while_paused()
            elif outcome == "game":
                self._release()
                self._wait_for_guard()
            else:  # "stop"
                self._stop()

    def _stream(
        self,
        spec: OpSpec,
        request_id: str,
        pending: dict[str, Any],
        sources: Mapping[str, Any],
        counts: _Counts,
    ) -> Iterator[ItemResult]:
        """Results of one request until it ends. Returns done, hang, pause, game or stop."""
        t = self.timings
        worker = self._worker
        assert worker is not None
        now = self._clock()
        last_progress, loading, starting = now, False, False
        next_control = now
        cancel: str | None = None
        cancel_sent = False
        try:
            while True:
                now = self._clock()
                if cancel is None and now >= next_control:
                    next_control = now + t.control_poll
                    command = read_control(self.project)
                    if command != "run":
                        cancel = command
                # a game slows no CPU op; the guard reads the GPU once per its interval
                if cancel is None and spec.gpu and self._guard_poll(now).state == "busy":
                    cancel = "game"
                if cancel is not None and not cancel_sent:
                    cancel_sent = True
                    worker.send("cancel", id=request_id)
                    self.events.emit("request_cancel", volume=self.volume, reason=Label(cancel))
                # The speech engine's start and the encoding of references cannot be
                # interrupted, and nothing is made then: the worker is removed. A request
                # whose engine already runs only reads its inputs ("loading"): waited for.
                if cancel and starting and spec.name == "synthesize":
                    worker.note("loading interrupted by " + cancel)
                    self._kill_worker()
                    return cancel
                limit = t.load_timeout if loading else t.hang_timeout
                if now - last_progress > limit:
                    return "hang"
                message = worker.get(t.tick)
                if message is None:
                    continue
                if message is EXITED:
                    self._crashed(len(pending))
                kind, same = message["type"], message.get("id") == request_id
                if kind == "progress" and same:
                    # an op without the GPU loads no model: its silence is never a load
                    loading = spec.gpu and message.get("phase") in ("loading", "starting")
                    starting = loading and message.get("phase") == "starting"
                    last_progress = now
                elif kind in ("result", "item_error") and same:
                    last_progress, loading, starting = now, False, False
                    key = message.get("item")
                    if not isinstance(key, str) or key not in pending:
                        worker.note(f"ignored a {kind} for an unknown item")
                        continue
                    del pending[key]
                    result = self._item_result(spec, key, sources.get(key), message)
                    counts.done += 1
                    counts.errors += 0 if result.ok else 1
                    self._status("running", spec.name, counts)
                    yield result
                    # the time the caller spends on a result is not a stall
                    last_progress = max(last_progress, self._clock())
                elif kind == "done" and same:
                    return cancel or "done"
                elif kind == "error" and (same or message.get("id") is None):
                    code = _code(message.get("code"))
                    raise WorkerRequestError(
                        f"the worker could not run {spec.name} ({code})",
                        code=code,
                        details=str(message.get("message", "")),
                        volume=self.volume,
                        project=self.project,
                    )
                else:
                    worker.note(f"ignored a {kind} message")
        except GeneratorExit:
            self._abandon(request_id)
            raise

    def _item_result(self, spec: OpSpec, key: str, source: Any, message: dict) -> ItemResult:
        if message["type"] == "item_error":
            return ItemResult(
                key, source, error_code=_code(message.get("code")), error=message.get("message")
            )
        try:
            data = from_dict(spec.result, message.get("data"))
        except ProtocolError as exc:
            return ItemResult(key, source, error_code="protocol", error=str(exc))
        return ItemResult(key, source, data=data)

    def _abandon(self, request_id: str) -> None:
        """The caller stopped reading: cancel without waiting (an interrupt must stay quick).

        The worker finishes the item in progress; ``_drain`` reads the end of the request
        before the next one.
        """
        worker = self._worker
        if worker is None or not worker.send("cancel", id=request_id):
            self._kill_worker()
            return
        self._draining = request_id

    def _drain(self) -> bool:
        """Wait for the end of an abandoned request, or remove the worker.

        Returns True if a stop was asked for meanwhile (the worker is then removed at once).
        """
        request_id, self._draining = self._draining, None
        worker = self._worker
        if request_id is None or worker is None:
            return False
        t = self.timings
        deadline = self._clock() + t.hang_timeout
        next_control = self._clock()
        while self._clock() < deadline:
            if self._clock() >= next_control:
                next_control = self._clock() + t.control_poll
                if read_control(self.project) == "stop":
                    self._kill_worker()
                    return True
            message = worker.get(t.tick)
            if message is EXITED:
                break
            if message is not None and message["type"] in ("done", "error"):
                if message.get("id") == request_id:
                    return False
        self._kill_worker()
        return False

    # -- worker lifecycle ------------------------------------------------------------------

    def hold_gpu(self) -> None:
        """Take the GPU lock now, waiting for any other GPU job, without starting the worker.

        Use it to decide what to do once no other job can change it (another ``fullcast
        generate`` of the same volume may have made takes while this one waited).
        """
        self._check_idle()
        self._take_lock()

    def _ensure_worker(self, *, gpu: bool = True) -> None:
        """A running worker for the next request; with ``gpu``, the GPU lock first. An op
        without the GPU never takes the lock, even when it was released before."""
        if gpu:
            self._take_lock()
        if self._drain():
            self._stop()
        worker = self._worker
        if worker is not None and (self._mounts_changed or worker.returncode is not None):
            self._shutdown_worker()
        if self._worker is None:
            self._start_worker()

    def _take_lock(self) -> None:
        if self._released_depth:
            raise SessionMisuse(
                "GPU work was asked for inside gpu_released(); leave the block first"
            )
        while not self.lock.held:
            self._wait_for_guard()
            self._status("waiting_gpu", force=True)
            with self._idle():
                taken = self.lock.acquire(
                    should_abort=lambda: read_control(self.project) == "stop",
                    on_wait=lambda: self.events.emit("gpu_wait", volume=self.volume),
                )
            if not taken:
                self._stop()
            # a program may have started during the wait: its first busy reading is confirmed
            # (or not) before the engine is loaded; a confirmed one frees the lock again
            if self._settle_guard().state == "busy":
                self.lock.release()
                continue
            self.events.emit("gpu_acquired", volume=self.volume)

    def _start_worker(self) -> None:
        t = self.timings
        self._mounts_changed = False
        argv = self.launcher.argv(
            external=tuple(self._external), heartbeat_timeout=t.worker_heartbeat_timeout
        )
        worker = WorkerProcess(argv, self.log_path, t.heartbeat_interval)
        worker.note(f"starting the worker ({len(self._external)} outside paths)")
        started = self._clock()
        self.events.emit("worker_start", volume=self.volume, max_sequences=self.max_sequences)
        self._worker = worker  # recorded first: an interrupt during start() still removes it
        try:
            worker.start()
        except OSError as exc:
            self._worker = None
            raise WorkerStartError(
                getattr(self.launcher, "start_failure", ContainerLauncher.start_failure),
                details=str(exc),
                project=self.project,
            ) from None
        while True:
            if self._clock() - started > t.start_timeout:
                self._kill_worker()
                raise WorkerStartError(
                    "the worker did not answer within {seconds} s; log: {log}",
                    seconds=round(t.start_timeout),
                    log=self.log_path,
                    project=self.project,
                )
            message = worker.get(t.tick)
            if message is None:
                continue
            if message is EXITED:
                code = worker.wait(10)
                tail = self._log_tail()
                self._kill_worker()
                raise WorkerStartError(
                    "the worker exited while starting (exit code {code}); log: {log}",
                    code=-1 if code is None else code,
                    log=self.log_path,
                    details=tail,
                    volume=self.volume,
                    project=self.project,
                )
            if message["type"] != "ready":
                worker.note(f"ignored a {message['type']} message before ready")
                continue
            protocol = message.get("protocol")
            if protocol != PROTOCOL_VERSION:
                self._kill_worker()
                raise WorkerStartError(
                    "the worker speaks protocol {got}, this fullcast speaks {want}",
                    got=protocol if isinstance(protocol, int) else -1,
                    want=PROTOCOL_VERSION,
                    project=self.project,
                )
            self.events.emit(
                "worker_ready", volume=self.volume, seconds=round(self._clock() - started, 1)
            )
            return

    def _release(self) -> None:
        """Engines stopped (no GPU memory left) and the lock freed; the container stays."""
        self._drain()
        worker = self._worker
        if worker is not None and worker.returncode is None:
            if not worker.send("release"):
                self._kill_worker()
            else:
                deadline = self._clock() + self.timings.release_timeout
                while True:
                    message = worker.get(self.timings.tick)
                    if message is EXITED or self._clock() > deadline:
                        self._kill_worker()
                        break
                    if message is not None and message["type"] == "released":
                        if message.get("cuda_initialized"):
                            # its own process would keep GPU memory: only removing it is safe
                            worker.note("the worker process holds a CUDA context: removed")
                            self.events.emit("worker_cuda_leak", volume=self.volume)
                            self._kill_worker()
                        break
        if self.lock.held:
            self.lock.release()
            self.events.emit("gpu_released", volume=self.volume)

    def _shutdown_worker(self) -> None:
        worker = self._worker
        if worker is None:
            return
        if worker.send("shutdown"):
            deadline = self._clock() + self.timings.shutdown_timeout
            while self._clock() < deadline:
                if worker.get(self.timings.tick) is EXITED:
                    break
        worker.close(grace=10)
        self.launcher.cleanup()
        self._worker = None

    def _kill_worker(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.kill()
            self.launcher.cleanup()

    def _crashed(self, left: int) -> None:
        worker = self._worker
        code = worker.wait(10) if worker is not None else None
        tail = self._log_tail()
        self._kill_worker()
        self.events.emit(
            "worker_crash", volume=self.volume, code=-1 if code is None else code, left=left
        )
        raise WorkerCrashed(
            "the worker stopped unexpectedly (exit code {code}) with {left} items left; log: {log}",
            code=-1 if code is None else code,
            left=left,
            log=self.log_path,
            details=tail,
            volume=self.volume,
            project=self.project,
        )

    def _stalled(self, left: int) -> None:
        minutes = round(self.timings.hang_timeout / 60, 1)
        self._kill_worker()  # a stalled engine cannot be trusted to obey: remove it all
        if self._hang_restarts >= 1:
            self.events.emit("worker_hang", volume=self.volume, left=left, again=True)
            raise WorkerHang(
                "the engine made no progress for {minutes} min, again with {sequences} "
                "sequences at a time; stopped with {left} items left. log: {log}",
                minutes=minutes,
                sequences=self.max_sequences,
                left=left,
                log=self.log_path,
                project=self.project,
            )
        self._hang_restarts += 1
        # Strictly fewer sequences, at most reduced_sequences: 6 -> 4, 4 -> 3, 2 -> 1.
        self.max_sequences = max(1, min(self.max_sequences - 1, self.timings.reduced_sequences))
        self.events.emit(
            "worker_hang", volume=self.volume, left=left, max_sequences=self.max_sequences
        )

    def _log_tail(self, lines: int = 40) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])

    # -- control and games -----------------------------------------------------------------

    def _honour_control(self) -> None:
        command = read_control(self.project)
        if command == "stop":
            self._stop()
        if command == "pause":
            self._release()
            self._wait_while_paused()

    @contextmanager
    def _idle(self) -> Iterator[None]:
        """Count the time of the block as waiting (``idle_seconds``), however it ends."""
        started = self._clock()
        try:
            yield
        finally:
            self.idle_seconds += self._clock() - started

    def _wait_while_paused(self) -> None:
        self.events.emit("paused", volume=self.volume)
        self._status("paused", force=True)
        with self._idle():
            while (command := read_control(self.project)) == "pause":
                self._sleep(self.timings.control_poll)
        if command == "stop":
            self._stop()
        self.events.emit("resumed", volume=self.volume)

    def _guard_poll(self, now: float, *, force: bool = False) -> Decision:
        decision = self.guard.poll(now, force=force)
        self._guard_state = None if decision.state == "off" else decision.state
        if decision.state != "blind":
            self._guard_blind = None  # seen again: a later blindness is said again
        elif decision.reason != self._guard_blind:
            self._guard_blind = decision.reason  # said once per reason, never a pause
            self.events.emit(
                "guard_blind",
                volume=self.volume,
                reason=Label(decision.reason or "unknown"),
                details={"message": decision.message},
            )
        return decision

    def _settle_guard(self) -> Decision:
        """The guard's decision once it can be trusted: a reading that may still turn busy
        is confirmed first, a few seconds at most (counted as waiting)."""
        decision = self._guard_poll(self._clock())
        if decision.state == "off":
            return decision
        with self._idle():
            while not self.guard.settled(self._clock()):
                if read_control(self.project) == "stop":
                    self._stop()
                self._sleep(self.guard.interval)
                decision = self._guard_poll(self._clock(), force=True)
                if decision.state == "off":
                    break
        return decision

    def _wait_for_guard(self) -> None:
        """Wait while the guard says another program uses the GPU (counted as waiting)."""
        decision = self._settle_guard()
        if decision.state == "busy":
            with self._idle():
                self._wait_out_guard(decision)

    def _wait_out_guard(self, decision: Decision) -> None:
        process = decision.process
        started = self._clock()
        self.events.emit(
            "guard_paused",
            volume=self.volume,
            pid=process.pid if process else 0,
            percent=round(process.percent, 1) if process else 0.0,
            memory_gb=round(process.memory / GB, 2) if process else 0.0,
            use=Label(_use_label(process.kind) if process else "unknown"),
            details={"program": process.name if process else ""},
        )
        self._status("paused_game", force=True)
        while decision.state == "busy":
            if read_control(self.project) == "stop":
                self._stop()
            self._sleep(self.guard.interval)
            decision = self._guard_poll(self._clock(), force=True)
        self.events.emit(
            "guard_resumed",
            volume=self.volume,
            seconds=round(self._clock() - started, 1),
            switched_off=decision.state == "off",
        )

    def _stop(self) -> None:
        self.stopped = True
        self._release()
        self.events.emit("stopped", volume=self.volume)
        self._status("stopped", force=True)
        raise StopRequested("stopped as asked in {path}", path=self.project.control_path)

    # -- paths -----------------------------------------------------------------------------

    def _absolute(self, value: PathLike) -> Path:
        path = Path(value)
        return Path(os.path.normpath(path if path.is_absolute() else self.project.root / path))

    def _path_for_worker(self, value: PathLike, *, writable: bool = False) -> str:
        root = self.project.root
        path = self._absolute(value)
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            pass
        if writable:
            raise SessionMisuse("{path} is outside the project folder", path=path)
        # The file or folder itself is mounted, never its parent: a file at a drive root would
        # otherwise expose the whole drive. It must exist (Docker would create a folder).
        if not path.exists():
            raise _MissingFile(path)
        for index, mounted in enumerate(self._external):
            if path != mounted and path.is_relative_to(mounted):  # inside a mounted folder
                inner = path.relative_to(mounted).as_posix()
                return f"{self.launcher.external_path(index, mounted)}/{inner}"
        if path not in self._external:
            self._external.append(path)
            self._mounts_changed = self._worker is not None
        return self.launcher.external_path(self._external.index(path), path)

    def _files_for_worker(
        self, files: Iterable[PathLike]
    ) -> tuple[list[str], dict[str, Any], list[ItemResult]]:
        names, sources, missing = [], {}, []
        for value in files:
            try:
                name = self._path_for_worker(value)
            except _MissingFile as exc:
                missing.append(_missing(str(value), value, exc))
                continue
            if name not in sources:
                names.append(name)
                sources[name] = value
        return names, sources, missing

    def _take_for_worker(self, take: Take) -> Take:
        return dataclasses.replace(
            take,
            output=self._path_for_worker(take.output, writable=True),
            reference=self._path_for_worker(take.reference),
            lora=None if take.lora is None else self._path_for_worker(take.lora),
        )

    def _voices_for_worker(
        self,
        voices: Mapping[str, Sequence[PathLike]],
        bounds: Mapping[str, tuple[float, str]] | None = None,
    ) -> tuple[Voice, ...]:
        """Each voice's references that exist, as worker paths (a missing one is left out of
        the drift centre; the lines using it fail on their own), with its drift bound when
        ``bounds`` has one."""
        out = []
        for name, files in voices.items():
            found = []
            for value in files:
                try:
                    found.append(self._path_for_worker(value))
                except _MissingFile:
                    continue
            out.append(Voice(name, tuple(found), *(bounds or {}).get(name, ())))
        return tuple(out)

    # -- status and signals ----------------------------------------------------------------

    def _status(
        self,
        state: str,
        step: str | None = None,
        counts: _Counts | None = None,
        force: bool = False,
    ) -> None:
        now = self._clock()
        if not force and now - self._last_status < self.timings.status_interval:
            return
        self._last_status = now
        if self.stage is not None:  # the caller's own step first: produce.generate:synthesize
            step = self.stage if step is None else f"{self.stage}:{step}"
        self.events.write_status(
            Status(
                state=state,
                step=step,
                volume=self.volume,
                done=counts.done if counts else 0,
                total=counts.total if counts else 0,
                errors=counts.errors if counts else 0,
                guard=self._guard_state,
            )
        )

    def _catch_signals(self) -> None:
        """Ctrl+Break (Windows) and SIGTERM end the session like Ctrl+C: cleanly."""
        if threading.current_thread() is not threading.main_thread():
            return
        for name in ("SIGBREAK", "SIGTERM"):
            number = getattr(signal, name, None)
            if number is not None:
                self._old_signals[number] = signal.signal(number, _interrupt)

    def _restore_signals(self) -> None:
        for number, handler in self._old_signals.items():
            signal.signal(number, handler)
        self._old_signals.clear()

    # -- music ops (lot M) --

    def music_probe(self, items: Iterable[MusicProbeItem]) -> Iterator[ItemResult]:
        """Length, format and tags of track files (results carry ``MusicProbed``), without
        the GPU. Sources may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, source=source))
        if converted:
            yield from self._run("music_probe", MusicProbeParams(tuple(converted)), sources)

    def music_decode(self, items: Iterable[MusicDecodeItem]) -> Iterator[ItemResult]:
        """Canonical decodings of track files, written inside the project (results carry
        ``MusicDecoded``), without the GPU. Sources may be outside the project (give them at
        the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        if converted:
            yield from self._run("music_decode", MusicDecodeParams(tuple(converted)), sources)

    def music_render(self, items: Iterable[MusicRenderItem]) -> Iterator[ItemResult]:
        """Mix chapters from their jobs (results carry ``MusicRendered``), without the GPU.
        Only ``output`` is converted here and must be inside the project; the worker finds
        the job's own paths itself, each under the project root."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, output=output))
        if converted:
            yield from self._run("music_render", MusicRenderParams(tuple(converted)), sources)

    def music_fingerprint(
        self, items: Iterable[MusicFingerprintItem], known: Iterable[MusicKnown] = ()
    ) -> Iterator[ItemResult]:
        """Sound fingerprints of track files, written inside the project, each compared with
        ``known`` and the earlier items (results carry ``MusicFingerprinted``), without the
        GPU. Sources may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        prints = tuple(
            dataclasses.replace(k, path=self._path_for_worker(k.path, writable=True)) for k in known
        )
        if converted:
            params = MusicFingerprintParams(tuple(converted), prints)
            yield from self._run("music_fingerprint", params, sources)

    def music_recognize(
        self,
        items: Iterable[MusicRecognizeItem],
        known: Iterable[MusicKnown],
        tolerant: bool = False,
    ) -> Iterator[ItemResult]:
        """The passages of the ``known`` tracks heard in each media item's sound, written as a cues
        file inside the project (results carry ``MusicRecognized``), without the GPU."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        prints = tuple(
            dataclasses.replace(k, path=self._path_for_worker(k.path, writable=True)) for k in known
        )
        if converted:
            params = MusicRecognizeParams(tuple(converted), prints, tolerant)
            yield from self._run("music_recognize", params, sources)

    def music_beats(self, items: Iterable[MusicBeatsItem]) -> Iterator[ItemResult]:
        """Beats and downbeats of track decodings by the beats model, written inside the
        project (results carry ``MusicBeats``), with the GPU. Every path is in the project."""
        items = [dataclasses.replace(i, source=self._path_for_worker(i.source, writable=True),
                                     output=self._path_for_worker(i.output, writable=True))
                 for i in items]  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            yield from self._run("music_beats", MusicBeatsParams(tuple(items)), sources)

    def music_analyze(self, items: Iterable[MusicAnalyzeItem]) -> Iterator[ItemResult]:
        """The form of track decodings, written under ``build/music/analysis/`` (results carry
        ``MusicAnalyzed``), without the GPU. Every path is in the project."""
        converted = []
        for i in items:
            beats = self._path_for_worker(i.beats, writable=True) if i.beats else ""
            structure = self._path_for_worker(i.structure, writable=True) if i.structure else ""
            converted.append(dataclasses.replace(
                i, source=self._path_for_worker(i.source, writable=True),
                output=self._path_for_worker(i.output, writable=True), beats=beats,
                structure=structure,
            ))  # fmt: skip
        if converted:
            sources = {i.id: i for i in converted}
            yield from self._run("music_analyze", MusicAnalyzeParams(tuple(converted)), sources)

    def music_candidates(self, items: Iterable[MusicCandidatesItem]) -> Iterator[ItemResult]:
        """Transition candidates from the form of track decodings (results carry
        ``MusicCandidates``), without the GPU. The worker finds each spec's ``decoded`` itself,
        under the project root; nothing is written."""
        items = list(items)
        if items:
            sources = {i.id: i for i in items}
            yield from self._run("music_candidates", MusicCandidatesParams(tuple(items)), sources)

    def music_align(self, items: Iterable[media_protocol.MusicAlignItem]) -> Iterator[ItemResult]:
        """Edits of a source measured on its media items (results carry ``MusicAligned``), without
        the GPU. The worker finds each spec's paths itself, under the project root; nothing is
        written."""
        items = list(items)
        if items:
            sources = {i.id: i for i in items}
            params = media_protocol.MusicAlignParams(tuple(items))
            yield from self._run("music_align", params, sources)

    def music_splice(self, items: Iterable[MusicSpliceItem]) -> Iterator[ItemResult]:
        """Listening sounds of transitions, passages of tracks, or checks of kept transitions
        (results carry ``MusicSpliced``), without the GPU. ``output`` ("" for a check) must be
        inside the project; the worker finds the spec's own paths itself, each under the
        project root."""
        converted = [dataclasses.replace(i, output=self._path_for_worker(i.output, writable=True))
                     if i.output else i for i in items]  # fmt: skip
        if converted:
            sources = {i.id: i for i in converted}
            yield from self._run("music_splice", MusicSpliceParams(tuple(converted)), sources)

    def music_structure(self, items: Iterable[MusicStructureItem]) -> Iterator[ItemResult]:
        """Beats, downbeats and labelled segments of track decodings by the structure model,
        written inside the project (results carry ``MusicStructured``), with the GPU. Every
        path is in the project."""
        items = [dataclasses.replace(i, source=self._path_for_worker(i.source, writable=True),
                                     output=self._path_for_worker(i.output, writable=True))
                 for i in items]  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            yield from self._run("music_structure", MusicStructureParams(tuple(items)), sources)

    def music_vocals(self, items: Iterable[media_protocol.MusicVocalsItem]) -> Iterator[ItemResult]:
        """The share of each track that is sung, from its voice separated (results carry
        ``MusicVocals``), without the GPU. Every path is in the project."""
        items = [dataclasses.replace(i, mix=self._path_for_worker(i.mix, writable=True),
                                     voice=self._path_for_worker(i.voice, writable=True))
                 for i in items]  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            params = media_protocol.MusicVocalsParams(tuple(items))
            yield from self._run("music_vocals", params, sources)

    def music_hints(
        self, items: Iterable[MusicHintsItem], known: Iterable[MusicKnown]
    ) -> Iterator[ItemResult]:
        """What can be measured of each track, from its decoding and the chromas (results carry
        ``MusicHinted``), without the GPU. Every path is in the project."""
        items = [dataclasses.replace(
            i, source=self._path_for_worker(i.source, writable=True),
            chroma=self._path_for_worker(i.chroma, writable=True) if i.chroma else "")
            for i in items]  # fmt: skip
        known = tuple(dataclasses.replace(k, path=self._path_for_worker(k.path, writable=True))
                      for k in known)  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            yield from self._run("music_hints", MusicHintsParams(tuple(items), known), sources)

    def music_instruments(self, items: Iterable[MusicInstrumentsItem]) -> Iterator[ItemResult]:
        """Instruments and prints of track decodings by the AudioSet model, written inside the
        project (results carry ``MusicInstrumented``), with the GPU."""
        items = [dataclasses.replace(
            i, source=self._path_for_worker(i.source, writable=True),
            output=self._path_for_worker(i.output, writable=True),
            prints=self._path_for_worker(i.prints, writable=True)) for i in items]  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            params = MusicInstrumentsParams(tuple(items))
            yield from self._run("music_instruments", params, sources)

    def music_variants(
        self, items: Iterable[MusicVariantsItem], known: Iterable[MusicKnown]
    ) -> Iterator[ItemResult]:
        """The tracks holding the melody of each item (results carry ``MusicVaried``), without
        the GPU. Every path is in the project; a ``known`` track may be an item too, and counts
        once it is done (a request sent again after a pause holds the pending items only)."""
        items = [dataclasses.replace(
            i, source=self._path_for_worker(i.source, writable=True),
            melody=self._path_for_worker(i.melody, writable=True)) for i in items]  # fmt: skip
        known = tuple(dataclasses.replace(k, path=self._path_for_worker(k.path, writable=True))
                      for k in known)  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            params = MusicVariantsParams(tuple(items), known)
            yield from self._run("music_variants", params, sources)

    def music_moods(
        self,
        items: Iterable[MusicMoodsItem],
        known: Iterable[MusicKnown],
        references: Iterable[MusicMoodRef],
    ) -> Iterator[ItemResult]:
        """The mood of each window of each item (results carry ``MusicMooded``), from the
        prints ``known`` and the windows of ``references``, without the GPU. Every path is in
        the project."""
        items = [dataclasses.replace(
            i, prints=self._path_for_worker(i.prints, writable=True)) for i in items]  # fmt: skip
        known = tuple(dataclasses.replace(k, path=self._path_for_worker(k.path, writable=True))
                      for k in known)  # fmt: skip
        if items:
            sources = {i.id: i for i in items}
            params = MusicMoodsParams(tuple(items), known, tuple(references))
            yield from self._run("music_moods", params, sources)

    def music_excerpt(
        self, items: Iterable[media_protocol.MusicExcerptItem]
    ) -> Iterator[ItemResult]:
        """Passages of sounds written as FLAC inside the project (results carry
        ``MusicExcerpt``), without the GPU. Sources may be outside the project (give them at
        the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        if converted:
            params = media_protocol.MusicExcerptParams(tuple(converted))
            yield from self._run("music_excerpt", params, sources)

    # -- media ops (lot V) --

    def media_probe(self, files: Iterable[PathLike]) -> Iterator[ItemResult]:
        """The tracks of each media file (results carry ``MediaProbe``), without the GPU.
        Files may be outside the project (give them at the start)."""
        names, sources, missing = self._files_for_worker(files)
        yield from missing
        if names:
            params = media_protocol.MediaProbeParams(tuple(names))
            yield from self._run("media_probe", params, sources)

    def media_extract(self, items: Iterable[media_protocol.ExtractItem]) -> Iterator[ItemResult]:
        """Extract tracks of media files to files inside the project (results carry
        ``Extracted``), without the GPU. Sources may be outside the project (give them at the
        start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, source=source, output=output))
        if converted:
            params = media_protocol.MediaExtractParams(tuple(converted))
            yield from self._run("media_extract", params, sources)

    def media_assemble(self, items: Iterable[media_protocol.AssembleItem]) -> Iterator[ItemResult]:
        """Join slices of recordings into files inside the project (results carry
        ``Assembled``), without the GPU. Slices may be outside the project (give them at the
        start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                slices = tuple(self._path_for_worker(p) for p in item.slices)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, slices=slices, output=output))
        if converted:
            params = media_protocol.MediaAssembleParams(tuple(converted))
            yield from self._run("media_assemble", params, sources)

    def separate(
        self, items: Iterable[media_protocol.SeparateItem], *, separator: str
    ) -> Iterator[ItemResult]:
        """A voice and a rest for windows of recordings, written inside the project (results
        carry ``Separated``), by ``separator`` (one of ``SEPARATORS``), on the GPU. Sources may
        be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                source = self._path_for_worker(item.source)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            voice = self._path_for_worker(item.voice, writable=True)
            rest = self._path_for_worker(item.rest, writable=True)
            converted.append(dataclasses.replace(item, source=source, voice=voice, rest=rest))
        if converted:
            params = media_protocol.SeparateParams(tuple(converted), separator)
            yield from self._run("separate", params, sources)

    def media_transcribe(
        self,
        items: Iterable[media_protocol.TranscribeSlice],
        language: str,
        *,
        detect_language: bool = False,
    ) -> Iterator[ItemResult]:
        """Timed words of windows of recordings, written as JSON inside the project (results
        carry ``TranscribedSlice``), on the GPU; ``detect_language`` also gives the probability
        of ``language``. Recordings may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, audio=audio, output=output))
        if converted:
            params = media_protocol.MediaTranscribeParams(tuple(converted), language,
                                                          detect_language)  # fmt: skip
            yield from self._run("media_transcribe", params, sources)

    def media_clips(
        self,
        items: Iterable[media_protocol.ClipBatch],
        language: str,
        *,
        lead: float,
        tail: float,
        window_seconds: float,
        window_hop: float,
        edge_word: float,
        edge_prob: float,
    ) -> Iterator[ItemResult]:
        """Clips cut from windows of voice tracks, transcribed twice, embedded and measured,
        written inside the project (results carry ``ClipsMade``), on the GPU. Tracks may be
        outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            clips_dir = self._path_for_worker(item.clips_dir, writable=True)
            embeddings = self._path_for_worker(item.embeddings, writable=True)
            converted.append(dataclasses.replace(item, audio=audio, clips_dir=clips_dir,
                                                 embeddings=embeddings))  # fmt: skip
        if converted:
            params = media_protocol.MediaClipsParams(tuple(converted), language, lead, tail,
                                                     window_seconds, window_hop, edge_word,
                                                     edge_prob)  # fmt: skip
            yield from self._run("media_clips", params, sources)

    def media_voices(
        self,
        items: Iterable[media_protocol.VoicesItem],
        *,
        other_voice: float,
        far_from_centre: float,
        centre_drop: float,
    ) -> Iterator[ItemResult]:
        """Each row's clips measured against the centre of its voice, ``row.tsv`` and
        ``centre.json`` written inside the project (results carry ``VoicesDone``), without the
        GPU. Every file is inside the project."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            clips = tuple(
                dataclasses.replace(c, embeddings=self._path_for_worker(c.embeddings,
                                                                        writable=True))
                for c in (*item.clips, *item.loose)
            )  # fmt: skip
            converted.append(dataclasses.replace(
                item,
                clips=clips[: len(item.clips)],
                loose=clips[len(item.clips) :],
                output=self._path_for_worker(item.output, writable=True),
                centre=self._path_for_worker(item.centre, writable=True) if item.centre else "",
                known=self._path_for_worker(item.known, writable=True) if item.known else "",
            ))  # fmt: skip
        if converted:
            params = media_protocol.MediaVoicesParams(tuple(converted), other_voice,
                                                      far_from_centre, centre_drop)  # fmt: skip
            yield from self._run("media_voices", params, sources)

    def media_recordings(
        self,
        items: Iterable[media_protocol.RecordingsItem],
        *,
        parts: int,
        min_part_seconds: float,
        link_db: float,
        floor_weight: float,
        join_db: float,
        join_floor_db: float,
    ) -> Iterator[ItemResult]:
        """Voice tracks measured by parts, or the measured media items of a source grouped by
        recording (results carry ``RecordingsDone``), without the GPU. Every file is inside the
        project."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            media_items = tuple(
                dataclasses.replace(e, spectrum=self._path_for_worker(e.spectrum, writable=True))
                for e in item.media_items
            )
            converted.append(dataclasses.replace(
                item,
                output=self._path_for_worker(item.output, writable=True),
                audio=self._path_for_worker(item.audio, writable=True) if item.audio else "",
                media_items=media_items,
            ))  # fmt: skip
        if converted:
            params = media_protocol.MediaRecordingsParams(
                tuple(converted), parts, min_part_seconds, link_db, floor_weight, join_db,
                join_floor_db,
            )  # fmt: skip
            yield from self._run("media_recordings", params, sources)

    def media_join(self, items: Iterable[media_protocol.JoinItem]) -> Iterator[ItemResult]:
        """The parts of composite references joined with their gaps into files inside the
        project (results carry ``CutAudio``), without the GPU. Parts may be outside the
        project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                parts = tuple(
                    dataclasses.replace(part, source=self._path_for_worker(part.source))
                    for part in item.parts
                )
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            output = self._path_for_worker(item.output, writable=True)
            converted.append(dataclasses.replace(item, parts=parts, output=output))
        if converted:
            params = media_protocol.MediaJoinParams(tuple(converted))
            yield from self._run("media_join", params, sources)

    def media_train_lora(
        self, items: Iterable[media_protocol.TrainMark], settings: media_protocol.TrainSettings
    ) -> Iterator[ItemResult]:
        """One LoRA training run, on the GPU, answered at each mark (results carry
        ``TrainProgress``). The run's folder and the training set are inside the project."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            converted.append(dataclasses.replace(
                item,
                run=self._path_for_worker(item.run, writable=True),
                dataset=self._path_for_worker(item.dataset),
            ))  # fmt: skip
        if converted:
            params = media_protocol.MediaTrainLoraParams(tuple(converted), settings)
            yield from self._run("media_train_lora", params, sources)

    def media_emotion(self, items: Iterable[media_protocol.EmotionItem]) -> Iterator[ItemResult]:
        """The scores of the emotion model for clips (results carry ``EmotionScores``), on the
        GPU. Clips may be outside the project (give them at the start)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, audio=audio))
        if converted:
            params = media_protocol.MediaEmotionParams(tuple(converted))
            yield from self._run("media_emotion", params, sources)

    def force_words(
        self, items: Iterable[media_protocol.ForceItem], language: str
    ) -> Iterator[ItemResult]:
        """Whisper's probability of each word of each reading imposed on each kept take
        (results carry ``ForcedWords``; ``quality.forced``)."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, audio=audio))
        if converted:
            params = media_protocol.ForceParams(tuple(converted), language)
            yield from self._run("force_words", params, sources)

    def phonemes(self, items: Iterable[media_protocol.PhonemeItem]) -> Iterator[ItemResult]:
        """The phonemes heard in each sound (results carry ``PhonemesHeard``;
        ``quality.phonemes``), on the GPU."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, audio=audio))
        if converted:
            params = media_protocol.PhonemeParams(tuple(converted))
            yield from self._run("phonemes", params, sources)

    def voice_distances(
        self,
        items: Iterable[media_protocol.DistanceItem],
        voices: Mapping[str, Sequence[PathLike]],
    ) -> Iterator[ItemResult]:
        """The distances of each kept take to the centre of its voice's references (results
        carry ``VoiceMeasured``; ``quality.voice_drift``), on the GPU. ``voices``: as for
        ``synthesize``."""
        converted, sources = [], {}
        for item in items:
            sources[item.id] = item
            try:
                audio = self._path_for_worker(item.audio)
            except _MissingFile as exc:
                yield _missing(item.id, item, exc)
                continue
            converted.append(dataclasses.replace(item, audio=audio))
        if converted:
            params = media_protocol.DistanceParams(
                tuple(converted), self._voices_for_worker(voices),
                self.settings.batch_voice_windows,
            )  # fmt: skip
            yield from self._run("voice_distances", params, sources)


_NOTICE_SHOWN: set[Path] = set()


def _use_label(kind: str) -> str:
    """A probe's kind of use as an event label: ``3D``, ``C``, ``G``, and ``C+G`` or ``M+C``
    (nvidia-smi pmon) as ``c_g``, ``m_c``; anything else that is no label as ``unknown``."""
    text = re.sub(r"[^a-z0-9_.:-]", "_", kind.strip().lower())
    return text if is_label(text) else "unknown"


def _print_legacy_notice(project: Project) -> None:
    """Say once per process and project what its superseded [gpu] keys still do."""
    if project.root in _NOTICE_SHOWN:
        return
    _NOTICE_SHOWN.add(project.root)
    print(f"note: {legacy_notice(project.gpu)}", file=sys.stderr)


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


class _MissingFile(Exception):
    """An input file outside the project does not exist."""

    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        self.path = path


def _missing(item: str, source: Any, exc: _MissingFile) -> ItemResult:
    return ItemResult(item, source, error_code="missing_file", error=f"{exc.path} does not exist")
