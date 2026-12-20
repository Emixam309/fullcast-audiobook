"""Text of a take: the book's words turned into what the engine is sent.

Order, as in the tool this one replaces:

1. the lexicon (``lexicon.tsv``), on the book's words: the language rules must see the
   respelt words (a respelling that writes a sentence-initial French "Un" still gets the
   "Ain" rule; a respelt interjection is still recognised). A hyphen that a respelling
   writes (``É-lo-ize``) separates syllables: the language rules never read it as a
   stutter (``Na-nao`` is not "Nao… nao"); a hyphen of the book is left to them;
2. the language rules (``Language.prepare``): quotes, dashes, interjections, final stop;
3. the segment's own ``pronounce=written>spoken`` respellings, which win over everything
   else and apply to this take only. ``written`` is looked for in the book's words first:
   a form found there more often than in the text after steps 1 and 2 (the lexicon or the
   rules changed it: "Hum" said "Euh", "M." said "Monsieur") is replaced in the book's
   words, and the lexicon and the rules never see it. Otherwise (the form is in the text
   as said, or written against it while listening: ``Euh>Hem``) it is replaced last, in
   the text as said, exactly as before. ``fullcast check`` warns about a ``written`` found
   neither way (``unmatched``).

A take with nothing sayable left after the three steps gives no take at all.
"""

from __future__ import annotations

import os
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


def _pattern(written: str) -> re.Pattern[str]:
    literal = re.escape(written)
    return re.compile(rf"\b{literal}\b" if written.isalnum() else literal)


def apply_pronounce(text: str, pronounce: Iterable[tuple[str, str]]) -> str:
    """``pronounce=written>spoken`` of a segment: a word is replaced as a whole word, any
    other written form (punctuation, several words) wherever it appears."""
    for written, spoken in pronounce:
        if not written:
            continue
        text = _pattern(written).sub(lambda _m, s=spoken: s, text)
    return text


_SYLLABLE = "\u2011"  # a non-breaking hyphen: no language rule reads it


def _prepare(text: str, lexicon: Lexicon, language: Language) -> str:
    """Steps 1 and 2. Only the hyphens a respelling wrote are hidden from the rules (as
    ``_SYLLABLE``, put back after): those of the book still reach the stutter rule."""
    respelt = lexicon.apply(text)
    if "-" not in respelt or respelt == text:
        return language.prepare(respelt)
    from difflib import SequenceMatcher

    original = set()
    if "-" in text:
        for _, start, size in SequenceMatcher(
            None, text, respelt, autojunk=False
        ).get_matching_blocks():
            original.update(range(start, start + size))
    masked = "".join(
        _SYLLABLE if c == "-" and i not in original else c for i, c in enumerate(respelt)
    )
    return language.prepare(masked).replace(_SYLLABLE, "-")


def prepare_again(said: str, language: Language) -> str:
    """The language rules run again on text already made ready by ``speak`` (a carrier):
    every hyphen left in it is a respelling's or one the rules kept, never a stutter."""
    return language.prepare(said.replace("-", _SYLLABLE)).replace(_SYLLABLE, "-")


def unmatched(segment: Segment, lexicon: Lexicon, language: Language) -> list[str]:
    """The ``written`` forms of the segment's ``pronounce=`` found neither in its words nor
    in its text as said: they change nothing (``fullcast check`` warns)."""
    raw = spoken_words(segment, language)
    prepared = _prepare(raw, lexicon, language)
    missed = []
    for written, spoken in segment.pronounce:
        pattern = _pattern(written)
        if not pattern.search(raw) and not pattern.search(prepared):
            missed.append(written)
        prepared = apply_pronounce(prepared, [(written, spoken)])
    return missed


def speak(
    text: str,
    lexicon: Lexicon,
    language: Language,
    pronounce: Iterable[tuple[str, str]] = (),
    *,
    following: str = "",
) -> str:
    """Text sent to the engine for ``text`` (see the module docstring for the order);
    an empty string when nothing sayable is left."""
    said = _prepare(said_at_cut(text, following, language), lexicon, language)
    late = []
    protected = {}
    for written, spoken in pronounce:
        if not written:
            continue
        pattern = _pattern(written)
        if len(pattern.findall(text)) > len(pattern.findall(said)):
            # An opaque word keeps spacing and sentence punctuation intact.
            token = chr(0xE000 + len(protected)) + "x" + chr(0xE000 + len(protected))
            while token in text:
                token += "x"
            text = pattern.sub(token, text)
            protected[token] = spoken
        else:
            late.append((written, spoken))
    if protected:
        # Never pass protected spans to lexicon regexes, even broad ones.
        parts = re.split("(" + "|".join(map(re.escape, protected)) + ")", text)
        for i in range(0, len(parts), 2):
            piece = parts[i]
            if i == len(parts) - 1:
                piece = said_at_cut(piece, following, language)
            parts[i] = lexicon.apply(piece)
        said = language.prepare("".join(parts))
    said = apply_pronounce(said, late)
    for token, spoken in protected.items():
        said = said.replace(token, spoken)
    said = said.strip()
    return said if language.tokens(said) else ""


# Marks that may come before a parenthesis opening a line: spaces, quotes, dialogue dashes.
_OPENING_GROUP = re.compile(r"^([\s\"'«“„‘「『—―–-]*)[(（]")
_GROUP_ENDS = ".!?…。！？"
_AFTER_GROUP = ".,;:，、。；："


def without_opening_parenthesis(text: str, language: Language) -> str:
    """``text`` for a timbre-only voice: never opening with a parenthesised group.

    Without a transcript, the engine takes a group in brackets at the very start of the text
    (after quotes, dashes or spaces) as a style instruction: it is obeyed and never said, so
    the sentence is missing from every take. The brackets are dropped and their words kept:
    a group ending on its own end mark loses its closing bracket (and a stop or comma right
    after it, which would be doubled); a group without one gets a comma for the pause the
    bracket made (``、`` in Japanese, ``，`` in the other languages without spaces). A
    bracket never closed is dropped alone. Brackets inside the line are left alone. A voice
    with a transcript reads such a group aloud: its text is never passed here.
    """
    comma = "," if language.spaced else ("、" if language.code == "ja" else "，")
    while match := _OPENING_GROUP.match(text):
        lead, rest = match.group(1), text[match.end() :]
        close = _closing_bracket(rest)
        if close < 0:
            text = lead + rest.lstrip()
            continue
        inner, after = rest[:close].strip(), rest[close + 1 :]
        if not inner:
            text = lead + after.lstrip()
        elif inner[-1] in _GROUP_ENDS:
            text = lead + inner + after.lstrip(_AFTER_GROUP)
        elif inner[-1] in _AFTER_GROUP or after[:1] in _AFTER_GROUP or not after.strip():
            text = lead + inner + after
        else:
            text = lead + inner + comma + after
    return text


def _closing_bracket(rest: str) -> int:
    """Index of the bracket closing a group opened just before ``rest``; -1 if never closed."""
    depth = 0
    for index, char in enumerate(rest):
        if char in "(（":
            depth += 1
        elif char in ")）":
            if depth == 0:
                return index
            depth -= 1
    return -1


def said_at_cut(piece: str, following: str, language: Language) -> str:
    """``piece`` with a word at its very end said as the next piece shows it should be.

    ``chunks`` may cut a passage between an abbreviation and the name after it ("…de M." |
    "Dupré…"): alone, the abbreviation cannot be expanded (``Language.spoken_form`` needs the
    name) and was read as the letter. The first word of the ``following`` piece of the same
    passage decides; only the end of ``piece`` changes, never the cut, and nothing at all
    when the language says nothing otherwise (``spoken_form`` the same with that word)."""
    words = following.split()
    if not words or not language.spaced:
        return piece
    word = words[0]
    alone = language.spoken_form(piece) + " " + word
    joined = language.spoken_form(f"{piece} {word}")
    if joined == alone or not joined.endswith(" " + word):
        return piece
    same = len(os.path.commonprefix([alone, joined]))
    changed = len(alone) - len(word) - 1 - same  # characters of the end of ``piece`` replaced
    return piece[: len(piece) - changed] + joined[same : len(joined) - len(word) - 1]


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
