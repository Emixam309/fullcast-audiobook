"""Words heard against the text: similarity, then the defects the overall similarity misses.

Standard library only. Words are compared as the language's tokens (``Language.tokens``), so the
rules apply to any language; the letter counts below were tuned on French and never fire on
scripts tokenised one character per token (Chinese, Japanese, Thai...), where only the
similarity and the end check judge the words.

Known gap: numbers are not spelled out. Whisper often writes "42" for spoken words; a span
heard with digits is never counted as a missed word, but it still lowers the similarity.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from typing import Protocol

from fullcast.quality.transcript import Transcript
from fullcast.quality.verdict import THRESHOLD, Scorer, Verdict

# Languages Whisper large-v3-turbo transcribes too poorly for word checks (among the worst
# error rates of Whisper's published evaluations): words are not judged, only the signal.
POORLY_TRANSCRIBED = frozenset({"lo", "my", "km"})
# Fewer words than this: no language to hear in it (interjections).
LANGUAGE_MIN_WORDS = 3
# Another language must lead the expected one by this much (two languages near 0.45 each is
# Whisper hesitating, not an accent).
LANGUAGE_MARGIN = 0.05
# Languages Whisper's detection confuses with each other: close written and spoken forms
# (Malay and Indonesian; the Scandinavian languages; Serbo-Croatian; Czech and Slovak; the
# Ibero-Romance languages; the East Slavic languages; Hindi and Urdu, spoken alike; Dutch and
# Afrikaans; Chinese and Cantonese). A neighbour heard more never caps a take.
_CLOSE_GROUPS = (
    {"ms", "id"},
    {"no", "nn", "da", "sv"},
    {"hr", "sr", "bs"},
    {"cs", "sk"},
    {"es", "pt", "gl", "ca"},
    {"ru", "uk", "be"},
    {"hi", "ur"},
    {"nl", "af"},
    {"zh", "yue"},
)
CLOSE_LANGUAGES = {
    code: frozenset().union(*(g for g in _CLOSE_GROUPS if code in g)) - {code}
    for group in _CLOSE_GROUPS
    for code in group
}

_DIGIT = re.compile(r"\d")
# Words heard before the first word of the line or after its last (the engine went on from the
# end of its reference, or read something else): refused from two words, one of them longer
# than three letters (the volume audit's ``extra_start`` rule). One word, or short words
# only, is left: Whisper writes a hesitation or splits a word. Interjections of the language
# (``AuditWords.interjections``) never count.
EXTRA_MIN_WORDS = 2
EXTRA_LONG_WORD = 4


class Language(Protocol):
    code: str

    def tokens(self, text: str) -> list[str]: ...

    def spoken_form(self, text: str) -> str: ...


def text_verdict(
    expected: Sequence[str], transcript: Transcript, language: Language, *, judge_start: bool = True
) -> Verdict:
    """Score of the words heard against the best of ``expected`` (the text sent to the engine,
    then the book's text: a respelled name is written the book's way by Whisper).

    The language check uses ``transcript.language_probs`` when present, on lines of at least
    three words (counted on the last of ``expected``). Each side is compared as written and in
    its ``Language.spoken_form`` (abbreviations said in full); the best pair counts.
    ``judge_start``: False for a speech tag
    said behind its carrier (what comes before the tag is cut away; the tag checks judge what
    is left in front of it).
    """
    if language.code in POORLY_TRANSCRIBED:
        scorer = Scorer(1.0)
        scorer.note("cannot_judge", 1)
        return scorer.verdict()
    # each side as written and as said: Whisper writes "M." for a "Monsieur" said right, and
    # "M Dupré" or "M. dupré" (no expansion) still match the book's "M. Dupré" as written
    heard_forms = _forms(transcript.text, language)
    words = getattr(language, "audit_words", None)
    spoken = words.interjections if words is not None else frozenset()
    best: Scorer | None = None
    for text in expected:
        for said in _forms(text, language):
            for heard in heard_forms:
                scorer = _score_one(said, heard, spoken, judge_start)
                if best is None or scorer.score > best.score:
                    best = scorer
    assert best is not None, "expected at least one text"
    if len(language.tokens(expected[-1])) >= LANGUAGE_MIN_WORDS and transcript.language_probs:
        own = transcript.probability_of(language.code)
        close = CLOSE_LANGUAGES.get(language.code, frozenset())
        other = max(
            (
                p.probability
                for p in transcript.language_probs
                if p.code != language.code and p.code not in close
            ),
            default=0.0,
        )
        # read the English way ("Bonne chance !" said as English words): refused when another
        # language, not a close neighbour, is heard clearly more than the expected one
        if other > own + LANGUAGE_MARGIN:
            best.cap("wrong_language", other)
    return best.verdict()


def _forms(text: str, language: Language) -> list[list[str]]:
    """Tokens of ``text`` as written, then as said when that differs."""
    written = language.tokens(text)
    said = language.tokens(language.spoken_form(text))
    return [written] if said == written else [written, said]


def _extra(tokens: list[str], spoken: frozenset[str]) -> int:
    """How many words of ``tokens`` are extra words (``EXTRA_MIN_WORDS``); 0 when they are
    too few or too short to be more than a hesitation or a split word."""
    words = [t for t in tokens if t not in spoken]
    if len(words) >= EXTRA_MIN_WORDS and any(len(t) >= EXTRA_LONG_WORD for t in words):
        return len(words)
    return 0


def _score_one(
    expected: list[str], heard: list[str], spoken: frozenset[str] = frozenset(),
    judge_start: bool = True,
) -> Scorer:  # fmt: skip
    ratio = difflib.SequenceMatcher(None, expected, heard).ratio()
    scorer = Scorer(ratio)
    if ratio < THRESHOLD:
        scorer.note("text_mismatch", ratio)
    # Sentence cut short by the model (it sometimes stops before the end): the last expected
    # words must be found at the end of what is heard, whatever the overall similarity.
    last, tail = expected[-2:], heard[-5:]
    found = sum(bool(difflib.get_close_matches(w, tail, n=1, cutoff=0.5)) for w in last)
    if last and found < len(last):
        scorer.cap("end_missing", len(last) - found)
    # Start of the first word swallowed ("arcel" for "Marcel"): the overall ratio misses it.
    # The first word (3 letters or more) must be heard among the first three, with its first
    # two letters.
    first = expected[0] if expected else ""
    if len(first) >= 3:
        similar = [difflib.SequenceMatcher(None, first, x).ratio() for x in heard[:3]]
        if not any(
            x == first or (x[:2] == first[:2] and s >= 0.75)
            for x, s in zip(heard[:3], similar, strict=True)
        ):
            scorer.cap("start_missing", max(similar, default=0.0))
    # Isolated words swallowed or mangled ("many isolated words badly said", passed at 0.97
    # because the score covers the whole sentence): every expected word of 4 letters or more
    # that is missing or heard very differently counts as missed. Lenient ("Whisper makes
    # mistakes too, avoid needless retakes"): spans heard with digits are ignored, and the take
    # is capped only from 2 missed words, or 2 words swallowed at once.
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    opcodes = matcher.get_opcodes()
    # Words heard before the first word of the line, or after its last: the similarity counts
    # only what is missing, so "Quiet, slow voice. Il fallait..." passed at 0.93. A first
    # word heard otherwise (a replace, not an insert) is the start check's business.
    if expected and opcodes:
        op, _, _, j1, j2 = opcodes[0]
        extra = _extra(heard[j1:j2], spoken) if op == "insert" and judge_start else 0
        if extra:
            scorer.cap("extra_start", extra)
        op, i1, _, j1, j2 = opcodes[-1]
        extra = _extra(heard[j1:j2], spoken) if op == "insert" and i1 == len(expected) else 0
        if extra:
            scorer.cap("extra_end", extra)
    missed = 0
    for op, i1, i2, j1, j2 in opcodes:
        if op not in ("replace", "delete"):
            continue
        said, got = "".join(expected[i1:i2]), "".join(heard[j1:j2])
        if _DIGIT.search(got):
            continue
        if op == "delete" and i2 - i1 >= 2 and len(said) >= 6:
            missed += 2
        elif len(said) >= 4 and difflib.SequenceMatcher(None, said, got).ratio() < 0.5:
            missed += 1
    if missed >= 2:
        scorer.cap("words_missed", missed)
    return scorer
