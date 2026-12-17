"""Judging one synthesised take, in the order every check needs. Called per take by synthesis.

0. The audio is made mono float32 (integer formats scaled); empty, silent or non-finite audio
   is refused at once with its own reason, below every real take, and never sent to Whisper.
1. The sound is checked on the raw take (an end cut mid-syllable is hidden by later fades).
2. A speech tag is transcribed whole, with its carrier, and judged on those words; its tag is
   then cut out (``tag_cut``).
3. The edges are trimmed (``signal.trim``).
4. The result is transcribed: that transcript is the one stored next to the take, read by every
   later check. A cut tag is checked on it at once (line or end of line left in front, cut too
   far); an end of line left in front is cut at the pause and transcribed once more.
5. The voice is compared with the centre of its references; pace and hiss are noted.

Transcriptions per take: one for a line; for a speech tag, one of the whole take, then one per
anchor tried (at most three) and one more for each end of line cut off: two in the usual case.
In a language Whisper transcribes poorly, the cut tag is judged on its sound only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from fullcast.quality import signal, tag_cut, voice_drift
from fullcast.quality.signal import PitchTracker, Sound
from fullcast.quality.take_check import CheckedTake, Language, VoiceProfile, check_take, letters
from fullcast.quality.text_check import LANGUAGE_MIN_WORDS, POORLY_TRANSCRIBED
from fullcast.quality.transcript import Transcript
from fullcast.quality.verdict import Scorer, Verdict


class Models(Protocol):
    """Whisper and ECAPA, wherever they run (``fullcast.worker.models``)."""

    def transcribe(
        self, sound: Sound, language: str, *, word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript: ...  # fmt: skip

    def embed(self, clips: Sequence[np.ndarray], rate: int) -> list[np.ndarray]: ...


@dataclass(frozen=True)
class Judged:
    audio: Sound  # what to keep: trimmed, the tag alone for a speech tag
    transcript: Transcript  # of ``audio``, to store next to it
    verdict: Verdict


SILENT_DB = -80.0  # peak level under which a take holds nothing
SLOW_PACE = 1.6  # seconds per letter over the voice's median (the old glitch scan's bound)
HISS_SHARE = 0.3  # share of flat loud frames worth a note
UNHEARD = 0.2  # letter similarity under which a cut tag is heard as nothing


def judge(
    audio: Sound,
    take: CheckedTake,
    language: Language,
    models: Models,
    voice: VoiceProfile | None = None,
    tracker: PitchTracker | None = None,
) -> Judged:
    """Check one raw take and give what to keep, its transcript and its verdict.

    Never raises on bad audio: it is refused with ``empty_audio``, ``silent_audio`` or
    ``nonfinite_audio``, and nothing is kept (empty audio, empty transcript).
    """
    tracker = tracker or signal.LibrosaPitch()
    audio, bad = prepare(audio)
    if bad is not None:
        scorer = Scorer(1.0)
        scorer.cap(*bad)
        return Judged(Sound(np.zeros(0, np.float32), audio.rate), Transcript("", language.code),
                      scorer.verdict())  # fmt: skip
    detect = len(language.tokens(take.original)) >= LANGUAGE_MIN_WORDS
    code = language.code
    if not take.carrier:
        kept = signal.trim(audio, tracker)
        transcript = models.transcribe(kept, code, detect_language=detect)
        verdict = check_take(audio, transcript, take, language, voice, tracker)
        problems: list[tuple[str, float]] = []
        said = take.original
    else:
        whole = models.transcribe(audio, code, detect_language=detect)
        verdict = check_take(audio, whole, take, language, voice, tracker)
        kept, transcript, problems = _cut_tag(audio, whole, take, language, models, tracker)
        said = take.tag_text
    notes: list[tuple[str, float]] = []
    if voice is not None and voice.centre is not None:
        refusals, notes = voice_drift.drift_problems(
            voice_drift.measure_drift(kept, voice.centre, models.embed)
        )
        problems += refusals
    count = letters(said, language)
    if voice is not None and voice.pace and count and kept.seconds:
        pace = kept.seconds / count / voice.pace
        if pace > SLOW_PACE:
            notes.append(("slow_pace", pace))
    hiss = signal.hiss_share(kept, tracker)
    if hiss > HISS_SHARE:
        notes.append(("hiss", hiss))
    if problems or notes:
        verdict = _with(verdict, problems, notes)
    return Judged(kept, transcript, verdict)


def prepare(audio: Sound) -> tuple[Sound, tuple[str, float] | None]:
    """Mono float32 audio, and the reason it cannot be judged (None when it can)."""
    x = np.asarray(audio.samples)
    if x.ndim == 2:  # (samples, channels) or (channels, samples)
        x = (x if x.shape[0] >= x.shape[1] else x.T).mean(axis=1)
    x = x.reshape(-1)
    if x.dtype.kind == "u":
        half = 2 ** (8 * x.dtype.itemsize - 1)
        x = (x.astype(np.float64) - half) / half
    elif x.dtype.kind == "i":
        x = x.astype(np.float64) / 2 ** (8 * x.dtype.itemsize - 1)
    x = x.astype(np.float32)
    sound = Sound(x, audio.rate)
    if len(x) < int(signal.FRAME * audio.rate) or len(x) == 0:
        return sound, ("empty_audio", len(x))
    finite = np.isfinite(x)
    if not finite.all():
        return sound, ("nonfinite_audio", int((~finite).sum()))
    peak = float(np.abs(x).max())
    if peak <= 10 ** (SILENT_DB / 20):
        return sound, ("silent_audio", 20 * np.log10(peak + 1e-12))
    return sound, None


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
    if code in POORLY_TRANSCRIBED:  # words heard are not trusted: the sound alone judges
        cut = tag_cut.cut_tag(audio, whole, take, language)
        if cut is None:  # kept whole, the end of the line would be heard twice
            kept = signal.trim(audio, tracker)
            return kept, models.transcribe(kept, code), [("tag_not_found", 0)]
        kept = signal.trim(cut.sound, tracker)
        short = tag_cut.truncated(kept, take, language)
        return (
            kept,
            models.transcribe(kept, code),
            [] if short is None else [("tag_truncated", short)],
        )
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
        similarity = tag_cut.tag_similarity(heard, take, language)
        if similarity < UNHEARD:  # heard as nothing, or as other words
            problems.append(("tag_unheard", similarity))
        if not problems:
            return kept, heard, []
        first = first or (kept, heard, problems)
    if first is not None:
        return first
    # no cut at all: the take is kept whole, flagged
    kept = signal.trim(audio, tracker)
    return kept, models.transcribe(kept, code), [("tag_not_found", 0)]


def _with(
    verdict: Verdict, problems: list[tuple[str, float]], notes: list[tuple[str, float]] = ()
) -> Verdict:
    scorer = Scorer(verdict.score)
    scorer.reasons = list(verdict.reasons)
    for code, value in problems:
        scorer.cap(code, value)
    for code, value in notes:
        scorer.note(code, value)
    return scorer.verdict()
