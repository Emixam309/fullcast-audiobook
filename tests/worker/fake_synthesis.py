"""A fake engine image for the synthesis op: no GPU, no model, scores written in advance.

A take's audio is 0.5 s of a constant made from its seed, so the test can tell which try was
kept. ``scores`` maps a text (or a (text, seed) pair) to the score of its takes; the default
is accepted. A score given with reasons, as ``(0.5, ("tag_not_found",))``, carries them.

The engine answers in steps, like a real one: every ``step`` seconds, the oldest
``max_sequences`` requests come out, so generations and verdicts interleave. Every array it
gives is tracked (``alive_arrays``), and so are the takes out of the engine and not judged
yet (``most_unjudged``).
"""

from __future__ import annotations

import gc
import hashlib
import json
import threading
import time
import weakref
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from fullcast.quality.transcript import Transcript, Word
from fullcast.quality.verdict import Reason, Verdict

RATE = 16000


class Tracked(np.ndarray):
    """An array that can be watched with a weak reference."""


class FakeEngine:
    def __init__(self, backend, steps, max_sequences, loras):
        self.backend = backend
        self.steps = steps
        self.max_sequences = max_sequences
        self.loras = list(loras)
        self.sample_rate = RATE
        self.stopped = False
        self.generated = 0
        self._queue: deque = deque()
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def alive(self):
        # die_after=N: the first N requests are answered, then the engine dies once their
        # lines are stored; the others never answer. dead: set by a test at any time
        die = self.backend.die_after
        if self.stopped or self.backend.dead:
            return False
        return die is None or self.backend.stored() < die

    def fits(self, steps, max_sequences, loras):
        return (
            self.alive
            and steps == self.steps
            and max_sequences == self.max_sequences
            and set(loras) <= set(self.loras)
        )

    def generate(self, request):
        future: Future = Future()
        self.generated += 1
        with self.backend.lock:
            self.backend.requests.append(request)
        silent = self.backend.hang or (
            self.backend.die_after is not None and self.generated > self.backend.die_after
        )
        if not silent:
            with self._lock:
                self._queue.append((future, request))
        return future  # a silent engine never answers: stalled or gone

    def _run(self):
        while not self.stopped:
            time.sleep(self.backend.step)
            with self._lock:
                batch = [
                    self._queue.popleft() for _ in range(min(self.max_sequences, len(self._queue)))
                ]
            for future, request in batch:
                if not future.set_running_or_notify_cancel():
                    continue
                if (request.text, request.seed) in self.backend.fail_generation:
                    future.set_exception(RuntimeError("the engine refused this one"))
                    continue
                audio = np.full(RATE // 2, request.seed / 10000, dtype=np.float32).view(Tracked)
                self.backend.watch(audio)
                with self.backend.lock:
                    self.backend.unjudged += 1
                    self.backend.most_unjudged = max(self.backend.most_unjudged,
                                                     self.backend.unjudged)  # fmt: skip
                future.set_result(audio)
            del batch

    def stop(self):
        self.stopped = True
        self.backend.stops += 1


class FakeBackend:
    def __init__(self, scores=None, *, die_after=None, identity_error=None, hang=False,
                 step=0.002, fail_generation=(), fail_judging=(), bad_loras=(),
                 words=False, heard=None):  # fmt: skip
        self.scores = scores or {}
        # words: every transcript carries its words (the text sent); heard: text -> the words
        # heard instead, for the audit
        self.words = words
        self.heard = heard or {}
        self.die_after = die_after
        self.identity_error = identity_error
        self.hang = hang
        self.step = step
        self.fail_generation = set(fail_generation)
        self.fail_judging = set(fail_judging)
        self.bad_loras = set(bad_loras)
        self.dead = False
        self.distances = None  # the voice distances of every verdict
        self.on_judge = None  # called with (text, seed) inside each verdict
        self.requests = []
        self.starts = []
        self.encoded = []
        self.stops = 0
        self.judged = []
        self.counted = []  # (text, spoken_numbers) of each count of letters
        self.unjudged = 0
        self.most_unjudged = 0
        self.lock = threading.Lock()
        self.root: Path | None = None
        self._arrays: list = []

    def watch(self, array):
        with self.lock:
            self._arrays.append(weakref.ref(array))

    def alive_arrays(self) -> int:
        gc.collect()
        with self.lock:
            return sum(ref() is not None for ref in self._arrays)

    def stored(self) -> int:
        if self.root is None:
            return 0
        return len(list((self.root / "build" / "takes").glob("*.transcript.json")))

    def check_identity(self):
        if self.identity_error:
            raise RuntimeError(self.identity_error)

    def prepare(self, source: Path, target: Path):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"prepared:" + source.read_bytes())

    def encode(self, wavs, targets, cancelled):
        for wav, target in zip(wavs, targets, strict=True):
            self.encoded.append(wav)
            target.write_bytes(b"latents:" + hashlib.sha256(wav.read_bytes()).digest())

    def start_engine(self, steps, max_sequences, loras):
        self.starts.append((steps, max_sequences, [str(x) for x in loras]))
        return FakeEngine(self, steps, max_sequences, [str(x) for x in loras])

    def lora_problem(self, folder):
        return "lora_config.json cannot be read" if folder.name in self.bad_loras else None

    def judge(self, worker):
        self.root = worker.root

        def run(samples, rate, info):
            seed = int(round(float(samples[0]) * 10000))
            with self.lock:
                self.unjudged -= 1
                self.judged.append((info["text"], seed, info))
            if self.on_judge is not None:
                self.on_judge(info["text"], seed)
            if (info["text"], seed) in self.fail_judging:
                raise RuntimeError("the check models failed")
            score = self.scores.get((info["text"], seed), self.scores.get(info["text"], 0.95))
            reasons = ()
            if isinstance(score, tuple):
                score, codes = score
                reasons = tuple(Reason(code, 0.0) for code in codes)
            kept = samples.copy().view(Tracked)
            self.watch(kept)
            said = self.heard.get(info["text"], info["text"])
            words = ()
            if self.words or info["text"] in self.heard:
                words = tuple(
                    Word(w, 0.1 * i, 0.1 * i + 0.08, 0.95) for i, w in enumerate(said.split())
                )
            transcript = Transcript(said, info["language"], words)
            return kept, rate, transcript, Verdict(score, reasons), self.distances

        return run

    def request(self, text, latents, reference_text, lora, seed, cfg):
        return SimpleNamespace(
            text=text, latents=latents, reference_text=reference_text, lora=lora, seed=seed,
            cfg=cfg,
        )  # fmt: skip

    def letters(self, text, language, *, spoken_numbers=False):
        self.counted.append((text, spoken_numbers))
        return sum(c.isalpha() for c in text)


def load(path: Path) -> FakeBackend:
    """A backend from a JSON file: {"scores": {text: score}, "die_after": n, "words": true,
    "heard": {text: words heard}}."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return FakeBackend(data.get("scores"), die_after=data.get("die_after"),
                       words=data.get("words", False), heard=data.get("heard"))  # fmt: skip
