"""The music track of a chain: what its legs play, before any gain (geometry ``GEOMETRY``).

One function makes it, for the listening sounds and for the rendering of the chapters alike.
Every instant is a sample of the canonical decoding (48 kHz, stereo, 16-bit integers). The
track is in float32, at the scale of the decoding's integers divided by 32768; outside a fade
it **is** the decoding. A fade's table is computed in float64 with ``math`` then converted to
float32: numpy's float32 functions may differ by one bit from one machine to another.

For now a leg plays its whole track from its start, and ends with it (``track_end``) or with
a fade-out (``fade``, power shape over the last ``fade_samples``). Entries, paths, stops and
crossings are a later task.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from fullcast.music.placing import GEOMETRY, Leg

__all__ = ["GEOMETRY", "RenderInputError", "music_track", "to_pcm16"]


class RenderInputError(ValueError):
    """Inputs the music maths refuse; ``code`` names the case in a few words."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_SCALE = np.float32(32768.0)


def _fade_out(count: int) -> np.ndarray:
    """``cos(pi x / 2)`` with ``x = (k + 0.5) / count``, float64 by ``math``, then float32."""
    return np.array(
        [math.cos(math.pi * ((k + 0.5) / count) / 2) for k in range(count)], dtype=np.float64
    ).astype(np.float32)


def _leg_track(decoded: Mapping[str, np.ndarray], leg: Leg) -> np.ndarray:
    if leg.enter is not None or leg.path or leg.end_how not in ("track_end", "fade"):
        raise NotImplementedError("entries, paths, stops and crossings are not rendered yet")
    pcm = np.asarray(decoded[leg.track])
    if pcm.ndim != 2 or pcm.shape[1] != 2:
        raise RenderInputError(
            "decoding_shape", f"{leg.track}: a decoding is stereo, (n, 2); got {pcm.shape}"
        )
    if len(pcm) != leg.length:
        raise RenderInputError(
            "decoding_length",
            f"{leg.track}: the decoding has {len(pcm)} samples, the leg {leg.length}",
        )
    part = pcm.astype(np.float32) / _SCALE
    if leg.end_how == "fade" and leg.fade_samples > 0:
        if leg.fade_samples > len(part):
            raise RenderInputError(
                "fade_too_long", f"{leg.track}: a fade of {leg.fade_samples} samples is too long"
            )
        part[-leg.fade_samples :] *= _fade_out(leg.fade_samples)[:, None]
    return part


def music_track(decoded: Mapping[str, np.ndarray], legs: Sequence[Leg]) -> np.ndarray:
    """The music track of a chain's ``legs``, without any gain: float32, ``(n, 2)``.
    ``decoded`` maps a track to its decoding (16-bit integers, ``(n, 2)``).
    ``NotImplementedError`` for what is not rendered yet; ``RenderInputError`` for a decoding
    that is not stereo or not as long as the leg, or a fade longer than the track."""
    parts = [_leg_track(decoded, leg) for leg in legs]
    if not parts:
        return np.zeros((0, 2), dtype=np.float32)
    return np.concatenate(parts) if len(parts) > 1 else parts[0]


def to_pcm16(track: np.ndarray) -> np.ndarray:
    """``track`` as 16-bit integers: to the nearest, half to even, bounded."""
    scaled = np.rint(np.asarray(track, dtype=np.float64) * 32768.0)
    return np.clip(scaled, -32768, 32767).astype(np.int16)
