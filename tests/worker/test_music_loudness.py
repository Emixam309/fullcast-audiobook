"""Loudness (BS.1770, gated), level profile and levelling of the music, in numpy."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest
from music_signals import clicks, noise, silence, sine, stereo_noise

from fullcast.assembly import loudness as host_loudness
from fullcast.worker import music_loudness
from fullcast.worker.music_loudness import integrated_loudness, level_profile, levelling

RATE = 48000


@pytest.mark.parametrize("signal", [
    sine(997.0, 3.0, 0.3),
    noise(4.0, 0.05, seed=2),
    np.concatenate([clicks(3.0, 0.25, 0.6), silence(1.0), noise(2.0, 0.01, seed=5)]),
], ids=["sine", "noise", "clicks-silence-noise"])  # fmt: skip
def test_mono_loudness_matches_the_assembly_measure(signal):
    ours = integrated_loudness(signal, RATE)
    theirs = host_loudness.integrated_loudness(signal.tolist(), RATE)
    assert math.isfinite(ours)
    assert abs(ours - theirs) <= 0.1


def test_two_identical_channels_measure_3_db_above_one():
    mono = noise(3.0, 0.05, seed=7)
    stereo = np.stack([mono, mono], axis=1)
    difference = integrated_loudness(stereo, RATE) - integrated_loudness(mono, RATE)
    assert abs(difference - 10 * math.log10(2)) < 1e-6


def test_silence_and_short_signals_do_not_raise():
    assert integrated_loudness(silence(2.0), RATE) == -math.inf
    assert integrated_loudness(silence(2.0, channels=2), RATE) == -math.inf
    assert integrated_loudness(sine(440.0, 0.2, 0.5), RATE) == -math.inf


def test_small_blocks_measure_as_one_block(monkeypatch):
    signal = np.concatenate([stereo_noise(2.0, 0.1, seed=8),
                             sine(300.0, 1.5, 0.2, channels=2)])  # fmt: skip
    monkeypatch.setattr(music_loudness, "BLOCK", len(signal))
    whole = integrated_loudness(signal, RATE)
    monkeypatch.setattr(music_loudness, "BLOCK", 1000)
    small = integrated_loudness(signal, RATE)
    assert abs(whole - small) <= 1e-9


def test_loudness_of_a_whole_chapter_is_fast():
    block = noise(10.0, 0.05, seed=9, channels=2)
    chapter = np.tile(block, (60, 1))  # ten minutes
    assert chapter.dtype == np.float32
    began = time.perf_counter()
    level = integrated_loudness(chapter, RATE)
    assert time.perf_counter() - began < 30.0
    assert abs(level - integrated_loudness(block, RATE)) < 0.05


def test_decorrelated_channels_add_in_power():
    stereo = stereo_noise(4.0, 0.05, seed=10)
    left = host_loudness.integrated_loudness(stereo[:, 0].tolist(), RATE)
    right = host_loudness.integrated_loudness(stereo[:, 1].tolist(), RATE)
    both = 10 * math.log10(10 ** (left / 10) + 10 ** (right / 10))
    assert abs(integrated_loudness(stereo, RATE) - both) <= 0.1


def test_the_profile_finds_known_levels_per_frame():
    signal = np.concatenate([sine(1000.0, 1.0, 0.5, channels=2),
                             sine(1000.0, 1.0, 0.05, channels=2)])  # fmt: skip
    profile = level_profile(signal, RATE)
    assert profile.shape == (4,)
    loud, quiet = 20 * math.log10(0.5 / math.sqrt(2)), 20 * math.log10(0.05 / math.sqrt(2))
    assert np.allclose(profile, [loud, loud, quiet, quiet], atol=0.01)
    assert level_profile(signal, RATE, frame_s=0.25).shape == (8,)
    assert level_profile(signal[:30000], RATE).shape == (1,)  # a last, partial frame is left out


def test_the_profile_is_the_level_of_the_mono_reduction():
    stereo = stereo_noise(1.0, 0.1, seed=24)
    assert np.allclose(level_profile(stereo, RATE), level_profile(stereo.mean(axis=1), RATE))
    opposite = np.stack([stereo[:, 0], -stereo[:, 0]], axis=1)
    assert np.allclose(level_profile(opposite, RATE), 20 * math.log10(1e-9))


def validated_levelling(profile: np.ndarray, bounds=(-8.0, 3.0)) -> np.ndarray:
    """The steps of the tool validated by ear, written out again with numpy."""
    slow = np.convolve(profile, np.ones(12) / 12, mode="same")
    sound = slow > slow.max() - 45
    reference = np.median(slow[sound]) if sound.any() else 0.0
    correction = np.clip(reference - slow, *bounds)
    correction[~sound] = 0.0
    padded = np.pad(correction, (6, 6), mode="edge")
    return np.convolve(padded, np.ones(6) / 6, mode="same")[6:-6]


def music_with_silences() -> np.ndarray:
    return np.concatenate([
        silence(2.0, channels=2), stereo_noise(10.0, 0.1, seed=25), silence(3.0, channels=2),
        sine(440.0, 8.0, 0.5, channels=2), stereo_noise(6.0, 0.01, seed=26),
        silence(1.3, channels=2),
    ])  # fmt: skip


def test_levelling_follows_the_validated_tool():
    music = music_with_silences()
    frame = RATE // 2
    count = len(music) // frame
    mono = music[: count * frame].mean(axis=1).reshape(count, frame)
    profile = 20 * np.log10(np.sqrt(np.mean(mono.astype(np.float64) ** 2, axis=1)) + 1e-9)
    assert np.allclose(level_profile(music, RATE), profile, atol=1e-6)
    expected = validated_levelling(profile)
    correction = levelling(level_profile(music, RATE), (-8.0, 3.0))
    assert np.allclose(correction, expected, atol=1e-6)
    assert correction.min() < -1.0 and correction.max() > 1.0  # it does level


def test_levelling_of_silence_keeps_the_edge_effects_of_the_validated_tool():
    silent = np.full(30, -180.0)
    assert np.allclose(levelling(silent, (-8.0, 3.0)), validated_levelling(silent), atol=1e-9)
    assert levelling(np.array([]), (-8.0, 3.0)).shape == (0,)
