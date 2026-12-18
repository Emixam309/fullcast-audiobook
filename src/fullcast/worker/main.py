"""The GPU worker's message loop. Runs in the engine container (``python -m fullcast.worker.main``).

Messages are described in ``fullcast.worker.protocol``. This module only needs the standard
library at import time; each op imports its GPU libraries when it first runs.

Rules every engine follows:

- The worker's own process never initialises CUDA. Every model lives in a child process (an
  "engine") registered with ``Worker.add_engine``; ``release`` stops them all, so the GPU
  memory really goes back. ``released`` reports whether this rule was broken.
- Results are sent one by one, as soon as each item is done.
- Progress is sent at least once per item, with phase ``loading`` while an engine starts.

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

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def progress(self, done: int, total: int, phase: str = "working") -> None:
        self.worker.channel.send("progress", id=self.id, phase=phase, done=done, total=total)

    def result(self, item: str, data: Any) -> None:
        self.count += 1
        self.worker.channel.send("result", id=self.id, item=item, data=to_dict(data))

    def item_error(self, item: str, code: str, message: str) -> None:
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
        exit_process: Callable[[int], None] = os._exit,
    ) -> None:
        self.channel = channel
        self.handlers = handlers
        self.root = root
        self.heartbeat_timeout = heartbeat_timeout
        self.stop_grace = stop_grace
        self._exit_process = exit_process
        self._inbox: queue.Queue[Any] = queue.Queue()
        self._engines: list[Engine] = []
        self._named: dict[str, Engine] = {}
        self._engines_lock = threading.Lock()
        self._start_lock = threading.Lock()  # engines start one at a time
        # Cancel flags of requests queued or running, by id. The reader registers a request's
        # flag before queuing it, so a cancel that follows its request at once is kept. A
        # cancel sets the flags registered at that moment only, and each flag is removed when
        # its request ends: nothing reaches a later request, nothing accumulates.
        self._cancels: dict[str, list[threading.Event]] = {}
        self._cancels_lock = threading.Lock()
        self._last_host = time.monotonic()
        self._shutdown_seen = False
        self._stopping = threading.Event()

    # -- engines ---------------------------------------------------------------------------

    def add_engine(self, engine: Engine) -> None:
        with self._engines_lock:
            self._engines.append(engine)

    def engine(
        self, name: str, start: Callable[[], Engine], reuse: Callable[[Any], bool] | None = None
    ) -> Any:
        """The running engine called ``name``, started with ``start`` if there is none, if it
        died (an engine with ``alive`` False), or if ``reuse`` says it does not fit: the old
        one is stopped first. One start at a time."""
        with self._start_lock:
            with self._engines_lock:
                found = self._named.get(name)
            if (
                found is not None
                and getattr(found, "alive", True)
                and (reuse is None or reuse(found))
            ):
                return found
            if found is not None:
                with self._engines_lock:
                    self._named.pop(name, None)
                    if found in self._engines:
                        self._engines.remove(found)
                try:
                    found.stop()
                except Exception:  # noqa: BLE001 - it is dead already
                    traceback.print_exc()
            engine = start()
            with self._engines_lock:
                self._engines.append(engine)
                self._named[name] = engine
            return engine

    def stop_engine(self, name: str) -> None:
        """Stop the engine called ``name``, if any (its GPU memory goes back)."""
        with self._start_lock:
            with self._engines_lock:
                found = self._named.pop(name, None)
                if found is not None and found in self._engines:
                    self._engines.remove(found)
            if found is not None:
                try:
                    found.stop()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()

    def stop_engines(self) -> None:
        with self._engines_lock:
            engines, self._engines = self._engines, []
            self._named = {}
        for engine in reversed(engines):
            try:
                engine.stop()
            except Exception:  # noqa: BLE001 - stop the others whatever happens
                traceback.print_exc()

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
                self.stop_engines()
                return 0
            kind = message["type"]
            if kind == "request":
                self._run_request(message)
            elif kind == "release":
                self.stop_engines()
                self.channel.send("released", cuda_initialized=_cuda_initialized())
            elif kind == "shutdown":
                self.stop_engines()
                self.channel.send("bye")
                return 0

    def _run_request(self, message: dict) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, str):
            self.channel.send("error", id=None, code="bad_request", message="request without id")
            return
        cancel = message.get("_cancel") or threading.Event()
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
            traceback.print_exc()
            self.channel.send(
                "error", id=request_id, code="failed", message=f"{type(exc).__name__}: {exc}"
            )
            return
        finally:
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
                print(f"worker: ignored input line ({exc})", file=sys.stderr, flush=True)
                continue
            kind = message["type"]
            if kind == "heartbeat":
                continue
            if kind == "cancel":
                cancel_id = message.get("id")
                if not isinstance(cancel_id, str):  # a list or object id cannot name a request
                    print("worker: ignored a cancel without a text id", file=sys.stderr, flush=True)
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
            silent = time.monotonic() - self._last_host
            if silent > self.heartbeat_timeout:
                self.exit_now(3, f"no message from the host for {silent:.0f} s")

    def exit_now(self, code: int, reason: str) -> None:
        """Stop the engines and end the process at once (the host is gone)."""
        if self._stopping.is_set():
            return
        self._stopping.set()
        print(f"worker: exiting ({reason})", file=sys.stderr, flush=True)
        # A stalled engine may never stop: exit anyway after a grace period (the container's
        # end then takes every process, and its GPU memory, with it).
        deadline = threading.Timer(self.stop_grace, self._exit_process, args=(code,))
        deadline.daemon = True
        deadline.start()
        self.stop_engines()
        self._exit_process(code)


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
    code = worker.serve()
    # Leave at once: a normal interpreter exit with the stdin thread still blocked in a read
    # can crash on Windows.
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
