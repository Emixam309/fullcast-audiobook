"""The rules of a part of a composite reference (pure logic, invented words and levels)."""

import dataclasses

import pytest

from fullcast.casting import parts, prepare
from fullcast.casting.prepare import FRAME, Levels, PrepareError
from fullcast.languages import get_language
from fullcast.media.config import ReferenceSettings
from fullcast.quality.transcript import Transcript, Word

EN = get_language("en")
LOUD, QUIET = -18.0, -60.0
SETTINGS = ReferenceSettings()


def levels(*spans, seconds):
    count = round(seconds / FRAME)
    db = tuple(
        LOUD if any(a <= (n + 0.5) * FRAME < b for a, b in spans) else QUIET for n in range(count)
    )
    return Levels(FRAME, db, seconds)


def said(text, start, word=0.4, gap=0.05):
    words, t = [], start
    for token in text.split():
        words.append(Word(" " + token, round(t, 3), round(t + word, 3), 0.95))
        t += word + gap
    return words, round(t - gap, 3)


def cut(words, lv, *, start=None, end=None, last=False, timbre_only=False, text=None,
        settings=SETTINGS):  # fmt: skip
    return parts.choose_part_cut(words, lv, EN, settings, start=start, end=end, last=last,
                                 timbre_only=timbre_only, text=text)  # fmt: skip


def codes(made):
    return [f.code for f in made.refusals]


@pytest.fixture(autouse=True)
def no_window_rules(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("choose_cut judges a window of cast add, not a part")

    monkeypatch.setattr(prepare, "choose_cut", refuse)


@pytest.mark.parametrize("count", [3, 5, 9])  # about 1.3, 2.2 and 4 s of words
@pytest.mark.parametrize("last", [False, True])
def test_parts_of_one_to_four_seconds_pass(count, last):
    words, end = said(" ".join(["word"] * (count - 1) + ["done."]), 0.5)
    made = cut(words, levels((0.5, end), seconds=end + 1.0), last=last)
    assert made.refusals == ()
    assert made.start == pytest.approx(0.35) and made.fade_in == prepare.FADE_IN
    assert made.fade_out == prepare.FADE_OUT


def test_a_part_of_under_the_minimum_is_too_short_and_the_settings_decide():
    words, end = said("Yes no", 0.5, word=0.275)  # 0.6 s of words
    lv = levels((0.5, end), seconds=end + 1.0)
    assert codes(cut(words, lv)) == ["part_too_short"]
    shorter = dataclasses.replace(SETTINGS, part_min_seconds=0.5)
    assert cut(words, lv, settings=shorter).refusals == ()


def test_a_part_without_a_word_is_refused():
    assert codes(cut([], levels(seconds=2.0))) == ["part_nothing_heard"]


def test_a_part_may_start_lowercase_in_the_middle_of_a_sentence():
    words, end = said("and then we rode home.", 0.5)
    lv = levels((0.5, end), seconds=end + 1.0)
    assert cut(words, lv).refusals == ()
    assert cut(words, lv, last=True).refusals == ()


def test_the_last_part_needs_real_silence_after_its_last_word():
    words, end = said("We ride now.", 0.5)  # 1.25 s
    assert cut(words, levels((0.5, end), seconds=end + 1.0), last=True).refusals == ()
    loud_after = levels((0.5, end + 0.5), seconds=end + 1.0)
    assert codes(cut(words, loud_after, last=True)) == ["no_end"]
    assert cut(words, loud_after).refusals == ()  # a part that is not the last


def test_the_last_part_is_judged_on_its_window_alone():
    words, end = said("We ride now.", 0.5)
    more, after = said("and more", end + 0.4)  # goes on the sentence, outside the window
    lv = levels((0.5, end), (end + 0.4, after), seconds=after + 1.0)
    assert cut(words + more, lv, end=end + 0.3, last=True).refusals == ()
    assert codes(cut(words + more, lv, end=end + 0.01, last=True)) == ["no_end"]


def test_the_times_are_those_of_the_sound_described():
    words, end = said("one two three four five.", 10.0)  # 10.0 to 12.2 s
    lv = levels((10.0, end), seconds=20.0)
    far = cut(words, lv, start=9.5, end=12.5, last=True)
    shifted = [Word(w.text, round(w.start - 9.5, 3), round(w.end - 9.5, 3), w.probability)
               for w in words]  # fmt: skip
    near = cut(shifted, levels((0.5, end - 9.5), seconds=3.0), last=True)
    assert far.refusals == () and near.refusals == ()
    assert near.start == pytest.approx(far.start - 9.5)
    assert near.end == pytest.approx(far.end - 9.5)
    at_zero = [Word(w.text, round(w.start - 10, 3), round(w.end - 10, 3), w.probability)
               for w in words]  # fmt: skip
    gone = cut(at_zero, levels((0.0, end - 10), seconds=3.0), start=9.5, end=12.5)
    assert codes(gone) == ["part_nothing_heard"]


def test_a_part_text_needs_no_sentence_end_but_the_last_does():
    assert parts.part_text("  and then\n we rode ") == "and then we rode"
    with pytest.raises(PrepareError) as empty:
        parts.part_text("  ")
    assert empty.value.codes == ["text_empty"]
    words, end = said("and then we rode", 0.5)
    lv = levels((0.5, end), seconds=end + 1.0)
    assert cut(words, lv, text="and then we rode").text == "and then we rode"
    with pytest.raises(PrepareError) as unended:
        cut(words, lv, last=True, text="and then we rode")
    assert unended.value.codes == ["text_no_sentence_end"]


def test_a_text_that_does_not_match_the_part_is_refused():
    heard = Transcript("we ride at dawn", "en", ())
    assert parts.part_text_finding("we ride at dawn", heard, EN, SETTINGS) is None
    finding = parts.part_text_finding("the sea is calm tonight", heard, EN, SETTINGS)
    assert finding.code == "part_text_mismatch"


def test_tight_edges_are_a_warning():
    words, end = said("We ride now.", 0.5)
    assert parts.part_edge_findings(words, levels((0.5, end), seconds=end + 0.5), SETTINGS) == []
    tight = parts.part_edge_findings(words, levels((0.0, end), seconds=end + 0.5), SETTINGS)
    assert [f.code for f in tight] == ["part_tight_edge"]


def test_the_joined_text_follows_the_gaps():
    texts = ["we ride at dawn", "and the sea is calm", "Go."]
    assert parts.joined_text(texts, [0.35, 0.12, 0.0], EN, SETTINGS) == (
        "we ride at dawn. and the sea is calm Go."
    )


def test_the_part_of_another_voice_is_named():
    a, b = (1.0, 0.0), (0.0, 1.0)
    assert parts.other_voice_parts([a, a, b], SETTINGS) == [3]
    assert parts.other_voice_parts([a, b], SETTINGS) == [1, 2]
    assert parts.other_voice_parts([a, a], SETTINGS) == []
