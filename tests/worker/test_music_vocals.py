"""The music_vocals op: the share of a track that is sung, second by second."""

from __future__ import annotations

import numpy as np

from fullcast.worker import music_vocals as mv

RATE = 1000


def tone(seconds: float, level: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return (level * np.sin(2 * np.pi * 50 * t)).astype(np.float32)


def test_a_voice_close_to_the_track_is_sung_and_the_rest_is_vocal_free():
    mix = np.concatenate([tone(4, 0.5), tone(6, 0.5)])
    voice = np.concatenate([tone(4, 0.001), tone(6, 0.4)])  # sung from 4 s
    sung = mv.sung_seconds(voice, mix, RATE)
    assert sung.tolist() == [False] * 4 + [True] * 6
    assert mv.runs_without(sung) == [(0.0, 4.0)]


def test_a_voice_far_under_the_loudest_second_is_not_sung():
    mix = np.concatenate([tone(2, 0.9), tone(2, 0.001)])
    voice = np.concatenate([tone(2, 0.0), tone(2, 0.001)])  # loud next to a quiet mix only
    assert not mv.sung_seconds(voice, mix, RATE).any()
