"""The greedy CTC decoding of the phoneme model's frames."""

from fullcast.quality.phonemes import Phoneme, decode

SYMBOLS = {0: "<pad>", 1: "<s>", 2: "</s>", 3: "<unk>", 4: "a", 5: "b"}
STEP = 0.02


def heard(*best):
    return [(p.symbol, p.start, p.end) for p in decode(best, SYMBOLS, STEP)]


def test_repeats_are_merged_with_their_times():
    assert heard(0, 4, 4, 4, 5, 0) == [("a", 0.02, 0.08), ("b", 0.08, 0.1)]


def test_a_blank_between_two_equal_symbols_makes_two_phonemes():
    assert heard(4, 0, 4) == [("a", 0.0, 0.02), ("a", 0.04, 0.06)]


def test_special_symbols_are_dropped():
    assert heard(1, 4, 3, 3, 4, 2) == [("a", 0.02, 0.04), ("a", 0.08, 0.1)]


def test_nothing_in_nothing_out():
    assert decode([], SYMBOLS, STEP) == ()


def test_a_phoneme_is_its_symbol_and_its_span():
    assert decode([4], SYMBOLS, STEP) == (Phoneme("a", 0.0, 0.02),)
