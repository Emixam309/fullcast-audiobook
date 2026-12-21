"""``music_mix.mix_bookend``: a track played whole, the lines said over it."""

import numpy as np
import pytest
from music_signals import noise, silence, sine

from fullcast.worker.music_geometry import to_pcm16
from fullcast.worker.music_loudness import integrated_loudness
from fullcast.worker.music_mix import mix_bookend

S = 48000
LEVELS = {"bookend_level_lu": 0.0, "bookend_duck_db": -10.0}


def rms(samples):
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def test_the_track_is_played_whole_at_the_bookend_level():
    track = sine(220.0, 20.0, 0.1, channels=2)
    mixed = mix_bookend([], [], track, LEVELS, -22.0)
    assert mixed.samples.shape == (len(track), 2)
    out = mixed.samples.astype(np.float64) / 32768.0
    gain = 10.0 ** (mixed.music_gain_db[0] / 20.0)
    # its first sample is the track's first, its last the track's last (same gain everywhere)
    assert np.allclose(out[: S // 10], track[: S // 10] * gain, atol=2 / 32768)
    assert np.allclose(out[-S // 10 :], track[-S // 10 :] * gain, atol=2 / 32768)
    assert integrated_loudness(out, S) == pytest.approx(-22.0, abs=0.2)
    lifted = mix_bookend([], [], track, {**LEVELS, "bookend_level_lu": 3.0}, -22.0)
    assert integrated_loudness(lifted.samples / 32768.0, S) == pytest.approx(-19.0, abs=0.2)


def test_the_music_is_ten_db_lower_under_a_line_with_half_second_ramps():
    track = sine(220.0, 20.0, 0.1, channels=2)
    line = np.zeros(4 * S, dtype=np.float32)  # a silent line: the music alone is heard
    mixed = mix_bookend([line], [8 * S], track, LEVELS, -22.0)
    out = mixed.samples.astype(np.float64)
    free, under = rms(out[2 * S : 4 * S]), rms(out[9 * S : 11 * S])
    assert 20 * np.log10(under / free) == pytest.approx(-10.0, abs=0.1)
    # the ramp: lowered from 0.3 s before the line, over 0.5 s centred on that edge
    before = rms(out[8 * S - S * 3 // 10 - S // 4 - S // 10 : 8 * S - S * 3 // 10 - S // 4])
    assert 20 * np.log10(before / free) == pytest.approx(0.0, abs=0.1)
    after = rms(out[12 * S + S // 5 + S // 4 + S // 50 : 12 * S + S // 5 + S // 4 + S // 5])
    assert 20 * np.log10(after / free) == pytest.approx(0.0, abs=0.1)


def test_over_silent_music_each_channel_carries_the_line_in_its_place():
    track = silence(10.0, channels=2)
    line = noise(2.0, 0.05, seed=3)
    mixed = mix_bookend([line], [3 * S], track, LEVELS, -22.0)
    expected = to_pcm16(line)
    assert np.array_equal(mixed.samples[3 * S : 5 * S, 0], expected)
    assert np.array_equal(mixed.samples[3 * S : 5 * S, 1], expected)
    assert not mixed.samples[: 3 * S].any() and not mixed.samples[5 * S :].any()


def test_the_music_is_not_lowered_further_under_a_line_near_full_scale():
    track = sine(220.0, 20.0, 0.1, channels=2)
    line = sine(1000.0, 4.0, 0.95)
    mixed = mix_bookend([line], [8 * S], track, LEVELS, -22.0)
    out = mixed.samples.astype(np.float64) / 32768.0
    free = rms(out[2 * S : 4 * S])
    under = rms(out[9 * S : 11 * S] - line[S : 3 * S, None])
    assert 20 * np.log10(under / free) == pytest.approx(-10.0, abs=0.1)
    assert mixed.clipped == 0


def test_a_sum_past_full_scale_is_bounded_and_each_sample_frame_counted_once():
    track = sine(220.0, 3.0, 0.6, channels=2)
    track[:, 1] *= 0.5  # only the left channel passes full scale
    line = sine(220.0, 1.0, 0.6)
    own = integrated_loudness(track, S)  # the music at its own level: a gain of 0 dB
    mixed = mix_bookend([line], [S], track, {**LEVELS, "bookend_duck_db": 0.0}, own)
    total = track.copy()
    total[S : 2 * S] += line[:, None]
    assert mixed.clipped == np.count_nonzero((np.abs(total) > 1.0).any(axis=1)) > 0
    assert mixed.samples.max() == 32767 and mixed.samples.min() == -32768
