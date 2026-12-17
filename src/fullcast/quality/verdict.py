"""The verdict on one take: a score on the scale of the old tool, and every reason behind it.

Standard library only: the host reads verdicts (status, safety stop, choice of the best take).

The score starts as the text similarity (0 to 1: what Whisper heard against the text) and each
defect found caps it. A take is kept at once from ``THRESHOLD`` (0.9) up; below, another seed is
tried and the best take is kept. Each reason is a short stable code (a ``Label``) with the value
that was measured, so that ``fullcast status`` can count them.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

THRESHOLD = 0.9


@dataclass(frozen=True)
class ReasonInfo:
    cap: float | None  # highest score a take with this defect keeps; None: a note only
    unit: str
    description: str


REASONS: dict[str, ReasonInfo] = {
    # text, against the transcript
    "text_mismatch": ReasonInfo(
        None,
        "ratio",
        "the words heard differ from the text (the score is their similarity)",
    ),
    "end_missing": ReasonInfo(
        0.5,
        "words",
        "of the last two words of the text, this many are not heard at the end (the model "
        "stopped early)",
    ),
    "start_missing": ReasonInfo(
        0.6,
        "ratio",
        "the first word is not heard among the first three (start swallowed); best similarity",
    ),
    "words_missed": ReasonInfo(
        0.75,
        "words",
        "words of four letters or more swallowed or mangled (two needed; two swallowed at once "
        "count two)",
    ),
    "wrong_language": ReasonInfo(
        0.5,
        "probability",
        "Whisper hears another language more than the expected one (read with a foreign "
        "accent); its probability",
    ),
    # signal, on the raw take
    "cut_end": ReasonInfo(
        0.5,
        "dB",
        "the take ends while still loud (stopped mid-syllable); level of the end below the peak",
    ),
    "goes_dull": ReasonInfo(
        0.6,
        "dB",
        "the treble of the last third drops against the first third (voice turning to blur); "
        "the drop",
    ),
    "noise_onset": ReasonInfo(
        0.6,
        "s",
        "a short unvoiced burst (breath, noise) then silence before the speech; its length",
    ),
    "pitch_high": ReasonInfo(
        0.6,
        "ratio",
        "median pitch above 1.3 times the reference's (1.7 for a shout); the ratio",
    ),
    "pitch_peak": ReasonInfo(
        0.6,
        "ratio",
        "the voice breaks into the treble: max(median / 1.3, 90th percentile / 1.7) of the "
        "pitch over the reference's above 1.5; that score",
    ),
    "too_long": ReasonInfo(
        -0.5,
        "s",
        "speech far too long for its text (stammering, a runaway take); its length",
    ),
    # voice, against the voice's references
    "voice_drift": ReasonInfo(
        0.6,
        "distance",
        "the voice is far from the centre of its references (cosine distance of ECAPA embeddings)",
    ),
    "voice_drift_window": ReasonInfo(
        0.6,
        "distance",
        "one stretch of 1.2 s is far from the centre of the voice's references",
    ),
    # speech tags, generated behind the last words of their line then cut
    "tag_not_found": ReasonInfo(
        0.5,
        "count",
        "no cut between the line and its speech tag was found; the take is kept whole",
    ),
    "tag_carrier": ReasonInfo(
        0.5,
        "ratio",
        "the cut tag still holds the line spoken before it; gain of similarity with the line",
    ),
    "tag_residue": ReasonInfo(
        0.5,
        "words",
        "the end of the line is still heard in front of the cut tag; words before the tag",
    ),
    "tag_truncated": ReasonInfo(
        0.5,
        "s",
        "the cut tag is too short for its syllables (cut too far); its speech length",
    ),
    # notes
    "cannot_judge": ReasonInfo(
        None,
        "count",
        "Whisper transcribes this language too poorly: the words were not judged",
    ),
}

INFORMATIONAL = frozenset(code for code, info in REASONS.items() if info.cap is None) - {
    "text_mismatch"
}


@dataclass(frozen=True)
class Reason:
    code: str
    value: float


@dataclass(frozen=True)
class Verdict:
    score: float
    reasons: tuple[Reason, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.score >= THRESHOLD

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(reason.code for reason in self.reasons)

    @property
    def refusals(self) -> tuple[Reason, ...]:
        """The reasons of a refused take (notes left out); empty when accepted."""
        if self.accepted:
            return ()
        return tuple(r for r in self.reasons if r.code not in INFORMATIONAL)

    @property
    def judged(self) -> bool:
        return "cannot_judge" not in self.codes

    def to_dict(self) -> dict:
        return {"score": self.score, "reasons": [[r.code, r.value] for r in self.reasons]}

    @classmethod
    def from_dict(cls, data: dict) -> Verdict:
        reasons = tuple(Reason(str(code), float(value)) for code, value in data["reasons"])
        return cls(float(data["score"]), reasons)


class Scorer:
    """Builds a verdict: a starting score, then caps and notes, each with its reason."""

    def __init__(self, score: float) -> None:
        self.score = score
        self.reasons: list[Reason] = []

    def cap(self, code: str, value: float) -> None:
        info = REASONS[code]
        if info.cap is not None:
            self.score = min(self.score, info.cap)
        self._add(code, value)

    def note(self, code: str, value: float) -> None:
        REASONS[code]  # noqa: B018 - unknown codes fail here
        self._add(code, value)

    def _add(self, code: str, value: float) -> None:
        if code not in (r.code for r in self.reasons):
            self.reasons.append(Reason(code, round(float(value), 4)))

    def verdict(self) -> Verdict:
        return Verdict(self.score, tuple(self.reasons))


# -- seeds and the best take ---------------------------------------------------------------

SEEDS = (42, 7, 3)
# When the three takes all have their end cut or a word missed (best score above 0, at most
# 0.5: a sentence missing its last word was kept as the least bad), three more. Not for an
# interjection, which Whisper scores 0 whatever the take.
BACKUP_SEEDS = (11, 23, 57)


def max_attempts(best_score: float) -> int:
    """How many takes a line gets, given the best score so far."""
    return len(SEEDS) + (len(BACKUP_SEEDS) if 0 < best_score <= 0.5 else 0)


def seed_for(attempt: int, retake: int = 0) -> int:
    """Seed of attempt ``attempt`` (0-based); a retake asked after listening shifts them all."""
    return (SEEDS + BACKUP_SEEDS)[attempt] + 1000 * retake


# -- safety stop ---------------------------------------------------------------------------


class SafetyStop:
    """Stops a run whose first takes are mostly refused (a voice, a language or a setting that
    cannot work), instead of burning seeds on a whole volume.

    Fed with every take's verdict. Lines under ``min_words`` words (interjections, where
    Whisper hears little) and takes it cannot judge are not counted. Trips when more than
    ``max_share`` of the first ``first`` counted takes are refused, as soon as that is certain.
    """

    def __init__(self, first: int = 50, max_share: float = 0.30, min_words: int = 3) -> None:
        self.first = first
        self.max_share = max_share
        self.min_words = min_words
        self.counted = 0
        self.refused = 0
        self.reasons: Counter[str] = Counter()
        self.tripped = False

    def add(self, verdict: Verdict, words: int) -> bool:
        """Count one take; returns whether the run must stop."""
        if self.tripped or self.counted >= self.first:
            return self.tripped
        if words < self.min_words or not verdict.judged:
            return False
        self.counted += 1
        if not verdict.accepted:
            self.refused += 1
            self.reasons.update(r.code for r in verdict.refusals)
        self.tripped = self.refused > self.max_share * self.first
        return self.tripped
