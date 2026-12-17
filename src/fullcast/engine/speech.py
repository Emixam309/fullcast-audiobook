"""Text of a take: the book's words turned into what the engine is sent.

Order, as in the tool this one replaces:

1. the lexicon (``lexicon.tsv``), on the book's words: the language rules must see the
   respelt words (a respelling that writes a sentence-initial French "Un" still gets the
   "Ain" rule; a respelt interjection is still recognised);
2. the language rules (``Language.prepare``): quotes, dashes, interjections, final stop;
3. the segment's own ``pronounce=`` respellings, last: written while listening against the
   text as it is said, they must win over everything else and apply to this take only.

A take with nothing sayable left after the three steps gives no take at all.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from fullcast.annotation.model import Segment
from fullcast.languages.base import Language
from fullcast.text.lexicon import Lexicon

_DIALOGUE_DASH = re.compile(r"^\s*(?:[—―]+|-{2,}|[–-](?=\s))\s*")
_TRAILING_PUNCTUATION = ".,;:!?…。！？、，"


def spoken_words(segment: Segment, language: Language) -> str:
    """The words of a segment as the voice reads them: a quote loses its leading dialogue
    dash and its outer quotation marks (the old annotations held quotes without them, and
    a whole line sent between quotes lost its final stop); narration is kept as written.

    The closing mark is removed only when it closes the outer quote (unbalanced once the
    opening mark is gone), with any punctuation the draft kept after it: a quote that runs
    on into the next paragraph keeps a closed inner quote at its end. (Not
    ``annotation.model.strip_marks``, which drops any final closing mark, inner quotes
    included, and keeps one followed by punctuation.)"""
    text = segment.text.strip()
    if segment.kind != "quote":
        return text
    text = _DIALOGUE_DASH.sub("", text)
    if text[:1] and (text[0] in language.quote_open + language.quote_toggle + '"'):
        text = text[1:]
    body = text.rstrip(_TRAILING_PUNCTUATION + " ")
    if body and _closes_outer(body, language):
        text = body[:-1].rstrip() + text[len(body) :]
    return text.strip()


def _closes_outer(text: str, language: Language) -> bool:
    last = text[-1]
    if last == '"' or last in language.quote_toggle:
        return text.count(last) % 2 == 1
    if last in language.quote_close:
        closes = sum(text.count(c) for c in language.quote_close)
        return closes > sum(text.count(c) for c in language.quote_open)
    return False


def apply_pronounce(text: str, pronounce: Iterable[tuple[str, str]]) -> str:
    """``pronounce=written>spoken`` of a segment: a word is replaced as a whole word, any
    other written form (punctuation, several words) wherever it appears."""
    for written, spoken in pronounce:
        if not written:
            continue
        if written.isalnum():
            text = re.sub(rf"\b{re.escape(written)}\b", lambda _m, s=spoken: s, text)
        else:
            text = text.replace(written, spoken)
    return text


def speak(
    text: str,
    lexicon: Lexicon,
    language: Language,
    pronounce: Iterable[tuple[str, str]] = (),
) -> str:
    """Text sent to the engine for ``text`` (see the module docstring for the order);
    an empty string when nothing sayable is left."""
    said = language.prepare(lexicon.apply(text))
    if not said:
        return ""
    said = apply_pronounce(said, pronounce).strip()
    return said if language.tokens(said) else ""


def chunks(text: str, language: Language) -> list[str]:
    """``text`` cut into pieces of at most ``language.max_chunk_chars`` characters, at
    sentence ends only: a passage that fits stays whole; a single sentence longer than the
    limit stays whole too (cutting inside a sentence sounds worse than a long take)."""
    whole = text.strip()
    if not whole:
        return []
    limit = language.max_chunk_chars
    if len(whole) <= limit:
        return [whole]
    sep = " " if language.spaced else ""
    out: list[str] = []
    current = ""
    for sentence in language.sentences(whole):
        if current and len(current) + len(sep) + len(sentence) > limit:
            out.append(current)
            current = sentence
        else:
            current = f"{current}{sep}{sentence}" if current else sentence
    if current:
        out.append(current)
    return out
