"""The pure computations of media_voices: a row's centre, distances, register by thirds."""

import numpy as np
import pytest

from fullcast.worker import media_math


def voice(seed: int, count: int, spread: float = 0.15) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = rng.normal(size=192)
    return base + spread * np.linalg.norm(base) / 14 * rng.normal(size=(count, 192))


def test_the_two_pass_centre_leaves_out_the_intruders():
    own, other = voice(1, 30), voice(2, 5)
    vectors = np.vstack([own, other])
    centre, kept = media_math.two_pass_centre(vectors, 0.25)
    simple = media_math.unit_rows(vectors).mean(axis=0)
    own_centre = media_math.unit_rows(own).mean(axis=0)
    assert (
        media_math.cosine_distances(own_centre[None], centre)[0]
        < (media_math.cosine_distances(own_centre[None], simple)[0])
    )
    assert not kept[30:].any() and kept.sum() >= 26
    distances = media_math.cosine_distances(vectors, centre)
    assert set(np.argsort(distances)[-5:]) == set(range(30, 35))


def test_under_four_clips_every_clip_is_kept():
    _, kept = media_math.two_pass_centre(voice(3, 3), 0.25)
    assert kept.all()


def test_a_window_of_another_voice_makes_a_large_worst_window_and_a_middling_distance():
    own, other = voice(1, 31), voice(2, 1)
    centre, _ = media_math.two_pass_centre(own[:30], 0.25)
    mixed = np.vstack([own[30], other[0]])
    whole = (own[30] + other[0])[None] / 2
    worst = media_math.worst_windows(
        [mixed, np.zeros((0, 192))], centre, np.vstack([whole, own[0]])
    )
    distance = media_math.cosine_distances(whole, centre)[0]
    assert worst[0] > 0.6 and distance < worst[0] - 0.2
    assert worst[1] == pytest.approx(media_math.cosine_distances(own[:1], centre)[0])  # the whole


def test_the_register_is_relative_to_the_row():
    db = np.array([-20.0, -20.0, -20.0, -14.0, -26.0])
    f0 = np.array([200.0, 200.0, 200.0, 300.0, 0.0])
    centroid = np.array([1500.0, 1500.0, 1500.0, 2100.0, 900.0])
    intensity = media_math.relative_intensity(db, f0, centroid)
    assert intensity[3] > 1.0 and intensity[4] < -1.0
    assert np.isfinite(intensity[4])  # no pitch: the level and brightness count
    assert abs(intensity[0]) < 0.6


def test_a_speaker_who_always_shouts_has_his_ordinary_tone_in_mid():
    rng = np.random.default_rng(4)
    db = -6.0 + 0.5 * rng.normal(size=30)
    f0 = 420.0 + 10 * rng.normal(size=30)
    centroid = 2600.0 + 50 * rng.normal(size=30)
    levels = media_math.thirds(media_math.relative_intensity(db, f0, centroid))
    ordinary = np.argsort(np.abs(media_math.relative_intensity(db, f0, centroid)))[:5]
    assert all(levels[i] == "mid" for i in ordinary)
    assert abs(levels.count("low") - levels.count("high")) <= 1


def test_thirds_under_three_values_are_mid():
    assert media_math.thirds(np.array([1.0, 5.0])) == ["mid", "mid"]


def test_one_speaker_on_two_rows_has_two_centres():
    first, second = voice(5, 10), voice(6, 10)
    centres = media_math.centres_by(np.vstack([first, second]), ["a"] * 10 + ["b"] * 10)
    assert media_math.cosine_distances(centres["a"][None], centres["b"])[0] > 0.5
