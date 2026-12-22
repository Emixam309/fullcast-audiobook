"""The music_vocals op: the share of a track that is sung, frame by frame."""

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
    sung = mv.sung_frames(voice, mix, RATE)
    assert sung.tolist() == [False] * 16 + [True] * 24  # 4 frames a second
    assert mv.runs_without(sung) == [(0.0, 4.0)]


def test_a_voice_far_under_the_loudest_frame_is_not_sung():
    mix = np.concatenate([tone(2, 0.9), tone(2, 0.001)])
    voice = np.concatenate([tone(2, 0.0), tone(2, 0.001)])  # loud next to a quiet mix only
    assert not mv.sung_frames(voice, mix, RATE).any()


def under(sound: np.ndarray, db: float) -> np.ndarray:
    return sound * np.float32(10 ** (-db / 20))


def test_a_voice_10_db_under_the_track_is_sung_and_13_db_under_is_not():
    mix = tone(6, 0.5)
    voice = np.concatenate([under(mix[: 3 * RATE], 10), under(mix[3 * RATE :], 13)])
    assert mv.sung_frames(voice, mix, RATE).tolist() == [True] * 12 + [False] * 12


def test_the_runs_without_singing_are_on_the_quarter_second_grid():
    mix = tone(8, 0.5)
    voice = mix.copy()
    voice[int(1.25 * RATE) : int(3.5 * RATE)] = 0  # 2.25 s without voice
    voice[int(5.0 * RATE) : int(6.75 * RATE)] = 0  # 1.75 s
    sung = mv.sung_frames(voice, mix, RATE)
    assert mv.runs_without(sung) == [(1.25, 3.5), (5.0, 6.75)]


def test_digital_silence_at_the_start_of_a_track_is_not_sung():
    mix = np.concatenate([np.zeros(2 * RATE, dtype=np.float32), tone(2, 0.5)])
    sung = mv.sung_frames(mix.copy(), mix, RATE)
    assert mv.runs_without(sung) == [(0.0, 2.0)]
