"""The music track of a chain, before any gain, and its rounding to 16-bit integers."""

from __future__ import annotations

import hashlib
import math

import numpy as np
import pytest
from music_signals import noise, pcm

from fullcast.music import placing
from fullcast.music.placing import Leg, Splice
from fullcast.worker import music_geometry
from fullcast.worker.music_geometry import RenderInputError, music_track, to_pcm16


def leg(track: str, length: int, end_how: str = "track_end", fade: int = 0, **kw) -> Leg:
    fields = {"cue": "c1", "track": track, "length": length, "enter": None, "path": (),
              "end_how": end_how, "end": None, "fade_samples": fade}  # fmt: skip
    fields.update(kw)
    return Leg(**fields)


def test_geometry_comes_from_the_placing():
    assert music_geometry.GEOMETRY is placing.GEOMETRY


def test_outside_a_fade_the_track_is_the_decoding():
    decoded = {"t0001": pcm(noise(1.0, 0.2, seed=3, channels=2)),
               "t0002": pcm(noise(0.5, 0.1, seed=4, channels=2))}  # fmt: skip
    legs = [leg("t0001", 48000), leg("t0002", 24000, "fade", fade=4800)]
    track = music_track(decoded, legs)
    assert track.dtype == np.float32 and track.shape == (72000, 2)
    expected = np.concatenate([decoded["t0001"], decoded["t0002"]]).astype(np.float32) / 32768
    assert np.array_equal(track[: 72000 - 4800], expected[: 72000 - 4800])
    assert np.array_equal(to_pcm16(track[: 72000 - 4800]), np.concatenate(
        [decoded["t0001"], decoded["t0002"][: 24000 - 4800]]))  # fmt: skip


def test_the_fade_out_has_the_power_shape():
    decoded = {"t0001": np.full((10, 2), 16384, dtype=np.int16)}
    track = music_track(decoded, [leg("t0001", 10, "fade", fade=4)])
    by_hand = [0.98078528, 0.83146961, 0.55557023, 0.19509032]  # cos(pi x / 2), x = (k + .5) / 4
    assert np.allclose(track[6:, 0], [0.5 * v for v in by_hand], atol=1e-7)
    exact = [np.float32(0.5) * np.float32(math.cos(math.pi * ((k + 0.5) / 4) / 2))
             for k in range(4)]  # fmt: skip
    assert track[6:, 0].tolist() == exact and track[6:, 1].tolist() == exact
    assert np.all(track[:6] == np.float32(0.5))


# The digest of the track below at GEOMETRY 1.
FINGERPRINT = "6ebe01cf5aff48a063a50134c66e1a90da2585d70449758188e80af06c44021a"


def test_the_fingerprint_of_the_geometry_is_fixed():
    # Changing the computation without raising GEOMETRY breaks this test.
    ramp = np.arange(-9000, 9000, 9, dtype=np.int16)
    decoded = {"t0001": np.stack([ramp, -ramp], axis=1)}
    track = music_track(decoded, [leg("t0001", len(ramp), "fade", fade=600)])
    digest = hashlib.sha256(to_pcm16(track).tobytes()).hexdigest()
    assert placing.GEOMETRY == 1
    assert digest == FINGERPRINT


def test_to_pcm16_rounds_half_to_even_and_bounds():
    halves = np.array([[0.5, 1.5], [2.5, -0.5], [-1.5, -2.5]], dtype=np.float32) / 32768
    assert to_pcm16(halves).tolist() == [[0, 2], [2, 0], [-2, -2]]
    beyond = np.array([[1.0, -1.0], [2.0, -2.0]], dtype=np.float32)
    out = to_pcm16(beyond)
    assert out.dtype == np.int16 and out.tolist() == [[32767, -32768], [32767, -32768]]


@pytest.mark.parametrize("change", [
    {"path": (Splice("x1", "loop", "t0001", None, 25, 2, 0, "power"),)},
    {"enter": Splice("x2", "entry", "t0001", None, 0, 25, 0, "power")},
    {"end_how": "stop"},
    {"end_how": "cross"},
])  # fmt: skip
def test_a_route_that_cannot_be_played_is_refused(change):
    decoded = {"t0001": np.zeros((20, 2), dtype=np.int16)}
    with pytest.raises(RenderInputError):
        music_track(decoded, [leg("t0001", 20, **change)])


def test_a_decoding_of_another_length_is_refused():
    decoded = {"t0001": np.zeros((20, 2), dtype=np.int16)}
    with pytest.raises(RenderInputError) as refused:
        music_track(decoded, [leg("t0001", 21)])
    assert refused.value.code == "decoding_length" and isinstance(refused.value, ValueError)
    with pytest.raises(RenderInputError) as refused:
        music_track({"t0001": np.zeros((20,), dtype=np.int16)}, [leg("t0001", 20)])
    assert refused.value.code == "decoding_shape"
    with pytest.raises(RenderInputError) as refused:
        music_track(decoded, [leg("t0001", 20, "fade", fade=21)])
    assert refused.value.code == "fade_too_long"


def test_a_fade_until_ends_at_that_sample_of_the_track():
    decoded = {"t0001": np.full((20, 2), 16384, dtype=np.int16)}
    track = music_track(decoded, [leg("t0001", 20, "fade", fade=4, until=10)])
    assert len(track) == 10
    assert np.all(track[:6] == np.float32(0.5)) and np.all(track[6:] < np.float32(0.5))
