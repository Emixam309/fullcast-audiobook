"""Stand-ins for Whisper and ECAPA, for the model engine tests (importable by a spawned child)."""

from __future__ import annotations

import numpy as np

from fullcast.quality.transcript import LanguageProbability, Transcript


class FakeModels:
    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        if len(sound.samples) == 0:
            raise ValueError("empty audio")
        probs = (LanguageProbability(language or "en", 0.9),) if detect_language else ()
        return Transcript(f"{len(sound.samples)} at {sound.rate}", language or "en", (), probs)

    def embed(self, clips, rate):
        return [np.array([len(c), rate], dtype=np.float32) for c in clips]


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
