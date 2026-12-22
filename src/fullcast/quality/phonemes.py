"""The phonemes heard in a sound, from the frames of a phoneme CTC model (standard library only).

The model (``phonemes`` in ``docker/pinned_models.py``) gives one symbol per frame. Greedy
decoding: the best symbol of each frame, repeats merged, then the blank (``<pad>``) and every
other ``<…>`` symbol dropped, so that the same phoneme on both sides of a blank is heard twice.

For a word tried in a carrier sentence (``fullcast lexicon try``): ``word_place`` finds where it
lies in a take from the words Whisper heard, ``in_place`` the phonemes there, and ``heard_in``
whether the expected ones (``expected_symbols``) are among them, compared symbol by symbol.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import groupby

from fullcast.quality.transcript import Tokenizer, Transcript, heard_tokens

_MARK = "{}"  # where the word goes in the carrier sentence; no token holds a brace
_LENGTH = "\u02d0"  # ː
_STRESS = "\u02c8\u02cc"  # ˈ ˌ


@dataclass(frozen=True)
class Phoneme:
    """One phoneme heard, with its start and end in the sound, in seconds."""

    symbol: str
    start: float
    end: float


def decode(
    best: Sequence[int], symbols: Mapping[int, str], frame_seconds: float
) -> tuple[Phoneme, ...]:
    """``best``: the index of the best symbol of each frame; ``symbols``: the model's
    vocabulary by index; ``frame_seconds``: the time between two frames."""
    heard = []
    frame = 0
    for index, run in groupby(best):
        first, frame = frame, frame + sum(1 for _ in run)
        symbol = symbols[index]
        if not (symbol.startswith("<") and symbol.endswith(">")):
            start, end = round(first * frame_seconds, 3), round(frame * frame_seconds, 3)
            heard.append(Phoneme(symbol, start, end))
    return tuple(heard)


def word_place(
    carrier: str, transcript: Transcript, language: Tokenizer, duration: float
) -> tuple[float, float] | None:
    """Start and end, in seconds, of the word tried in ``carrier`` (``{}`` marks it) within a
    take of ``duration`` seconds, ``transcript`` being what Whisper heard of it.

    From the end of the last Whisper word that is wholly the carrier's to the start of the next
    such one (0 and ``duration`` where the sentence starts or ends with the word): what
    Whisper made of the word, in any spelling, in several words or in one with an elision of
    the carrier, is inside. None when the carrier's token on either side of the word was not
    heard."""
    left, _, right = carrier.partition(_MARK)
    before, after = language.tokens(left), language.tokens(right)
    heard = heard_tokens(transcript, language)
    matcher = SequenceMatcher(None, [*before, _MARK, *after], heard.tokens, autojunk=False)
    found = {
        block.a + n: block.b + n
        for block in matcher.get_matching_blocks()
        for n in range(block.size)
    }  # index in the carrier's tokens -> index in the tokens heard
    first_after = len(before) + 1
    if (before and len(before) - 1 not in found) or (after and first_after not in found):
        return None

    def wholly(side: range) -> list[int]:
        """The Whisper words whose every token is one of the carrier's of this side."""
        carried = {found[i] for i in side if i in found}
        words = {heard.word_of[j] for j in carried}
        return sorted(
            w for w in words if all(j in carried for j, o in enumerate(heard.word_of) if o == w)
        )

    start, end = 0.0, duration
    if before:
        last = heard.word_of[found[len(before) - 1]]
        ends = [transcript.words[w].end for w in wholly(range(len(before))) if w <= last]
        start = ends[-1] if ends else 0.0
    if after:
        next_one = heard.word_of[found[first_after]]
        sides = wholly(range(first_after, first_after + len(after)))
        starts = [transcript.words[w].start for w in sides if w >= next_one]
        end = starts[0] if starts else duration
    return start, end


def in_place(
    phonemes: Sequence[Phoneme], place: tuple[float, float], margin: float = 0.0
) -> list[Phoneme]:
    """The phonemes whose middle lies in ``place``, widened by ``margin`` on each side."""
    start, end = place[0] - margin, place[1] + margin
    return [p for p in phonemes if start <= (p.start + p.end) / 2 <= end]


def _plain(symbol: str) -> str:
    return symbol.replace(_LENGTH, "")


def expected_symbols(text: str) -> list[str]:
    """The symbols of expected phonemes given separated by spaces; stress and length marks
    are dropped, so a text holding only those gives none."""
    stress = str.maketrans("", "", _STRESS)
    return [s for s in (_plain(part.translate(stress)) for part in text.split()) if s]


def heard_in(expected: Sequence[str], phonemes: Sequence[Phoneme]) -> bool:
    """Whether the ``expected`` symbols are among ``phonemes`` in a row, each a whole symbol."""
    said = [_plain(p.symbol) for p in phonemes]
    size = len(expected)
    return any(said[i : i + size] == list(expected) for i in range(len(said) - size + 1))
