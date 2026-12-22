"""Where the tried word lies in a take, and whether the expected phonemes are heard there."""

import pytest

from fullcast.languages import get_language
from fullcast.quality.phonemes import (
    Phoneme,
    expected_symbols,
    heard_in,
    in_place,
    word_place,
)
from fullcast.quality.transcript import Transcript, Word


def said(text):
    """One Whisper word per space-separated piece: word n from n to n + 0.5 seconds."""
    words = tuple(Word(w, float(n), n + 0.5, 1.0) for n, w in enumerate(text.split()))
    return Transcript(text, "en", words)


def place(carrier, heard, code="en"):
    return word_place(carrier, said(heard), get_language(code), 20.0)


@pytest.mark.parametrize(
    "carrier, heard, expected",
    [
        ("He saw the {} at dawn.", "He saw the tower at dawn.", (2.5, 4.0)),
        ("{} stood at the door.", "Brann stood at the door.", (0.0, 1.0)),
        ("He called for {}.", "He called for Brann.", (2.5, 20.0)),
        # the word written by Whisper in two words, or not at all
        ("He saw the {} at dawn.", "He saw the tow er at dawn.", (2.5, 5.0)),
        ("He saw the {} at dawn.", "He saw the at dawn.", (2.5, 3.0)),
        # the word repeats words of the carrier
        ("He saw the {} at dawn.", "He saw the at the at dawn.", (2.5, 5.0)),
    ],
)
def test_the_word_lies_between_the_carriers_neighbours(carrier, heard, expected):
    assert place(carrier, heard) == expected


def test_a_word_glued_to_an_elision_is_in_the_place_whole():
    carrier, heard = "Voici la tour d’{} enfin.", "Voici la tour d'Ilse enfin."
    assert place(carrier, heard, "fr") == (2.5, 4.0)


@pytest.mark.parametrize(
    "heard",
    ["He saw a tower at dawn.", "He saw the tower by dawn.", ""],
)
def test_no_place_when_a_neighbour_is_not_heard(heard):
    assert place("He saw the {} at dawn.", heard) is None


def phonemes(symbols, start=0.0):
    return tuple(
        Phoneme(s, round(start + n * 0.1, 3), round(start + (n + 1) * 0.1, 3))
        for n, s in enumerate(symbols.split())
    )


def test_a_phoneme_is_in_the_place_when_its_middle_is():
    heard = phonemes("a b c d")
    assert [p.symbol for p in in_place(heard, (0.14, 0.26))] == ["b", "c"]
    # widened by 0.1 s on each side
    assert [p.symbol for p in in_place(heard, (0.14, 0.26), margin=0.1)] == ["a", "b", "c", "d"]


@pytest.mark.parametrize(
    "expect, heard, found",
    [
        ("n a ʃ i", "o n a ʃ i o", True),
        ("ʃ i", "tʃ i", False),  # one symbol is not part of another
        ("t ʃ i", "tʃ i", False),
        ("n a", "n o a", False),  # in a row
        ("n aː", "n a", True),  # the length mark is ignored on both sides
        ("n a", "n aː", True),
        ("ˈn ˌa", "n a", True),  # stress marks of what is given
    ],
)
def test_the_expected_phonemes_are_compared_symbol_by_symbol(expect, heard, found):
    assert heard_in(expected_symbols(expect), phonemes(heard)) is found


@pytest.mark.parametrize("given", ["", "  ", "ˈ ː"])
def test_an_empty_expectation_gives_no_symbol(given):
    assert expected_symbols(given) == []
