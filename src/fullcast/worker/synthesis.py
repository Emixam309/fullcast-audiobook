"""The ``synthesize`` op: a window of lines in the engine, each take judged as soon as it
exists, a refused line sent again with its next seed, the best take of each line stored
under its key.

For each request:

1. A line whose key is already stored whole is answered from the store without any work
   (``already_made``): another run, or this worker before a restart, made it already.
2. Every input is checked: a missing file fails its own line (``missing_file``), a
   reference or LoRA whose content differs from the hash the line was planned with fails
   it too (``stale_input``, the file named in the message): never a take of other inputs
   under a good key. A LoRA whose settings cannot be read fails its own lines.
3. References are prepared (``engine.refs``) and encoded once into latents, cached by
   content in ``build/cache/refs``; the host sends every reference of the volume with each
   request, and the first encodes those not yet done. Encoding needs its own small engine:
   a running synthesis engine is stopped first (only a request bringing references never
   seen does that).
4. The synthesis engine starts, or the running one is kept when it fits (same step count
   and sequences, LoRAs among its own). The check models (Whisper, ECAPA) start and load
   in a thread as soon as the synthesis engine is up, while it makes its first takes (the
   engine sizes its memory first, as before); a later engine (another step count) starts
   while they are loaded.
5. ``worker.scheduler.Scheduler`` runs the lines: a window of lines in flight, seeds in the
   project's order, the fallback seeds when the best take is poor, a speech tag whose
   carrier never cuts spoken alone, judging in threads (``worker.judging``). The engine can
   still wait on the verdicts: the time it had free sequences while takes waited for one is
   measured and written to the worker log.
6. Each line's best take is stored (``engine.cache.store_take``) before its result is sent.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

from fullcast.engine import cache
from fullcast.engine.keys import FileHashes
from fullcast.quality.transcript import read_take_record
from fullcast.worker.lines import Judge, Line, OpFailed
from fullcast.worker.log import say
from fullcast.worker.nano_backend import NanoBackend
from fullcast.worker.protocol import SynthesizeParams, Take, TakeOutput
from fullcast.worker.scheduler import Requests, Scheduler

__all__ = ["ENGINE_NAME", "Backend", "NanoBackend", "OpFailed", "synthesize"]

ENGINE_NAME = "synthesis"


class Backend(Requests, Protocol):
    """What the op needs from the engine image; tests give a fake one."""

    def check_identity(self) -> None: ...

    def prepare(self, source: Path, target: Path) -> None: ...

    def encode(
        self, wavs: Sequence[Path], targets: Sequence[Path], cancelled: Callable[[], bool]
    ) -> None: ...

    def start_engine(self, steps: int, max_sequences: int, loras: Sequence[Path]) -> Any: ...

    def judge(self, worker: Any) -> Judge: ...

    def lora_problem(self, folder: Path) -> str | None: ...


def _answer_if_made(ctx: Any, take: Take) -> bool:
    """Answer a line already stored whole from the store, without any work."""
    audio = ctx.resolve(take.output)
    record = read_take_record(audio) if audio.is_file() else None
    if record is None or record.verdict is None:
        return False
    from fullcast.engine.wav import read_wav

    try:
        samples, rate = read_wav(audio)
    except (OSError, ValueError):
        return False  # unreadable: made again
    ctx.result(
        take.id,
        TakeOutput(
            output=take.output,
            duration_s=round(len(samples) / rate, 3) if rate else 0.0,
            sample_rate=rate,
            verdict=record.verdict,
            attempts=record.attempts,
            already_made=True,
        ),
    )
    return True


class _Stale(Exception):
    def __init__(self, path: Path, planned: str | None, found: str) -> None:
        super().__init__(
            f"{path} changed since the plan (planned {str(planned)[:12]}, found {found[:12]}); "
            "plan the volume again"
        )


def _inputs(ctx: Any, params: SynthesizeParams) -> list[Line]:
    """Lines to make whose files are there and as planned; the others are answered (made
    already) or fail with their own error."""
    hashes = FileHashes(None)
    voices = {v.name: tuple(str(ctx.resolve(r)) for r in v.references) for v in params.voices}
    bounds = {v.name: (v.drift_max, v.drift_centre) for v in params.voices}
    lines = []
    for take in params.takes:
        if _answer_if_made(ctx, take):
            continue
        reference = ctx.resolve(take.reference)
        lora = ctx.resolve(take.lora) if take.lora else None
        missing = [p for p in (reference, lora) if p is not None and not p.exists()]
        if missing:
            ctx.item_error(take.id, "missing_file", f"{missing[0]} does not exist")
            continue
        try:
            found = hashes.file(reference)
            if found != take.ref_sha:
                raise _Stale(reference, take.ref_sha, found)
            if lora is not None:
                found = hashes.lora(lora)
                if found != take.lora_sha:
                    raise _Stale(lora, take.lora_sha, found)
        except _Stale as stale:
            ctx.item_error(take.id, "stale_input", str(stale))
            continue
        except OSError as exc:
            ctx.item_error(take.id, "failed", f"cannot read {reference}: {exc}")
            continue
        references = voices.get(take.voice, ())
        lines.append(Line(take, reference, str(lora) if lora else None, references,
                          *bounds.get(take.voice, ())))  # fmt: skip
    return lines


def _usable_loras(ctx: Any, lines: list[Line], folders: Sequence[str], backend: Backend
                  ) -> tuple[list[Line], list[str]]:  # fmt: skip
    """LoRA folders whose settings can be read; the lines of the others fail."""
    problems = {folder: backend.lora_problem(Path(folder)) for folder in dict.fromkeys(folders)}
    kept = []
    for line in lines:
        problem = problems.get(line.lora) if line.lora else None
        if problem:
            ctx.item_error(line.take.id, "failed", f"{line.lora}: {problem}")
        else:
            kept.append(line)
    return kept, [folder for folder, problem in problems.items() if not problem]


def _latents(ctx: Any, lines: list[Line], backend: Backend, stop_engine: Callable[[], None],
             others: Sequence[Any] = ()) -> tuple[list[Line], dict[Path, bytes]]:  # fmt: skip
    """Latents of every reference of ``lines``, encoded once; lines whose reference cannot be
    prepared fail. ``others``: the volume's other references, encoded now too when they are
    as planned (the reference encoder then never starts again for this volume)."""
    root = ctx.worker.root
    by_reference: dict[Path, str] = {line.reference: line.take.ref_sha for line in lines}
    hashes = FileHashes(None)
    for other in others:
        path = ctx.resolve(other.path)
        if path not in by_reference and not cache.reference_latents(root, other.sha).is_file():
            try:
                if path.is_file() and hashes.file(path) == other.sha:
                    by_reference[path] = other.sha
            except OSError:
                continue  # its own lines will say why
    broken: dict[Path, str] = {}
    to_encode: list[tuple[Path, Path]] = []
    for reference, sha in by_reference.items():
        if ctx.cancelled:
            return [], {}
        latents = cache.reference_latents(root, sha)
        if latents.is_file():
            continue
        prepared = cache.prepared_reference(root, sha)
        try:
            backend.prepare(reference, prepared)
        except Exception as exc:  # noqa: BLE001 - this reference only
            broken[reference] = f"cannot prepare {reference}: {type(exc).__name__}: {exc}"
            continue
        to_encode.append((prepared, latents))
    if to_encode:
        # nothing can be interrupted from here until the engine runs: the host removes the
        # worker on a stop or a pause
        ctx.progress(0, len(lines), "starting")
        stop_engine()  # the encoder and the synthesis engine never share the card
        backend.encode([w for w, _ in to_encode], [t for _, t in to_encode], lambda: ctx.cancelled)
        if ctx.cancelled:
            return [], {}
    kept = []
    for line in lines:
        if line.reference in broken:
            ctx.item_error(line.take.id, "failed", broken[line.reference])
        else:
            kept.append(line)
    found = {r: cache.reference_latents(root, by_reference[r]).read_bytes()
             for r in {line.reference for line in kept}}  # fmt: skip
    return kept, found


def synthesize(ctx: Any, params: SynthesizeParams, backend: Backend) -> None:
    """The op (module docstring). ``backend``: ``NanoBackend`` in the image."""
    total = len(params.takes)
    ctx.progress(0, total, "loading")
    try:
        backend.check_identity()
    except Exception as exc:  # noqa: BLE001 - the whole request
        raise OpFailed(str(exc)) from None
    lines = _inputs(ctx, params)
    worker = ctx.worker
    config = params.engine
    asked = [str(ctx.resolve(f)) for f in config.loras] + [x.lora for x in lines if x.lora]
    lines, loras = _usable_loras(ctx, lines, asked, backend)
    if lines and not ctx.cancelled:
        lines, latents = _latents(
            ctx, lines, backend, lambda: worker.stop_engine(ENGINE_NAME), params.references
        )
    if not lines or ctx.cancelled:
        return

    def fits(found: Any) -> bool:
        return found.fits(config.steps, config.max_sequences, loras)

    starting = getattr(worker, "must_start", lambda *_: True)(ENGINE_NAME, fits)
    ctx.progress(0, total, "starting" if starting else "loading")
    engine = worker.engine(
        ENGINE_NAME,
        lambda: backend.start_engine(config.steps, config.max_sequences, [Path(f) for f in loras]),
        reuse=fits,
    )
    if ctx.cancelled:
        return
    judge = backend.judge(worker)
    warm_up = getattr(judge, "warm_up", None)
    loading = warm_up() if warm_up is not None else None
    finished = False
    try:
        # loaded: from now on the host's shorter stall watch applies, not the loading one
        ctx.progress(total - len(lines), total)
        options = {"batch_voice_windows": config.batch_voice_windows,
                   "plausible_word": config.plausible_word,
                   "spoken_numbers": config.spoken_numbers}  # fmt: skip
        scheduler = Scheduler(ctx, engine, judge, backend, params.language, latents,
                              options=options)  # fmt: skip
        stats = scheduler.run(lines, total, done_before=total - len(lines))
        finished = not ctx.cancelled
    finally:
        if loading is not None:
            _end_loading(worker, loading, wait=finished)
    say("synthesis stats " + json.dumps(stats.__dict__))


# Seconds a request waits, once its lines are done, for the check models it began loading.
LOADING_WAIT = 120.0
# Seconds a cancelled or failed request waits for the loading thread once its models are
# stopped (the child killed: the load fails at once).
LOADING_STOP_WAIT = 10.0
# Seconds between looks at the clock while waiting for the loading.
LOADING_SLICE = 0.25


def _end_loading(worker: Any, loading: Any, *, wait: bool,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
    """Never leave the check models loading after the request: a release that follows would
    miss a model process still starting, which would then hold the GPU after it is given
    back. Done normally, the request waits for the loading, bounded; cancelled or failed, it
    does not wait for models it will not use: it stops them (the loading then fails at once,
    and a start in progress gives up: ``Worker.stop_engine``), so that a pause or a stop stays
    prompt; a later request starts them again."""
    from fullcast.worker.checks import ENGINE_NAME as CHECKS

    if wait:
        deadline = clock() + LOADING_WAIT
        while loading.is_alive() and clock() < deadline:
            loading.join(LOADING_SLICE)
    if loading.is_alive():
        abort = getattr(loading, "abort", None)
        if abort is not None:
            abort.set()  # not started yet: it never starts them
        worker.stop_engine(CHECKS)
        loading.join(LOADING_STOP_WAIT)
        worker.stop_engine(CHECKS)  # started meanwhile by the loading thread: stopped too
