"""How suspect a kept take sounds: the old glitch scan's sum of sound deviations, per take.

A voice may glitch on a line while Whisper still recognises its words: the take check passes
it. The old scan ranked a volume's takes by a sum of deviations, to listen to the worst ones:

- the voice's similarity to its centre, on the whole take: ``max(0, 0.55 - sim) * 4``;
- the same on its worst stretch of 1.2 s: ``max(0, 0.4 - sim_min) * 2``;
- its pace over the voice's median: ``max(0, pace - 1.6)``;
- its share of hissing loud frames: ``hiss * 3``;
- for takes over 1.5 s, the take's score: ``max(0, 0.85 - score)``.

Nothing is measured again here: the values come from the take's record (``quality.verdict``),
the score from its verdict as the rule stands now (``quality.forced``). The record stores a
cosine distance (similarity = 1 - distance), and stores the sound values only as notes, when
they cross a bound: a distance over 0.60 (the voice terms count from 0.45 and 0.60; the
distances a record now keeps apart, ``TakeRecord.voice_distances``, are not read here), a pace
over 1.6 (its term is whole), a hiss share over 0.3 (under it, its term is lost). A take whose
record holds none of them scores on its text alone. Standard library only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from fullcast.quality.verdict import Verdict

# the old scan's bounds and weights, as they were
VOICE_SIMILAR = 0.55
VOICE_WEIGHT = 4.0
WINDOW_SIMILAR = 0.4
WINDOW_WEIGHT = 2.0
PACE_SLOW = 1.6
HISS_WEIGHT = 3.0
SCORE_GOOD = 0.85
TOO_SHORT = 0.25  # seconds: no voice measure (``voice_drift.MIN_SECONDS``, numpy-free here)
SCORE_MIN_SECONDS = 1.5  # shorter takes (interjections): Whisper scores them poorly anyway
# Default of ``[engine] suspects``: the most suspect takes of a volume listed to listen to.
SUSPECTS = 20

# the parts, by the code of the reason each is read from ("score": the verdict's score)
PARTS = ("voice_drift", "voice_drift_window", "slow_pace", "hiss", "score")


@dataclass(frozen=True)
class Suspicion:
    """A take's suspicion and its non-zero parts, as (code, value), in ``PARTS`` order."""

    value: float
    parts: tuple[tuple[str, float], ...] = ()


def suspicion(verdict: Verdict, seconds: float) -> Suspicion | None:
    """The suspicion of a take kept with ``verdict`` and lasting ``seconds``; None for a take
    too short to judge (under 0.25 s, as the old scan skipped them)."""
    if seconds < TOO_SHORT:
        return None
    values = {r.code: r.value for r in verdict.reasons}
    drift = values.get("voice_drift", values.get("voice_drift_short"))
    terms = {
        "voice_drift": 0.0
        if drift is None
        else max(0.0, VOICE_SIMILAR - (1 - drift)) * VOICE_WEIGHT,
        "voice_drift_window": (
            max(0.0, WINDOW_SIMILAR - (1 - values["voice_drift_window"])) * WINDOW_WEIGHT
            if "voice_drift_window" in values
            else 0.0
        ),
        "slow_pace": max(0.0, values["slow_pace"] - PACE_SLOW) if "slow_pace" in values else 0.0,
        "hiss": values.get("hiss", 0.0) * HISS_WEIGHT,
        "score": max(0.0, SCORE_GOOD - verdict.score) if seconds > SCORE_MIN_SECONDS else 0.0,
    }
    parts = tuple((code, round(terms[code], 2)) for code in PARTS if round(terms[code], 2) > 0)
    return Suspicion(round(sum(terms.values()), 2), parts)


def most_suspect(
    items: Sequence[tuple[object, Suspicion]], count: int
) -> list[tuple[object, Suspicion]]:
    """The ``count`` items of highest suspicion, highest first (a stable sort: ties keep their
    order); takes of suspicion 0 are never listed; ``count`` 0: none."""
    ranked = sorted((i for i in items if i[1].value > 0), key=lambda i: -i[1].value)
    return ranked[: max(0, count)]
