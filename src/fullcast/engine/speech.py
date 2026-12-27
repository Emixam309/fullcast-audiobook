"""Text of a take: the book's words turned into what the engine is sent.

Order, as in the tool this one replaces:

1. the lexicon (``lexicon.tsv``), on the book's words: the language rules must see the
   respelt words (a respelling that writes a sentence-initial French "Un" still gets the
   "Ain" rule; a respelt interjection is still recognised). A hyphen that a respelling
   writes (``É-lo-ize``) separates syllables: the language rules never read it as a
   stutter (``Na-nao`` is not "Nao… nao"); a hyphen of the book is left to them.
   Then, only when the project asks for it (``Language.spoken_numbers``), the numbers of the
   book in words (``Language.say_numbers``): a number that a respelling writes itself is
   sent as the respelling writes it;
2. the language rules (``Language.prepare``): quotes, dashes, interjections, final stop;
3. the segment's own ``pronounce=written>spoken`` respellings, which win over everything
   else and apply to this take only. Each is first looked for in the text as said, after
   steps 1 and 2, and replaced there, last, exactly as it always was (written while
   listening: ``Euh>Hem``, ``Ain>Un``): a line whose overrides all work this way sends the
   same text as before, by construction. Only an override the text as said does not hold
   (the lexicon or the rules changed it: "Hum" said "Euh", "M." said "Monsieur", a name of
   the lexicon) is replaced in the book's words instead (``_from_the_book``): the rest of
   the line is then made ready as it would be without the override, the language rules
   seeing the spoken word in its place, and the lexicon never rewriting it.
   ``fullcast check`` warns about a ``written`` found neither way (``unmatched``).

A take with nothing sayable left after the three steps gives no take at all.
"""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Iterable

from fullcast.annotation.model import Segment
from fullcast.languages.base import Language
from fullcast.text.lexicon import Lexicon

_DIALOGUE_DASH = re.compile(r"^\s*(?:[—―]+|-{2,}|[–-](?=\s))\s*")
_TRAILING_PUNCTUATION = ".,;:!?…。！？、，"
# English single marks: the closing one is also the apostrophe, so no language lists them
_SINGLE_OPEN, _SINGLE_CLOSE = "‘", "’"


def spoken_words(segment: Segment, language: Language) -> str:
    """The words of a segment as the voice reads them: a quote loses its leading dialogue
    dash and its outer quotation marks (the old annotations held quotes without them, and
    a whole line sent between quotes lost its final stop), English single marks included;
    narration is kept as written.

    The closing mark is removed only when it closes the outer quote (unbalanced once the
    opening mark is gone), with any punctuation the draft kept after it: a quote that runs
    on into the next paragraph keeps a closed inner quote at its end. (Not
    ``annotation.model.strip_marks``, which drops any final closing mark, inner quotes
    included, and keeps one followed by punctuation.)"""
    text = segment.text.strip()
    if segment.kind != "quote":
        return text
    text = _DIALOGUE_DASH.sub("", text)
    single = text[:1] == _SINGLE_OPEN
    if text[:1] and (single or text[0] in language.quote_open + language.quote_toggle + '"'):
        text = text[1:]
    body = text.rstrip(_TRAILING_PUNCTUATION + " ")
    if body and (_closes_outer(body, language) or _closes_single(body, opened=single)):
        text = body[:-1].rstrip() + text[len(body) :]
    return text.strip()


def _closes_single(text: str, *, opened: bool) -> bool:
    """A final ``’`` is a closing mark, not an apostrophe, when the quote opened with ``‘``
    or when it follows punctuation (``‘Well,’``)."""
    if text[-1] != _SINGLE_CLOSE:
        return False
    return opened or text[-2:-1] in tuple(_TRAILING_PUNCTUATION)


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
_PRIVATE = range(0xE000, 0xF900)  # private-use characters: stand-ins of the tool's own
# Letters without case of a script no language module reads (Hebrew): a stand-in the rules
# take for a word, so that a line holding only the override is not emptied by them.
_LETTERS = range(0x05D0, 0x05EB)


def _free_char(
    texts: Iterable[str], preferred: str | None = None, taken: str = "", *, letter: bool = False
) -> str:
    """A character found in none of ``texts`` nor ``taken``: ``preferred`` when it is free,
    else (``letter``) the first free caseless letter, else the first free private-use
    character. Whatever the book holds, it never collides."""
    used = set("".join(texts)) | set(taken)
    if preferred is not None and preferred not in used:
        return preferred
    for code in (*_LETTERS, *_PRIVATE) if letter else _PRIVATE:
        if chr(code) not in used:
            return chr(code)
    raise ValueError("no free character")  # 6400 distinct private characters in one line


def _mask(original: str, respelt: str, mark: str) -> str:
    """``respelt`` (the lexicon's output for ``original``) with each hyphen the lexicon
    wrote replaced by ``mark``; the hyphens of the book stay (the stutter rule needs them)."""
    if "-" not in respelt or respelt == original:
        return respelt
    from difflib import SequenceMatcher

    kept = set()
    if "-" in original:
        for _, start, size in SequenceMatcher(
            None, original, respelt, autojunk=False
        ).get_matching_blocks():
            kept.update(range(start, start + size))
    return "".join(mark if c == "-" and i not in kept else c for i, c in enumerate(respelt))


_GROUP = re.compile(r"\\(?:g<\w+>|\d+)")  # the book's own words in a replacement
_NUMBER = re.compile(r"\d|\b[IVXLC]+(?:er|re|e|ème)?\b")


def _respell(pieces: list[str], lexicon: Lexicon, language: Language) -> list[str]:
    """Step 1 on the pieces of one line (cut around its overrides): the lexicon on each,
    then, when the project asks for it, the numbers in words, read across the whole line.

    What a rule wrote with a number of its own (``R2`` -> ``R 2``) is hidden meanwhile behind
    a character the line does not hold, so that it is sent as the owner wrote it; a number it
    only copies from the book (``\\1``) is the book's."""
    if not language.spoken_numbers:
        return [lexicon.apply(piece) for piece in pieces]
    respelt, kept = [], []
    for piece in pieces:
        text, own = piece, [False] * len(piece)  # own: the characters written by such a rule
        for step in lexicon.trace(piece):
            writes = _NUMBER.search(_GROUP.sub("", step.rule.replacement)) is not None
            marks: list[bool] = []
            at = 0
            for match in step.matches:
                start, end = match.span()
                mine = writes or any(own[start:end])
                marks += own[at:start] + [mine] * len(match.expand(step.rule.replacement))
                at = end
            text, own = step.after, marks + own[at:]
        respelt.append(text)
        kept.append(own)
    hidden = _free_char(respelt)
    cut = _free_char(respelt, None, hidden)
    masked, words = [], []
    for text, own in zip(respelt, kept, strict=True):
        out = ""
        for mine, run in itertools.groupby(zip(text, own, strict=True), key=lambda c: c[1]):
            chars = "".join(c for c, _ in run)
            if mine:
                words.append(chars)
            out += hidden if mine else chars
        masked.append(out)
    said = language.say_numbers(cut.join(masked))
    back = iter(words)
    return re.sub(hidden, lambda _: next(back), said).split(cut)


def _prepare(text: str, lexicon: Lexicon, language: Language) -> str:
    """Steps 1 and 2. Only the hyphens a respelling wrote are hidden from the rules (as a
    character the text does not hold, put back after): those of the book still reach the
    stutter rule."""
    [respelt] = _respell([text], lexicon, language)
    if "-" not in respelt or respelt == text:
        return language.prepare(respelt)
    mark = _free_char((text, respelt), _SYLLABLE)
    return language.prepare(_mask(text, respelt, mark)).replace(mark, "-")


def prepare_again(said: str, language: Language, keep: Iterable[str] = ()) -> str:
    """The language rules run again on text already made ready by ``speak`` (a carrier):
    every hyphen left in it is a respelling's or one the rules kept, never a stutter. The
    words of ``keep`` (what an override wrote on the book's words: ``speak``'s
    ``from_book``) are hidden from them as in ``speak``, so that the carrier says them as
    its line does; should the rules drop a stand-in, they are not hidden."""
    keep = [k for k in dict.fromkeys(keep) if k and _pattern(k).search(said)]
    if "-" not in said and not keep:
        return language.prepare(said)
    mark = _free_char((said, *keep), _SYLLABLE)
    hidden: dict[str, str] = {}
    text = said.replace("-", mark)
    for word in keep:
        stand_in = _free_char((said, *keep), None, mark + "".join(hidden.values()), letter=True)
        found = _pattern(word.replace("-", mark))
        text, count = found.subn(stand_in, text)
        if count:
            hidden[word] = stand_in
    out = language.prepare(text)
    if any(out.count(c) != text.count(c) for c in hidden.values()):
        return prepare_again(said, language)  # dropped or doubled: not hidden
    for word, stand_in in hidden.items():
        out = out.replace(stand_in, word.replace("-", mark))
    return out.replace(mark, "-")


def _as_said(said: str, pronounce: Iterable[tuple[str, str]]) -> tuple[str, list]:
    """Step 3 as it always was: each override whose written form is in the text as said is
    applied there, in order. Returns that text and the overrides it left without effect."""
    missed = []
    for written, spoken in pronounce:
        if not written:
            continue
        pattern = _pattern(written)
        if pattern.search(said):
            said = pattern.sub(lambda _m, s=spoken: s, said)
        else:
            missed.append((written, spoken))
    return said, missed


def unmatched(segment: Segment, lexicon: Lexicon, language: Language) -> list[str]:
    """The ``written`` forms of the segment's ``pronounce=`` that change nothing: found
    neither in its words nor in its text as said, or that the line could not take (``speak``
    gave up on them and said the line as before). ``fullcast check`` warns about each."""
    raw = spoken_words(segment, language)
    _, missed = _as_said(_prepare(raw, lexicon, language), segment.pronounce)
    gave_up: list[str] = []
    speak(raw, lexicon, language, segment.pronounce, gave_up=gave_up)
    found = [written for written, _ in missed if not _pattern(written).search(raw)]
    return found + [written for written in gave_up if written not in found]


MAX_SAID = 200_000  # lines remembered per lexicon (all forgotten past it)


def speak(
    text: str,
    lexicon: Lexicon,
    language: Language,
    pronounce: Iterable[tuple[str, str]] = (),
    *,
    following: str = "",
    gave_up: list[str] | None = None,
    from_book: list[str] | None = None,
) -> str:
    """Text sent to the engine for ``text`` (see the module docstring for the order);
    an empty string when nothing sayable is left. ``gave_up`` receives the written forms of
    the overrides the line could not take (said as before them): ``unmatched`` reports
    them, so that no override is ever dropped in silence. ``from_book`` receives the spoken
    forms of the overrides taken on the book's words (a carrier keeps them: ``prepare_again``).
    What a lexicon made of a line is remembered with it (``Lexicon.said``)."""
    if gave_up is not None or from_book is not None:
        return _speak(text, lexicon, language, pronounce, following, gave_up, from_book)
    pronounce = tuple(map(tuple, pronounce))
    key = (language.code, language.spoken_numbers, text, following, pronounce)
    said = lexicon.said.get(key)
    if said is None:
        if len(lexicon.said) >= MAX_SAID:
            lexicon.said.clear()
        said = _speak(text, lexicon, language, pronounce, following, None, None)
        lexicon.said[key] = said
    return said


def _speak(
    text: str,
    lexicon: Lexicon,
    language: Language,
    pronounce: Iterable[tuple[str, str]],
    following: str,
    gave_up: list[str] | None,
    from_book: list[str] | None,
) -> str:
    overrides = [(w, s) for w, s in pronounce if w]
    said = _prepare(said_at_cut(text, following, language), lexicon, language)
    if said:
        said, missed = _as_said(said, overrides)
    else:
        missed = overrides
    if missed:
        # only the overrides the text as said never reached take the book's words
        reached = [o for o in overrides if o not in missed]
        given_up: list[str] = []
        said = _from_the_book(
            text, following, lexicon, language, missed, reached, said, gave_up=given_up
        )
        if gave_up is not None:
            gave_up.extend(w for w in given_up if w not in gave_up)
        if from_book is not None:
            from_book.extend(s for w, s in missed if w not in given_up and s)
    said = said.strip()
    return said if language.sayable(said) else ""


def _spans(text: str, overrides: list[tuple[str, str]]) -> list[tuple[int, int, int, str]]:
    """Where each override's written form is in the book's words: (start, end, which
    override, a stutter written in front of it), without overlaps (the first override
    wins). A stutter on the word (``S-Siobhan``) is taken with it and written again on the
    spoken form (``C-`` before ``Chivonne``), so that the language rules write it out as
    they would on the word."""
    found: list[tuple[int, int, int, str]] = []
    for number, (_written, spoken) in enumerate(overrides):
        for match in _pattern(_written).finditer(text):
            start, end, stutter = match.start(), match.end(), ""
            before = re.search(r"(?<![\w-])(\w+)-$", text[:start])
            if before and match.group(0).lower().startswith(before.group(1).lower()):
                letters = spoken[: len(before.group(1))]
                if len(letters) == len(before.group(1)) and letters.isalpha():
                    first = letters[0].upper() if before.group(1)[0].isupper() else letters[0]
                    start, stutter = before.start(1), first + letters[1:].lower() + "-"
            if all(end <= s or start >= e for s, e, _, _ in found):
                found.append((start, end, number, stutter))
    return sorted(found)


def _from_the_book(
    text: str,
    following: str,
    lexicon: Lexicon,
    language: Language,
    missed: list[tuple[str, str]],
    reached: list[tuple[str, str]],
    as_said: str,
    *,
    gave_up: list[str] | None = None,
) -> str:
    """The text as said, the overrides ``missed`` replaced in the book's words.

    The rest of the line is treated as it is without them: the lexicon reads every other
    word (never what an override wrote), its hyphens are syllables, and the language rules
    see the spoken word in its place (an abbreviation before it is expanded, a stutter on it
    written out). Only an override whose spoken form the rules would change (``Un>Un``, which
    French says "Ain" at a sentence start) is hidden from them, behind a character the line
    does not hold, put back after. The overrides ``reached`` then apply last, as always.
    The stand-in is a caseless letter the line does not hold, which the rules read as a word
    (a line holding only the override keeps its own punctuation, treated as for any word).
    Should the rules drop or double a stand-in, the line is said as before (``as_said``) and
    its overrides go to ``gave_up``: no stand-in ever reaches the engine, and no override is
    dropped in silence."""
    spans = _spans(text, missed)
    if not spans:
        return as_said

    def give_up() -> str:
        if gave_up is not None:
            gave_up.extend(w for w, _ in missed if w not in gave_up)
        return as_said

    pieces, at = [], 0
    for start, end, _, _ in spans:
        pieces.append(text[at:start])
        at = end
    pieces.append(said_at_cut(text[at:], following, language))
    respelt = _respell(pieces, lexicon, language)
    every = (text, *respelt, *(f"{w}{s}" for w, s in (*missed, *reached)))
    syllable = _free_char(every, _SYLLABLE)
    masked = [_mask(p, r, syllable) for p, r in zip(pieces, respelt, strict=True)]
    # the spoken form's hyphens are syllables; a stutter written again keeps its own
    words = [missed[number][1].replace("-", syllable) for _, _, number, _ in spans]
    hidden: dict[int, str] = {}  # override number -> its stand-in

    def joined() -> str:
        out = masked[0]
        for k, (_, _, number, stutter) in enumerate(spans):
            word = hidden.get(number, stutter + words[k])
            after = masked[k + 1]
            if not word and out[-1:].isspace() and after[:1].isspace():
                after = after.lstrip()  # an emptied word leaves one space, not two
            out += word + after
        return out

    for _ in range(len(missed) + 1):
        before = joined()
        out = language.prepare(before)
        changed = {
            number
            for k, (_, _, number, _) in enumerate(spans)
            if number not in hidden
            and words[k]
            and len(_pattern(words[k]).findall(out)) < len(_pattern(words[k]).findall(before))
        }
        if not changed:
            break
        for number in sorted(changed):
            taken = syllable + "".join(hidden.values())
            hidden[number] = _free_char(every, None, taken=taken, letter=True)
    else:
        return give_up()
    for number, stand_in in hidden.items():
        if out.count(stand_in) != sum(n == number for _, _, n, _ in spans):
            return give_up()  # dropped or doubled by the rules: said as before
    for k, (_, _, number, _) in enumerate(spans):
        if number in hidden:
            out = out.replace(hidden[number], words[k], 1)
    out = apply_pronounce(out.replace(syllable, "-"), reached)
    # the stand-ins are characters found nowhere in the line, its lexicon output or the
    # overrides: one left here can only be the tool's own
    if any(c in out for c in (syllable, *hidden.values())):
        return give_up()
    return out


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
