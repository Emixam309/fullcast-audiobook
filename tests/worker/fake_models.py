"""Stand-ins for Whisper and ECAPA, for the model engine tests (importable by a spawned child)."""

from __future__ import annotations

import numpy as np

from fullcast.quality.phonemes import Phoneme
from fullcast.quality.transcript import LanguageProbability, Transcript


class FakeModels:
    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        if len(sound.samples) == 0:
            raise ValueError("empty audio")
        probs = (LanguageProbability(language or "en", 0.9),) if detect_language else ()
        return Transcript(f"{len(sound.samples)} at {sound.rate}", language or "en", (), probs)

    def embed(self, clips, rate):
        return [np.array([len(c), rate], dtype=np.float32) for c in clips]

    def phonemes(self, sound):
        return (Phoneme(str(len(sound.samples)), 0.0, 0.02),)


def make() -> FakeModels:
    return FakeModels()


def broken() -> FakeModels:
    raise RuntimeError("no GPU in this test")


class DyingModels(FakeModels):
    def transcribe(self, sound, language, **kwargs):
        import os

        os._exit(3)


def dying() -> DyingModels:
    return DyingModels()


class DyingPhonemes(FakeModels):
    """The process ends on the phonemes of an empty sound."""

    def phonemes(self, sound):
        import os

        if len(sound.samples) == 0:
            os._exit(3)
        return super().phonemes(sound)


def dying_phonemes() -> DyingPhonemes:
    return DyingPhonemes()


class GatedModels(FakeModels):
    """A transcription that waits until the file ``gate`` exists; an embedding that never
    waits. ``preload`` writes ``loaded`` next to the gate."""

    def __init__(self, gate: str) -> None:
        self.gate = gate

    def transcribe(self, sound, language, **kwargs):
        import time
        from pathlib import Path

        deadline = time.monotonic() + 60
        while not Path(self.gate).exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        return super().transcribe(sound, language, **kwargs)

    def preload(self):
        from pathlib import Path

        Path(self.gate).with_name("loaded").write_text("yes")


class EchoModels:
    """Answers that tell exactly what each call was given: the hash of the samples, the
    rate and every argument."""

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        import hashlib

        digest = hashlib.sha256(np.ascontiguousarray(sound.samples).tobytes()).hexdigest()
        return Transcript(f"{digest} {sound.rate} {word_timestamps} {detect_language}",
                          language)  # fmt: skip

    def embed(self, clips, rate):
        return [np.asarray(c, dtype=np.float32)[:4] * rate for c in clips]


class CountingModels(FakeModels):
    """Counts the calls running at once in this process (``peak``), each call 30 ms long."""

    def __init__(self) -> None:
        import threading

        self.lock = threading.Lock()
        self.running = 0
        self.most = 0

    def _enter(self):
        import time

        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(0.03)
        with self.lock:
            self.running -= 1

    def transcribe(self, sound, language, **kwargs):
        self._enter()
        return super().transcribe(sound, language, **kwargs)

    def embed(self, clips, rate):
        self._enter()
        return super().embed(clips, rate)

    def peak(self):
        return self.most


class EndlessLoad(FakeModels):
    """A loading that never ends (a download that hangs)."""

    def preload(self):
        import time

        while True:
            time.sleep(0.05)


def endless() -> EndlessLoad:
    return EndlessLoad()


def hanging() -> FakeModels:
    """A start that never ends (the models' process never says it is ready)."""
    import time

    while True:
        time.sleep(0.05)


class Unpicklable(FakeModels):
    """A transcription whose answer cannot be sent back."""

    def transcribe(self, sound, language, **kwargs):
        return lambda: None


def unpicklable() -> Unpicklable:
    return Unpicklable()
