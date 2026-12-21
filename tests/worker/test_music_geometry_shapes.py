"""The two shapes that take up a splice heard elsewhere as it was heard: ``ramp`` and ``sqrt``,
bounds included, an odd fade allowed."""

from __future__ import annotations

import math

import numpy as np
import pytest
from music_signals import noise, pcm

from fullcast.music.placing import Chain, Leg, Splice, offset_of, route_length
from fullcast.worker.music_geometry import (
    SHAPES,
    RenderInputError,
    music_track,
    splice_positions,
    to_pcm16,
)
from fullcast.worker.music_listen import compare_window, listen_sound


def signal(length: int, step: int, base: int) -> np.ndarray:
    values = (base + step * np.arange(length)).astype(np.int16)
    return np.stack([values, -values], axis=1)


A = signal(100, 10, 0)
DECODED = {"t0001": A}
SCALE = 32768.0


def loop_leg(count: int, shape: str) -> Leg:
    loop = Splice("x1", "loop", "t0001", None, 60, 20, count, shape)
    return Leg("c", "t0001", 100, None, (loop,), "track_end", None, 0)


def tables(count: int, shape: str) -> tuple[list[float], list[float]]:
    rs = [k / (count - 1) if count > 1 else 0.0 for k in range(count)]
    if shape == "ramp":
        return rs, [1 - r for r in rs]
    return [math.sqrt(r) for r in rs], [math.sqrt(1 - r) for r in rs]


def test_the_four_shapes():
    assert SHAPES == ("linear", "power", "ramp", "sqrt")


@pytest.mark.parametrize("shape", ["ramp", "sqrt"])
@pytest.mark.parametrize("count", [4, 5, 1])
def test_a_loop_fade_by_hand_from_a_alone_to_b_alone(shape, count):
    track = music_track(DECODED, [loop_leg(count, shape)])
    assert len(track) == 60 + 80  # the length of the route does not depend on the fade
    low = count // 2
    fade_in, fade_out = tables(count, shape)
    at = 60  # the splice in the track
    for k in range(count):
        a, b = A[60 - low + k, 0] / SCALE, A[20 - low + k, 0] / SCALE
        assert track[at - low + k, 0] == np.float32(a * fade_out[k] + b * fade_in[k])
    assert track[at - low, 0] == np.float32(A[60 - low, 0] / SCALE)  # a alone
    if count > 1:
        assert track[at - low + count - 1, 0] == np.float32(A[20 - low + count - 1, 0] / SCALE)
    # outside the fade the track is the decoding: a before it, b after it
    assert np.array_equal(to_pcm16(track[: at - low]), A[: 60 - low])
    assert np.array_equal(to_pcm16(track[at - low + count :]), A[20 - low + count :])


def test_an_odd_fade_keeps_the_places_of_the_splices_and_of_the_anchors():
    leg = loop_leg(5, "sqrt")
    assert splice_positions([leg]) == (60,)
    chain = Chain((leg,), 0, None, 0, False)
    assert route_length(chain) == 140 and offset_of(chain, 0, 30, 2) == 70


def test_an_odd_fade_stays_refused_for_linear_and_power():
    for shape in ("linear", "power"):
        with pytest.raises(RenderInputError) as refused:
            music_track(DECODED, [loop_leg(5, shape)])
        assert refused.value.code == "fade_odd"


def test_an_entry_and_a_stop_with_the_new_shapes_fade_over_their_n_samples():
    entry = Splice("x2", "entry", "t0001", None, 0, 10, 3, "ramp")
    stop = Splice("x3", "stop", "t0001", None, 50, 0, 3, "sqrt")
    track = music_track(DECODED, [Leg("c", "t0001", 100, entry, (), "stop", stop, 0)])
    assert len(track) == 40
    assert track[0, 0] == 0.0 and track[2, 0] == np.float32(A[12, 0] / SCALE)
    assert track[1, 0] == np.float32(A[11, 0] / SCALE * 0.5)
    assert track[-1, 0] == 0.0 and track[-3, 0] == np.float32(A[47, 0] / SCALE)


def test_the_listening_sound_of_an_odd_sqrt_splice_equals_the_mix_around_it():
    decoded = {"t0001": pcm(noise(3.0, 0.2, seed=7, channels=2))}
    jump = Splice("x4", "jump", "t0001", None, 96001, 48000, 481, "sqrt")
    sound, (heard_at,) = listen_sound(decoded, jump, "splice", 1.0, 1.0)
    leg = Leg("c", "t0001", len(decoded["t0001"]), None, (jump,), "track_end", None, 0)
    track = music_track(decoded, [leg])
    (at,) = splice_positions([leg])
    verdict = compare_window(sound, heard_at, track, at, before=48000, after=48000,
                             decode_changed=False)  # fmt: skip
    assert verdict.how == "same"
