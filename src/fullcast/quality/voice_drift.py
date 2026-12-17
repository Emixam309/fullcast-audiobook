"""Voice drift: a take whose voice no longer sounds like its references.

Whisper may still recognise every word of a take whose voice glitches (the voice "completely
glitches on some lines"), and it scores interjections poorly anyway. The voice is compared with
the centre of the ECAPA embeddings of the voice's references: the whole take, and its worst
stretch of 1.2 s. Thresholds are those of the old after-the-fact scan (similarity 0.55 for the
whole take, 0.4 for the worst stretch), as cosine distances.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from fullcast.quality.signal import Sound

DRIFT_MAX = 0.45  # 1 - 0.55
WINDOW_DRIFT_MAX = 0.60  # 1 - 0.40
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
    return Drift(distances[0], max(distances))


def drift_problems(drift: Drift | None) -> list[tuple[str, float]]:
    if drift is None:
        return []
    problems = []
    if drift.distance > DRIFT_MAX:
        problems.append(("voice_drift", drift.distance))
    if drift.worst_window > WINDOW_DRIFT_MAX:
        problems.append(("voice_drift_window", drift.worst_window))
    return problems
