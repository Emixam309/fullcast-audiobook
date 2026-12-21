"""The words heard against the words expected, word by word: what the page shows of a take.

The same alignment as the volume audit (``quality.audit.audit_take``): ``difflib`` on the
language's tokens, against the best of the expected readings (the text sent to the engine and
the book's text; for a speech tag behind its carrier, the tag alone and its own book words).
Each side is then given back as written, one entry per word (Whisper's words on the heard side,
the reading split at spaces on the expected side), each with its marks:

- ``equal``: every token of the word found on the other side;
- ``replaced``: heard as other words; ``missing``: expected, not heard; ``extra``: heard, not
  expected;
- ``doubtful``: heard as written, but Whisper was unsure (``audit.DOUBTFUL_PROBABILITY``).

Marks are a list: a later rule adds its own (an excused difference) to the words of a span
(``Alignment.mark``) without changing this alignment. Standard library only.
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from dataclasses import dataclass, field

from fullcast.quality.audit import DOUBTFUL_MIN_LETTERS, DOUBTFUL_PROBABILITY
from fullcast.quality.transcript import Tokenizer, Transcript

MARKS = ("equal", "replaced", "missing", "extra", "doubtful", "excused")
_OP_MARK = {"replace": "replaced", "delete": "missing", "insert": "extra"}


@dataclass
class AlignedWord:
    """One word as written, with its marks; ``probability``: Whisper's, heard words only."""

    text: str
    marks: list[str] = field(default_factory=list)
    probability: float | None = None

    def add(self, mark: str) -> None:
        """Add ``mark``; ``equal`` only to a word with no other mark, and another difference
        takes its place (a word half heard is not equal)."""
        if mark in self.marks or (mark == "equal" and self.marks):
            return
        if mark != "doubtful" and "equal" in self.marks:
            self.marks.remove("equal")
        self.marks.append(mark)

    def to_dict(self) -> dict:
        out: dict = {"text": self.text, "marks": list(self.marks)}
        if self.probability is not None:
            out["probability"] = round(self.probability, 3)
        return out


@dataclass(frozen=True)
class Span:
    """One opcode of the token alignment: ``op`` (``equal``, ``replace``, ``delete``,
    ``insert``) over tokens ``expected[i1:i2]`` and ``heard[j1:j2]``."""

    op: str
    i1: int
    i2: int
    j1: int
    j2: int


@dataclass
class Alignment:
    reading: int  # index of the reading used among those given
    expected: list[AlignedWord]
    heard: list[AlignedWord]
    expected_tokens: list[str]
    heard_tokens: list[str]
    spans: list[Span]
    expected_word_of: list[int]  # for each expected token, its word in ``expected``
    heard_word_of: list[int]

    def mark(self, span: Span, mark: str) -> None:
        """Add ``mark`` to every word, on both sides, holding a token of ``span``."""
        for i in range(span.i1, span.i2):
            self.expected[self.expected_word_of[i]].add(mark)
        for j in range(span.j1, span.j2):
            self.heard[self.heard_word_of[j]].add(mark)

    def to_dict(self) -> dict:
        return {"reading": self.reading,
                "expected": [w.to_dict() for w in self.expected],
                "heard": [w.to_dict() for w in self.heard]}  # fmt: skip


def _split(words: Sequence[str], language: Tokenizer) -> tuple[list[str], list[int]]:
    tokens: list[str] = []
    word_of: list[int] = []
    for index, text in enumerate(words):
        for token in language.tokens(text):
            tokens.append(token)
            word_of.append(index)
    return tokens, word_of


def align(readings: Sequence[str], transcript: Transcript, language: Tokenizer) -> Alignment:
    """The words of ``transcript`` aligned with the best of ``readings`` (empty ones left
    out; at least one must be given). A transcript stored without word times gives its text
    split at spaces, with no probability."""
    if transcript.words:
        heard_words = [w.text.strip() for w in transcript.words]
        probabilities: list[float | None] = [w.probability for w in transcript.words]
    else:
        heard_words = transcript.text.split()
        probabilities = [None] * len(heard_words)
    heard, heard_of = _split(heard_words, language)
    options = [(i, r) for i, r in enumerate(readings) if r and r.strip()] or [(0, readings[0])]
    index, best = max(options, key=lambda o: difflib.SequenceMatcher(
        None, language.tokens(o[1]), heard).ratio())  # fmt: skip
    expected_words = best.split()
    expected, expected_of = _split(expected_words, language)
    out = Alignment(
        index,
        [AlignedWord(w) for w in expected_words],
        [AlignedWord(w, probability=p) for w, p in zip(heard_words, probabilities, strict=True)],
        expected, heard, [], expected_of, heard_of,
    )  # fmt: skip
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        span = Span(op, i1, i2, j1, j2)
        out.spans.append(span)
        if op != "equal":
            out.mark(span, _OP_MARK[op])
            continue
        out.mark(span, "equal")
        for j in range(j1, j2):
            word = out.heard[heard_of[j]]
            if (word.probability is not None and word.probability < DOUBTFUL_PROBABILITY
                    and len(heard[j]) >= DOUBTFUL_MIN_LETTERS):  # fmt: skip
                word.add("doubtful")
    for word in (*out.expected, *out.heard):  # punctuation alone: no token, nothing to say
        if not word.marks:
            word.marks.append("equal")
    return out
