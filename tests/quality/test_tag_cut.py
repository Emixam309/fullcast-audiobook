"""Cutting a speech tag out of its take, on made-up sounds with hand-written word times."""

from dataclasses import dataclass

from sounds import RATE, silence, sound, tone

from fullcast.languages import get_language
from fullcast.quality.tag_cut import (
    carrier_gain,
    cut_tag,
    remove_residue,
    residue_tokens,
    tag_cuts,
    tag_problems,
    truncated,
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


def test_tag_is_cut_after_the_last_word_of_the_line():
    cut = cut_tag(TAKE, heard(*LINE, *TAG), Tag(), EN)
    assert cut.anchor == "line_end"
    assert abs(cut.start - (1.15 - 0.03)) < 0.015
    assert abs(cut.sound.seconds - (TAKE.seconds - cut.start)) < 1e-3
    assert abs(cut.sound.samples[0]) < 1e-3  # faded in


def test_a_line_heard_as_other_words_falls_back_to_the_tag_start():
    # a carrier heard as other words: the line cannot be found, the tag can
    garbled = [("they", 0.1, 0.3), ("ate", 0.3, 0.5), ("west", 0.5, 0.7), ("hope", 0.7, 0.9)]
    cut = cut_tag(TAKE, heard(*garbled, *TAG), Tag(), EN)
    assert cut.anchor == "tag_start"
    assert abs(cut.start - (1.15 - 0.03)) < 0.015


def test_a_tag_heard_as_other_words_still_cuts_after_the_line():
    cut = cut_tag(TAKE, heard(*LINE, ("set", 1.15, 1.4), ("banana", 1.4, 1.75)), Tag(), EN)
    assert cut.anchor == "line_end"


def test_nothing_recognised_cuts_at_the_longest_silence():
    cut = cut_tag(TAKE, heard(("mm", 0.1, 1.7)), Tag(), EN)
    assert cut.anchor == "longest_gap"
    assert abs(cut.start - 1.12) < 0.02


def test_a_cut_leaving_too_little_for_the_tag_is_skipped():
    # Whisper mangled the tag's first word, so the line's end was placed inside the tag:
    # only the last syllable was kept. The next anchor is used instead.
    tag = Tag(tag_text="insisted Anna.")  # 5 syllables: at least 0.45 s
    late = [*LINE[:3], ("open", 0.6, 1.62), ("anna", 1.62, 1.75)]
    cuts = list(tag_cuts(TAKE, heard(*late), tag, EN))
    assert [c.anchor for c in cuts] == ["longest_gap"]


def test_nothing_to_cut_gives_none():
    flat = sound(tone(1.5))
    assert cut_tag(flat, heard(("hello", 0.0, 1.5)), Tag(), EN) is None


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
    assert tag_problems(clean, heard(("said", 0.04, 0.3), ("anna", 0.3, 0.64)), Tag(), EN) == []


def test_end_of_the_line_is_cut_off_at_the_pause_before_the_tag():
    # Whisper's end of word falls before the real end: the cut came too late
    kept = sound(tone(0.15, hz=180), silence(0.15), tone(0.5, hz=220), silence(0.1))
    words = heard(("eus", 0.0, 0.12), ("added", 0.3, 0.55), ("she", 0.55, 0.8))
    repaired = remove_residue(kept, words, Tag(tag_text="added she."), EN)
    assert repaired is not None
    assert abs(repaired.seconds - (kept.seconds - 0.27)) < 0.02


def test_end_of_the_line_run_into_the_tag_cannot_be_separated():
    kept = sound(tone(0.15, hz=180), tone(0.5, hz=220), silence(0.1))
    words = heard(("eus", 0.0, 0.12), ("added", 0.15, 0.4), ("she", 0.4, 0.65))
    assert remove_residue(kept, words, Tag(tag_text="added she."), EN) is None


def test_end_of_the_line_in_the_same_word_as_the_tag_cannot_be_separated():
    kept = sound(silence(0.05), tone(0.15, hz=180), silence(0.15), tone(0.5, hz=220))
    words = heard(("eus-added", 0.0, 0.6), ("she", 0.6, 0.85))
    assert remove_residue(kept, words, Tag(tag_text="added she."), EN) is None


def test_nothing_in_front_leaves_the_tag_as_it_is():
    kept = sound(tone(0.5))
    words = heard(("added", 0.0, 0.25), ("she", 0.25, 0.5))
    assert remove_residue(kept, words, Tag(tag_text="added she."), EN) is kept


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
