"""Voice drift: a take whose voice no longer sounds like its references.

Whisper may still recognise every word of a take whose voice glitches (the voice "completely
glitches on some lines"), and it scores interjections poorly anyway. The voice is compared with
the centre of the ECAPA embeddings of the voice's references: the whole take, and its worst
stretch of 1.2 s.

The old after-the-fact scan only ranked takes for listening, by similarity to a centre built
from many clips of the voice (0.55 for the whole take, 0.4 for the worst stretch). Against a
centre of the voice's few references those bounds refused 38 % of 300 real takes the old
control accepted. The bounds below were CHOSEN on those 300 takes of one volume (validation of
Task 12), not inherited: a take is refused when the whole of it is beyond distance 0.60 and it
lasts at least 1.5 s; the worst stretch, and shorter takes, are noted only. Check them on more
volumes before trusting them further.

The whole take is judged by the bound of its own voice once enough takes of it were measured
(``quality.voice_bounds``, where both bounds are written); 0.60 holds until then. The worst
stretch keeps its fixed bound.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from fullcast.quality.signal import Sound
from fullcast.quality.voice_bounds import DRIFT_MAX, JUDGED_SECONDS

WINDOW_DRIFT_MAX = 0.60  # noted only
WINDOW = 1.2  # seconds
WINDOW_HOP = 0.6
MIN_SECONDS = 0.25  # shorter: too little voice to judge

Embed = Callable[[Sequence[np.ndarray], int], Sequence[np.ndarray]]


def centre(embeddings: Sequence[np.ndarray]) -> np.ndarray:
    """Unit-length mean of the unit-length embeddings of a voice's references."""
    units = [np.asarray(e, dtype=np.float64) / np.linalg.norm(e) for e in embeddings]
    mean = np.mean(units, axis=0)
    return mean / np.linalg.norm(mean)


@dataclass(frozen=True)
class Drift:
    distance: float  # whole take
    worst_window: float  # worst stretch of WINDOW seconds (the whole take when shorter)
    seconds: float


def measure_drift(sound: Sound, voice_centre: np.ndarray, embed: Embed) -> Drift | None:
    """Cosine distances to the voice's centre; None for a take too short to judge."""
    if sound.seconds < MIN_SECONDS:
        return None
    clips = [sound.samples]
    size, hop = int(WINDOW * sound.rate), int(WINDOW_HOP * sound.rate)
    if len(sound.samples) > size:
        clips += [sound.samples[i : i + size] for i in range(0, len(sound.samples) - size + 1, hop)]
    vectors = embed(clips, sound.rate)
    unit = voice_centre / np.linalg.norm(voice_centre)
    distances = [1.0 - float(np.dot(v, unit) / np.linalg.norm(v)) for v in vectors]
    return Drift(distances[0], max(distances), sound.seconds)


def drift_problems(
    drift: Drift | None, bound: float = DRIFT_MAX
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """(refusals, notes) as (code, distance); ``bound``: of the whole take, for its voice."""
    refusals: list[tuple[str, float]] = []
    notes: list[tuple[str, float]] = []
    if drift is None:
        return refusals, notes
    if drift.distance > bound:
        if drift.seconds >= JUDGED_SECONDS:
            refusals.append(("voice_drift", drift.distance))
        else:
            notes.append(("voice_drift_short", drift.distance))
    if drift.worst_window > WINDOW_DRIFT_MAX:
        notes.append(("voice_drift_window", drift.worst_window))
    return refusals, notes
