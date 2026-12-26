"""Judging one synthesised take, in the order every check needs. Called per take by synthesis.

0. The audio is made mono float32 (integer formats scaled); empty, silent or non-finite audio
   is refused at once with its own reason, below every real take, and never sent to Whisper.
1. The sound is checked on the raw take (an end cut mid-syllable is hidden by later fades).
2. A speech tag is transcribed whole, with its carrier, and judged on those words; its tag is
   then cut out in the real pause before it (``tag_cut.cut_tag``; no pause: refused) and the
   piece is judged on its sound (the end of the line's syllable left in front, a start cut
   into speech).
3. The edges are trimmed (``signal.trim``; in front of a cut tag, a short voiced block is
   dropped too).
4. The result is transcribed: that transcript is the one stored next to the take, read by every
   later check. A cut tag is checked on it at once (line or end of line left in front, its
   first or last word missing, cut too far). A refused tag is never repaired: the next seed
   is tried.
5. The voice is compared with the centre of its references; pace and hiss are noted.

Transcriptions per take: one for a line, two for a speech tag (the whole take, then the tag).
When the words kept differ from their text, Whisper also weighs each expected word given the
sound (``Models.force``, ``quality.forced``): the words check forgives a word written
otherwise that it finds plausible, and the probabilities are stored with the transcript. For
a speech tag, that is the cut tag against its own words (what the record holds); its words
check, on the whole take, forgives only what the audit forgives.
In a language Whisper transcribes poorly, the cut tag is judged on its sound only.

A plain take (no carrier) is checked on its sound and voice before its words. With ``defer``,
one that these checks already refuse is not transcribed: its words could only lower its
score, which they bound (``Judged.low``, ``Judged.high``), and the scheduler transcribes it
later (``Judged.later``) only when that score decides something (``worker.lines``). A speech
tag is always transcribed at once: its cut, hence what is kept, reads the words.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from fullcast.quality import signal, tag_cut, voice_drift
from fullcast.quality.forced import (
    CUT_AWAY,
    PLAUSIBLE_WORD,
    at_stake,
    differs,
    token_probabilities,
)
from fullcast.quality.signal import PitchTracker, Sound
from fullcast.quality.take_check import (
    CheckedTake,
    Language,
    VoiceProfile,
    letters_said,
    readings_of,
    sound_caps,
    with_caps,
    words_verdict,
)
from fullcast.quality.text_check import LANGUAGE_MIN_WORDS, POORLY_TRANSCRIBED
from fullcast.quality.transcript import Transcript, VoiceDistances
from fullcast.quality.verdict import REASONS, THRESHOLD, Scorer, Verdict


class Models(Protocol):
    """Whisper and ECAPA, wherever they run (``fullcast.worker.models``)."""

    def transcribe(
        self, sound: Sound, language: str, *, word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript: ...  # fmt: skip

    def embed(self, clips: Sequence[np.ndarray], rate: int) -> list[np.ndarray]: ...

    # also ``force(sound, language, texts)``: for each text imposed on the sound, Whisper's
    # words with their probabilities (``worker.models.LocalModels.force``); models without it
    # give no forced probabilities

    # with ``[engine] batch_voice_windows``, also ``embed(clips, rate, batched=True)``


@dataclass(frozen=True)
class Judged:
    """What to keep, its transcript and its verdict.

    A take judged without its words (``judge`` with ``defer``) has no transcript yet:
    ``later(models)`` transcribes it and gives what ``judge`` would have given at once; until
    then its score is only known to lie between ``low`` and ``high``, and ``verdict`` (score
    ``high``, its refusals, the note ``not_transcribed``) is what the log says of it.
    """

    audio: Sound  # what to keep: trimmed, the tag alone for a speech tag
    transcript: Transcript | None  # of ``audio``, to store next to it; None: not yet
    verdict: Verdict
    later: Callable[[Models], Judged] | None = None
    low: float = 0.0
    high: float = 0.0
    # of ``audio``, whether refused for them or not; None: not measured
    voice_distances: VoiceDistances | None = None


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
    *,
    defer: bool = False,
    batch_windows: bool = False,
    plausible: float = PLAUSIBLE_WORD,
) -> Judged:
    """Check one raw take and give what to keep, its transcript and its verdict.

    Never raises on bad audio: it is refused with ``empty_audio``, ``silent_audio`` or
    ``nonfinite_audio``, and nothing is kept (empty audio, empty transcript).

    ``defer``: a plain take already refused by its sound or its voice is not transcribed
    (``Judged.later``, module docstring). ``batch_windows``: the voice drift embeds the
    windows of the take in one batch (``[engine] batch_voice_windows``).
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
    if take.carrier:
        whole = models.transcribe(audio, code, detect_language=detect)
        # the raw take starts with the carrier, cut away: a burst there is not in the tag
        caps = sound_caps(audio, take, language, voice, tracker)
        caps = [c for c in caps if c[0] not in CUT_AWAY]
        verdict = with_caps(words_verdict(whole, take, language, plausible), caps)
        kept, transcript, problems = _cut_tag(audio, whole, take, language, models, tracker)
        transcript = with_forced(models, kept, transcript, _readings_of_tag(take, language),
                                 language)  # fmt: skip
        refusals, notes, distances = _voice_and_notes(kept, take.tag_text, language, models,
                                                      voice, tracker, batch_windows)  # fmt: skip
        problems += refusals
        if problems or notes:
            verdict = _with(verdict, problems, notes)
        return Judged(kept, transcript, verdict, voice_distances=distances)
    # a plain take: its sound and its voice first, then its words (``check_take``)
    kept = signal.trim(audio, tracker)
    caps = sound_caps(audio, take, language, voice, tracker)
    refusals, notes, distances = _voice_and_notes(kept, take.original, language, models, voice,
                                                  tracker, batch_windows)  # fmt: skip

    def heard(with_models: Models) -> Judged:
        transcript = with_models.transcribe(kept, code, detect_language=detect)
        transcript = with_forced(with_models, kept, transcript, readings_of(take), language)
        verdict = with_caps(words_verdict(transcript, take, language, plausible), caps)
        if refusals or notes:
            verdict = _with(verdict, refusals, notes)
        return Judged(kept, transcript, verdict, voice_distances=distances)

    # the words' score lies in [0, 1]: once heard, the take scores min(words, high)
    high = min((REASONS[c].cap for c, _ in caps + refusals), default=None)
    if not defer or high is None or high >= THRESHOLD:
        return heard(models)
    scorer = Scorer(high)
    for c, value in caps + refusals:
        scorer.cap(c, value)
    for c, value in notes:
        scorer.note(c, value)
    scorer.note("not_transcribed", high)
    return Judged(kept, None, scorer.verdict(), heard, min(0.0, high), high, distances)


def with_forced(
    models: Models, sound: Sound, transcript: Transcript, readings: Sequence[str], language: Any
) -> Transcript:
    """``transcript`` with the forced probabilities of the words at stake of each reading,
    when its words differ from all of them (else as it is)."""
    readings = list(dict.fromkeys(r for r in readings if r and r.strip()))
    force = getattr(models, "force", None)
    if force is None or not readings or language.code in POORLY_TRANSCRIBED:
        return transcript
    if not differs(readings, transcript, language):
        return transcript
    scored = force(sound, language.code, readings)
    found = tuple(
        at_stake(text, token_probabilities(text, words, language), transcript, language)
        for text, words in zip(readings, scored, strict=True)
    )
    return dataclasses.replace(transcript, forced=found)


def _readings_of_tag(take: CheckedTake, language: Any) -> list[str]:
    from fullcast.engine.carrier import tag_of

    return [take.tag_text, tag_of(take.original, language)]


def measure_voice(
    kept: Sound, centre: np.ndarray, models: Models, batch_windows: bool = False
) -> voice_drift.Drift | None:
    """The drift of the kept audio from its voice's centre; None: too short to measure."""
    embed = functools.partial(models.embed, batched=True) if batch_windows else models.embed
    return voice_drift.measure_drift(kept, centre, embed)


def voice_distances(
    drift: voice_drift.Drift | None, centre_print: str, bound: float | None = None
) -> VoiceDistances | None:
    """What a take's record keeps of ``drift``, rounded as a verdict's values are, with the
    ``bound`` that judged it (None: none did); None when not measured, or against a centre
    that is not known."""
    if drift is None or not centre_print:
        return None
    return VoiceDistances(round(float(drift.distance), 4), round(float(drift.worst_window), 4),
                          round(float(drift.seconds), 4), centre_print, bound)  # fmt: skip


def _voice_and_notes(
    kept: Sound,
    said: str,
    language: Language,
    models: Models,
    voice: VoiceProfile | None,
    tracker: PitchTracker,
    batch_windows: bool = False,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]], VoiceDistances | None]:
    """(refusals, notes, distances) of the kept audio: its voice against the centre of its
    references, its pace, its hiss; the distances of its voice, to keep."""
    refusals: list[tuple[str, float]] = []
    notes: list[tuple[str, float]] = []
    distances = None
    if voice is not None and voice.centre is not None:
        drift = measure_voice(kept, voice.centre, models, batch_windows)
        refusals, notes = voice_drift.drift_problems(drift, voice.drift_max)
        distances = voice_distances(drift, voice.centre_print, voice.drift_max)
    count = letters_said(said, language)
    if voice is not None and voice.pace and count and kept.seconds:
        pace = kept.seconds / count / voice.pace
        if pace > SLOW_PACE:
            notes.append(("slow_pace", pace))
    hiss = signal.hiss_share(kept, tracker)
    if hiss > HISS_SHARE:
        notes.append(("hiss", hiss))
    return refusals, notes, distances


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
    cut = tag_cut.cut_tag(audio, whole, take, language)
    if cut.sound is None:
        # refused; what is given back is never kept in the book: the line goes to its next
        # seed, and with no clean tag at all the tag is spoken alone (``carrier_unusable``)
        kept = signal.trim(audio, tracker)
        return kept, models.transcribe(kept, code), [(cut.problem, 0)]
    problems = tag_cut.sound_problems(cut.sound)  # on the piece as cut, before the trim
    kept = signal.trim(cut.sound, tracker, after_cut=True)
    heard = models.transcribe(kept, code)
    if code in POORLY_TRANSCRIBED:  # words heard are not trusted: the sound alone judges
        short = tag_cut.truncated(kept, take, language)
        return kept, heard, problems + ([] if short is None else [("tag_truncated", short)])
    problems += tag_cut.word_problems(kept, heard, take, language)
    similarity = tag_cut.tag_similarity(heard, take, language)
    if similarity < UNHEARD:  # heard as nothing, or as other words
        problems.append(("tag_unheard", similarity))
    return kept, heard, problems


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
