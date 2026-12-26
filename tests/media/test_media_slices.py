"""Bounded slices of a media item: fixed ones for the separation, cut in silences for the
transcription, and the two alerts of a prepared media item."""

import pytest

from fullcast.media.config import PrepareSettings
from fullcast.media.slices import (
    Slice,
    fixed_slices,
    separation_suspect,
    silence_slices,
    speech_in_language,
)
from fullcast.worker.media_math import join_faults
from fullcast.worker.protocol import SEPARATOR_RATE, Separated

EPSILON = 1e-6


def test_fixed_slices_cover_the_whole_and_overlap_by_the_overlap():
    slices = fixed_slices(130, 60, 2)
    assert slices[0].start == 0 and slices[-1].end == 130
    for before, after in zip(slices, slices[1:], strict=False):
        assert before.end - after.start == pytest.approx(2)
    assert [s.id for s in slices] == [f"{round(s.start * 100):07d}" for s in slices]
    assert slices[0] == Slice("0000000", 0.0, 60.0)


def test_a_length_under_the_size_gives_one_slice():
    assert fixed_slices(42.5, 60, 2) == [Slice("0000000", 0.0, 42.5)]


def test_a_short_rest_is_taken_by_the_slice_before():
    # 58 s per step: a second slice would start at 58 and end at 118; 125 - 118 = 7 s < 15 s
    slices = fixed_slices(125, 60, 2)
    assert [(s.start, s.end) for s in slices] == [(0.0, 60.0), (58.0, 125.0)]


def durations(size: float, overlap: float) -> list[float]:
    step = size - overlap
    found = {0.5, 1.0, 59.99, 3 * 3600.0, size, size + 0.01, size - 0.01, size / 4}
    for n in range(1, 8):
        for near in (-0.01, 0.0, 0.01, size / 4 - 0.01, size / 4, size / 4 + 0.01):
            found.add(n * step + near)
            found.add(n * step + overlap + near)
    return sorted(d for d in found if d > 0)


SETTINGS = [(60.0, 2.0), (30.0, 1.5), (10.0, 0.5), (300.0, 5.0), (5.0, 2.4)]


@pytest.mark.parametrize(("size", "overlap"), SETTINGS)
def test_every_guarantee_of_fixed_slices_holds_on_a_grid(size, overlap):
    for seconds in durations(size, overlap):
        slices = fixed_slices(seconds, size, overlap)
        assert slices, seconds
        assert slices[0].start == 0 and slices[-1].end == seconds
        for one in slices:
            assert one.end - one.start > 0
        for before, after in zip(slices, slices[1:], strict=False):
            assert before.end - after.start == pytest.approx(overlap, abs=EPSILON)
            assert after.end - before.end >= size / 4 - EPSILON
        lengths = [round((s.end - s.start) * SEPARATOR_RATE) for s in slices]
        assert join_faults(lengths, [s.start for s in slices], SEPARATOR_RATE) == [], seconds


@pytest.mark.parametrize(
    ("seconds", "size", "overlap"),
    [(0, 60, 2), (-1, 60, 2), (100, 60, 0), (100, 4, 2), (100, 3, 2)],
)
def test_settings_that_break_a_guarantee_are_refused(seconds, size, overlap):
    with pytest.raises(ValueError):
        fixed_slices(seconds, size, overlap)


# -- slices cut in silences ---------------------------------------------------------------------

FRAME = 0.1
LOUD, QUIET = -20.0, -70.0


def levels_of(*runs: tuple[float, float]) -> list[float]:
    """Levels of ``(seconds, level)`` runs, one per frame."""
    out: list[float] = []
    for seconds, level in runs:
        out += [level] * round(seconds / FRAME)
    return out


def cut(levels, size):
    return silence_slices(levels, FRAME, size, silence_db=-45.0, min_silence=0.3, voice_db=-50.0)


def test_silence_slices_cut_in_the_middle_of_the_silence_nearest_the_size():
    # speech, a silence of 1 s around 40 s, speech, a silence of 1 s around 100 s, speech
    levels = levels_of((39.5, LOUD), (1.0, QUIET), (59.0, LOUD), (1.0, QUIET), (49.5, LOUD))
    slices = cut(levels, 120)
    assert [(s.start, s.end) for s in slices] == [(0.0, 100.0), (100.0, 150.0)]
    assert slices[1].id == "0010000"


def test_a_silence_shorter_than_the_minimum_is_no_cut_and_no_silence_cuts_at_the_size():
    levels = levels_of((50.0, LOUD), (0.2, QUIET), (99.8, LOUD))
    assert [(s.start, s.end) for s in cut(levels, 60)] == [(0.0, 60.0), (60.0, 120.0),
                                                            (120.0, 150.0)]  # fmt: skip


def test_a_slice_without_voice_is_not_given_and_the_same_levels_give_the_same_slices():
    # a silence from 30 s to 130 s: cut at the size (60), then in its middle (80): 60-80 is mute
    levels = levels_of((30.0, LOUD), (100.0, QUIET), (30.0, LOUD))
    slices = cut(levels, 60)
    assert [(s.start, s.end) for s in slices] == [(0.0, 60.0), (80.0, 140.0), (140.0, 160.0)]
    assert cut(levels, 60) == slices


# -- the two alerts -------------------------------------------------------------------------------


def separated(mix_db: float, rest_db: float) -> Separated:
    return Separated("v.flac", "r.flac", 60.0, SEPARATOR_RATE, mix_db, mix_db - 1, rest_db)


def test_a_rest_far_under_the_mix_is_a_suspect_separation():
    gap = PrepareSettings().separation_gap_db
    assert separation_suspect([separated(-20.0, -90.0)] * 3, gap)
    assert not separation_suspect([separated(-20.0, -25.0)] * 3, gap)
    assert separation_suspect([separated(-20.0, -25.0)] * 3, 4.0)
    assert not separation_suspect([], gap)


def test_speech_in_language_is_judged_on_the_first_three_slices_with_voice():
    floor = PrepareSettings().language_floor
    assert not speech_in_language([0.1, 0.1, 0.1], floor)
    assert speech_in_language([0.9, 0.8, 0.95, 0.0, 0.0], floor)
    assert speech_in_language([0.1, 0.1, 0.1], 0.05)
    assert not speech_in_language([], floor)
