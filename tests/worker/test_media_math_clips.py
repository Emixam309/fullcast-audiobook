"""The pure measures of media_clips."""

import numpy as np
import pytest

from fullcast.worker import media_math

RATE = 16000


def test_sliding_windows_fit_in_the_clip():
    windows = media_math.sliding_windows(3.0, 1.2, 0.6)
    assert np.allclose(windows, [(0.0, 1.2), (0.6, 1.8), (1.2, 2.4), (1.8, 3.0)])
    assert media_math.sliding_windows(1.0, 1.2, 0.6) == []


def test_acoustics_tell_a_tone_from_noise_and_count_clipped_samples():
    t = np.arange(RATE) / RATE
    tone = media_math.acoustics(0.5 * np.sin(2 * np.pi * 440 * t), RATE)
    noise = media_math.acoustics(np.random.default_rng(1).uniform(-0.5, 0.5, RATE), RATE)
    assert tone["flatness"] < 0.05 and noise["flatness"] > 0.5
    assert tone["centroid"] == pytest.approx(440, rel=0.1)
    assert tone["db"] == pytest.approx(20 * np.log10(0.5 / np.sqrt(2)), abs=0.5)
    assert tone["clipping"] == 0.0
    clipped = np.full(1000, 0.1)
    clipped[:10] = 1.0
    assert media_math.acoustics(clipped, RATE)["clipping"] == pytest.approx(0.01)


def test_the_floor_is_measured_outside_the_words_and_the_edges_at_their_loudest():
    samples = np.full(RATE, 0.01)
    samples[4000:12000] = 0.5
    assert media_math.floor_level(samples, RATE, [(0.25, 0.75)]) == pytest.approx(-40.0, abs=0.1)
    assert media_math.floor_level(samples, RATE, [(0.0, 1.0)]) == media_math.LEVEL_FLOOR_DB
    assert media_math.edge_level(samples, RATE) == pytest.approx(-40.0, abs=0.1)
    samples[-100:] = 0.5
    assert media_math.edge_level(samples, RATE) > -40.0
