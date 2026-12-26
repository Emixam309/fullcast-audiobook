"""Text rules shared by every language: tokens, sentences, text for the TTS, syllables.

Everything here must work for any of the 30 languages with no prior work. Rules learned by ear
for one language only live in that language's module (``fr.py``).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass, field

# Target speech duration of one take. French: 220 characters was the longest chunk before the
# voice drifted towards a blur at the end of a take (tuned by ear); the French speaking rate of
# the engine, measured on the active speech of thousands of prepared French takes, is about 22.5
# characters per second (spaces and punctuation included), rounded down to 22. 22 x 10 s = 220.
TAKE_SECONDS = 10.0
CHARS_PER_SECOND = {
    "alphabet": 22.0,  # measured for French; reused, unmeasured, for other alphabetic scripts
    "abjad": 16.0,  # estimate: short vowels are not written, so fewer characters per second
    "brahmic": 16.0,  # estimate: Devanagari, Thai, Lao, Khmer, Burmese, marks counted
    "hangul": 9.0,  # estimate: about 7 syllable blocks per second, plus spaces
    "kana": 8.0,  # estimate: Japanese, mixed kanji and kana
    "han": 5.5,  # estimate: Chinese, one syllable per character
}


def _open_incise(match: re.Match[str]) -> str:
    before = match.group(1)
    if not before or before in ",.;:!?…¡¿":
        return before + " "
    return before + ", "


def chunk_chars(chars_per_second: float) -> int:
    """Longest chunk for a script family, from the target duration of one take."""
    return math.floor(TAKE_SECONDS * chars_per_second)


# --- Characters -----------------------------------------------------------------------------------

# Optional marks that Whisper never writes: Arabic harakat and Quranic marks, Hebrew niqqud and
# cantillation, plus the Arabic tatweel (a stretching stroke). They are dropped from tokens.
_OPTIONAL_MARKS = re.compile(
    "[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e4\u06e7\u06e8\u06ea-\u06ed\u0640"
    "\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]"
)
# Invisible characters that join rather than separate: soft hyphen, zero-width (non-)joiner,
# word joiner, byte order mark.
_PLAIN_WORD = re.compile("[0-9A-Za-z]")  # always a token of ``Language.tokens``
_INVISIBLE_JOINERS = re.compile("[\u00ad\u200c\u200d\u2060\ufeff]")

# Scripts written without spaces between words, and Korean: one token per character or syllable
# block (with its marks).
_PER_CHARACTER = re.compile(
    "[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\U00020000-\U0003134f"  # Han and kana
    "\u0e00-\u0eff"  # Thai, Lao
    "\u1780-\u17ff\u19e0-\u19ff"  # Khmer
    "\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f"  # Myanmar
    "\uac00-\ud7a3]"  # Hangul blocks: Whisper's Korean spacing differs from the book's
)

# Sentence ends of the target scripts. Those in _NO_SPACE_ENDS end a sentence even when the next
# sentence follows with no space (CJK full-width marks, Burmese and Khmer full stops).
_SENTENCE_ENDS = ".!?…‼⁇⁈⁉。！？｡।॥؟۔။។៕"
_NO_SPACE_ENDS = "。！？｡။។៕"
# Closing quotes and brackets kept with the sentence they close, when glued to its end.
# Marks that go on a sentence and never start one: a sentence end followed by one of them
# (after spaces) is not the end ("Stop! , he said", left by pieces joined in one take).
_NEVER_STARTS = ",;:)]}、，；：）］،؛"
_GLUED_CLOSERS = "\"'’”“»«」』）)］]】〉》〕›"

# Decorations of a line that are not read (stars, notes, hearts, tildes).
_DECORATIONS = re.compile(r"\s*[✩☆★✧✦♪♫♬♩♡♥❤\ufe0f]+")
# A tilde is a decoration only when no word follows it ("Hello~"); between two numbers it is a
# range ("10~20"), elsewhere between two words it is left alone.
_TILDES = re.compile(r"\s*[~〜～]+(?!\w)")
_RANGE = re.compile(r"(\d)\s*[~〜～]\s*(?=\d)")
# A dialogue dash at the start: an em dash, horizontal bar or double hyphen even when glued to the
# text; a hyphen or en dash only before a space, so that "-5" stays a number.
_LEADING_DASH = re.compile(r"^\s*(?:[—―]+|-{2,})\s*|^\s*[–-]\s+")
# Spanish and Portuguese speech tags between em dashes ("Hola —dijo ella—. Vamos.")
_INCISE_OPEN = re.compile(r"(\S?)\s+—(?=[\w¿¡])")
_INCISE_CLOSE = re.compile(r"(?<=\w)—(?:(?=\s*[.,;:!?…]|\s*$)|\s+(?=[\w¿¡]))")
_SPACE_BEFORE_PUNCTUATION = re.compile(r"\s+([,.;:!?…،؟؛।॥၊။។៕])")
# Marks of a pause, never of an end, that a line may end on: commas, semicolons and colons of
# every script. Ending a line, the stop replaces them: "said she;" was sent "said she;.".
_PAUSE_MARKS = ",;:،؛，、；："
_LEADING_PUNCTUATION = re.compile(r"^[\s,;:.،，、。：；]+")
_SPACES = re.compile(r"\s+")

_LATIN_VOWELS = set("aeiouy")
_CYRILLIC_VOWELS = set("аеёиоуыэюяіїєў")
_GREEK_VOWELS = set("αεηιουω")
_SMALL_KANA = set("ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ")
_VIRAMAS = set(
    "\u094d\u09cd\u0a4d\u0acd\u0b4d\u0bcd\u0c4d\u0ccd\u0d4d\u0e3a\u0eba\u17d2\u1039\u103a"
)


@dataclass(frozen=True)
class SpeechTag:
    """A dialogue tag read after a quote (``said Ilse``, ``she asked``), as the checks see it.

    ``words``: the tag as matched; ``first_person``: the speaker is the one telling the story
    (``said I``); ``gender``: ``m`` or ``f`` when a pronoun gives it; ``subject``: the words
    after the verb that may name the speaker (``Ilse``, ``the Grey Queen``), else None.
    """

    words: str
    first_person: bool = False
    gender: str | None = None
    subject: str | None = None


class SpeechTagRules:
    """How a language writes dialogue tags and gendered agreement, for the attribution checks
    of ``fullcast check``. A language without such rules (``Language.speech_tags`` is None)
    skips those checks and says so."""

    def parse(self, narration: str) -> SpeechTag | None:
        """The tag that opens ``narration`` (the narration right after a quote), if any."""
        raise NotImplementedError

    def agreements(self, line: str) -> list[tuple[str, str]]:
        """Words of a spoken line that agree with the speaker's gender: (word, m or f)."""
        return []

    def strip_article(self, name: str) -> str:
        """A name without its leading article (``the Grey Queen`` -> ``Grey Queen``)."""
        return name

    def is_relative(self, name: str) -> bool:
        """Whether a name means someone different for each speaker (``Mum``, ``my brother``):
        such aliases never identify a character in a tag."""
        return False


class ElisionRules:
    """Elision of the language, to judge a lexicon replacement in its context."""

    def fault(self, before: str, original: str, replacement: str) -> str | None:
        """The wrong elision that ``replacement`` of ``original`` makes with the few
        characters ``before`` it, as it would be read (``l'faculty``), or None."""
        raise NotImplementedError


@dataclass(frozen=True)
class AuditWords:
    """What the volume audit (``quality.audit``) must know of a language's words.

    - ``number_words``: numbers written in words, and ``number_joiners`` the words between
      them ("vingt et un"); heard as digits, they are the same number. The other words of a
      span are still judged, word against word.
    - ``homophones``: groups of words (as tokens joined by spaces) said alike; one heard for
      another of its group is Whisper's spelling.
    - ``interjections``: sounds heard before the first word of a line that are no extra
      words (Whisper writes the breath or the hesitation in front of a line).
    """

    number_words: frozenset[str]
    homophones: tuple[frozenset[str], ...] = ()
    number_joiners: frozenset[str] = frozenset()
    interjections: frozenset[str] = frozenset()

    def without_numbers(self, tokens: list[str]) -> list[str] | None:
        """``tokens`` without their number words; None when there is no number word."""
        rest = [t for t in tokens if t not in self.number_words and t not in self.number_joiners]
        return (
            None
            if len(rest) == len(tokens) or all(t in self.number_joiners for t in tokens)
            else rest
        )

    def same_sound(self, said: str, heard: str) -> bool:
        return any(said in group and heard in group for group in self.homophones)


@dataclass(frozen=True)
class Language:
    """Text rules of one language. Get one with ``fullcast.languages.get_language(code)``.

    ``max_chunk_chars``: longest text sent to the TTS in one take. ``spaced``: whether words are
    separated by spaces. ``skip_sections``: patterns for titles of front and back matter, matched
    against the whole normalised title (see ``is_skipped_section``).
    """

    code: str
    name: str
    max_chunk_chars: int
    spaced: bool = True
    full_stop: str = "."
    quote_open: str = "«“„「『〝"
    quote_close: str = "»”」』〞"
    quote_toggle: str = ""
    range_word: str | None = None
    incise_dashes: bool = False
    pad_quotes: bool = True
    space_ends_sentence: bool = False
    extra_sentence_ends: str = ""
    skip_sections: tuple[re.Pattern[str], ...] = field(default=())
    # whether the project asks for its numbers in words (``[text] numbers = "spoken"``): set by
    # ``registry.project_language``; False: nothing of ``say_numbers`` is ever used
    spoken_numbers: bool = False

    def quote_tags(self, inner: str) -> list[tuple[int, int]] | None:
        """Dialogue tags set inside a quote (``inner``), as (start, end) slices, for the
        draft; None when the language has no rule of its own (the draft then uses the
        generic dash rules)."""
        return None

    @property
    def speech_tags(self) -> SpeechTagRules | None:
        """Dialogue tag rules for the attribution checks; None: the checks are skipped."""
        return None

    @property
    def elision_rules(self) -> ElisionRules | None:
        """Elision rules for the lexicon checks; None: that check is skipped."""
        return None

    @property
    def audit_words(self) -> AuditWords | None:
        """Number words and homophones for the volume audit; None: digits heard for words
        are warnings that do not weigh, and no homophones are admitted."""
        return None

    @property
    def stop_words(self) -> frozenset[str]:
        """Short common words left out when two texts are compared by their words (the scenes
        of a video source linked to the book); empty: every word counts."""
        return frozenset()

    @property
    def whisper_code(self) -> str:
        """Language code given to Whisper (the same ISO 639-1 code for all 30 languages)."""
        return self.code

    def is_word(self, word: str, words: Collection[str]) -> bool:
        """Whether ``word`` (lower case) is a word of the language, ``words`` being a list of
        them; by default only the listed ones. A language may add their derived forms."""
        return word in words

    # --- tokens ---------------------------------------------------------------------------------

    def tokens(self, text: str) -> list[str]:
        """Words for comparing a transcript with the expected text.

        Casefolded and Unicode-normalised; apostrophes, hyphens and all punctuation separate words
        (``l'homme`` -> ``l``, ``homme``); combining marks stay with their letter; Arabic and
        Hebrew optional marks are dropped; digits of any script become ASCII digits. Scripts
        written without spaces (Chinese, Japanese, Thai, Lao, Khmer, Burmese) give one token per
        character, and Korean one per syllable block (Whisper spaces Korean its own way); Latin
        words and numbers inside them stay whole.
        """
        text = unicodedata.normalize("NFKC", text).casefold()
        # Turkish: capital İ casefolds to i + combining dot, and dotless ı has no capital of its
        # own; both compare as i
        text = text.replace("i\u0307", "i").replace("ı", "i")
        text = _INVISIBLE_JOINERS.sub("", _OPTIONAL_MARKS.sub("", text))
        text = unicodedata.normalize("NFC", text)
        tokens: list[str] = []
        word: list[str] = []
        attach = False  # whether the last token is a single character that marks may follow

        def flush() -> None:
            if word:
                tokens.append("".join(word))
                word.clear()

        for char in text:
            category = unicodedata.category(char)
            if category[0] == "M":
                # a mark belongs to the letter before it, even in a one-character token
                if word:
                    word.append(char)
                elif tokens and attach:
                    tokens[-1] += char
                continue
            attach = False
            if category == "Nd":
                word.append(str(unicodedata.decimal(char)))
            elif _PER_CHARACTER.match(char) and category[0] in "LN":
                flush()
                tokens.append(char)
                attach = True
            elif category[0] in "LN":
                word.append(char)
            else:
                flush()
        flush()
        return tokens

    def sayable(self, text: str) -> bool:
        """Whether ``tokens`` finds a word in ``text``."""
        return _PLAIN_WORD.search(text) is not None or bool(self.tokens(text))

    # --- sentences ------------------------------------------------------------------------------

    def sentences(self, text: str) -> list[str]:
        """Split ``text`` into sentences, each stripped; no character is lost or reordered.

        A sentence ends on an end mark of its script, with the closing quotes glued to it (and a
        French ``»`` after a space). It does not end before a lowercase letter (``… ? asked he``,
        ``Wait… wait``), which never happens in scripts without case. ASCII marks need a space
        after them (``3.5`` stays whole); CJK, Burmese and Khmer full stops do not. Nor does
        it end before a comma, semicolon, colon or closing bracket (``Stop! , he said``).
        """
        ends = re.escape(_SENTENCE_ENDS + self.extra_sentence_ends)
        closers = re.escape(_GLUED_CLOSERS)
        pattern = re.compile(rf"[{ends}]+(?:[{closers}]|[ \u00a0\u202f]+»)*")
        if self.space_ends_sentence:
            pattern = re.compile(rf"{pattern.pattern}|(?=\s)")
        pieces: list[str] = []
        start = 0
        for match in pattern.finditer(text):
            end = match.end()
            rest = text[end:]
            if not rest.strip():
                break
            following = rest.lstrip()[0]
            if following in _NEVER_STARTS:
                continue
            if rest[0].isspace():
                if following.islower():
                    continue
            elif not any(char in _NO_SPACE_ENDS for char in match.group()):
                continue
            piece = text[start:end].strip()
            if piece:
                pieces.append(piece)
            start = end
        piece = text[start:].strip()
        if piece:
            pieces.append(piece)
        return pieces

    # --- text for the TTS -----------------------------------------------------------------------

    def spoken_form(self, text: str) -> str:
        """``text`` with what is written one way and said another way written as it is said:
        courtesy and title abbreviations in French ("M. Dupré" -> "Monsieur Dupré"). Applied
        first by ``prepare`` (the engine reads what is written) and to both sides of the text
        check (Whisper writes "M." for a "Monsieur" said right). Nothing for most languages."""
        return text

    def say_numbers(self, text: str) -> str:
        """``text`` with its numbers, hours, measures and numerals (``XIV``) written in words. A
        language with no such rules (all but French) leaves the text as it is. Called on the
        text sent only when the project asks for it (``engine.speech``, right after the
        lexicon, so before ``prepare``), and by ``as_said``."""
        return text

    def as_said(self, text: str) -> str:
        """``text`` as it is said, to compare what was heard with a line: ``spoken_form``,
        then the numbers in words when the project asks for them."""
        said = self.spoken_form(text)
        return self.say_numbers(said) if self.spoken_numbers else said

    def prepare(self, text: str) -> str:
        """Text to send to the TTS for one line.

        Words said otherwise than written are spelled out first (``spoken_form``). Quotes become
        straight quotes attached to the quoted text (the model marks a short pause before a
        quotation); a leading dialogue dash, decorations and dangling punctuation at the
        start are removed; spaces before punctuation are removed; a trailing comma, semicolon
        or colon (a line cut before its speech tag, a tag going on in the book) becomes a full
        stop, never followed by one, and a full stop of the script is added when
        the line has no final punctuation (otherwise the end is rushed or cut).

        Returns an empty string when nothing sayable is left (for example a line made only of an
        onomatopoeia that the language removes): the caller then skips the line.
        """
        t = self.spoken_form(unicodedata.normalize("NFC", text))
        t = self._before_quotes(t)
        t = self._convert_quotes(t)
        t = _LEADING_DASH.sub("", t)
        if self.incise_dashes:
            t = _INCISE_OPEN.sub(_open_incise, t)
            t = _INCISE_CLOSE.sub(lambda m: "" if m.group() == "—" else ", ", t)
        t = _DECORATIONS.sub("", t)
        if self.range_word is not None:
            t = _RANGE.sub(lambda m: m.group(1) + self.range_word, t)
        t = _TILDES.sub("", t)
        t = _SPACE_BEFORE_PUNCTUATION.sub(r"\1", t)
        t = self._after_spacing(t)
        t = self._without_final_pause(t.strip())
        t = _LEADING_PUNCTUATION.sub("", t)
        t = self._after_leading(t)
        if t and self._needs_final_stop(t):
            t += self.full_stop
        t = _SPACES.sub(" ", t).strip()
        return t if self.sayable(t) else ""

    def _without_final_pause(self, text: str) -> str:
        """``text`` ending on a full stop instead of the pause marks it ended on (a comma,
        semicolon or colon of any script, several in a row too), spaces between them
        included; a mark that ends a sentence in the language (a Greek question) is kept."""
        marks = "".join(m for m in _PAUSE_MARKS if m not in self.extra_sentence_ends)
        body = text.rstrip(marks + " \u00a0\u202f")
        if body == text.rstrip() or not body:
            return text
        return body + self.full_stop

    def _needs_final_stop(self, text: str) -> bool:
        """Whether the line lacks a final stop; closing quotes and brackets after it are skipped."""
        ends = _SENTENCE_ENDS + self.extra_sentence_ends
        return text[-1] != '"' and text.rstrip(_GLUED_CLOSERS + "]")[-1:] not in tuple(ends)

    def _before_quotes(self, text: str) -> str:
        """Language rules that must see the original quotes (onomatopoeia, stutters)."""
        return text

    def _after_spacing(self, text: str) -> str:
        """Language rules on punctuation, once spaces before it are removed."""
        return text

    def _after_leading(self, text: str) -> str:
        """Language rules on the start of the line, once dangling punctuation is removed."""
        return text

    def _convert_quotes(self, text: str) -> str:
        # Mark each quote as opening (\x01) or closing (\x02); a mark used on both sides toggles.
        out = []
        is_open = False
        for char in text:
            if char in self.quote_toggle:
                is_open = not is_open
                out.append("\x01" if is_open else "\x02")
            elif char in self.quote_open:
                is_open = True
                out.append("\x01")
            elif char in self.quote_close:
                is_open = False
                out.append("\x02")
            else:
                out.append(char)
        opening, closing = (' "', '" ') if self.pad_quotes else ('"', '"')
        text = re.sub(r"\x01\s*", opening, "".join(out))
        return re.sub(r"\s*\x02", closing, text)

    # --- syllables ------------------------------------------------------------------------------

    def syllables(self, text: str) -> int:
        """Rough number of spoken syllables, for a minimum or maximum speech duration only.

        Estimate by script: vowel groups per word in alphabets (Latin, Cyrillic, Greek), one per
        Han character, Hangul block or kana (small kana excepted), one per consonant not silenced
        by a virama in Brahmic scripts, one per two letters in Arabic and Hebrew (short vowels are
        not written). At least 1 per word and at least 1 overall.
        """
        counts = [_token_syllables(token) for token in self.tokens(text)]
        if self.spaced:
            counts = [max(count, 1) for count in counts]
        return max(sum(counts), 1)

    # --- sections -------------------------------------------------------------------------------

    def is_skipped_section(self, title: str) -> bool:
        """Whether a section with this title is front or back matter to leave out.

        Only a whole title matches: "Contents" is skipped, "The Contents of the Box" is kept.
        """
        normal = unicodedata.normalize("NFKC", title).casefold().replace("’", "'")
        normal = normal.replace("i\u0307", "i")  # casefolded Turkish dotted capital I
        normal = _SPACES.sub(" ", normal).strip(" \t\n.:;-–—*#|")
        return any(pattern.fullmatch(normal) for pattern in self.skip_sections)


def _token_syllables(token: str) -> int:
    count = 0.0
    previous_vowel = False
    for index, char in enumerate(token):
        code = ord(char)
        following = token[index + 1] if index + 1 < len(token) else ""
        if 0xAC00 <= code <= 0xD7A3 or 0x3400 <= code <= 0x9FFF or code >= 0x20000:
            count += 1  # Hangul block, Han character
        elif 0x3040 <= code <= 0x30FF:
            count += char not in _SMALL_KANA and char != "ー"  # one mora per kana
        elif 0x0E01 <= code <= 0x0E2E or 0x0E81 <= code <= 0x0EAE:
            count += 0.5  # Thai, Lao: about two consonant letters per syllable
        elif 0x0900 <= code <= 0x0DFF or 0x1000 <= code <= 0x109F or 0x1780 <= code <= 0x17FF:
            # Indic, Burmese, Khmer: one per letter not silenced by a virama, asat or coeng
            count += unicodedata.category(char) == "Lo" and following not in _VIRAMAS
        elif 0x0590 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0xFB1D <= code <= 0xFDFF:
            count += 0.5  # Arabic, Hebrew: short vowels are not written
        else:
            base = unicodedata.normalize("NFD", char)[0]
            vowel = base in _LATIN_VOWELS or base in _CYRILLIC_VOWELS or base in _GREEK_VOWELS
            count += vowel and not previous_vowel
            previous_vowel = vowel
            continue
        previous_vowel = False
    return math.ceil(count)
