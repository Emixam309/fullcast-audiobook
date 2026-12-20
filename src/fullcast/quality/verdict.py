"""The verdict on one take: a score on the scale of the old tool, and every reason behind it.

Standard library only: the host reads verdicts (status, safety stop, choice of the best take).

The score starts as the text similarity (0 to 1: what Whisper heard against the text) and each
defect found caps it. A take is kept at once from ``THRESHOLD`` (0.9) up; below, another seed is
tried and the best take is kept. Each reason is a short stable code (a ``Label``) with the value
that was measured, so that ``fullcast status`` can count them.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Sequence
from dataclasses import dataclass

from fullcast.spoilers import FullcastError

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
    "extra_start": ReasonInfo(
        0.6,
        "words",
        "words heard before the first word of the text (the engine went on from the end of its "
        "reference, or read something else): two or more, one longer than three letters, "
        "interjections aside; not judged for a speech tag behind its carrier",
    ),
    "extra_end": ReasonInfo(
        0.6,
        "words",
        "words heard after the last word of the text, as extra_start (four words or more are "
        "also an end_missing)",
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
        "the voice is far from the centre of its references (cosine distance of ECAPA "
        "embeddings); takes of 1.5 s or more",
    ),
    "voice_drift_short": ReasonInfo(
        None, "distance", "as voice_drift on a take under 1.5 s, too short to judge (noted only)"
    ),
    "voice_drift_window": ReasonInfo(
        None,
        "distance",
        "one stretch of 1.2 s is far from the centre of the voice's references (noted only)",
    ),
    # speech tags, generated behind the last words of their line then cut; when no take of
    # the line gives a clean tag (none of these reasons), the tag is spoken alone
    "tag_not_found": ReasonInfo(
        0.5,
        "count",
        "neither the line's last word nor the tag's first word was heard: nowhere to look "
        "for the cut",
    ),
    "tag_no_pause": ReasonInfo(
        0.5,
        "count",
        "no pause of 60 ms (frames 50 dB under the peak) between the line and its speech tag: "
        "line and tag run together, never cut inside speech",
    ),
    "tag_line_tail": ReasonInfo(
        0.5,
        "dB",
        "the cut tag starts with the end of the line's last syllable (a short sound dying away "
        "from the cut, then silence, then the tag); its peak under the piece's peak",
    ),
    "tag_abrupt_start": ReasonInfo(
        0.5,
        "dB",
        "the cut tag starts inside speech (within 8 dB of its peak from 10 to 30 ms, before "
        "the attack the cut aims for); that "
        "level",
    ),
    "tag_first_missing": ReasonInfo(
        0.5,
        "ratio",
        "the tag's first word is not heard whole (its first six letters against those heard, "
        "under 0.6); that similarity",
    ),
    "tag_last_missing": ReasonInfo(
        0.5,
        "ratio",
        "the tag's last word is not heard at its end (under 0.5); that similarity",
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
    "tag_unheard": ReasonInfo(
        0.5,
        "ratio",
        "the cut tag is heard as nothing or as other words (letter similarity under 0.2)",
    ),
    # audio that cannot be judged: below every real take, never sent to Whisper
    "empty_audio": ReasonInfo(-1.0, "samples", "no audio, or less than one 20 ms frame"),
    "silent_audio": ReasonInfo(-1.0, "dB", "nothing above -80 dB full scale; its peak"),
    "nonfinite_audio": ReasonInfo(-1.0, "samples", "NaN or infinite samples; their count"),
    # notes from the old glitch scan
    "slow_pace": ReasonInfo(
        None,
        "ratio",
        "seconds per letter over the voice's median, above 1.6 (drags, stammers; noted only)",
    ),
    "hiss": ReasonInfo(
        None,
        "share",
        "share of loud frames that are spectrally flat (breath, hiss, crackle; noted only)",
    ),
    # notes
    "tag_alone": ReasonInfo(
        None,
        "count",
        "a speech tag spoken alone, without its line: no take of the line gave a clean cut; "
        "said alone a tag starts higher, like a sentence of its own, and some voices mumble "
        "it: to listen to (listed by fullcast audit)",
    ),
    "cannot_judge": ReasonInfo(
        None,
        "count",
        "Whisper transcribes this language too poorly: the words were not judged",
    ),
    "not_transcribed": ReasonInfo(
        None,
        "score",
        "a try already refused by its sound or its voice, never transcribed: it could not be "
        "kept nor change the line's choice, so its words were not checked (their refusals are "
        "not listed); the highest score it could have had. Never on a kept take",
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

    def noted(self, code: str, value: float = 1.0) -> Verdict:
        """This verdict with one more note (``code`` must be a note: no cap)."""
        if REASONS[code].cap is not None:
            raise ValueError(f"{code} is not a note")
        scorer = Scorer(self.score)
        scorer.reasons = list(self.reasons)
        scorer.note(code, value)
        return scorer.verdict()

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

# The seeds come from the project (``[engine] seeds`` and ``fallback_seeds``, read into the
# plan's settings), never from constants here: the cache key holds them.


def seed_order(seeds: Sequence[int], fallback_seeds: Sequence[int]) -> tuple[int, ...]:
    """Every seed a line may try, in order: the seeds, then the fallback seeds not already
    among them."""
    return tuple(seeds) + tuple(s for s in fallback_seeds if s not in seeds)


def max_attempts(best_score: float, seeds: Sequence[int], fallback_seeds: Sequence[int]) -> int:
    """How many takes a line gets, given the best score so far.

    When every take so far has its end cut or a word missed (best score above 0, at most
    0.5: a sentence missing its last word was kept as the least bad), the fallback seeds
    too. Not for an interjection, which Whisper scores 0 whatever the take.
    """
    extra = len(fallback_seeds) if 0 < best_score <= 0.5 else 0
    return min(len(seed_order(seeds, fallback_seeds)), len(seeds) + extra)


def seed_for(attempt: int, retake: int, seeds: Sequence[int], fallback_seeds: Sequence[int]) -> int:
    """Seed of attempt ``attempt`` (0-based); a retake asked after listening shifts them all
    by 1000."""
    return seed_order(seeds, fallback_seeds)[attempt] + 1000 * retake


# What is wrong with the tag cut out of its carrier (``quality.tag_cut``): a take with one of
# these never gives the kept tag.
TAG_REFUSALS = frozenset(
    {
        "tag_not_found",
        "tag_no_pause",
        "tag_line_tail",
        "tag_abrupt_start",
        "tag_residue",
        "tag_carrier",
        "tag_first_missing",
        "tag_last_missing",
        "tag_truncated",
        "tag_unheard",
    }
)


def clean_tag(verdict: Verdict) -> bool:
    """Whether a take of a speech tag behind its carrier gave a clean tag (none of
    ``TAG_REFUSALS``), whatever its other reasons."""
    return not TAG_REFUSALS.intersection(verdict.codes)


def carrier_unusable(verdicts: Sequence[Verdict]) -> bool:
    """Whether a speech tag must be spoken alone, without its carrier: every take of the line
    was given (``verdicts`` of all its seeds) and none gave a clean tag (``clean_tag``).

    Then the tag is generated by itself, with no carrier, judged as a plain take and kept
    with the note ``tag_alone`` (to listen to): never the least bad cut, which keeps a piece
    of the line or loses a piece of the tag.
    """
    return bool(verdicts) and not any(clean_tag(v) for v in verdicts)


# -- safety stop ---------------------------------------------------------------------------

# Measured on the old tool's control logs of volumes 7 to 14 (final score of each line, lines of
# 3 words or more, speech tags left out): 12 to 16 % of lines are kept below the threshold, the
# worst run of 50 consecutive lines holds 20 failures (40 %), and no voice failed more than 6
# of its first 10 lines. A systemic failure (broken engine, wrong language) fails nearly all.
WINDOW_LINES = 50
MAX_FAILED_SHARE = 0.60  # more than 30 failed lines in any 50: 20 points above the worst seen
VOICE_FIRST_LINES = 10
VOICE_MAX_FAILED = 8  # 8 failed among a voice's first 10 lines: a bad reference (worst seen: 6)
# Takes that could not be made or judged at all (the check models cannot load, the engine
# fails): not refusals. 8 in a row, or more than 30 in any 50 takes, stop the run.
FAILED_IN_A_ROW = 8


class SafetyStop:
    """Stops a run that cannot work, instead of burning seeds on a whole volume.

    Fed once per LINE with the verdict of its kept take (after all its seeds): a line fails
    when that take is still refused. Lines under ``min_words`` words (interjections, which
    Whisper hears poorly), speech tags (scored with their carrier, low by nature) and takes it
    cannot judge are not counted. Trips when more than ``max_share`` of the last ``window``
    counted lines failed, at any point of the run, or when one voice fails ``voice_max`` of
    its first ``voice_first`` lines (a bad reference is the most common cause).

    Apart from those, ``add_failed`` counts the takes that could not be made or judged at all
    (an item error: no verdict). They are never taken for refusals, and a judged take, even
    refused, is never taken for one of them. Trips on ``FAILED_IN_A_ROW`` of them in a row,
    or more than ``max_share`` of the last ``window`` takes.
    """

    def __init__(
        self,
        window: int = WINDOW_LINES,
        max_share: float = MAX_FAILED_SHARE,
        min_words: int = 3,
        voice_first: int = VOICE_FIRST_LINES,
        voice_max: int = VOICE_MAX_FAILED,
    ) -> None:
        self.window = window
        self.limit = int(max_share * window)
        self.min_words = min_words
        self.voice_first = voice_first
        self.voice_max = voice_max
        self.counted = 0
        self.failed = 0
        self.tripped = False
        self.reason: str | None = None  # "lines" or "voice"
        self.voice: str | None = None
        self.reasons: Counter[str] = Counter()  # refusal codes of the failures behind the stop
        self._recent: deque[tuple[bool, tuple[str, ...]]] = deque(maxlen=window)
        self._voices: dict[str, list[tuple[bool, tuple[str, ...]]]] = {}
        # every take answered: the kind of error of one that failed, None for one judged
        self._takes: deque[str | None] = deque(maxlen=window)
        self._in_a_row = 0
        self.first_error: str | None = None  # may hold story text: details only

    def add_line(self, kept: Verdict, words: int, voice: str, is_tag: bool = False) -> bool:
        """Count one line by its kept take; returns whether the run must stop."""
        if self.tripped:
            return True
        self._takes.append(None)
        self._in_a_row = 0
        if words < self.min_words or is_tag or not kept.judged:
            return False
        self.counted += 1
        entry = (not kept.accepted, tuple(r.code for r in kept.refusals))
        self.failed += entry[0]
        self._recent.append(entry)
        if sum(bad for bad, _ in self._recent) > self.limit:
            self._trip("lines", list(self._recent), None)
        first = self._voices.setdefault(voice, [])
        if len(first) < self.voice_first:
            first.append(entry)
            if not self.tripped and sum(bad for bad, _ in first) >= self.voice_max:
                self._trip("voice", first, voice)
        return self.tripped

    def add_failed(self, kind: str, message: str | None = None) -> bool:
        """Count one take that could not be made or judged (``kind``: what failed, a code);
        returns whether the run must stop."""
        if self.tripped:
            return True
        self.first_error = self.first_error or message
        self._takes.append(kind)
        self._in_a_row += 1
        failed = [k for k in self._takes if k is not None]
        if self._in_a_row >= FAILED_IN_A_ROW or len(failed) > self.limit:
            self.tripped, self.reason, self.voice = True, "failed", None
            self.reasons = Counter(failed)
        return self.tripped

    def _trip(self, reason: str, entries: list, voice: str | None) -> None:
        self.tripped, self.reason, self.voice = True, reason, voice
        self.reasons = Counter(code for bad, codes in entries if bad for code in codes)

    def error(self, volume: str | None = None, project: object = None) -> FullcastError:
        """The error to raise: reason codes in the message, the voice only in ``details``."""
        codes = ", ".join(f"{code} {n}" for code, n in self.reasons.most_common()) or "none"
        if self.reason == "voice":
            text = (
                f"stopped: one voice failed {self.voice_max} of its first "
                f"{self.voice_first} lines (refusals: {codes}); check its reference"
            )
        else:
            text = (
                f"stopped: more than {self.limit} of the last {self.window} lines failed "
                f"(refusals: {codes}); check the engine, the language and the references"
            )
        if self.reason == "failed":
            failed = sum(self.reasons.values())
            text = (
                f"stopped: {failed} takes could not be made or judged (errors: {codes}), "
                "nothing kept for them; the worker log (build/logs/, or build/private/logs/) "
                "says why: fix that, then run the same command again (the takes already kept "
                "stay)"
            )
            details = {"first error": self.first_error} if self.first_error else None
            return SafetyStopped(text, details, volume=volume, project=project)
        details = {"voice": self.voice} if self.voice is not None else None
        return SafetyStopped(text, details, volume=volume, project=project)


class SafetyStopped(FullcastError):
    """A run stopped by ``SafetyStop``."""
