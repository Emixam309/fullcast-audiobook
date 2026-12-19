"""Sound checks on made-up sounds, one test per defect heard in real takes."""

import numpy as np
from sounds import RATE, NumpyPitch, fade_out, noise, silence, sound, tone

from fullcast.quality.signal import (
    Pitch,
    cut_end,
    frame_db,
    goes_dull,
    longest_gap,
    noise_onset,
    pitch,
    pitch_high,
    pitch_peak,
    speech_seconds,
    too_long,
    trim,
)

PITCH = NumpyPitch()


# -- end cut mid-syllable --------------------------------------------------------------------


def test_take_stopped_mid_syllable_is_seen():
    take = sound(silence(0.2), tone(1.5))  # still loud at its last sample
    level = cut_end(take)
    assert level is not None and level > -1


def test_take_dying_away_is_not_cut():
    take = sound(silence(0.2), fade_out(tone(1.5), 0.3), silence(0.3))
    assert cut_end(take) is None


def test_cut_word_followed_by_digital_silence_is_seen():
    # a word cut at -23 dB then 100 ms of zeros went unnoticed: the zeros are not the end
    take = sound(silence(0.2), tone(1.0), tone(0.1, level_db=-29), silence(0.1))
    assert cut_end(take) is not None


def test_cut_diluted_in_its_last_frame_before_zeros_is_seen():
    # the cut falls inside a frame: -21 dB, then -51 dB, then zeros went unnoticed
    take = sound(silence(0.2), tone(1.0), tone(0.02, level_db=-27), tone(0.02, level_db=-57),
                 silence(0.1))  # fmt: skip
    db = frame_db(take.samples, RATE) - frame_db(take.samples, RATE).max()
    assert [round(float(x)) for x in db[-7:-5]] == [-21, -51] and db[-1] < -100
    assert cut_end(take) is not None


def test_normal_end_before_zeros_is_not_cut():
    take = sound(silence(0.2), fade_out(tone(1.0), 0.2, depth_db=45), silence(0.1))
    assert cut_end(take) is None


# -- voice turning to blur ---------------------------------------------------------------------


def bright(seconds: float) -> np.ndarray:
    return tone(seconds) + noise(seconds, level_db=-20)


def test_voice_turning_dull_at_the_end_of_a_long_take_is_seen():
    take = sound(bright(2.0), bright(1.0) * 0 + tone(1.0), tone(2.0))
    drop = goes_dull(take)
    assert drop is not None and drop > 4


def test_short_takes_are_never_called_dull():
    assert goes_dull(sound(bright(1.5), tone(2.0))) is None


def test_steady_voice_is_not_dull():
    assert goes_dull(sound(bright(5.0))) is None


# -- noise before the speech ------------------------------------------------------------------


def test_noise_burst_then_silence_before_the_speech_is_seen():
    take = sound(silence(0.1), noise(0.4), silence(0.6), tone(1.5), silence(0.2))
    length = noise_onset(take, PITCH)
    assert length is not None and 0.35 <= length <= 0.45


def test_short_spoken_word_then_silence_is_not_noise():
    # a real short word ("Yes.") is voiced
    take = sound(silence(0.1), tone(0.4), silence(0.6), tone(1.5), silence(0.2))
    assert noise_onset(take, PITCH) is None


def test_burst_under_a_quarter_second_is_left_to_the_edge_trim():
    take = sound(silence(0.1), noise(0.15), silence(0.6), tone(1.5), silence(0.2))
    assert noise_onset(take, PITCH) is None


# -- pitch ------------------------------------------------------------------------------------


def test_pitch_is_measured_on_the_voiced_frames():
    measured = pitch(sound(silence(0.3), tone(1.0, hz=200), silence(0.3)), PITCH)
    assert abs(measured.median - 200) < 5 and abs(measured.wide_median - 200) < 5


def test_voice_gone_far_above_its_reference_is_seen():
    reference = pitch(sound(tone(1.0, hz=200)), PITCH)
    take = pitch(sound(tone(1.0, hz=290)), PITCH)
    ratio = pitch_high(take, reference, shout=False)
    assert ratio is not None and 1.4 < ratio < 1.5


def test_a_shout_may_rise_up_to_1_7_times():
    reference = pitch(sound(tone(1.0, hz=200)), PITCH)
    take = pitch(sound(tone(1.0, hz=290)), PITCH)
    assert pitch_high(take, reference, shout=True) is None
    assert pitch_high(pitch(sound(tone(1.0, hz=360)), PITCH), reference, shout=True) is not None


def test_voice_breaking_into_the_treble_is_seen_even_on_a_shout():
    reference = Pitch(200.0, 200.0, 220.0, 40)
    breaking = Pitch(330.0, 330.0, 560.0, 40)  # 90th percentile at 2.8 times the reference
    assert pitch_peak(breaking, reference, seconds=1.0) is not None
    calm = Pitch(250.0, 250.0, 300.0, 40)
    assert pitch_peak(calm, reference, seconds=1.0) is None
    assert pitch_peak(breaking, reference, seconds=0.2) is None  # too short to judge


def test_no_reference_pitch_means_no_pitch_check():
    nothing = Pitch(0.0, 0.0, 0.0, 0)
    take = Pitch(400.0, 400.0, 500.0, 40)
    assert pitch_high(take, nothing, shout=False) is None
    assert pitch_peak(take, nothing, seconds=1.0) is None


# -- runaway takes ----------------------------------------------------------------------------


def test_runaway_take_far_too_long_for_its_text_is_seen():
    # an interjection of 4.8 s: 3 letters allow 1.8 s
    take = sound(silence(0.1), tone(4.8), silence(0.1))
    assert too_long(take, letters=3) is not None
    assert too_long(take, letters=20) is None


def test_slower_scripts_get_more_time_per_character():
    take = sound(tone(4.0))
    assert too_long(take, letters=10, seconds_per_letter=0.2) is not None
    assert too_long(take, letters=10, seconds_per_letter=0.8) is None


def test_speech_length_ignores_silence_around_it():
    assert abs(speech_seconds(sound(silence(0.5), tone(1.0), silence(0.5))) - 1.0) < 0.03


def test_longest_gap_between_line_and_tag():
    take = sound(tone(0.8), silence(0.25), tone(0.5), silence(0.1), tone(0.6))
    start = longest_gap(take, hop=int(0.01 * RATE))
    assert start is not None and abs(start - 0.8) < 0.02


# -- edge trim --------------------------------------------------------------------------------


def test_trim_keeps_speech_with_a_margin_and_fades():
    take = sound(silence(0.5), tone(1.0), silence(1.0))
    trimmed = trim(take, PITCH)
    assert 1.0 < trimmed.seconds < 1.2
    assert abs(trimmed.samples[0]) < 1e-3 and abs(trimmed.samples[-1]) < 1e-3


def test_trim_drops_a_click_before_silence():
    # a "t" heard before a quotation: 0.1 s of noise, then 0.9 s of silence
    take = sound(silence(0.2), noise(0.1), silence(0.9), tone(1.0), silence(0.3))
    trimmed = trim(take, PITCH)
    assert trimmed.seconds < 1.2  # the tone and its margins only


def test_trim_keeps_a_short_spoken_word_before_silence():
    # "No." then silence: the word disappeared when every short block was dropped
    take = sound(silence(0.2), tone(0.2), silence(0.6), tone(1.0), silence(0.3))
    trimmed = trim(take, PITCH)
    assert trimmed.seconds > 1.75  # word, silence and tone


def test_trim_keeps_a_brief_vowel_before_a_stop_consonant():
    # an 80 ms vowel, the silence of the stop, then the word: the vowel was cut
    take = sound(silence(0.3), tone(0.08), silence(0.06), tone(1.0), silence(0.3))
    trimmed = trim(take, PITCH)
    assert trimmed.seconds > 1.17  # vowel, stop and word (1.14 s) and the margins


def test_trim_follows_a_weak_last_syllable():
    # the end decays slowly: cutting at the detection level cut word ends
    take = sound(silence(0.2), tone(1.0), fade_out(tone(0.5, level_db=-30), 0.5, depth_db=20),
                 silence(1.0))  # fmt: skip
    trimmed = trim(take, PITCH)
    assert trimmed.seconds > 1.4


def test_trim_crosses_a_short_dip_before_the_final_consonant():
    # 40 ms dip, then the end of the word
    take = sound(silence(0.2), tone(1.0), silence(0.04), noise(0.08, level_db=-40), silence(1.0))
    trimmed = trim(take, PITCH)
    assert trimmed.seconds > 1.15


def test_trim_removes_a_voiced_block_in_front_of_a_tag_and_keeps_it_in_a_line():
    # the end of the line's last syllable left in front of a cut speech tag is voiced, as a
    # short word ("No.") is: kept in an ordinary line, removed in front of a tag
    take = sound(tone(0.15, hz=180), silence(0.5), tone(1.0, hz=220), silence(0.3))
    assert trim(take, PITCH).seconds > 1.6  # word, silence and tone
    tag = trim(take, PITCH, after_cut=True)
    assert 1.0 < tag.seconds < 1.2  # the tone and its margins only


def test_trim_keeps_the_start_of_a_cut_tag():
    # the cut is already in the pause, 30 ms before the attack: a soft first sound under the
    # detection level (60 ms at -40 dB) stays whole
    take = sound(silence(0.03), tone(0.06, level_db=-46), tone(1.0), silence(0.3))
    tag = trim(take, PITCH, after_cut=True)
    assert len(tag.samples) >= len(take.samples) - int(0.3 * 16000)
    assert np.allclose(tag.samples[int(0.02 * 16000) : int(0.09 * 16000)],
                       take.samples[int(0.02 * 16000) : int(0.09 * 16000)])  # fmt: skip
