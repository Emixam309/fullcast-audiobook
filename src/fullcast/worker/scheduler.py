"""Runs the lines of one request on one engine: a window of lines in flight, judged in
threads, refused lines sent again with their next seed, each best take stored then answered.

Memory: only the lines in flight hold audio: the take being generated or judged, and every
try that may still be the line's best (one when its tries are transcribed; with tries refused
on their sound left untranscribed, up to one per seed of the line, fallback seeds included).
A stored line keeps its verdicts and nothing else.

Timing, in the worker log (numbers): one ``try timing`` line per judged try (seconds in
the engine, waiting for a judging thread, judging, in the check models, from leaving the
engine to the verdict; ``unheard`` 1 for a try judged without its transcription), one
``transcribed later`` line when tries left untranscribed are transcribed because their line
needs their score (``worker.lines``) and, in ``Stats``, the share of the run the check models
were busy and the share the engine had free sequences while takes waited for a verdict
(starved).
"""

from __future__ import annotations

import json
import statistics
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent import futures
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from fullcast.engine import cache
from fullcast.quality.verdict import clean_tag
from fullcast.worker.lines import Judge, Line, OpFailed, Unheard
from fullcast.worker.log import say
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
# Kept takes waiting to be stored, at most: past it the run loop waits for the oldest store
# (storing is far faster than judging; the bound keeps their audio from piling up).
STORE_BACKLOG = 3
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

    def letters(self, text: str, language: str, *, spoken_numbers: bool = False) -> int: ...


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
    first_verdict_s: float | None = None  # first try judged, accepted or not
    starved_share: float = 0.0  # starved_s / wall_s
    model_calls: int = 0  # calls answered by the check models during the run
    model_busy_s: float = 0.0  # time with at least one check-model call in flight
    model_busy_share: float = 0.0  # model_busy_s / wall_s
    transcribe_s: float = 0.0  # seconds in Whisper (measured in the check-model process)
    embed_s: float = 0.0  # seconds in ECAPA
    unheard: int = 0  # tries refused on their sound or voice, judged without a transcription
    heard_later: int = 0  # of those, transcribed later because their line needed their score


def _log(line: str) -> None:
    say(line)  # whole lines: the run loop and the storing thread both write


class Scheduler:
    """See the module docstring. ``window``: lines in flight (default
    ``WINDOW_PER_SEQUENCE`` times the engine's sequences)."""

    def __init__(self, ctx: Any, engine: SpeechEngine, judge: Judge, backend: Requests,
                 language: str, latents: dict[Path, bytes], *, tick: float = TICK,
                 clock: Callable[[], float] = time.monotonic, window: int | None = None,
                 judges: int = JUDGE_THREADS, options: dict | None = None,
                 log: Callable[[str], None] = _log) -> None:  # fmt: skip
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
        self.options = dict(options or {})  # judging settings, given to the judge with each try
        self.stats = Stats(window=self.window)
        self.paces: dict[str, list[float]] = {}
        self.log = log
        self._last_progress = -1e9
        self._sent_at: dict[futures.Future, float] = {}
        self._timings: dict[futures.Future, dict[str, float]] = {}
        # judging jobs that transcribe untranscribed tries of a line: what to do once done
        # ("": decide the line; else the message of a try that failed: keep the best)
        self._later: dict[futures.Future, str] = {}
        self._heard_again: set[int] = set()  # lines whose late transcription was tried twice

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
        self._started = started
        usage_before = self._usage()
        self._done = done_before
        waiting = deque(lines)
        self._generating: dict[futures.Future, Line] = {}
        self._judging: dict[futures.Future, Line] = {}
        generating, judging = self._generating, self._judging
        pool = futures.ThreadPoolExecutor(self.judges, thread_name_prefix="judge")
        self._pool = pool
        # kept takes are stored (gain measured, written) off this thread: the engine is fed
        # meanwhile; results are sent once stored, as before
        self._storer = futures.ThreadPoolExecutor(1, thread_name_prefix="store")
        self._stores: list[futures.Future] = []
        try:
            self._refill(waiting)
            while generating or judging:
                if ctx.cancelled:
                    self._finish_judging(total, started)
                    break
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
                self._stored(every=False)
        finally:
            for future in generating:
                future.cancel()
            # never wait for a judge here: a hung one would block a cancel
            pool.shutdown(wait=False, cancel_futures=True)
            # the takes already kept are stored before the request ends (seconds at most)
            self._storer.shutdown(wait=True)
            stats.wall_s = round(self.clock() - started, 2)
            self._usage_stats(usage_before)
        self._stored(every=True)
        return stats

    def _stored(self, *, every: bool) -> None:
        """Raise the error of a store that failed (the request fails, as when it stored
        on this thread); forget the stores done."""
        pending = []
        for future in self._stores:
            if every or future.done():
                future.result()
            else:
                pending.append(future)
        self._stores = pending

    def _usage(self) -> Any:
        usage = getattr(self.judge, "usage", None)
        return usage() if usage is not None else None

    def _usage_stats(self, before: Any) -> None:
        """The check models' share of the run, from their usage before and after it."""
        stats = self.stats
        wall = stats.wall_s
        stats.starved_share = round(stats.starved_s / wall, 3) if wall > 0 else 0.0
        after = self._usage()
        if after is None:
            return
        # the check models started or replaced meanwhile: the ones in use count from zero
        replaced = getattr(before, "engine", None) != getattr(after, "engine", None)
        if before is None or replaced or before.calls > after.calls:
            before = type(after)()
        stats.model_calls = after.calls - before.calls
        stats.model_busy_s = round(after.busy_s - before.busy_s, 2)
        stats.model_busy_share = round(stats.model_busy_s / wall, 3) if wall > 0 else 0.0
        for name in ("transcribe", "embed"):
            spent = after.seconds(name) - before.seconds(name)
            setattr(stats, f"{name}_s", round(spent, 2))

    def _finish_judging(self, total: int, started: float) -> None:
        """On a cancel: no new try; takes already being judged are kept if their verdict
        comes within ``CANCEL_GRACE`` (the items in progress finish); a hung judge is left
        behind, never waited for."""
        for future in list(self._generating):
            future.cancel()
        self._generating.clear()
        self._sent_at.clear()
        done, _ = futures.wait(list(self._judging), timeout=CANCEL_GRACE)
        for future in done:
            line = self._judging.pop(future)
            then = self._later.pop(future, None)
            try:
                result = future.result()
            except Exception:  # noqa: BLE001 - not kept, made by the next run
                continue
            if then is None:
                outcome = line.judged(result)
            elif not then:
                outcome = line.finished(result)
            else:
                line.finished(result, decide=False)
                outcome = None
                self._settle(line, then, later=False)
            if outcome:  # None: words still to hear; not kept, made by the next run
                self._keep(line)

    def _send(self, line: Line) -> None:
        future = self.engine.generate(self._request(line))
        self._generating[future] = line
        self._sent_at[future] = self.clock()
        self.stats.tries += 1

    def _refill(self, waiting: deque) -> None:
        while waiting and len(self._generating) + len(self._judging) < self.window:
            self._send(waiting.popleft())

    def _generated(self, line: Line, future: futures.Future) -> None:
        sent = self._sent_at.pop(future, None)
        try:
            samples = future.result()
        except futures.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001 - this line only
            self._settle(line, f"generation failed: {type(exc).__name__}: {exc}")
            return
        out = self.clock()
        rate = self.engine.sample_rate
        timing = {"steps": line.take.steps, "try": len(line.tries) + 1,
                  "engine_s": out - sent if sent is not None else 0.0,
                  "audio_s": len(samples) / rate if rate else 0.0}  # fmt: skip
        info = {**line.info(self.language, self._pace(line.take.voice)), **self.options}
        job = self._pool.submit(self._judge, timing, out, samples, rate, info)
        self._timings[job] = timing
        self._judging[job] = line
        self.stats.most_waiting = max(self.stats.most_waiting, len(self._judging))

    def _judge(self, timing: dict, out: float, samples: Any, rate: int, info: dict) -> Any:
        """The judge, in a judging thread, timed (``timing``: the try's log line)."""
        begun = self.clock()
        timing["queued_s"] = begun - out
        try:
            return self.judge(samples, rate, info)
        finally:
            timing["judge_s"] = self.clock() - begun
            last = getattr(self.judge, "last_timing", None)
            for name, seconds in ((last() if last is not None else None) or {}).items():
                timing[f"{name}_s"] = seconds

    def _log_try(self, timing: dict | None, judged_at: float, out_to_verdict: float | None,
                 accepted: bool | None, *, now: bool = True) -> dict | None:  # fmt: skip
        """Complete a try's timing; log it now, or (``now`` False: the try ends its line)
        once its take is stored, with ``gain_s`` and ``store_s``."""
        if timing is None:
            return None
        if self.stats.first_verdict_s is None:
            self.stats.first_verdict_s = round(judged_at - self._started, 2)
        if out_to_verdict is not None:
            timing["verdict_s"] = out_to_verdict
        timing["accepted"] = -1 if accepted is None else int(accepted)
        if now:
            self._emit(timing)
        return timing

    def _emit(self, timing: dict) -> None:
        shown = {k: round(v, 3) if isinstance(v, float) else v for k, v in timing.items()}
        self.log("try timing " + json.dumps(shown))

    def _judged(self, line: Line, future: futures.Future, total: int, started: float) -> None:
        timing = self._timings.pop(future, None)
        then = self._later.pop(future, None)
        now = self.clock()
        waited = None
        if timing is not None:
            waited = timing.get("queued_s", 0.0) + timing.get("judge_s", 0.0)
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - this line only
            message = f"judging failed: {type(exc).__name__}: {exc}"
            if then is not None:
                if id(line) not in self._heard_again:
                    # once more: the judge replaces check models that died at each call
                    self._heard_again.add(id(line))
                    self._transcribe_later(line, then)
                    return
                self._fail(line, message)  # its best cannot be known: made by the next run
                return
            self._log_try(timing, now, waited, None)
            self._settle(line, message)
            return
        if then is not None:
            self._heard_later(line, result, then, timing, total, started)
            return
        unheard = isinstance(result, Unheard)
        verdict = result.verdict if unheard else result[3]
        if unheard:
            self.stats.unheard += 1
            if timing is not None:
                timing["unheard"] = 1
        timing = self._log_try(timing, now, waited, bool(verdict.accepted), now=False)
        self._decided(line, line.judged(result), timing, total, started)

    def _decided(self, line: Line, outcome: bool | None, timing: dict | None, total: int,
                 started: float) -> None:  # fmt: skip
        """What the line said after a try (``Line.judged``): its next try, transcriptions it
        needs first, or its best to keep."""
        if not outcome:
            if timing is not None:
                self._emit(timing)
            if outcome is None:
                self._transcribe_later(line)
            else:
                self._send(line)
            return
        self._keep(line, timing=timing)
        if self.stats.first_result_s is None:
            self.stats.first_result_s = round(self.clock() - started, 2)
        self.ctx.progress(self._done, total)
        self._last_progress = self.clock()

    def _transcribe_later(self, line: Line, then: str = "") -> None:
        """Transcribe, in a judging thread, the tries the line needs heard (``to_finish``);
        then decide the line (``then`` empty) or keep its best (``then``: why it stopped)."""
        unheard = list(line.to_finish)
        timing: dict = {"steps": line.take.steps, "tries": len(unheard)}
        job = self._pool.submit(self._hear, unheard, timing, self.clock())
        self._timings[job] = timing
        self._later[job] = then
        self._judging[job] = line

    def _hear(self, unheard: list[Unheard], timing: dict, asked: float) -> list:
        begun = self.clock()
        timing["queued_s"] = begun - asked
        results = []
        try:
            for item in unheard:
                results.append(item.finish())
                last = getattr(self.judge, "last_timing", None)
                for name, seconds in ((last() if last is not None else None) or {}).items():
                    timing[f"{name}_s"] = timing.get(f"{name}_s", 0.0) + seconds
        finally:
            timing["judge_s"] = self.clock() - begun
        return results

    def _heard_later(self, line: Line, results: list, then: str, timing: dict | None,
                     total: int, started: float) -> None:  # fmt: skip
        self.stats.heard_later += len(results)
        if timing is not None:
            shown = {k: round(v, 3) if isinstance(v, float) else v for k, v in timing.items()}
            self.log("transcribed later " + json.dumps(shown))
        if then:
            line.finished(results, decide=False)
            self._settle(line, then)
            return
        self._decided(line, line.finished(results), None, total, started)

    def _fail(self, line: Line, message: str) -> None:
        self._done += 1
        self.ctx.item_error(line.take.id, "failed", message)

    def _settle(self, line: Line, message: str, *, later: bool = True) -> None:
        """A try failed: keep the best take already judged, if any, saying why the line
        stopped there; else the line fails. A speech tag behind its carrier whose best take
        gave no clean tag fails too: a stored take is never judged again, and the end of the
        line left in front of the tag would stay in the book; the next run makes it again.
        Tries the best depends on, still untranscribed, are transcribed first (``later``;
        else the line is left to the next run)."""
        needs = line.best_needs()
        if needs:
            if later:
                line.to_finish = needs
                self._transcribe_later(line, then=message)
            return
        best = line.best
        if best is not None and line.take.carrier and not line.alone and not clean_tag(best[3]):
            line.kept()  # not kept: its audio dropped
            message += "; no clean tag cut yet: not kept"
            best = None
        if best is not None:
            self._keep(line, note=message)
        else:
            self._fail(line, message)

    def _keep(self, line: Line, note: str = "", timing: dict | None = None) -> None:
        """The line is done: counted here, its best take stored and answered by the storing
        thread (``_store``)."""
        # stored: only the verdicts stay
        samples, rate, transcript, verdict, distances = line.kept()
        self._done += 1
        t = line.take
        seconds = len(samples) / rate if rate else 0.0
        count = self.backend.letters(
            line.said, self.language, spoken_numbers=bool(self.options.get("spoken_numbers"))
        )
        if count and seconds and verdict.accepted:
            self.paces.setdefault(t.voice, []).append(seconds / count)
        self.stats.lines += 1
        self.stats.audio_s += seconds
        output = TakeOutput(
            output=t.output,
            duration_s=round(seconds, 3),
            sample_rate=rate,
            verdict=verdict,
            attempts=len(line.tries),
            tries=tuple(line.tries),
            tag_alone=line.alone,
            note=note,
        )
        self._stored(every=False)
        while len(self._stores) >= STORE_BACKLOG:
            self._stores.pop(0).result()
        self._stores.append(self._storer.submit(
            self._store, t.id, self.ctx.resolve(t.output), samples, transcript, distances, output,
            timing,
        ))  # fmt: skip

    def _store(self, item: str, path: Path, samples: Any, transcript: Any, distances: Any,
               output: TakeOutput, timing: dict | None) -> None:  # fmt: skip
        """On the storing thread: the take stored (its gain measured, ``engine.cache``), then
        its result sent; the try that ended the line logged with ``gain_s`` and ``store_s``."""
        begun = self.clock()
        measured: dict = {}
        cache.store_take(path, samples, output.sample_rate, transcript, output.verdict,
                         output.attempts, voice_distances=distances, timing=measured,
                         clock=self.clock)  # fmt: skip
        if timing is not None:
            timing["gain_s"] = measured.get("gain_s", 0.0)
            timing["store_s"] = self.clock() - begun
            self._emit(timing)
        self.ctx.result(item, output)
