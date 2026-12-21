"""The fingerprint of a route through every kind of splice, at GEOMETRY 1.

Changing this computation without changing ``placing.GEOMETRY`` breaks this test: a kept
transition would then be rendered otherwise than the owner heard it. The signal is integer
arithmetic only, and the fade tables come from ``math`` in float64, so the digest is the same
under Linux and under Windows.
"""

from __future__ import annotations

import hashlib

import numpy as np

from fullcast.music import placing
from fullcast.music.placing import Leg, Splice
from fullcast.worker.music_geometry import music_track, to_pcm16

FINGERPRINT = "d3f425bde938b2a941e2b06abbb6655033389f32388ce51239c15da57d48b3bc"


def signal(length: int) -> np.ndarray:
    index = np.arange(length, dtype=np.int64)
    left = (index * 7919) % 20001 - 10000
    right = (index * 104729 + 17) % 16001 - 8000
    return np.stack([left, right], axis=1).astype(np.int16)


def test_the_fingerprint_of_every_splice_is_fixed():
    decoded = {"t0001": signal(20000)}
    legs = [Leg("c1", "t0001", 20000,
                Splice("x1", "entry", "t0001", None, 0, 1000, 64, "linear"),
                (Splice("x2", "loop", "t0001", None, 12000, 4000, 480, "power"),
                 Splice("x3", "jump", "t0001", None, 15000, 17000, 240, "linear")),
                "stop", Splice("x4", "stop", "t0001", None, 19000, 0, 200, "power"),
                0)]  # fmt: skip
    track = music_track(decoded, legs)
    assert len(track) == 11000 + 11000 + 2000
    digest = hashlib.sha256(to_pcm16(track).tobytes()).hexdigest()
    assert placing.GEOMETRY == 1
    assert digest == FINGERPRINT
