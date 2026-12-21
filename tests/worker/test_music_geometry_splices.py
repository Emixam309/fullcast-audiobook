"""Every kind of splice rendered on a known signal: the samples at the splice, by hand."""

from __future__ import annotations

import math

import numpy as np
import pytest

from fullcast.music.placing import Chain, Leg, Splice, route_length
from fullcast.worker.music_geometry import (
    RenderInputError,
    music_track,
    splice_positions,
    to_pcm16,
)


def ramp(length: int, step: int = 10, base: int = 0) -> np.ndarray:
    """A decoding whose sample ``i`` is ``base + step * i`` (its opposite on the right)."""
    values = (base + step * np.arange(length)).astype(np.int16)
    return np.stack([values, -values], axis=1)


A = ramp(100)
B = ramp(50, step=20, base=3000)
DECODED = {"t0001": A, "t0002": B}


def splice(kind: str, frm: int, to: int, fade: int = 0, shape: str = "linear",
           to_track: str | None = None) -> Splice:  # fmt: skip
    return Splice(f"x{kind}", kind, "t0001", to_track, frm, to, fade, shape)


def leg(track: str = "t0001", **kw) -> Leg:
    fields = {"cue": "c", "track": track, "length": len(DECODED[track]), "enter": None,
              "path": (), "end_how": "track_end", "end": None, "fade_samples": 0}  # fmt: skip
    fields.update(kw)
    return Leg(**fields)


def left(track: np.ndarray) -> list[int]:
    return to_pcm16(track)[:, 0].tolist()


def length_of(legs) -> int:
    return route_length(Chain(tuple(legs), 0, None, 0, False))


def test_a_linear_loop_of_four_samples_by_hand():
    legs = [leg(path=(splice("loop", 60, 20, fade=4),))]
    track = music_track(DECODED, legs)
    assert len(track) == 140 == length_of(legs) and splice_positions(legs) == (60,)
    # x = 1/8, 3/8, 5/8, 7/8: a[58 + k] * (1 - x) + a[18 + k] * x
    assert left(track[58:62]) == [530, 440, 350, 260]
    assert np.array_equal(to_pcm16(track[:58]), A[:58])  # a up to from - N/2 - 1
    assert np.array_equal(to_pcm16(track[62:]), A[22:])  # a again from to + N/2
    assert np.array_equal(to_pcm16(track[:, 1]), -to_pcm16(track[:, 0]))


def test_a_power_loop_of_four_samples_by_hand():
    track = music_track(DECODED, [leg(path=(splice("loop", 60, 20, fade=4, shape="power"),))])
    xs = [(k + 0.5) / 4 for k in range(4)]
    by_hand = [(580 + 10 * k) * math.cos(math.pi * x / 2) + (180 + 10 * k)
               * math.sin(math.pi * x / 2) for k, x in enumerate(xs)]  # fmt: skip
    assert np.allclose(track[58:62, 0] * 32768, by_hand, atol=1e-3)
    exact = [np.float32(a / 32768) * np.float32(math.cos(math.pi * x / 2))
             + np.float32(b / 32768) * np.float32(math.sin(math.pi * x / 2))
             for a, b, x in zip((580, 590, 600, 610), (180, 190, 200, 210), xs,
                                strict=True)]  # fmt: skip
    assert track[58:62, 0].tolist() == exact


def test_a_clean_cut_and_a_jump_to_the_ending():
    track = music_track(DECODED, [leg(path=(splice("loop", 60, 20),))])
    assert np.array_equal(to_pcm16(track), np.concatenate([A[:60], A[20:]]))
    jump = [leg(path=(splice("jump", 30, 80, fade=4),))]
    track = music_track(DECODED, jump)
    assert len(track) == 50 and splice_positions(jump) == (30,)
    assert np.array_equal(to_pcm16(track[:28]), A[:28])
    assert np.array_equal(to_pcm16(track[32:]), A[82:])


def test_the_length_does_not_depend_on_the_fade():
    lengths = {len(music_track(DECODED, [leg(path=(splice("loop", 60, 20, fade=n),))]))
               for n in (0, 2, 4, 16)}  # fmt: skip
    assert lengths == {140}


def test_an_entry_fades_in_and_a_stop_fades_out():
    entered = [leg(enter=splice("entry", 0, 40, fade=4))]
    track = music_track(DECODED, entered)
    assert len(track) == 60 and splice_positions(entered) == (0,)
    assert left(track[:4]) == [50, 154, 262, 376]  # a[40 + k] * x
    assert np.array_equal(to_pcm16(track[4:]), A[44:])
    stopped = [leg(end_how="stop", end=splice("stop", 50, 0, fade=4))]
    track = music_track(DECODED, stopped)
    assert len(track) == 50 and splice_positions(stopped) == (50,)
    assert left(track[46:]) == [402, 294, 180, 61]  # a[46 + k] * (1 - x)
    assert np.array_equal(to_pcm16(track[:46]), A[:46])


def test_a_crossing_between_two_tracks():
    cross = splice("cross", 60, 10, fade=4, to_track="t0002")
    legs = [leg(end_how="cross", end=cross), leg("t0002", enter=cross)]
    track = music_track(DECODED, legs)
    assert len(track) == 100 == length_of(legs) and splice_positions(legs) == (60,)
    # a[58 + k] * (1 - x) + b[8 + k] * x
    assert left(track[58:62]) == [round(580 * 0.875 + 3160 * 0.125),
                                  round(590 * 0.625 + 3180 * 0.375),
                                  round(600 * 0.375 + 3200 * 0.625),
                                  round(610 * 0.125 + 3220 * 0.875)]  # fmt: skip
    assert np.array_equal(to_pcm16(track[62:]), B[12:])


def test_a_chain_of_several_splices():
    legs = [leg(enter=splice("entry", 0, 10, fade=2), path=(splice("loop", 50, 20, fade=4),
                splice("jump", 60, 80, fade=2, shape="power")), end_how="stop",
                end=splice("stop", 95, 0, fade=2))]  # fmt: skip
    track = music_track(DECODED, legs)
    assert len(track) == 40 + 40 + 15 == length_of(legs)
    assert splice_positions(legs) == (0, 40, 80, 95)
    assert np.array_equal(to_pcm16(track[2:38]), A[12:48])
    assert np.array_equal(to_pcm16(track[42:79]), A[22:59])


@pytest.mark.parametrize(("legs", "code"), [
    ([leg(path=(splice("loop", 60, 20, fade=3),))], "fade_odd"),
    ([leg(path=(splice("jump", 30, 1, fade=4),))], "fade_outside"),
    ([leg(enter=splice("entry", 0, 40), path=(splice("loop", 41, 20, fade=4),))],
     "fade_overlap"),
    ([leg(end_how="stop", end=splice("stop", 120, 0))], "point_outside"),
])  # fmt: skip
def test_what_the_geometry_refuses(legs, code):
    with pytest.raises(RenderInputError) as refused:
        music_track(DECODED, legs)
    assert refused.value.code == code and isinstance(refused.value, ValueError)
