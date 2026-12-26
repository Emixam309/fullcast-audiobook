"""The ``music_beats`` op: beats and downbeats of a track by the beats model (with the GPU).

The model (``beat_this``) runs in a child process of the worker, started with ``spawn``, so that
the worker's own process never loads a model nor touches the GPU and ``release`` frees all its
memory. The worker finds the model's folder first (``models.model_dir``: it reads the model
cache, downloads once and checks the pinned checksums, without torch), then gives the child the
path of the weights file only: the model never gets its short name nor a missing path, which
would make it download without a checksum.

``model_dir`` answers in four ways: the folder; ``KeyError`` (the engine image predates the
beats model) becomes ``not_implemented`` with ``REBUILD``; ``OptionalLayerMissing`` does not
apply to the beats model; any ``ModelError`` (weights neither cached nor downloadable, a file
that is not the pinned one) fails the request with its own line, unchanged.

Each item writes ``{"format": 1, "pcm_sha256", "beats": [s...], "downbeats": [s...], "bpm"}``
(seconds; ``pcm_sha256`` the item's: the decoding the file was measured on). A model that finds
no beat writes empty lists and a tempo of 0: the analysis is then ``degraded`` (``no_beats``).
A call that fails fails its item alone; the next item gets a new engine.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker import models
from fullcast.worker.main import OpError
from fullcast.worker.models import ModelError
from fullcast.worker.music_files import OutsideRoot, confined
from fullcast.worker.protocol import MusicBeats

BEATS_MODEL = "beats"
BEATS_FILE = "final0.ckpt"
ENGINE_NAME = "music-beats"
REBUILD = (
    "the beats model is not in this engine image: rebuild the image (docs/developing/engine.md, "
    "section 4)"
)
RATE = 48000  # the canonical decoding; the model resamples it itself
DEVICE = "cuda"
START_POLL = 0.05  # seconds between looks at a start being cancelled
STOP_JOIN = 15.0
KILL_JOIN = 5.0


def checkpoint(model_dir: Callable[[str], str] = models.model_dir) -> Path:
    """The pinned weights file of the beats model, in the folder ``model_dir`` gives."""
    try:
        folder = model_dir(BEATS_MODEL)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    path = Path(folder) / BEATS_FILE
    if not path.is_file():
        raise ModelError(
            f"the {BEATS_MODEL} model folder of the model cache has no {BEATS_FILE}: rebuild "
            "the image (docs/developing/engine.md, section 4)"
        )
    return path


def serve_beats(conn: Any, checkpoint: str, device: str) -> None:
    """The child process: load the model from ``checkpoint`` (a file path), then answer one
    decoding path at a time with its beats and downbeats in seconds. Returns on ``stop`` or
    when the parent is gone."""
    try:
        import beat_this.inference
        import numpy as np

        from fullcast.worker import music_io

        tracker = beat_this.inference.Audio2Beats(
            checkpoint_path=checkpoint, device=device, float16=False, dbn=False
        )
    except Exception:  # noqa: BLE001 - reported to the parent
        conn.send(("error", traceback.format_exc()))
        return
    conn.send(("ready", None))
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message == "stop":
            return
        try:
            samples = music_io.read_pcm16(Path(message))
            signal = np.ascontiguousarray(samples.mean(axis=1) / 32768.0, dtype=np.float32)
            beats, downbeats = tracker(signal, RATE)
            kind, value = "ok", ([float(t) for t in beats], [float(t) for t in downbeats])
        except Exception as exc:  # noqa: BLE001 - one failed call, the engine goes on
            kind, value = "error", f"{type(exc).__name__}: {exc}"
        try:
            conn.send((kind, value))
        except (EOFError, OSError):
            return


class ChildEngine:
    """A model in a child process started with ``spawn`` (the pattern of
    ``models.ModelEngine``): ``serve(conn, *args)`` answers ``("ready", None)`` or
    ``("error", text)``, then one ``("ok", value)`` or ``("error", text)`` per message; ``what``
    names the model in its errors."""

    def __init__(
        self,
        serve: Callable[..., None],
        args: tuple,
        *,
        name: str,
        what: str,
        start_timeout: float = 300.0,
        cancel: threading.Event | None = None,
    ) -> None:
        self._what = what
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(target=serve, args=(child, *args), name=name, daemon=True)
        self._process.start()
        child.close()
        self._lock = threading.Lock()
        self._dead = False
        begun = time.monotonic()
        while not self._conn.poll(START_POLL):
            if cancel is not None and cancel.is_set():
                self._kill()
                raise ModelError(f"the {what} was stopped while it started")
            if time.monotonic() - begun > start_timeout:
                self._kill()
                raise ModelError(f"the {what} did not start")
        try:
            kind, detail = self._conn.recv()
        except (EOFError, OSError):
            self._kill()
            raise ModelError(f"the {what} exited while starting") from None
        if kind != "ready":
            self.stop()
            raise ModelError(f"the {what} failed to start: {detail}")

    @property
    def alive(self) -> bool:
        return not self._dead and self._process.is_alive()

    def call(self, message: Any) -> Any:
        """Send ``message`` to the child; its answer, or ``ModelError``."""
        with self._lock:
            if self._dead:
                raise ModelError(f"the {self._what} stopped")
            try:
                self._conn.send(message)
                kind, value = self._conn.recv()
            except (EOFError, OSError):
                self._dead = True
                raise ModelError(f"the {self._what} stopped") from None
        if kind != "ok":
            raise ModelError(value)
        return value

    def stop(self) -> None:
        """Tell the child to end, wait for it, kill it if it does not."""
        if not self._dead:
            try:
                self._conn.send("stop")
            except OSError:
                pass
            self._process.join(STOP_JOIN)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(KILL_JOIN)
        self._dead = True
        self._conn.close()

    def _kill(self) -> None:
        self._process.kill()
        self._process.join(KILL_JOIN)
        self._dead = True
        self._conn.close()


class BeatsEngine(ChildEngine):
    """The beats model in a child process."""

    def __init__(
        self,
        checkpoint: Path,
        *,
        device: str = DEVICE,
        serve: Callable[..., None] = serve_beats,
        start_timeout: float = 300.0,
        cancel: threading.Event | None = None,
    ) -> None:
        super().__init__(serve, (str(checkpoint), device), name=ENGINE_NAME, what="beats model",
                         start_timeout=start_timeout, cancel=cancel)  # fmt: skip

    def track(self, path: Path) -> tuple[list[float], list[float]]:
        """Beats and downbeats of the decoding at ``path``, in seconds."""
        return self.call(str(path))


def tempo(beats: list[float]) -> float:
    """Beats per minute from the median interval of ``beats``; 0 under two beats."""
    gaps = sorted(b - a for a, b in zip(beats, beats[1:], strict=False) if b > a)
    if not gaps:
        return 0.0
    middle = len(gaps) // 2
    median = gaps[middle] if len(gaps) % 2 else (gaps[middle - 1] + gaps[middle]) / 2
    return round(60.0 / median, 2)


def _write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    partial.write_text(json.dumps(document), encoding="utf-8")
    os.replace(partial, path)


def music_beats(
    ctx: Any,
    params: Any,
    *,
    model_dir: Callable[[str], str] = models.model_dir,
    engine: Callable[..., Any] = BeatsEngine,
) -> None:
    weights = checkpoint(model_dir)  # once per request, before any child starts

    def start() -> Any:
        return engine(weights, cancel=ctx.worker.start_cancel(ENGINE_NAME))

    total = len(params.items)
    current = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source, output = confined(ctx, item.source), confined(ctx, item.output)
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        if current is None or not current.alive:
            ctx.progress(done, total, "loading")
            current = ctx.worker.engine(ENGINE_NAME, start)
        try:
            beats, downbeats = current.track(source)
        except ModelError as exc:  # this track only; a new engine for the next
            ctx.item_error(item.id, "failed", f"{item.id}: {exc}")
            ctx.worker.stop_engine(ENGINE_NAME)
            current = None
            continue
        bpm = tempo(beats)
        document = {"format": 1, "pcm_sha256": item.pcm_sha256, "beats": beats,
                    "downbeats": downbeats, "bpm": bpm}  # fmt: skip
        _write_json(output, document)
        ctx.result(item.id, MusicBeats(item.output, len(beats), len(downbeats), bpm))
    ctx.progress(total, total)
