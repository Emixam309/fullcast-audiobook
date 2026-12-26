"""The check of one take: its words against the text, and its sound.

``check_take`` judges a take from its transcript and its raw sound (before any cut: the fade of
the edge trim would hide an end cut mid-syllable). For a speech tag, the transcript and the
text are those of the whole take, line words included: Whisper judges a short tag alone badly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from fullcast.languages.base import TAKE_SECONDS
from fullcast.quality import signal
from fullcast.quality.forced import PLAUSIBLE_WORD
from fullcast.quality.signal import Pitch, PitchTracker, Sound
from fullcast.quality.text_check import text_verdict
from fullcast.quality.transcript import Transcript
from fullcast.quality.verdict import Scorer, Verdict
from fullcast.quality.voice_bounds import DRIFT_MAX

# French speaks about 22 characters per second (languages.base); a runaway take is about three
# times slower: 0.2 s per letter. Other scripts scale with their rate.
FRENCH_RATE = 22.0
SECONDS_PER_LETTER = 0.2


class CheckedTake(Protocol):
    """What the checks read of a take (``fullcast.engine.plan.Take`` has it all).

    For a speech tag, ``text`` and ``original`` hold the carrier and the tag, as synthesised;
    ``carrier`` is empty for other takes.
    """

    text: str  # sent to the engine
    original: str  # the book's text for the same words
    carrier: str
    tag_text: str
    is_shout: bool


class Language(Protocol):
    code: str
    max_chunk_chars: int

    def tokens(self, text: str) -> list[str]: ...

    def syllables(self, text: str) -> int: ...


@dataclass(frozen=True)
class VoiceProfile:
    """What the checks know of the voice of a take.

    ``pitch``: of the take's reference (None, for a voice without a reference: no pitch
    check). ``centre``: unit ECAPA centre of the voice's references (None: no drift check).
    ``peaks``: the treble-break check (the old tool left the narrator out of it: False for the
    narrator). ``pace``: median seconds per letter of the voice's takes so far (None: no
    pace note). ``centre_print``: which references ``centre`` is made of
    (``quality.voice_centre``; "": not known, the distances are then judged but not kept).
    ``drift_max``: beyond which distance to ``centre`` a take is refused (the voice's own
    bound, ``quality.voice_bounds``, or the fixed one).
    """

    pitch: Pitch | None = None
    centre: np.ndarray | None = None
    peaks: bool = True
    pace: float | None = None
    centre_print: str = ""
    drift_max: float = DRIFT_MAX


def seconds_per_letter(language: Language) -> float:
    rate = language.max_chunk_chars / TAKE_SECONDS
    return SECONDS_PER_LETTER * FRENCH_RATE / rate


def letters(text: str, language: Language) -> int:
    return sum(char.isalpha() for token in language.tokens(text) for char in token)


def letters_said(text: str, language: Language) -> int:
    """``letters`` of a line of the book as it is said, for its length and its pace: digits
    hold no letter, so with the numbers sent in words ("En 1984.") they are counted in words.
    Without ``[text] numbers``, the letters as written, as always."""
    if getattr(language, "spoken_numbers", False):
        text = language.as_said(text)
    return letters(text, language)


def check_take(
    audio: Sound,
    transcript: Transcript,
    take: CheckedTake,
    language: Language,
    voice: VoiceProfile | None = None,
    tracker: PitchTracker | None = None,
) -> Verdict:
    """Verdict on one raw take (before cuts) and its transcript."""
    tracker = tracker or signal.LibrosaPitch()
    return with_caps(words_verdict(transcript, take, language),
                     sound_caps(audio, take, language, voice, tracker))  # fmt: skip


def words_verdict(
    transcript: Transcript, take: CheckedTake, language: Language,
    plausible: float = PLAUSIBLE_WORD,
) -> Verdict:  # fmt: skip
    """The words heard against the take's text: the part of ``check_take`` that reads the
    transcript. Its score is between 0 and 1 (a similarity, capped no lower than 0.5).
    ``plausible``: ``[engine] plausible_word`` (``quality.forced``)."""
    return text_verdict(readings_of(take), transcript, language, judge_start=not take.carrier,
                        plausible=plausible)  # fmt: skip


def readings_of(take: CheckedTake) -> list[str]:
    """The texts the words check compares with: the text sent, then the book's."""
    return [take.text] if take.original == take.text else [take.text, take.original]


def sound_caps(
    audio: Sound,
    take: CheckedTake,
    language: Language,
    voice: VoiceProfile | None,
    tracker: PitchTracker,
) -> list[tuple[str, float]]:
    """What the raw take's sound caps its score with, in ``check_take``'s order: the part of
    ``check_take`` that needs no transcript."""
    caps: list[tuple[str, float]] = []
    level = signal.cut_end(audio)
    if level is not None:
        caps.append(("cut_end", level))
    drop = signal.goes_dull(audio)
    if drop is not None:
        caps.append(("goes_dull", drop))
    burst = signal.noise_onset(audio, tracker)
    if burst is not None:
        caps.append(("noise_onset", burst))
    if voice is not None and voice.pitch is not None:
        measured = signal.pitch(audio, tracker, wide=voice.peaks)
        ratio = signal.pitch_high(measured, voice.pitch, take.is_shout)
        if ratio is not None:
            caps.append(("pitch_high", ratio))
        if voice.peaks:
            peak = signal.pitch_peak(measured, voice.pitch, signal.speech_seconds(audio))
            if peak is not None:
                caps.append(("pitch_peak", peak))
    count = letters_said(take.original, language)
    length = signal.too_long(audio, count, seconds_per_letter(language))
    if length is not None:
        caps.append(("too_long", length))
    return caps


def with_caps(words: Verdict, caps: list[tuple[str, float]]) -> Verdict:
    """``words`` capped by ``caps`` in order (``check_take``)."""
    scorer = Scorer(words.score)
    scorer.reasons = list(words.reasons)
    for code, value in caps:
        scorer.cap(code, value)
    return scorer.verdict()
