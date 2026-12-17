"""The ``synthesize`` op: lines into the engine's queue all at once, each take judged as soon
as it exists, a refused line sent again with its next seed, the best take of each line
stored under its key.

For each request:

1. Every input is checked: a missing file fails its own line (``missing_file``), a
   reference or LoRA whose content differs from the hash the line was planned with fails
   it too (``stale_input``, the file named in the message): never a take of other inputs
   under a good key.
2. References are prepared (``engine.refs``) and encoded once into latents, cached by
   content in ``build/cache/refs``. Encoding needs its own small engine: a running
   synthesis engine is stopped first (only a request bringing new references does that).
3. The synthesis engine starts, or the running one is kept when it fits (same step count
   and sequences, LoRAs among its own); then the check models (Whisper, ECAPA), after it,
   as the engine reserves its share of GPU memory first.
4. ``Scheduler`` runs the lines: seeds in the project's order, then the fallback seeds when
   the best take is poor (``quality.verdict.max_attempts``); a speech tag whose carrier
   never cuts is spoken alone (``quality.verdict.carrier_unusable``). Judging runs in the
   check models' process, from a thread of its own, so that the engine is never waiting on
   it; the time the engine had free sequences while takes waited for their verdict is
   measured and written to the worker log.
5. Each line's best take is stored (``engine.cache.store_take``) before its result is sent.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from concurrent import futures
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from fullcast.engine import cache
from fullcast.engine.keys import FileHashes
from fullcast.quality.verdict import Verdict, carrier_unusable, max_attempts, seed_for
from fullcast.worker.protocol import SynthesizeParams, Take, TakeOutput

ENGINE_NAME = "synthesis"
TICK = 0.2  # seconds between looks at cancel and the engine's health
# At most one progress message a second, and only when a take was generated or judged: the
# host takes a long silence for a stalled engine (GPU busy, nothing coming out) and restarts
# it with fewer sequences.
PROGRESS_EVERY = 1.0


class SpeechEngine(Protocol):
    sample_rate: int
    max_sequences: int

    @property
    def alive(self) -> bool: ...

    def generate(self, request: Any) -> futures.Future: ...

    def fits(self, steps: int, max_sequences: int, loras: Sequence[str]) -> bool: ...

    def stop(self) -> None: ...


# (samples, rate, transcript, verdict) of one judged take: what to keep and why
JudgeResult = tuple[Any, int, Any, Verdict]
Judge = Callable[[Any, int, dict], JudgeResult]


class Backend(Protocol):
    """What the op needs from the engine image; tests give a fake one."""

    def check_identity(self) -> None: ...

    def prepare(self, source: Path, target: Path) -> None: ...

    def encode(self, wavs: Sequence[Path], targets: Sequence[Path]) -> None: ...

    def start_engine(self, steps: int, max_sequences: int, loras: Sequence[Path]) -> Any: ...

    def judge(self, worker: Any) -> Judge: ...

    def request(self, text: str, latents: bytes, reference_text: str | None,
                lora: str | None, seed: int, cfg: float) -> Any: ...  # fmt: skip

    def letters(self, text: str, language: str) -> int: ...


class OpFailed(Exception):
    """The whole request failed (sent as an ``error`` message)."""


# -- one line ---------------------------------------------------------------------------------


@dataclass
class Line:
    take: Take
    reference: Path
    lora: str | None
    references: tuple[str, ...]
    tries: list[Verdict] = field(default_factory=list)
    phase: list[Verdict] = field(default_factory=list)  # tries since the tag went alone
    best: JudgeResult | None = None
    alone: bool = False  # a speech tag spoken without its carrier

    def seed(self) -> int:
        t = self.take
        return seed_for(len(self.phase), t.retake, t.seeds, t.fallback_seeds)

    @property
    def text(self) -> str:
        return self.take.tag_text if self.alone else self.take.text

    @property
    def said(self) -> str:
        """The words of the kept audio, for the voice's pace."""
        t = self.take
        return t.tag_text if t.carrier else (t.original or t.text)

    def info(self, language: str, pace: float | None) -> dict:
        t = self.take
        return {
            "text": self.text,
            "original": t.tag_text if self.alone else (t.original or t.text),
            "carrier": "" if self.alone else t.carrier,
            "tag_text": "" if self.alone else t.tag_text,
            "is_shout": t.is_shout,
            "language": language,
            "voice": t.voice,
            "reference": str(self.reference),
            "references": list(self.references),
            "peaks": t.voice_peaks,
            "pace": pace,
        }

    def _rank(self, verdict: Verdict) -> tuple[bool, float]:
        """A take whose tag was cut out ranks above any uncut one (the end of its line would
        be heard twice in the book), then by score."""
        cut = not (self.take.carrier and not self.alone and "tag_not_found" in verdict.codes)
        return cut, verdict.score

    def judged(self, result: JudgeResult) -> bool:
        """Count one judged try; True when the line is done."""
        verdict = result[3]
        self.tries.append(verdict)
        self.phase.append(verdict)
        if self.best is None or self._rank(verdict) > self._rank(self.best[3]):
            self.best = result
        t = self.take
        if not verdict.accepted and len(self.phase) < max_attempts(
            self.best[3].score, t.seeds, t.fallback_seeds
        ):
            return False
        if t.carrier and not self.alone and carrier_unusable(self.phase):
            # never keep a take whose tag was not cut: its line would be heard twice
            self.alone, self.phase, self.best = True, [], None
            return False
        return True


@dataclass
class Stats:
    lines: int = 0
    tries: int = 0
    audio_s: float = 0.0
    first_result_s: float | None = None
    idle_s: float = 0.0  # nothing in the engine while lines waited for their verdict
    starved_s: float = 0.0  # free sequences in the engine while takes waited for a verdict
    wall_s: float = 0.0


class Scheduler:
    """Runs lines on one engine; see the module docstring."""

    def __init__(self, ctx: Any, engine: SpeechEngine, judge: Judge, backend: Backend,
                 language: str, latents: dict[Path, bytes], *, tick: float = TICK,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self.ctx = ctx
        self.engine = engine
        self.judge = judge
        self.backend = backend
        self.language = language
        self.latents = latents
        self.tick = tick
        self.clock = clock
        self.stats = Stats()
        self.paces: dict[str, list[float]] = {}
        self._last_progress = -1e9

    def _request(self, line: Line) -> Any:
        t = line.take
        return self.backend.request(
            line.text, self.latents[line.reference], t.reference_text, line.lora,
            line.seed(), t.cfg,
        )  # fmt: skip

    def _pace(self, voice: str) -> float | None:
        values = self.paces.get(voice)
        return statistics.median(values) if values else None

    def run(self, lines: list[Line], total: int, done_before: int = 0) -> Stats:
        ctx, engine = self.ctx, self.engine
        started = self.clock()
        done = done_before
        generating: dict[futures.Future, Line] = {}
        judging: dict[futures.Future, Line] = {}
        for line in lines:
            generating[engine.generate(self._request(line))] = line
            self.stats.tries += 1
        pool = futures.ThreadPoolExecutor(1, thread_name_prefix="judge")
        try:
            while generating or judging:
                if ctx.cancelled:
                    return self.stats
                if not engine.alive:
                    raise OpFailed("the synthesis engine stopped")
                before = self.clock()
                finished, _ = futures.wait(
                    [*generating, *judging], timeout=self.tick,
                    return_when=futures.FIRST_COMPLETED,
                )  # fmt: skip
                spent = self.clock() - before
                if judging and not generating:
                    self.stats.idle_s += spent
                if judging and len(generating) < engine.max_sequences:
                    self.stats.starved_s += spent
                if finished and self.clock() - self._last_progress >= PROGRESS_EVERY:
                    # only on real progress: a stalled engine must look stalled to the host
                    ctx.progress(done, total)
                    self._last_progress = self.clock()
                for future in finished:
                    if future in generating:
                        line = generating.pop(future)
                        try:
                            samples = future.result()
                        except futures.CancelledError:
                            continue
                        except Exception as exc:  # noqa: BLE001 - this line only
                            done += 1
                            self._fail(line, f"generation failed: {type(exc).__name__}: {exc}")
                            continue
                        info = line.info(self.language, self._pace(line.take.voice))
                        job = pool.submit(self.judge, samples, engine.sample_rate, info)
                        judging[job] = line
                        continue
                    line = judging.pop(future)
                    try:
                        result = future.result()
                    except Exception as exc:  # noqa: BLE001 - this line only
                        done += 1
                        self._fail(line, f"judging failed: {type(exc).__name__}: {exc}")
                        continue
                    if not line.judged(result):
                        generating[engine.generate(self._request(line))] = line
                        self.stats.tries += 1
                        continue
                    done += 1
                    self._keep(line)
                    if self.stats.first_result_s is None:
                        self.stats.first_result_s = round(self.clock() - started, 2)
                    ctx.progress(done, total)
                    self._last_progress = self.clock()
        finally:
            for future in generating:
                future.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
            self.stats.wall_s = round(self.clock() - started, 2)
        return self.stats

    def _fail(self, line: Line, message: str) -> None:
        self.ctx.item_error(line.take.id, "failed", message)

    def _keep(self, line: Line) -> None:
        assert line.best is not None
        samples, rate, transcript, verdict = line.best
        t = line.take
        cache.store_take(self.ctx.resolve(t.output), samples, rate, transcript, verdict,
                         len(line.tries))  # fmt: skip
        seconds = len(samples) / rate if rate else 0.0
        count = self.backend.letters(line.said, self.language)
        if count and seconds and verdict.accepted:
            self.paces.setdefault(t.voice, []).append(seconds / count)
        self.stats.lines += 1
        self.stats.audio_s += seconds
        self.ctx.result(
            t.id,
            TakeOutput(
                output=t.output,
                duration_s=round(seconds, 3),
                sample_rate=rate,
                verdict=verdict,
                attempts=len(line.tries),
                tries=tuple(line.tries),
                tag_alone=line.alone,
            ),
        )


# -- the op -----------------------------------------------------------------------------------


def _inputs(ctx: Any, params: SynthesizeParams, total: int) -> list[Line]:
    """Lines whose files are there and as planned; the others fail with their own error."""
    hashes = FileHashes(None)
    voices = {v.name: tuple(str(ctx.resolve(r)) for r in v.references) for v in params.voices}
    lines = []
    for take in params.takes:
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
        lines.append(Line(take, reference, str(lora) if lora else None, references))
    return lines


def cache_missing(root: Path, sha: str) -> bool:
    return not cache.reference_latents(root, sha).is_file()


class _Stale(Exception):
    def __init__(self, path: Path, planned: str | None, found: str) -> None:
        super().__init__(
            f"{path} changed since the plan (planned {str(planned)[:12]}, found {found[:12]}); "
            "plan the volume again"
        )


def _latents(ctx: Any, lines: list[Line], backend: Backend, stop_engine: Callable[[], None],
             others: Sequence[Any] = ()) -> tuple[list[Line], dict[Path, bytes]]:  # fmt: skip
    """Latents of every reference of ``lines``, encoded once; lines whose reference cannot be
    prepared fail. ``others``: references of the call's later groups, encoded now too when
    they are as planned (the reference encoder then never starts between two groups)."""
    root = ctx.worker.root
    by_reference: dict[Path, str] = {line.reference: line.take.ref_sha for line in lines}
    hashes = FileHashes(None)
    for other in others:
        path = ctx.resolve(other.path)
        if path not in by_reference and cache_missing(root, other.sha):
            try:
                if path.is_file() and hashes.file(path) == other.sha:
                    by_reference[path] = other.sha
            except OSError:
                continue  # its own lines will say why
    broken: dict[Path, str] = {}
    to_encode: list[tuple[Path, Path]] = []
    for reference, sha in by_reference.items():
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
        stop_engine()  # the encoder and the synthesis engine never share the card
        backend.encode([w for w, _ in to_encode], [t for _, t in to_encode])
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
    lines = _inputs(ctx, params, total)
    worker = ctx.worker
    if lines and not ctx.cancelled:
        lines, latents = _latents(
            ctx, lines, backend, lambda: worker.stop_engine(ENGINE_NAME), params.references
        )
    if not lines or ctx.cancelled:
        return
    config = params.engine
    loras = list(dict.fromkeys([str(ctx.resolve(f)) for f in config.loras]
                               + [line.lora for line in lines if line.lora]))  # fmt: skip
    ctx.progress(0, total, "loading")
    engine = worker.engine(
        ENGINE_NAME,
        lambda: backend.start_engine(config.steps, config.max_sequences, [Path(f) for f in loras]),
        reuse=lambda found: found.fits(config.steps, config.max_sequences, loras),
    )
    judge = backend.judge(worker)
    # loaded: from now on the host's shorter stall watch applies, not the loading one
    ctx.progress(total - len(lines), total)
    scheduler = Scheduler(ctx, engine, judge, backend, params.language, latents)
    stats = scheduler.run(lines, total, done_before=total - len(lines))
    print("synthesis stats " + json.dumps(stats.__dict__), file=sys.stderr, flush=True)


class NanoBackend:
    """The engine image: nano-vllm-voxcpm, the check models, the prepared references."""

    def __init__(self, models_dir: Path | None = None) -> None:
        from fullcast.worker.models import MODELS_DIR

        self.models_dir = models_dir or MODELS_DIR
        self._model_dir: str | None = None
        self._checked = False

    def _model(self) -> str:
        if self._model_dir is None:
            from fullcast.engine.nano import model_folder

            self._model_dir = model_folder(self.models_dir)
        return self._model_dir

    def check_identity(self) -> None:
        if not self._checked:
            from fullcast.engine.nano import apply_runtime_env, check_identity

            apply_runtime_env()
            check_identity()
            self._checked = True

    def prepare(self, source: Path, target: Path) -> None:
        from fullcast.engine.refs import prepare_reference

        prepare_reference(source, target)

    def encode(self, wavs: Sequence[Path], targets: Sequence[Path]) -> None:
        from fullcast.engine.nano import encode_references

        encode_references(self._model(), wavs, targets)

    def start_engine(self, steps: int, max_sequences: int, loras: Sequence[Path]) -> Any:
        from fullcast.engine.nano import NanoEngine

        return NanoEngine(self._model(), steps, max_sequences, loras)

    def judge(self, worker: Any) -> Judge:
        from fullcast.worker.checks import shared_models

        shared_models(worker)  # started now, after the synthesis engine

        def run(samples: Any, rate: int, info: dict) -> JudgeResult:
            # a model engine that died is replaced for the next take
            return shared_models(worker).judge(samples, rate, info)

        return run

    def request(self, text: str, latents: bytes, reference_text: str | None,
                lora: str | None, seed: int, cfg: float) -> Any:  # fmt: skip
        from fullcast.engine.nano import SpeechRequest

        return SpeechRequest(text, latents, reference_text, lora, seed, cfg)

    def letters(self, text: str, language: str) -> int:
        from fullcast.languages import get_language
        from fullcast.quality.take_check import letters

        return letters(text, get_language(language))
