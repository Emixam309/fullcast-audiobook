"""The GPU worker's message loop. Runs in the engine container (``python -m fullcast.worker.main``).

Messages are described in ``fullcast.worker.protocol``. This module only needs the standard
library at import time; each op imports its GPU libraries when it first runs.

Rules every engine follows:

- The worker's own process never initialises CUDA. Every model lives in a child process (an
  "engine") registered with ``Worker.add_engine``; ``release`` stops them all, so the GPU
  memory really goes back. ``released`` reports whether this rule was broken.
- Results are sent one by one, as soon as each item is done.
- Progress is sent at least once per item, with phase ``loading`` while a request reads its
  inputs, ``starting`` while references are encoded or the speech engine really starts.

The worker exits on its own when stdin closes, when the host's heartbeat stops, or on
SIGTERM/SIGINT; it stops its engines first. In the container it runs under ``--init``, so
when it exits every process of the container goes with it.
"""

from __future__ import annotations

import argparse
import os
import queue
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, Protocol

import fullcast
from fullcast.worker.log import say
from fullcast.worker.protocol import (
    ERROR_CODES,
    HOST_TYPES,
    OPS,
    PROTOCOL_VERSION,
    ProtocolError,
    decode,
    encode,
    from_dict,
    to_dict,
)

_EOF = object()


class Engine(Protocol):
    """A child process holding models on the GPU."""

    def stop(self) -> None: ...


class OpError(Exception):
    """A request that cannot run; sent to the host as an ``error`` message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code if code in ERROR_CODES else "failed"
        self.message = message


class _Cancelled(Exception):
    """A request cancelled before it started."""


class Channel:
    """The protocol stream. Writes are atomic per message, from any thread."""

    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self.reader = reader
        self.writer = writer
        self._lock = threading.Lock()

    @classmethod
    def from_stdio(cls) -> Channel:
        """Take stdin and stdout for messages, before anything else can print.

        fd 1 then points at stderr, so prints from libraries and child processes never reach
        the protocol. fd 0 points at the null device: child processes must not share the
        message pipe (on Windows, a child starting while a thread reads that pipe hangs).
        """
        sys.stdout.flush()
        protocol_in = os.dup(0)
        protocol_out = os.dup(1)
        os.dup2(2, 1)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        sys.stdout = sys.stderr
        sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115 - lives as long as the process
        return cls(os.fdopen(protocol_in, "rb"), os.fdopen(protocol_out, "wb", buffering=0))

    def send(self, kind: str, **fields: Any) -> None:
        self.write_raw(encode(kind, **fields))

    def write_raw(self, data: bytes) -> None:
        with self._lock:
            self.writer.write(data)
            self.writer.flush()


class RequestContext:
    """What an op handler uses to report progress and results."""

    def __init__(
        self, worker: Worker, request_id: str, cancel: threading.Event | None = None
    ) -> None:
        self.worker = worker
        self.id = request_id
        self.cancel = cancel if cancel is not None else threading.Event()
        self.count = 0
        self._count_lock = threading.Lock()  # results come from several threads

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def progress(self, done: int, total: int, phase: str = "working") -> None:
        self.worker.channel.send("progress", id=self.id, phase=phase, done=done, total=total)

    def result(self, item: str, data: Any) -> None:
        with self._count_lock:
            self.count += 1
        self.worker.channel.send("result", id=self.id, item=item, data=to_dict(data))

    def item_error(self, item: str, code: str, message: str) -> None:
        with self._count_lock:
            self.count += 1
        code = code if code in ERROR_CODES else "failed"
        self.worker.channel.send("item_error", id=self.id, item=item, code=code, message=message)

    def resolve(self, path: str) -> Path:
        """A path from a message, in this worker's file system."""
        return self.worker.resolve(path)


Handler = Callable[[RequestContext, Any], None]


def not_implemented(ctx: RequestContext, params: Any) -> None:
    raise OpError("not_implemented", "this operation is not implemented in this version")


def probe(ctx: RequestContext, params: Any) -> None:
    """Hold a buffer on the GPU (in a child process) until ``release``: checks the plumbing."""
    from fullcast.worker.probe import ProbeEngine

    ctx.progress(0, 1, "loading")
    engine = ProbeEngine(params.megabytes, params.gpu)
    ctx.worker.add_engine(engine)
    ctx.progress(0, 1)
    deadline = time.monotonic() + params.seconds
    while time.monotonic() < deadline and not ctx.cancelled:
        time.sleep(0.05)
    ctx.result("probe", engine.output)


def transcribe(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import checks

    checks.transcribe(ctx, params)


def embed(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import checks

    checks.embed(ctx, params)


def cut_audio(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import audio_cut

    audio_cut.cut_audio(ctx, params)


def encode_m4b(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import m4b_encode

    m4b_encode.encode_m4b(ctx, params)


_BACKENDS: list[Any] = []  # the engine image, set up once per worker


def synthesize(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import synthesis

    if not _BACKENDS:
        _BACKENDS.append(synthesis.NanoBackend())
    try:
        synthesis.synthesize(ctx, params, _BACKENDS[0])
    except synthesis.OpFailed as exc:
        raise OpError("failed", str(exc)) from None


def default_handlers() -> dict[str, Handler]:
    return {
        "synthesize": synthesize,
        "transcribe": transcribe,
        "align_text": not_implemented,
        "embed": embed,
        "cut_audio": cut_audio,
        "encode_m4b": encode_m4b,
        "probe": probe,
        "force_words": force_words,
        "phonemes": phonemes,
        "voice_distances": voice_distances,
        **MUSIC_HANDLERS,
        **MEDIA_HANDLERS,
    }


class Worker:
    """Serves requests from the host until shutdown, end of input or heartbeat loss."""

    def __init__(
        self,
        channel: Channel,
        handlers: dict[str, Handler],
        *,
        root: Path,
        heartbeat_timeout: float = 60.0,
        stop_grace: float = 15.0,
        stop_bound: float | None = None,
        exit_process: Callable[[int], None] = os._exit,
    ) -> None:
        self.channel = channel
        self.handlers = handlers
        self.root = root
        self.heartbeat_timeout = heartbeat_timeout
        self.stop_grace = stop_grace  # an exit asked by a signal or the watchdog
        self.stop_bound = STOP_BOUND if stop_bound is None else stop_bound  # a normal exit
        self._exit_process = exit_process
        self._inbox: queue.Queue[Any] = queue.Queue()
        self._engines: list[Engine] = []
        self._named: dict[str, Engine] = {}
        self._engines_lock = threading.Lock()
        self.request_over = threading.Event()
        self._start_lock = threading.Lock()  # engines start one at a time
        self._start_owner: int | None = None  # the thread holding ``_start_lock`` in engine()
        # the engine starting now, by name: set to ask its start to give up (``start_cancel``)
        self._starting: dict[str, threading.Event] = {}
        # Cancel flags of requests queued or running, by id. The reader registers a request's
        # flag before queuing it, so a cancel that follows its request at once is kept. A
        # cancel sets the flags registered at that moment only, and each flag is removed when
        # its request ends: nothing reaches a later request, nothing accumulates.
        self._cancels: dict[str, list[threading.Event]] = {}
        self._cancels_lock = threading.Lock()
        self._last_host = time.monotonic()
        self._shutdown_seen = False
        self._stopping = threading.Event()  # exit_now began
        self._leaving = threading.Event()  # the normal exit began: the watchdog stands down

    # -- engines ---------------------------------------------------------------------------

    def add_engine(self, engine: Engine) -> None:
        with self._engines_lock:
            self._engines.append(engine)

    def engine(
        self, name: str, start: Callable[[], Engine], reuse: Callable[[Any], bool] | None = None
    ) -> Any:
        """The running engine called ``name``, started with ``start`` if there is none, if it
        died (an engine with ``alive`` False), or if ``reuse`` says it does not fit: the old
        one is stopped first. One start at a time; ``start`` may read ``start_cancel(name)``,
        set when the engine is asked to stop while it starts."""
        with self._start_lock:
            self._start_owner = threading.get_ident()
            try:
                return self._engine(name, start, reuse)
            finally:
                self._start_owner = None

    def _engine(
        self, name: str, start: Callable[[], Engine], reuse: Callable[[Any], bool] | None
    ) -> Any:
        with self._engines_lock:
            found = self._named.get(name)
        if found is not None and getattr(found, "alive", True) and (reuse is None or reuse(found)):
            return found
        if found is not None:
            with self._engines_lock:
                self._named.pop(name, None)
                if found in self._engines:
                    self._engines.remove(found)
            try:
                found.stop()
            except Exception:  # noqa: BLE001 - it is dead already
                say(traceback.format_exc().rstrip())
        with self._engines_lock:
            self._starting[name] = threading.Event()
        try:
            engine = start()
        finally:
            with self._engines_lock:
                self._starting.pop(name, None)
        with self._engines_lock:
            self._engines.append(engine)
            self._named[name] = engine
        return engine

    def must_start(self, name: str, reuse: Callable[[Any], bool] | None = None) -> bool:
        """Whether ``engine(name, …, reuse)`` would start an engine now (none running, a
        dead one, or one ``reuse`` refuses)."""
        with self._engines_lock:
            found = self._named.get(name)
        return (
            found is None
            or not getattr(found, "alive", True)
            or not (reuse is None or reuse(found))
        )

    def start_cancel(self, name: str) -> threading.Event | None:
        """While the engine called ``name`` starts: the event set when it is asked to stop
        (its start then gives up instead of being waited for)."""
        with self._engines_lock:
            return self._starting.get(name)

    def stop_engine(self, name: str) -> None:
        """Stop the engine called ``name``, if any (its GPU memory goes back). One still
        starting is asked to give up first, so that this never waits for its start."""
        with self._engines_lock:
            starting = self._starting.get(name)
        if starting is not None:
            starting.set()
        with self._start_lock:
            with self._engines_lock:
                found = self._named.pop(name, None)
                if found is not None and found in self._engines:
                    self._engines.remove(found)
            if found is not None:
                try:
                    found.stop()
                except Exception:  # noqa: BLE001
                    say(traceback.format_exc().rstrip())

    def stop_engines(self) -> None:
        self.request_over.set()
        with self._engines_lock:
            for starting in self._starting.values():
                starting.set()
        # A concurrent start must finish registering before we take the list; but a signal
        # handled on the thread that is starting an engine must not wait for its own start.
        if self._start_owner == threading.get_ident():
            with self._engines_lock:
                engines, self._engines = self._engines, []
                self._named = {}
        else:
            with self._start_lock, self._engines_lock:
                engines, self._engines = self._engines, []
                self._named = {}
        for engine in reversed(engines):
            try:
                engine.stop()
            except Exception:  # noqa: BLE001 - stop the others whatever happens
                say(traceback.format_exc().rstrip())

    def resolve(self, path: str) -> Path:
        candidate = Path(path)
        return candidate if candidate.is_absolute() else self.root / candidate

    # -- loop ------------------------------------------------------------------------------

    def serve(self) -> int:
        self.channel.send(
            "ready", protocol=PROTOCOL_VERSION, version=fullcast.__version__, pid=os.getpid()
        )
        threading.Thread(target=self._read_loop, name="worker-stdin", daemon=True).start()
        threading.Thread(target=self._watchdog, name="worker-watchdog", daemon=True).start()
        while True:
            message = self._inbox.get()
            if message is _EOF:
                self._stop_for_exit(0)
                return 0
            kind = message["type"]
            if kind == "request":
                self._run_request(message)
            elif kind == "release":
                self.stop_engines()
                self.channel.send("released", cuda_initialized=_cuda_initialized())
            elif kind == "shutdown":
                self._stop_for_exit(0)
                self.channel.send("bye")
                return 0

    def _run_request(self, message: dict) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, str):
            self.channel.send("error", id=None, code="bad_request", message="request without id")
            return
        cancel = message.get("_cancel") or threading.Event()
        self.request_over = threading.Event()
        ctx = RequestContext(self, request_id, cancel)
        try:
            if ctx.cancelled:  # cancelled while queued: never started
                raise _Cancelled
            op = message.get("op")
            spec = OPS.get(op) if isinstance(op, str) else None
            handler = self.handlers.get(op) if spec else None
            if spec is None or handler is None:
                raise OpError("unknown_op", f"unknown operation {op!r}")
            try:
                params = from_dict(spec.params, message.get("params"))
            except ProtocolError as exc:
                raise OpError("bad_request", str(exc)) from None
            handler(ctx, params)
        except _Cancelled:
            pass
        except OpError as exc:
            self.channel.send("error", id=request_id, code=exc.code, message=exc.message)
            return
        except Exception as exc:  # noqa: BLE001 - report, keep serving
            say(traceback.format_exc().rstrip())
            self.channel.send(
                "error", id=request_id, code="failed", message=f"{type(exc).__name__}: {exc}"
            )
            return
        finally:
            self.request_over.set()
            with self._cancels_lock:
                flags = self._cancels.get(request_id, [])
                if cancel in flags:
                    flags.remove(cancel)
                if not flags:
                    self._cancels.pop(request_id, None)
        self.channel.send("done", id=request_id, count=ctx.count, cancelled=ctx.cancelled)

    def _read_loop(self) -> None:
        for line in self.channel.reader:
            self._last_host = time.monotonic()
            if not line.strip():
                continue
            try:
                message = decode(line, allowed=HOST_TYPES)
            except ProtocolError as exc:
                say(f"worker: ignored input line ({exc})")
                continue
            kind = message["type"]
            if kind == "heartbeat":
                continue
            if kind == "cancel":
                cancel_id = message.get("id")
                if not isinstance(cancel_id, str):  # a list or object id cannot name a request
                    say("worker: ignored a cancel without a text id")
                    continue
                with self._cancels_lock:
                    for flag in self._cancels.get(cancel_id, []):  # unknown: ignored
                        flag.set()
                continue
            if kind == "request" and isinstance(message.get("id"), str):
                flag = threading.Event()
                message["_cancel"] = flag
                with self._cancels_lock:
                    self._cancels.setdefault(message["id"], []).append(flag)
            if kind == "shutdown":
                self._shutdown_seen = True
            self._inbox.put(message)
        if self._shutdown_seen:
            self._inbox.put(_EOF)
        else:
            self.exit_now(0, "input closed")

    def _watchdog(self) -> None:
        while not self._stopping.wait(min(1.0, self.heartbeat_timeout / 4)):
            if self._leaving.is_set():  # a normal exit, however long its stop, is not a loss
                return
            silent = time.monotonic() - self._last_host
            if silent > self.heartbeat_timeout:
                self.exit_now(3, f"no message from the host for {silent:.0f} s")

    def exit_now(self, code: int, reason: str) -> None:
        """Stop the engines and end the process at once (the host is gone)."""
        if self._stopping.is_set():
            return
        # Before anything that can block (the log's lock, an engine's stop): a stalled engine
        # may never stop; exit anyway after a grace period (the container's end then takes
        # every process, and its GPU memory, with it).
        self._arm_deadline(code, self.stop_grace)
        self._stopping.set()
        say(f"worker: exiting ({reason})")
        self.stop_engines()
        self.leave(code)

    def _stop_for_exit(self, code: int) -> None:
        """The normal exit's stop: under a deadline no shorter than the longest healthy stop
        (``STOP_BOUND``), so that an engine stopping within its own timeouts is never cut
        short; then the short grace for what is left (``bye``, the diagnostic)."""
        self._arm_deadline(code, self.stop_bound)
        self._leaving.set()
        self.stop_engines()
        self._arm_deadline(code, self.stop_grace)

    def _arm_deadline(self, code: int, seconds: float) -> None:
        """From now on the process ends within ``seconds``, with ``code``, whatever is still
        running (a stalled engine, a finalizer that never returns)."""
        deadline = threading.Timer(seconds, self._exit_process, args=(code,))
        deadline.daemon = True
        deadline.start()

    def leave(self, code: int) -> None:
        """The last step, once the engines are stopped and the deadline armed: what is left
        is released and said (``release_leftovers``, bounded, never raising), then the
        process ends with ``code`` (``os._exit``)."""
        try:
            release_leftovers()
        except BaseException:  # noqa: BLE001 - the exit happens whatever
            pass
        try:
            sys.stderr.flush()
        except Exception:  # noqa: BLE001, S110 - stderr gone
            pass
        self._exit_process(code)


# Seconds the exit's diagnostic of what still holds semaphores may take, all included.
LEFTOVER_BUDGET = 1.0
# The longest a healthy stop of the engines can take at a normal exit, each part bounded by
# its own timeout: the synthesis engine 30 s (``engine.nano.STOP_TIMEOUT``) and 5 s for its
# loop (``LOOP_JOIN``); the check models 2 s for a running call to end
# (``worker.models.STOP_CALL_WAIT``), 15 s to end by themselves (``STOP_JOIN``), 5 s after a
# kill (``KILL_JOIN``); the exit's diagnostic 1 s; plus a margin. The deadline of a normal exit
# is this, kept in step with those constants by a test (``test_worker_main``); measured on the
# card, steady-state stops and pauses freed the GPU lock in 4.2-6.2 s.
STOP_BOUND = 30.0 + 5.0 + 2.0 + 15.0 + 5.0 + LEFTOVER_BUDGET + 10.0
_CONTAINERS = (dict, list, tuple, set, frozenset)


def release_leftovers(budget: float = LEFTOVER_BUDGET,
                      clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
    """Before the worker ends with ``os._exit``: collect the garbage (what stopped engines
    left in reference cycles is freed, the multiprocessing semaphores it owns included), then
    say in the worker log how many semaphores are still held and what holds them.

    The resource tracker reports the semaphores still registered when the worker is gone
    ("There appear to be N leaked semaphore objects"); they are removed by it then, and the
    container's end takes everything anyway: harmless, but worth naming. Never raises, and
    keeps to ``budget`` seconds of its own (a finalizer run by the collection may take longer:
    the exit's deadline, armed before, ends the process anyway). It reads no attribute of the
    objects it looks at: their types only (``type()`` never runs their code)."""
    try:
        _release_leftovers(budget, clock)
    except Exception as exc:  # noqa: BLE001 - a diagnostic never stops the exit
        _say_safely(f"worker: no count of the semaphores left at exit ({type(exc).__name__})")


def _say_safely(text: str) -> None:
    try:
        say(text)
    except Exception:  # noqa: BLE001, S110 - stderr gone: nothing to tell
        pass


def _release_leftovers(budget: float, clock: Callable[[], float]) -> None:
    import gc

    begun = clock()
    gc.collect()
    synchronize = sys.modules.get("multiprocessing.synchronize")
    if synchronize is None:
        return
    kinds = {k for k in vars(synchronize).values()
             if type(k) is type and issubclass(k, synchronize.SemLock)}  # fmt: skip
    held = []
    for n, o in enumerate(gc.get_objects()):
        if n % 4096 == 0 and clock() - begun > budget:
            _say_safely("worker: semaphores left at exit not counted (time budget spent)")
            return
        if type(o) in kinds:
            held.append(o)
    if not held:
        return
    mine: list = [held]  # the diagnostic's own containers: never taken for a holder
    owners = _owners(held, begun, budget, clock, mine)  # each semaphore's holder, if found
    mine.append(owners)
    groups: dict[tuple[str, str], set[int]] = {}
    holders: dict[int, Any] = {}
    mine.append(holders)
    for semaphore in held:
        owner = owners.get(id(semaphore))
        if owner is not None:
            holders[id(owner)] = owner
    tops = list(holders.values())
    mine.append(tops)
    above = _owners(tops, begun, budget, clock, mine) if holders else {}
    unnamed = 0
    for semaphore in held:
        owner = owners.get(id(semaphore))
        if owner is None:
            unnamed += 1
            continue
        top = above.get(id(owner))
        key = (_name(owner), "held by " + _name(top) if top is not None else "holder not found")
        groups.setdefault(key, set()).add(id(owner))
    parts = [f"{len(ids)} {name} {by}" for (name, by), ids in sorted(groups.items())]
    if unnamed:
        parts.append(f"{unnamed} not traced")
    _say_safely(
        f"worker: {len(held)} multiprocessing semaphores still held at exit: "
        + "; ".join(parts)
        + " (the resource tracker reports them as leaked and removes them: harmless)"
    )


def _name(obj: Any) -> str:
    kind = type(obj)
    return f"{kind.__qualname__} ({kind.__module__})"


def _owners(targets: list, begun: float, budget: float, clock: Callable[[], float],
            mine: list) -> dict:  # fmt: skip
    """For each of ``targets`` (by id), the first object found holding it, through at most
    three containers (an instance's dict, a tuple, a list...). One heap scan per level,
    within the budget; unknown ones are left out. ``mine``: the caller's own containers, and
    frames, are never holders."""
    import gc
    import types

    found: dict[int, Any] = {}
    # what holds each object looked at: container -> the target it leads to
    pending = {id(t): id(t) for t in targets}
    objects = list(targets)
    for _ in range(4):
        if not objects or clock() - begun > budget:
            break
        scanned = gc.get_referrers(*objects)
        ids = {id(o) for o in objects}
        reached: list = []
        skip = {id(c) for c in mine} | {id(targets), id(objects), id(found), id(pending),
                                         id(scanned), id(reached)}  # fmt: skip
        for ref in scanned:
            if id(ref) in skip or type(ref) is types.FrameType:
                continue
            target = None
            for referent in gc.get_referents(ref):
                if id(referent) in ids:
                    target = pending.get(id(referent))
                    break
            if target is None or target in found:
                continue
            if type(ref) in _CONTAINERS:
                pending[id(ref)] = target
                reached.append(ref)
            else:
                found[target] = ref
        objects = [r for r in reached if pending[id(r)] not in found]
    return found


def _cuda_initialized() -> bool:
    torch = sys.modules.get("torch")
    try:
        return bool(torch is not None and torch.cuda.is_initialized())
    except Exception:  # noqa: BLE001
        return False


def main(argv: list[str] | None = None, handlers: dict[str, Handler] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fullcast-worker")
    parser.add_argument("--root", default=".", help="project folder in this file system")
    parser.add_argument("--heartbeat-timeout", type=float, default=60.0)
    args = parser.parse_args(argv)
    channel = Channel.from_stdio()
    worker = Worker(
        channel,
        handlers if handlers is not None else default_handlers(),
        root=Path(args.root).resolve(),
        heartbeat_timeout=args.heartbeat_timeout,
    )

    def on_signal(signum: int, frame: object) -> None:
        worker.exit_now(0, f"signal {signum}")

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), on_signal)
    # Every way out goes through ``leave`` (os._exit): a normal interpreter exit with the stdin
    # thread still blocked in a read can crash on Windows.
    code = 1  # an error out of the loop: the code Python itself gives; the host reports
    # "the worker stopped unexpectedly (exit code 1)" with the end of this log
    try:
        code = worker.serve()
    except BaseException:  # noqa: BLE001 - said, then the exit below, whatever it was
        say(traceback.format_exc().rstrip())
        worker._stop_for_exit(code)
    finally:
        worker.leave(code)
    os._exit(code)  # not reached: ``leave`` ends the process


# -- music ops (lot M) --


def music_probe(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_files

    music_files.music_probe(ctx, params)


def music_decode(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_files

    music_files.music_decode(ctx, params)


def music_render(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_render as render

    render.music_render(ctx, params)


def music_fingerprint(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_fingerprint as prints

    prints.music_fingerprint(ctx, params)


def music_recognize(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_recognize as recognize

    recognize.music_recognize(ctx, params)


def music_beats(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_beats as beats

    beats.music_beats(ctx, params)


def music_analyze(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_analyze as analyze

    analyze.music_analyze(ctx, params)


def music_candidates(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_candidates as candidates

    candidates.music_candidates(ctx, params)


def music_structure(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_structure as structure

    structure.music_structure(ctx, params)


MUSIC_HANDLERS: dict[str, Handler] = {
    "music_probe": music_probe,
    "music_decode": music_decode,
    "music_render": music_render,
    "music_fingerprint": music_fingerprint,
    "music_recognize": music_recognize,
    "music_beats": music_beats,
    "music_analyze": music_analyze,
    "music_candidates": music_candidates,
    "music_structure": music_structure,
}


def music_splice(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_splice as splice

    splice.music_splice(ctx, params)


MUSIC_HANDLERS["music_splice"] = music_splice


def music_vocals(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_vocals as vocals

    vocals.music_vocals(ctx, params)


def music_excerpt(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_excerpt as excerpt

    excerpt.music_excerpt(ctx, params)


MUSIC_HANDLERS["music_vocals"] = music_vocals
MUSIC_HANDLERS["music_excerpt"] = music_excerpt


def music_align(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_align as align

    align.music_align(ctx, params)


MUSIC_HANDLERS["music_align"] = music_align


def music_hints(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_hints as hints

    hints.music_hints(ctx, params)


MUSIC_HANDLERS["music_hints"] = music_hints


def music_instruments(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_instruments as heard

    heard.music_instruments(ctx, params)


MUSIC_HANDLERS["music_instruments"] = music_instruments


def music_variants(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_variants as variants

    variants.music_variants(ctx, params)


MUSIC_HANDLERS["music_variants"] = music_variants


def music_moods(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import music_moods as moods

    moods.music_moods(ctx, params)


MUSIC_HANDLERS["music_moods"] = music_moods


# -- media ops (lot V) --


def media_probe(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_files

    media_files.media_probe(ctx, params)


def media_extract(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_files

    media_files.media_extract(ctx, params)


def media_assemble(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_files

    media_files.media_assemble(ctx, params)


def separate(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_separate

    media_separate.separate(ctx, params)


def media_transcribe(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_speech

    media_speech.media_transcribe(ctx, params)


def media_clips(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_speech

    media_speech.media_clips(ctx, params)


def media_voices(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_voices as voices

    voices.media_voices(ctx, params)


def media_recordings(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_recordings as recordings

    recordings.media_recordings(ctx, params)


def media_join(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_files

    media_files.media_join(ctx, params)


def media_emotion(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_emotion as emotion

    emotion.media_emotion(ctx, params)


MEDIA_HANDLERS: dict[str, Handler] = {
    "media_probe": media_probe,
    "media_extract": media_extract,
    "media_assemble": media_assemble,
    "separate": separate,
    "media_transcribe": media_transcribe,
    "media_clips": media_clips,
    "media_voices": media_voices,
    "media_recordings": media_recordings,
    "media_join": media_join,
    "media_emotion": media_emotion,
}


def media_train_lora(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import media_lora

    media_lora.media_train_lora(ctx, params)


MEDIA_HANDLERS["media_train_lora"] = media_train_lora


def force_words(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import checks

    checks.force_words(ctx, params)


def phonemes(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import checks

    checks.phonemes(ctx, params)


def voice_distances(ctx: RequestContext, params: Any) -> None:
    from fullcast.worker import checks

    checks.voice_distances(ctx, params)


if __name__ == "__main__":
    # Started with "-m", this file runs as the module "__main__", a second copy of
    # "fullcast.worker.main": the loop would not catch the "OpError" the op modules import from
    # the latter, and their refusals would lose their code. Run the loop of the imported module.
    from fullcast.worker import main as worker_main

    worker_main.main()
