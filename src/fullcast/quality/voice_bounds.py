"""Beyond which distance a voice has drifted: a bound of its own for each voice.

One fixed bound (``DRIFT_MAX``) refuses good takes of a voice whose references are far from how
it usually sounds, and lets a steady voice go wrong without a word. A voice is judged against
its own kept takes instead: their usual distance to the centre of its references (the median)
and their spread around it (the median absolute deviation, scaled to a standard deviation):

    bound = usual + K * spread, brought back into [BOUND_MIN, BOUND_MAX]

Takes shorter than ``JUDGED_SECONDS`` are not counted (their distances mean little), nor are
those measured against other references: distances to two centres do not compare. Under
``MIN_TAKES`` takes, the fixed bound holds.

``K``, ``MIN_TAKES``, ``BOUND_MIN`` and ``BOUND_MAX`` were chosen on paper, then kept after a
look at one real volume (skills/reference/checks.md, "Sound and voice checks"); no listening has
confirmed them. They are written here only.

``voice_bounds`` is a pure function (no project, no file); ``quality.voice_history`` gives it
the takes of a project. Standard library only.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from statistics import median

# The fixed bound: chosen on 300 takes of one volume (``quality.voice_drift``).
DRIFT_MAX = 0.60
JUDGED_SECONDS = 1.5  # chosen likewise; shorter takes are noted only, and not counted here

# Kept after one real volume, not confirmed by ear (see above).
K = 4.0
MIN_TAKES = 40
BOUND_MIN = 0.35
BOUND_MAX = 0.75

MAD_TO_DEVIATION = 1.4826  # a median absolute deviation as a standard deviation


@dataclass(frozen=True)
class VoiceBound:
    """The bound of a voice against one set of references: the ``takes`` counted, their
    ``usual`` distance and its ``spread`` (None without a take counted), and whether the
    ``bound`` is the voice's ``own`` or the fixed one."""

    takes: int
    usual: float | None
    spread: float | None
    bound: float
    own: bool


def voice_bounds(
    measures: Iterable[tuple[str, str, float, float]],
    *,
    k: float = K,
    min_takes: int = MIN_TAKES,
    bound_min: float = BOUND_MIN,
    bound_max: float = BOUND_MAX,
    fixed: float = DRIFT_MAX,
    judged_seconds: float = JUDGED_SECONDS,
) -> dict[tuple[str, str], VoiceBound]:
    """The bound of each (voice, print of its centre) of ``measures``: (voice, print,
    distance of the whole take, seconds of the take), one per take."""
    distances: dict[tuple[str, str], list[float]] = {}
    for voice, centre, distance, seconds in measures:
        found = distances.setdefault((voice, centre), [])
        if seconds >= judged_seconds:
            found.append(distance)
    out = {}
    for name, values in distances.items():
        if not values:
            out[name] = VoiceBound(0, None, None, fixed, False)
            continue
        usual = median(values)
        spread = median(abs(v - usual) for v in values) * MAD_TO_DEVIATION
        own = len(values) >= min_takes
        bound = min(max(usual + k * spread, bound_min), bound_max) if own else fixed
        out[name] = VoiceBound(len(values), round(usual, 4), round(spread, 4), round(bound, 4), own)
    return out
