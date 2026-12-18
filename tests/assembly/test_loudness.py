"""Loudness of takes on the host: EBU R128 integrated loudness and the per-take evening."""

import math
from array import array

import pytest

from fullcast.assembly import loudness
from fullcast.assembly.loudness import even_take, integrated_loudness

RATE = 48000


def tone(seconds, amplitude, frequency=997.0, rate=RATE):
    count = int(seconds * rate)
    step = 2 * math.pi * frequency / rate
    return array("f", (amplitude * math.sin(step * i) for i in range(count)))


def peak(samples):
    return max(abs(x) for x in samples)


def test_a_full_scale_sine_measures_minus_three_lufs():
    # ITU-R BS.1770: a 997 Hz sine at 0 dBFS on one channel reads -3.01 LKFS
    assert integrated_loudness(tone(3, 1.0), RATE) == pytest.approx(-3.01, abs=0.05)


def test_a_sine_twenty_db_down_measures_twenty_db_less():
    assert integrated_loudness(tone(3, 0.1), RATE) == pytest.approx(-23.01, abs=0.05)


def test_silence_has_no_finite_loudness():
    assert integrated_loudness(array("f", bytes(4 * RATE)), RATE) == -math.inf


def test_quiet_blocks_are_gated_out():
    # a loud second then three silent ones: averaged, the silence would take 6 dB off; gated,
    # only the blocks straddling the end lower the measure a little
    loud = tone(1, 0.1)
    padded = loud + array("f", bytes(4 * 3 * RATE))
    assert integrated_loudness(padded, RATE) == pytest.approx(
        integrated_loudness(loud, RATE), abs=1.0
    )


def test_every_take_is_brought_to_the_same_loudness():
    # two references of different moods sounded at different volumes in the book
    for amplitude in (0.02, 0.3):
        out = even_take(tone(3, amplitude), RATE)
        assert integrated_loudness(out, RATE) == pytest.approx(
            loudness.TAKE_LOUDNESS_LUFS, abs=0.05
        )


def test_short_takes_are_measured_repeated_and_evened_like_long_ones():
    # a short take measured raw ("Huh?", a cut tag) came out 4 to 20 dB off
    out = even_take(tone(0.4, 0.02), RATE)
    level = integrated_loudness(out * 4, RATE)
    assert level == pytest.approx(loudness.TAKE_LOUDNESS_LUFS, abs=0.1)


def test_rare_peaks_are_rounded_instead_of_lowering_the_whole_take():
    # lowering the whole take for its peaks brought the level differences back
    samples = tone(3, 0.05)
    samples[RATE] = 0.9  # one click far above the rest
    out = even_take(samples, RATE)
    assert peak(out) < 1.0
    assert out[RATE] > loudness.TAKE_LIMITER
    assert integrated_loudness(out, RATE) == pytest.approx(loudness.TAKE_LOUDNESS_LUFS, abs=0.1)


def test_a_take_too_short_or_silent_is_left_as_it_is():
    tiny = tone(0.01, 0.1)
    assert even_take(tiny, RATE) == tiny
    silent = array("f", bytes(4 * RATE))
    assert even_take(silent, RATE) == silent


def test_the_gain_of_a_take_is_known_without_its_samples_changed():
    samples = tone(2, 0.1)
    gain = loudness.take_gain(samples, RATE)
    assert gain == pytest.approx(10 ** ((loudness.TAKE_LOUDNESS_LUFS + 23.01) / 20), rel=0.01)
    assert loudness.apply_gain(samples, gain) == even_take(samples, RATE)
