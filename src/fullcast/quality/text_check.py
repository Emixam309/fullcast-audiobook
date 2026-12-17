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


class Language(Protocol):
    code: str

    def tokens(self, text: str) -> list[str]: ...


def text_verdict(expected: Sequence[str], transcript: Transcript, language: Language) -> Verdict:
    """Score of the words heard against the best of ``expected`` (the text sent to the engine,
    then the book's text: a respelled name is written the book's way by Whisper).

    The language check uses ``transcript.language_probs`` when present, on lines of at least
    three words (counted on the last of ``expected``).
    """
    if language.code in POORLY_TRANSCRIBED:
        scorer = Scorer(1.0)
        scorer.note("cannot_judge", 1)
        return scorer.verdict()
    heard = language.tokens(transcript.text)
    best: Scorer | None = None
    for text in expected:
        scorer = _score_one(language.tokens(text), heard)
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


def _score_one(expected: list[str], heard: list[str]) -> Scorer:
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
    missed = 0
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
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
