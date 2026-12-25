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
(``Alignment.mark``) without changing this alignment. ``Alignment.runs`` pairs the words
expected with those heard in their place, a run of consecutive differing words at a time.
Standard library only.
"""

from __future__ import annotations

import difflib
from collections.abc import Callable, Sequence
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


@dataclass(frozen=True)
class Run:
    """Consecutive words that differ: the words ``expected[slice]`` heard as ``heard[slice]``
    (``replaced``), not heard (``missing``) or heard in excess (``extra``). ``book``: the
    book's words in the place of those expected, when another text was compared (``runs``)."""

    op: str
    expected: tuple[int, int]
    heard: tuple[int, int]
    book: str | None = None

    def to_dict(self) -> dict:
        out: dict = {"op": self.op, "expected": list(self.expected), "heard": list(self.heard)}
        if self.book is not None:
            out["book"] = self.book
        return out


@dataclass
class _Block:
    """Words ``a[a1:a2]`` against words ``b[b1:b2]``, with the spans that make them differ."""

    a1: int
    a2: int
    b1: int
    b2: int
    spans: list[Span]

    def join(self, before: _Block) -> None:
        self.a1, self.b1 = min(before.a1, self.a1), min(before.b1, self.b1)
        self.a2, self.b2 = max(before.a2, self.a2), max(before.b2, self.b2)
        self.spans = before.spans + self.spans


def _blocks(spans: Sequence[Span], a_of: Sequence[int], b_of: Sequence[int]) -> list[_Block]:
    """The spans of tokens as blocks of whole words, in order: two spans that touch the same
    word, on either side, are one block (a word half heard goes with all it was heard as)."""
    out: list[_Block] = []
    for span in spans:
        if span.op == "equal":
            pieces = [Span("equal", span.i1 + k, span.i1 + k + 1, span.j1 + k, span.j1 + k + 1)
                      for k in range(span.i2 - span.i1)]  # fmt: skip
        else:
            pieces = [span]
        for one in pieces:
            a_end, b_end = (out[-1].a2, out[-1].b2) if out else (0, 0)
            a = (a_of[one.i1], a_of[one.i2 - 1] + 1) if one.i2 > one.i1 else (a_end, a_end)
            b = (b_of[one.j1], b_of[one.j2 - 1] + 1) if one.j2 > one.j1 else (b_end, b_end)
            block = _Block(*a, *b, [] if one.op == "equal" else [one])
            while out and (block.a1 < out[-1].a2 or block.b1 < out[-1].b2):
                block.join(out.pop())
            out.append(block)
    return out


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
    excused: set[Span] = field(default_factory=set)  # the spans marked ``excused``

    def mark(self, span: Span, mark: str) -> None:
        """Add ``mark`` to every word, on both sides, holding a token of ``span``."""
        if mark == "excused":
            self.excused.add(span)
        for i in range(span.i1, span.i2):
            self.expected[self.expected_word_of[i]].add(mark)
        for j in range(span.j1, span.j2):
            self.heard[self.heard_word_of[j]].add(mark)

    def runs(self, language: Tokenizer, book: str | None = None) -> list[Run]:
        """Each run of consecutive words that really differ (not ``excused``), the words
        expected paired with those heard by this alignment. ``book``: the book's text, when the
        reading used is another one (the text sent to the engine): each run then gives the
        book's words, and one heard just as the book writes it is no difference."""
        found: list[_Block] = []
        before = False  # whether the block just before differs too
        for block in _blocks(self.spans, self.expected_word_of, self.heard_word_of):
            differs = any(s not in self.excused for s in block.spans)
            if differs and before:
                block.join(found.pop())
            if differs:
                found.append(block)
            before = differs
        in_book = None if book is None else _book_words(self, book, language)
        out = []
        for block in found:
            op = ("extra" if block.a1 == block.a2 else "missing" if block.b1 == block.b2
                  else "replaced")  # fmt: skip
            written = None if in_book is None or op == "extra" else in_book(block.a1, block.a2)
            heard = " ".join(w.text for w in self.heard[block.b1 : block.b2])
            if written and language.tokens(written) == language.tokens(heard):
                continue
            out.append(Run(op, (block.a1, block.a2), (block.b1, block.b2), written))
        return out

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


def _book_words(
    found: Alignment, book: str, language: Tokenizer
) -> Callable[[int, int], str | None]:
    """What gives the words of ``book`` that stand where words ``expected[a1:a2]`` do."""
    words = book.split()
    tokens, word_of = _split(words, language)
    matcher = difflib.SequenceMatcher(None, found.expected_tokens, tokens, autojunk=False)
    spans = [Span(*code) for code in matcher.get_opcodes()]
    blocks = _blocks(spans, found.expected_word_of, word_of)

    def words_at(a1: int, a2: int) -> str | None:
        there = [b for b in blocks if b.a1 < a2 and b.a2 > a1 and b.b2 > b.b1]
        return " ".join(words[there[0].b1 : there[-1].b2]) if there else None

    return words_at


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
