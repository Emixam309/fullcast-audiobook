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
they cross a bound: a distance over 0.60 (the voice terms count from 0.45 and 0.60), a pace
over 1.6 (its term is whole), a hiss share over 0.3 (under it, its term is lost). A take whose
record holds none of them scores on its text alone.

A voice with a drift bound of its own (``quality.voice_bounds``) has another first term, read
from the distance the record keeps of every take (``TakeRecord.voice_distances``), noted or
not: how far it lies over that bound, in spreads of the voice, ``max(0, distance - bound) /
spread * 0.25``. A take under ``JUDGED_SECONDS`` keeps the old term, past the fixed bound:
the voice's own comes from longer takes only, and interjections would fill the list. The other
terms do not change. Standard library only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from fullcast.quality.verdict import Verdict
from fullcast.quality.voice_bounds import DRIFT_MAX, JUDGED_SECONDS, VoiceBound

# the old scan's bounds and weights, as they were
VOICE_SIMILAR = 0.55
VOICE_WEIGHT = 4.0
WINDOW_SIMILAR = 0.4
WINDOW_WEIGHT = 2.0
PACE_SLOW = 1.6
HISS_WEIGHT = 3.0
SCORE_GOOD = 0.85
# PROVISIONAL, never checked on a real volume: the weight of one spread over the voice's own
# bound (four of them count 1, as a distance of 0.70 does in the old scan's term)...
SPREAD_WEIGHT = 0.25
# ... and the least spread it is counted in: a voice whose takes hardly differ would otherwise
# outweigh every other sound.
SPREAD_MIN = 0.02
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


def suspicion(
    verdict: Verdict, seconds: float, voice: tuple[float, VoiceBound] | None = None
) -> Suspicion | None:
    """The suspicion of a take kept with ``verdict`` and lasting ``seconds``; None for a take
    too short to judge (under 0.25 s, as the old scan skipped them). ``voice``: the take's
    distance and the bound of its voice, when that is the voice's own (None: the old scan's
    term, as for any take under ``JUDGED_SECONDS``)."""
    if seconds < TOO_SHORT:
        return None
    values = {r.code: r.value for r in verdict.reasons}
    drift = values.get("voice_drift", values.get("voice_drift_short"))
    if voice is not None and seconds < JUDGED_SECONDS:
        # as noted under the fixed bound, whichever bound noted it when it was made
        drift = voice[0] if voice[0] > DRIFT_MAX else None
        voice = None
    if voice is not None:
        distance, bound = voice
        spreads = max(0.0, distance - bound.bound) / max(bound.spread or 0.0, SPREAD_MIN)
        drifted = spreads * SPREAD_WEIGHT
    else:
        drifted = 0.0 if drift is None else max(0.0, VOICE_SIMILAR - (1 - drift)) * VOICE_WEIGHT
    terms = {
        "voice_drift": drifted,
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
