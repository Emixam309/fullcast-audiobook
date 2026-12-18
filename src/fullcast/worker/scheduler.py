"""Runs the lines of one request on one engine: a window of lines in flight, judged in
threads, refused lines sent again with their next seed, each best take stored then answered.

Memory: only the lines in flight hold audio (at most one take each, generating or waiting
for its verdict, plus the best so far); a stored line keeps its verdicts and nothing else.
"""

from __future__ import annotations

import statistics
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent import futures
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from fullcast.engine import cache
from fullcast.worker.lines import Judge, Line, OpFailed
from fullcast.worker.protocol import TakeOutput

TICK = 0.2  # seconds between looks at cancel and the engine's health
# At most one progress message a second, and only when a take was generated or judged: the
# host takes a long silence for a stalled engine (GPU busy, nothing coming out) and restarts
# it with fewer sequences.
PROGRESS_EVERY = 1.0
# Lines in flight, per engine sequence. Measured on a real chapter (230 takes, 6 sequences,
# every line queued at once): the engine made about two tries a second and one judging
# process cleared about one, so the engine finished the first tries early and then had free
# sequences 52 % of the 16-step group. Four per sequence (24 for 6) keeps the 6 sequences
# busy with 6 more queued behind them while up to 12 takes wait for a verdict, and bounds
# what waits in memory to 24 takes whatever the size of the volume. Judging three takes at
# once (``JUDGE_THREADS``) is what lets that window drain as fast as the engine fills it.
WINDOW_PER_SEQUENCE = 4
# Judging threads: Whisper and ECAPA run one call at a time in the check-model process; the
# pitch tracking, signal checks and tag cuts of other takes run meanwhile in these threads.
JUDGE_THREADS = 3
# On a cancel, seconds given to takes already being judged before the op returns.
CANCEL_GRACE = 2.0


class SpeechEngine(Protocol):
    sample_rate: int
    max_sequences: int

    @property
    def alive(self) -> bool: ...

    def generate(self, request: Any) -> futures.Future: ...

    def fits(self, steps: int, max_sequences: int, loras: Sequence[str]) -> bool: ...

    def stop(self) -> None: ...


class Requests(Protocol):
    def request(self, text: str, latents: bytes, reference_text: str | None,
                lora: str | None, seed: int, cfg: float) -> Any: ...  # fmt: skip

    def letters(self, text: str, language: str) -> int: ...


@dataclass
class Stats:
    lines: int = 0
    tries: int = 0
    audio_s: float = 0.0
    first_result_s: float | None = None
    idle_s: float = 0.0  # nothing in the engine while lines waited for their verdict
    starved_s: float = 0.0  # free sequences in the engine while takes waited for a verdict
    wall_s: float = 0.0
    window: int = 0
    most_waiting: int = 0  # most takes waiting for a verdict at once


class Scheduler:
    """See the module docstring. ``window``: lines in flight (default
    ``WINDOW_PER_SEQUENCE`` times the engine's sequences)."""

    def __init__(self, ctx: Any, engine: SpeechEngine, judge: Judge, backend: Requests,
                 language: str, latents: dict[Path, bytes], *, tick: float = TICK,
                 clock: Callable[[], float] = time.monotonic, window: int | None = None,
                 judges: int = JUDGE_THREADS) -> None:  # fmt: skip
        self.ctx = ctx
        self.engine = engine
        self.judge = judge
        self.backend = backend
        self.language = language
        self.latents = latents
        self.tick = tick
        self.clock = clock
        self.window = window or WINDOW_PER_SEQUENCE * engine.max_sequences
        self.judges = judges
        self.stats = Stats(window=self.window)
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

    def run(self, lines: Sequence[Line], total: int, done_before: int = 0) -> Stats:
        ctx, engine, stats = self.ctx, self.engine, self.stats
        started = self.clock()
        self._done = done_before
        waiting = deque(lines)
        self._generating: dict[futures.Future, Line] = {}
        self._judging: dict[futures.Future, Line] = {}
        generating, judging = self._generating, self._judging
        pool = futures.ThreadPoolExecutor(self.judges, thread_name_prefix="judge")
        self._pool = pool
        try:
            self._refill(waiting)
            while generating or judging:
                if ctx.cancelled:
                    self._finish_judging(total, started)
                    return stats
                if not engine.alive:
                    raise OpFailed("the synthesis engine stopped")
                before = self.clock()
                finished, _ = futures.wait(
                    [*generating, *judging], timeout=self.tick,
                    return_when=futures.FIRST_COMPLETED,
                )  # fmt: skip
                spent = self.clock() - before
                if judging and not generating:
                    stats.idle_s += spent
                if judging and len(generating) < engine.max_sequences:
                    stats.starved_s += spent
                if finished and self.clock() - self._last_progress >= PROGRESS_EVERY:
                    # only on real progress: a stalled engine must look stalled to the host
                    ctx.progress(self._done, total)
                    self._last_progress = self.clock()
                for future in finished:
                    if future in generating:
                        self._generated(generating.pop(future), future)
                    else:
                        self._judged(judging.pop(future), future, total, started)
                del finished
                self._refill(waiting)
        finally:
            for future in generating:
                future.cancel()
            # never wait for a judge here: a hung one would block a cancel
            pool.shutdown(wait=False, cancel_futures=True)
            stats.wall_s = round(self.clock() - started, 2)
        return stats

    def _finish_judging(self, total: int, started: float) -> None:
        """On a cancel: no new try; takes already being judged are kept if their verdict
        comes within ``CANCEL_GRACE`` (the items in progress finish); a hung judge is left
        behind, never waited for."""
        for future in list(self._generating):
            future.cancel()
        self._generating.clear()
        done, _ = futures.wait(list(self._judging), timeout=CANCEL_GRACE)
        for future in done:
            line = self._judging.pop(future)
            try:
                result = future.result()
            except Exception:  # noqa: BLE001 - not kept, made by the next run
                continue
            if line.judged(result):
                self._keep(line)

    def _send(self, line: Line) -> None:
        self._generating[self.engine.generate(self._request(line))] = line
        self.stats.tries += 1

    def _refill(self, waiting: deque) -> None:
        while waiting and len(self._generating) + len(self._judging) < self.window:
            self._send(waiting.popleft())

    def _generated(self, line: Line, future: futures.Future) -> None:
        try:
            samples = future.result()
        except futures.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001 - this line only
            self._settle(line, f"generation failed: {type(exc).__name__}: {exc}")
            return
        info = line.info(self.language, self._pace(line.take.voice))
        job = self._pool.submit(self.judge, samples, self.engine.sample_rate, info)
        self._judging[job] = line
        self.stats.most_waiting = max(self.stats.most_waiting, len(self._judging))

    def _judged(self, line: Line, future: futures.Future, total: int, started: float) -> None:
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - this line only
            self._settle(line, f"judging failed: {type(exc).__name__}: {exc}")
            return
        if not line.judged(result):
            self._send(line)
            return
        self._keep(line)
        if self.stats.first_result_s is None:
            self.stats.first_result_s = round(self.clock() - started, 2)
        self.ctx.progress(self._done, total)
        self._last_progress = self.clock()

    def _settle(self, line: Line, message: str) -> None:
        """A try failed: keep the best take already judged, if any, saying why the line
        stopped there; else the line fails."""
        if line.best is not None:
            self._keep(line, note=message)
        else:
            self._done += 1
            self.ctx.item_error(line.take.id, "failed", message)

    def _keep(self, line: Line, note: str = "") -> None:
        assert line.best is not None
        samples, rate, transcript, verdict = line.best
        line.best = None  # stored: only the verdicts stay
        self._done += 1
        t = line.take
        cache.store_take(self.ctx.resolve(t.output), samples, rate, transcript, verdict,
                         len(line.tries))  # fmt: skip
        seconds = len(samples) / rate if rate else 0.0
        del samples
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
                note=note,
            ),
        )
