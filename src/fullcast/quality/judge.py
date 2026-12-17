"""Judging one synthesised take, in the order every check needs. Called per take by synthesis.

1. The sound is checked on the raw take (an end cut mid-syllable is hidden by later fades).
2. A speech tag is transcribed whole, with its carrier, and judged on those words; its tag is
   then cut out (``tag_cut``).
3. The edges are trimmed (``signal.trim``).
4. The result is transcribed: that transcript is the one stored next to the take, read by every
   later check. A cut tag is checked on it at once (line or end of line left in front, cut too
   far); an end of line left in front is cut at the pause and transcribed once more.
5. The voice is compared with the centre of its references.

So a take is transcribed once, a speech tag twice (three times when an end of line is cut off).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from fullcast.quality import signal, tag_cut, voice_drift
from fullcast.quality.signal import PitchTracker, Sound
from fullcast.quality.take_check import CheckedTake, Language, VoiceProfile, check_take
from fullcast.quality.text_check import LANGUAGE_MIN_WORDS
from fullcast.quality.transcript import Transcript
from fullcast.quality.verdict import Verdict


class Models(Protocol):
    """Whisper and ECAPA, wherever they run (``fullcast.worker.models``)."""

    def transcribe(
        self, sound: Sound, language: str, *, word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript: ...  # fmt: skip

    def embed(self, clips: Sequence[np.ndarray], rate: int) -> list[np.ndarray]: ...


class JudgedTake(CheckedTake, Protocol):
    key: str


@dataclass(frozen=True)
class Judged:
    audio: Sound  # what to keep: trimmed, the tag alone for a speech tag
    transcript: Transcript  # of ``audio``, to store next to it
    verdict: Verdict


def judge(
    audio: Sound,
    take: CheckedTake,
    language: Language,
    models: Models,
    voice: VoiceProfile | None = None,
    tracker: PitchTracker | None = None,
) -> Judged:
    """Check one raw take and give what to keep, its transcript and its verdict."""
    tracker = tracker or signal.LibrosaPitch()
    detect = len(language.tokens(take.original)) >= LANGUAGE_MIN_WORDS
    code = language.code
    if not take.carrier:
        kept = signal.trim(audio, tracker)
        transcript = models.transcribe(kept, code, detect_language=detect)
        verdict = check_take(audio, transcript, take, language, voice, tracker)
        problems: list[tuple[str, float]] = []
    else:
        whole = models.transcribe(audio, code, detect_language=detect)
        verdict = check_take(audio, whole, take, language, voice, tracker)
        kept, transcript, problems = _cut_tag(audio, whole, take, language, models, tracker)
    if voice is not None and voice.centre is not None:
        problems += voice_drift.drift_problems(
            voice_drift.measure_drift(kept, voice.centre, models.embed)
        )
    if problems:
        verdict = _with(verdict, problems)
    return Judged(kept, transcript, verdict)


def voice_profile(
    reference: Sound,
    references: Sequence[Sound],
    models: Models,
    tracker: PitchTracker | None = None,
    peaks: bool = True,
) -> VoiceProfile:
    """What the checks need of a voice: the pitch of the take's ``reference`` and the ECAPA
    centre of all the voice's ``references``. Compute it once per reference and reuse it."""
    tracker = tracker or signal.LibrosaPitch()
    vectors = [models.embed([r.samples], r.rate)[0] for r in references]
    return VoiceProfile(
        pitch=signal.reference_pitch(reference, tracker),
        centre=voice_drift.centre(vectors) if vectors else None,
        peaks=peaks,
    )


def _cut_tag(
    audio: Sound,
    whole: Transcript,
    take: CheckedTake,
    language: Language,
    models: Models,
    tracker: PitchTracker,
) -> tuple[Sound, Transcript, list[tuple[str, float]]]:
    """The cut tag, its transcript and what is wrong with it (empty: clean)."""
    code = language.code
    first: tuple[Sound, Transcript, list[tuple[str, float]]] | None = None
    for cut in tag_cut.tag_cuts(audio, whole, take, language):
        kept = signal.trim(cut.sound, tracker)
        heard = models.transcribe(kept, code)
        if tag_cut.residue_tokens(heard, take, language):
            # cut too late: the end of the line is still in front of the tag
            repaired = tag_cut.remove_residue(kept, heard, take, language)
            if repaired is None:
                problems = tag_cut.tag_problems(kept, heard, take, language)
                first = first or (kept, heard, problems)
                continue  # cannot be separated here: next anchor
            kept = signal.trim(repaired, tracker)
            heard = models.transcribe(kept, code)
        problems = tag_cut.tag_problems(kept, heard, take, language)
        if not problems:
            return kept, heard, []
        first = first or (kept, heard, problems)
    if first is not None:
        return first
    # no cut at all: the take is kept whole, flagged
    kept = signal.trim(audio, tracker)
    return kept, models.transcribe(kept, code), [("tag_not_found", 0)]


def _with(verdict: Verdict, problems: list[tuple[str, float]]) -> Verdict:
    from fullcast.quality.verdict import Scorer

    scorer = Scorer(verdict.score)
    scorer.reasons = list(verdict.reasons)
    for code, value in problems:
        scorer.cap(code, value)
    return scorer.verdict()
