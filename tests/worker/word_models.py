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
