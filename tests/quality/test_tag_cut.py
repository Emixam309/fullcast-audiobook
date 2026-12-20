"""Cutting a speech tag out of its take, on made-up sounds with hand-written word times."""

from dataclasses import dataclass

import numpy as np
import pytest
from sounds import RATE, fade_out, silence, sound, tone

from fullcast.languages import get_language
from fullcast.quality.signal import frame_db
from fullcast.quality.tag_cut import (
    carrier_gain,
    cut_tag,
    first_word_missing,
    last_word_missing,
    residue_tokens,
    sound_problems,
    truncated,
    word_problems,
)
from fullcast.quality.transcript import Transcript, Word

EN = get_language("en")


@dataclass
class Tag:
    carrier: str = "the gate was open"
    tag_text: str = "said Anna."


# line 0.1-0.9 s, pause 0.25 s, tag 1.15-1.75 s
TAKE = sound(silence(0.1), tone(0.8, hz=180), silence(0.25), tone(0.6, hz=220), silence(0.2))


def heard(*words: tuple[str, float, float]) -> Transcript:
    return Transcript(
        text=" ".join(w for w, _, _ in words),
        language="en",
        words=tuple(Word(w, s, e, 0.9) for w, s, e in words),
    )


LINE = [("the", 0.1, 0.25), ("gate", 0.25, 0.45), ("was", 0.45, 0.6), ("open,", 0.6, 0.9)]
TAG = [("said", 1.15, 1.4), ("Anna.", 1.4, 1.75)]


def test_tag_is_cut_just_before_its_attack():
    cut = cut_tag(TAKE, heard(*LINE, *TAG), Tag(), EN)
    assert abs(cut.start - (1.15 - 0.03)) < 0.015
    assert abs(cut.sound.seconds - (TAKE.seconds - cut.start)) < 1e-3
    assert abs(cut.sound.samples[0]) < 1e-3  # faded in


def test_a_line_heard_as_other_words_still_cuts_in_the_pause():
    # a carrier heard as other words: the line cannot be found, the tag can
    garbled = [("they", 0.1, 0.3), ("ate", 0.3, 0.5), ("west", 0.5, 0.7), ("hope", 0.7, 0.9)]
    cut = cut_tag(TAKE, heard(*garbled, *TAG), Tag(), EN)
    assert abs(cut.start - (1.15 - 0.03)) < 0.015


def test_a_tag_heard_as_other_words_still_cuts_in_the_pause():
    cut = cut_tag(TAKE, heard(*LINE, ("set", 1.15, 1.4), ("banana", 1.4, 1.75)), Tag(), EN)
    assert abs(cut.start - (1.15 - 0.03)) < 0.015


def test_nothing_recognised_is_refused():
    # nowhere to look: the longest silence of the take may be inside the line
    cut = cut_tag(TAKE, heard(("mm", 0.1, 1.7)), Tag(), EN)
    assert cut.sound is None and cut.problem == "tag_not_found"


def test_a_take_with_no_pause_is_refused_never_cut_inside_speech():
    # line and tag run together: 3 takes of 276 had no pause of 60 ms
    flat = sound(silence(0.1), tone(1.5), silence(0.1))
    cut = cut_tag(flat, heard(*LINE, ("said", 0.9, 1.3), ("anna", 1.3, 1.6)), Tag(), EN)
    assert cut.sound is None and cut.problem == "tag_no_pause"


def test_a_short_dip_inside_speech_is_no_pause():
    # 20 ms of silence (a stop consonant) between line and tag is not taken for the pause
    dip = sound(silence(0.1), tone(0.8), silence(0.02), tone(0.6), silence(0.1))
    cut = cut_tag(dip, heard(*LINE, ("said", 0.92, 1.2), ("anna", 1.2, 1.52)), Tag(), EN)
    assert cut.problem == "tag_no_pause"


# -- the kept tag -------------------------------------------------------------------------------


def test_end_of_the_line_left_in_front_is_counted():
    # "...eus, added she": the last word of the line before the tag
    tag = Tag(tag_text="added she.")
    assert (
        residue_tokens(heard(("eus", 0, 0.1), ("added", 0.3, 0.5), ("she", 0.5, 0.7)), tag, EN) == 1
    )
    assert residue_tokens(heard(("added", 0.0, 0.2), ("she", 0.2, 0.4)), tag, EN) == 0


def test_the_line_still_in_front_of_the_tag_is_seen():
    full = heard(("the", 0, 0.1), ("gate", 0.1, 0.3), ("was", 0.3, 0.4), ("open", 0.4, 0.6),
                 ("said", 0.9, 1.1), ("anna", 1.1, 1.4))  # fmt: skip
    assert carrier_gain(full, Tag(), EN) is not None
    assert carrier_gain(heard(("said", 0, 0.2), ("anna", 0.2, 0.5)), Tag(), EN) is None


def test_a_mangled_short_tag_alone_is_not_taken_for_the_line():
    # Whisper often writes a short tag wrong ("set Hannah"): letters, not words, are compared
    assert carrier_gain(heard(("set", 0, 0.2), ("hannah", 0.2, 0.5)), Tag(), EN) is None


def test_tag_cut_too_far_is_seen_on_its_sound():
    # "…, insisted I." cut to "I": far too short for four syllables
    tag = Tag(tag_text="insisted I.")
    assert truncated(sound(silence(0.05), tone(0.12), silence(0.05)), tag, EN) is not None
    assert truncated(sound(silence(0.05), tone(0.5), silence(0.05)), tag, EN) is None


def test_clean_tag_has_no_problems():
    clean = sound(silence(0.04), tone(0.6), silence(0.04))
    assert word_problems(clean, heard(("said", 0.04, 0.3), ("anna", 0.3, 0.64)), Tag(), EN) == []


def test_end_of_the_line_heard_in_front_of_the_tag_is_refused():
    # "...eus, added she": refused, the next seed is tried (the old repair cut again at a dip)
    kept = sound(tone(0.15, hz=180), silence(0.15), tone(0.5, hz=220), silence(0.1))
    words = heard(("eus", 0.0, 0.12), ("added", 0.3, 0.55), ("she", 0.55, 0.8))
    codes = [code for code, _ in word_problems(kept, words, Tag(tag_text="added she."), EN)]
    assert codes == ["tag_residue"]


def test_a_tag_missing_its_first_sound_is_refused():
    # "avoua Anna" heard "Voilanna": the cut threw away the soft first sound
    tag = Tag(tag_text="avoua Anna.")
    assert first_word_missing(heard(("Voilanna.", 0.0, 0.6)), tag, EN) is not None
    assert first_word_missing(heard(("avoua", 0.0, 0.3), ("Anna.", 0.3, 0.6)), tag, EN) is None
    # Whisper's own split of a joined tag is no missing word
    joined = Tag(tag_text="lâcha-t-elle.")
    assert first_word_missing(heard(("la", 0.0, 0.1), ("châtelle.", 0.1, 0.6)), joined, EN) is None


def test_a_tag_missing_its_last_word_is_refused():
    assert last_word_missing(heard(("said", 0.0, 0.3)), Tag(), EN) is not None
    assert last_word_missing(heard(("said", 0.0, 0.3), ("Anna.", 0.3, 0.6)), Tag(), EN) is None
    # "-ai-je" heard as one word
    tag = Tag(tag_text="demandai-je.")
    assert last_word_missing(heard(("demandage.", 0.0, 0.6)), tag, EN) is None


def test_each_word_refusal_has_its_own_reason():
    piece = sound(silence(0.04), tone(0.6), silence(0.04))
    tag = Tag(tag_text="avoua Anna.")
    codes = [code for code, _ in word_problems(piece, heard(("roger", 0.0, 0.3)), tag, EN)]
    assert codes == ["tag_first_missing", "tag_last_missing"]


def test_rate_assumption_is_per_sample_rate():
    # the same cut at 48 kHz lands at the same time
    take48 = sound(silence(0.1, rate=48000), tone(0.8, rate=48000), silence(0.25, rate=48000),
                   tone(0.6, rate=48000), silence(0.2, rate=48000), rate=48000)  # fmt: skip
    cut = cut_tag(take48, heard(*LINE, *TAG), Tag(), EN)
    assert abs(cut.start - (1.15 - 0.03)) < 0.015
    assert RATE == 16000


def test_a_clean_tag_heard_as_more_words_is_not_taken_for_the_line():
    # "said Anna" heard "was said in a": word by word it looks closer to line + tag and the
    # take was re-cut for nothing; letter by letter it is not
    mangled = heard(("was", 0, 0.1), ("said", 0.1, 0.3), ("in", 0.3, 0.4), ("a", 0.4, 0.5))
    assert carrier_gain(mangled, Tag(), EN) is None


# -- the cut in the real pause (the end of the line was heard in front of the tag) ---------------

PEAK_DB = -6.0  # level of the tones of ``sounds.tone``


def decaying_vowel_then_soft_tag(rate: int = RATE):
    """The line's last vowel (0.1-0.6 s) dying away over 0.2 s (to 0.8 s), 0.5 s of silence,
    then the tag: a soft 60 ms onset 40 dB under the peak (1.3 s), then its voiced body (1.36
    to 1.86 s). Returns the take and the time of the tag's first sound."""
    vowel = tone(0.7, hz=180, rate=rate)
    vowel[-int(0.2 * rate) :] *= (10 ** (-60 / 20 * np.linspace(0, 1, int(0.2 * rate)))).astype(
        np.float32
    )
    onset = tone(0.06, hz=220, level_db=PEAK_DB - 40, rate=rate)
    body = fade_out(tone(0.5, hz=220, rate=rate), 0.15, rate=rate)
    take = sound(silence(0.1, rate), vowel, silence(0.5, rate), onset, body, silence(0.2, rate),
                 rate=rate)  # fmt: skip
    return take, 1.3


def levels(take, start: float, end: float) -> np.ndarray:
    """Level of each 10 ms frame between two times, in dB under the take's peak."""
    db = frame_db(take.samples, take.rate, 0.01)
    return db[int(round(start / 0.01)) : int(round(end / 0.01))] - db.max()


def assert_cut_in_the_pause(take, cut, attack: float):
    assert cut is not None and cut.sound is not None
    # nothing of the line kept: no frame above peak - 40 dB between the cut and the attack
    assert levels(take, cut.start, attack).max(initial=-200) < -40, cut.start
    # the tag's first sound kept: its first frame above peak - 50 dB is in the kept piece
    tag = levels(take, 1.0, take.seconds)
    first = 1.0 + int(np.flatnonzero(tag > -50)[0]) * 0.01
    assert cut.start <= first, (cut.start, first)


def test_the_cut_falls_in_the_pause_when_whisper_ends_the_line_early():
    # Whisper's end of "open" 0.25 s before the vowel dies away: cut there, the end of the
    # syllable was kept, then the pause, then the tag ("a bit of the line said by the narrator")
    take, attack = decaying_vowel_then_soft_tag()
    words = heard(*LINE[:3], ("open,", 0.3, 0.55), ("said", 1.36, 1.6), ("anna", 1.6, 1.86))
    assert_cut_in_the_pause(take, cut_tag(take, words, Tag(), EN), attack)


def test_the_cut_keeps_a_soft_first_sound_of_the_tag():
    # Whisper's end of the line right: the old cut skipped everything under peak - 30 dB after
    # it, the soft first sound of the tag with it ("avoua" heard without its "a")
    take, attack = decaying_vowel_then_soft_tag()
    words = heard(*LINE[:3], ("open,", 0.3, 0.8), ("said", 1.36, 1.6), ("anna", 1.6, 1.86))
    assert_cut_in_the_pause(take, cut_tag(take, words, Tag(), EN), attack)


def test_the_cut_falls_in_the_pause_at_48_khz_too():
    take, attack = decaying_vowel_then_soft_tag(rate=48000)
    words = heard(*LINE[:3], ("open,", 0.3, 0.55), ("said", 1.36, 1.6), ("anna", 1.6, 1.86))
    assert_cut_in_the_pause(take, cut_tag(take, words, Tag(), EN), attack)


# -- the kept piece, by its sound ----------------------------------------------------------------


def soft_tag(seconds: float = 0.6) -> np.ndarray:
    """A tag's sound: a soft 60 ms onset 40 dB under the peak, then its voiced body."""
    return np.concatenate([tone(0.06, hz=220, level_db=PEAK_DB - 40),
                           fade_out(tone(seconds, hz=220), 0.15)])  # fmt: skip


def test_a_piece_starting_with_the_end_of_the_line_is_refused_whatever_its_words():
    # the vowel dying away from the cut, then silence, then the tag: Whisper hears "said Anna"
    # and nothing else (a fragment of a syllable is no word); its sound refuses it
    tail = fade_out(tone(0.15, hz=180), 0.15, depth_db=40)
    piece = sound(tail, silence(0.5), soft_tag())
    codes = [code for code, _ in sound_problems(piece)]
    assert codes == ["tag_line_tail"]
    perfect = heard(("said", 0.68, 0.95), ("Anna.", 0.95, 1.3))
    assert word_problems(piece, perfect, Tag(), EN) == []


def test_a_piece_cut_into_speech_is_refused():
    piece = sound(tone(0.6, hz=220), silence(0.1))
    assert [code for code, _ in sound_problems(piece)] == ["tag_abrupt_start"]


def test_a_piece_cut_in_the_pause_has_no_sound_problem():
    assert sound_problems(sound(silence(0.03), soft_tag(), silence(0.1))) == []


def sharp_attack_take(rise: float, rate: int = RATE):
    """Line 0.1-0.9 s, silence, then the tag rising linearly over ``rise`` seconds from
    exactly 1.3 s (on a frame edge)."""
    body = fade_out(tone(0.6, hz=220, rate=rate), 0.15, rate=rate)
    n = int(rise * rate)
    if n:
        body[:n] *= np.linspace(0, 1, n, dtype=np.float32)
    return sound(silence(0.1, rate), tone(0.8, hz=180, rate=rate), silence(0.4, rate), body,
                 silence(0.2, rate), rate=rate)  # fmt: skip


SHARP_WORDS = [*LINE, ("said", 1.3, 1.55), ("anna", 1.55, 1.9)]


@pytest.mark.parametrize("rise", [0.0, 0.01, 0.02])
def test_a_cut_in_the_pause_before_a_fast_attack_is_not_taken_for_a_cut_into_speech(rise):
    # every clean cut in front of a fast attack was refused tag_abrupt_start: the start was
    # judged over 10-40 ms, and the cut fell 20 ms before the attack, not 30
    take = sharp_attack_take(rise)
    cut = cut_tag(take, heard(*SHARP_WORDS), Tag(), EN)
    assert cut.sound is not None
    assert sound_problems(cut.sound) == []


@pytest.mark.parametrize("rate", [RATE, 48000])
def test_the_cut_lands_30_ms_before_the_attack(rate):
    cut = cut_tag(sharp_attack_take(0.0, rate), heard(*SHARP_WORDS), Tag(), EN)
    assert abs(cut.start - (1.3 - 0.03)) < 0.004, cut.start


def test_wave_respelled_edges():
    tag = Tag(tag_text="Zed answered Yuv.")
    tag.original = '"open," Anna answered Nix.'
    words = heard(("Anna", 0, 0.2), ("answered", 0.2, 0.4), ("Nix", 0.4, 0.6))
    assert first_word_missing(words, tag, EN) is None
    assert last_word_missing(words, tag, EN) is None
