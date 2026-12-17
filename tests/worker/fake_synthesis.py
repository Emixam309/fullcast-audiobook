"""A fake engine image for the synthesis op: no GPU, no model, scores written in advance.

A take's audio is 0.5 s of a constant made from its seed, so the test can tell which try was
kept. ``scores`` maps a text (or a (text, seed) pair) to the score of its takes; the default
is accepted. A score given with reasons, as ``(0.5, ("tag_not_found",))``, carries them.
"""

from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from fullcast.quality.transcript import Transcript
from fullcast.quality.verdict import Reason, Verdict

RATE = 16000


class FakeEngine:
    def __init__(self, backend, steps, max_sequences, loras):
        self.backend = backend
        self.steps = steps
        self.max_sequences = max_sequences
        self.loras = list(loras)
        self.sample_rate = RATE
        self.stopped = False
        self.generated = 0

    @property
    def alive(self):
        # die_after=N: the first N requests are answered, then the engine dies once their
        # lines are stored; the others never answer
        die = self.backend.die_after
        return not self.stopped and (die is None or self.backend.stored() < die)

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
        if self.backend.hang or (
            self.backend.die_after is not None and self.generated > self.backend.die_after
        ):
            return future  # never answers: the engine is stalled or gone
        future.set_result(np.full(RATE // 2, request.seed / 10000, dtype=np.float32))
        return future

    def stop(self):
        self.stopped = True
        self.backend.stops += 1


class FakeBackend:
    def __init__(self, scores=None, *, die_after=None, identity_error=None, hang=False):
        self.scores = scores or {}
        self.die_after = die_after
        self.hang = hang
        self.identity_error = identity_error
        self.requests = []
        self.starts = []
        self.encoded = []
        self.stops = 0
        self.judged = []
        self.lock = threading.Lock()
        self.root: Path | None = None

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

    def encode(self, wavs, targets):
        for wav, target in zip(wavs, targets, strict=True):
            self.encoded.append(wav)
            target.write_bytes(b"latents:" + hashlib.sha256(wav.read_bytes()).digest())

    def start_engine(self, steps, max_sequences, loras):
        self.starts.append((steps, max_sequences, [str(x) for x in loras]))
        return FakeEngine(self, steps, max_sequences, [str(x) for x in loras])

    def judge(self, worker):
        self.root = worker.root

        def run(samples, rate, info):
            seed = int(round(float(samples[0]) * 10000))
            with self.lock:
                self.judged.append((info["text"], seed, info))
            score = self.scores.get((info["text"], seed), self.scores.get(info["text"], 0.95))
            reasons = ()
            if isinstance(score, tuple):
                score, codes = score
                reasons = tuple(Reason(code, 0.0) for code in codes)
            return (
                samples,
                rate,
                Transcript(info["text"], info["language"]),
                Verdict(score, reasons),
            )

        return run

    def request(self, text, latents, reference_text, lora, seed, cfg):
        return SimpleNamespace(
            text=text, latents=latents, reference_text=reference_text, lora=lora, seed=seed,
            cfg=cfg,
        )  # fmt: skip

    def letters(self, text, language):
        return sum(c.isalpha() for c in text)


def load(path: Path) -> FakeBackend:
    """A backend from a JSON file: {"scores": {text: score}, "die_after": n}."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return FakeBackend(data.get("scores"), die_after=data.get("die_after"))
