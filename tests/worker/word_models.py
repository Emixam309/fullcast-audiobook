"""Stand-in models with timed words, for the media_transcribe tests (importable by a spawned
child: it is no test file)."""

from __future__ import annotations

import os

import fake_models

from fullcast.quality.transcript import Transcript, Word

# A word of the work, which must stay in the private transcript file.
SECRET = "zzhiddenword"


class WordModels:
    """Two words at fixed times of whatever slice it hears; the first is ``SECRET``."""

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        assert word_timestamps
        words = (Word(SECRET, 0.1, 0.4, 0.9), Word("two", 0.5, 0.8, 0.8))
        return Transcript(f"{SECRET} two", language, words)


def words() -> WordModels:
    return WordModels()


class DiesOnShort(fake_models.FakeModels):
    """Its process ends on a slice shorter than 0.6 s."""

    def transcribe(self, sound, language, **kwargs):
        if len(sound.samples) < 0.6 * sound.rate:
            os._exit(3)
        return super().transcribe(sound, language, **kwargs)


def dies_on_short() -> DiesOnShort:
    return DiesOnShort()


class FailsOnShort(fake_models.FakeModels):
    """Fails a slice shorter than 0.6 s with an error, and lives on."""

    def transcribe(self, sound, language, **kwargs):
        if len(sound.samples) < 0.6 * sound.rate:
            raise ValueError(f"{SECRET} cannot hear this slice")
        return super().transcribe(sound, language, **kwargs)


def fails_on_short() -> FailsOnShort:
    return FailsOnShort()


# A word of ``ClipModels`` by the peak of its stretch of sound; the quietest is unsure.
CLIP_WORDS = {0.5: SECRET, 0.4: "two", 0.3: "three", 0.2: "four"}
UNSURE = 0.2


class ClipModels:
    """Hears one word per stretch of sound (gaps under 30 ms joined), named by its peak
    (``CLIP_WORDS``); gives ``language`` a probability of 0.8 when asked; a voice print is the
    peak and the length in seconds."""

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        import numpy as np

        from fullcast.quality.transcript import LanguageProbability

        loud = np.abs(sound.samples) > 0.01
        words, start, quiet = [], None, 0
        gap = int(0.03 * sound.rate)
        for index, on in enumerate([*loud, False] + [False] * gap):
            if on:
                start = index if start is None else start
                quiet = 0
            elif start is not None:
                quiet += 1
                if quiet > gap:
                    end = index - quiet + 1
                    peak = round(float(np.max(np.abs(sound.samples[start:end]))), 1)
                    text = CLIP_WORDS[peak]
                    words.append(Word(text, start / sound.rate, end / sound.rate,
                                      0.1 if peak == UNSURE else 0.9))  # fmt: skip
                    start, quiet = None, 0
        probs = (LanguageProbability(language, 0.8),) if detect_language else ()
        return Transcript(" ".join(w.text for w in words), language, tuple(words), probs)

    def embed(self, clips, rate):
        import numpy as np

        return [np.array([np.max(np.abs(c)) if len(c) else 0.0, len(c) / rate], dtype=np.float32)
                for c in clips]  # fmt: skip


def clip_models() -> ClipModels:
    return ClipModels()
