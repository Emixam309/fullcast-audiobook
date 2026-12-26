"""The languages the engine can speak, as data (ISO 639-1 code -> English name), and their rules."""

from __future__ import annotations

import dataclasses
import re
from typing import Any

from fullcast.languages.base import CHARS_PER_SECOND, Language, chunk_chars
from fullcast.languages.fr import French

LANGUAGES: dict[str, str] = {
    "ar": "Arabic",
    "my": "Burmese",
    "zh": "Chinese",
    "da": "Danish",
    "nl": "Dutch",
    "en": "English",
    "fi": "Finnish",
    "fr": "French",
    "de": "German",
    "el": "Greek",
    "he": "Hebrew",
    "hi": "Hindi",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "km": "Khmer",
    "ko": "Korean",
    "lo": "Lao",
    "ms": "Malay",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ru": "Russian",
    "es": "Spanish",
    "sw": "Swahili",
    "sv": "Swedish",
    "tl": "Tagalog",
    "th": "Thai",
    "tr": "Turkish",
    "vi": "Vietnamese",
}


def describe_languages() -> str:
    """Return the supported languages as 'code (Name), ...', sorted by code."""
    return ", ".join(f"{code} ({name})" for code, name in sorted(LANGUAGES.items()))


# Script family of each language, for the chunk length (see base.CHARS_PER_SECOND).
_FAMILY = {
    "ar": "abjad",
    "he": "abjad",
    "hi": "brahmic",
    "th": "brahmic",
    "lo": "brahmic",
    "km": "brahmic",
    "my": "brahmic",
    "ko": "hangul",
    "ja": "kana",
    "zh": "han",
}
_UNSPACED = {"zh", "ja", "th", "lo", "km", "my"}
_FULL_STOP = {"zh": "。", "ja": "。", "hi": "।", "my": "။", "km": "។", "th": "", "lo": ""}

# The shape of the words of a source language written in the book's alphabet, one part of a
# hyphenated word at a time (``fullcast lexicon census``). Japanese romaji: syllables of an
# optional consonant and a vowel, or a final or pre-consonant n; two at least.
_SYLLABLE = r"(?:(?:sh|ch|ts|ky|gy|ny|hy|my|ry|by|py|j|[kgsztdnhbpmyrwf])?[aiueo]|n(?![aiueoy]))"
WORD_SHAPES: dict[str, re.Pattern[str]] = {
    "ja": re.compile(rf"(?:{_SYLLABLE}){{2,}}", re.IGNORECASE),
}

# Titles of front and back matter to leave out, as regular expressions over the whole title,
# casefolded, with "'" for apostrophes. English applies to every language (books in any language
# often keep English front matter); other lists hold only words known for sure.
_SKIP_TITLES: dict[str, list[str]] = {
    "en": [
        "contents",
        "table of contents",
        "copyright",
        "copyright page",
        "acknowledge?ments?",
        "about the (?:author|authors|translator|translators|illustrator)",
        "also by .+",
        "title page",
        "half title",
        "colophon",
        "credits",
        "newsletter",
        "legal notice",
    ],
    "fr": [
        "table des matières",
        "sommaire",
        "remerciements",
        "mentions légales",
        "crédits",
        "à propos (?:de l'auteur|de l'autrice|des auteurs|du traducteur|de la traductrice)",
        "du même auteur",
        "de la même autrice",
        "page de titre",
        "achevé d'imprimer",
    ],
    "de": [
        "inhalt",
        "inhaltsverzeichnis",
        "impressum",
        "danksagung(?:en)?",
        "über (?:den autor|die autorin|die autoren)",
    ],
    "es": [
        "índice",
        "contenido",
        "créditos",
        "agradecimientos",
        "(?:sobre|acerca de) (?:el autor|la autora)",
        "acerca del autor",
    ],
    "it": ["indice", "sommario", "ringraziamenti", "nota sull'autore", "colophon"],
    "pt": [
        "sumário",
        "índice",
        "agradecimentos",
        "sobre (?:o autor|a autora)",
        "créditos",
        "ficha técnica",
    ],
    "nl": ["inhoud", "inhoudsopgave", "dankwoord", "over de (?:auteur|schrijver)", "colofon"],
    "ru": ["содержание", "оглавление", "об авторе", "благодарности"],
    "pl": ["spis treści", "podziękowania", "o (?:autorze|autorce)"],
    "sv": ["innehåll", "innehållsförteckning", "tack", "om författaren"],
    "da": ["indhold", "indholdsfortegnelse", "tak", "om forfatteren", "kolofon"],
    "no": ["innhold", "innholdsfortegnelse", "takk", "om forfatteren"],
    "fi": ["sisällys", "sisällysluettelo", "sisältö", "kiitokset", "kirjailijasta"],
    "tr": ["içindekiler", "teşekkür(?:ler)?", "yazar hakkında"],
    "el": ["περιεχόμενα", "ευχαριστίες", "για τον συγγραφέα"],
    "ar": ["المحتويات", "الفهرس", "فهرس", "شكر وتقدير", "عن المؤلف"],
    "he": ["תוכן העניינים", "תודות", "על המחבר", "על הסופר"],
    "hi": ["विषय सूची", "अनुक्रमणिका", "आभार", "लेखक के बारे में", "लेखक परिचय"],
    "id": ["daftar isi", "ucapan terima kasih", "tentang penulis"],
    "ms": ["kandungan", "isi kandungan", "penghargaan", "tentang penulis"],
    "vi": ["mục lục", "lời cảm ơn", "về tác giả"],
    "ja": ["目次", "奥付", "著者紹介", "著者略歴", "謝辞"],
    "zh": [
        "目录",
        "目錄",
        "版权",
        "版權",
        "版权页",
        "版權頁",
        "致谢",
        "致謝",
        "作者简介",
        "作者簡介",
    ],
    "ko": ["목차", "차례", "판권", "저자 소개", "감사의 말"],
    "th": ["สารบัญ"],
    "km": ["មាតិកា"],
    "my": ["မာတိကာ"],
    "sw": ["yaliyomo"],
    "tl": ["nilalaman", "talaan ng nilalaman"],
}

# Quotation marks whose direction differs from the default (« “ „ open, » ” close).
_QUOTES: dict[str, dict[str, str]] = {
    "de": {"quote_open": "„»「『〝", "quote_close": "“”«」』〞"},
    "da": {"quote_open": "„»「『〝", "quote_close": "“”«」』〞"},
    "ru": {"quote_open": "«„「『〝", "quote_close": "»“”」』〞"},
    # Swedish and Finnish use the same mark on both sides: ”text” and »text»
    # (and »text« as in German, where « closes)
    "sv": {"quote_open": "“„「『〝", "quote_close": "«」』〞", "quote_toggle": "”»"},
    "fi": {"quote_open": "“„「『〝", "quote_close": "«」』〞", "quote_toggle": "”»"},
}


# How a range between two numbers ("10~20") is read, where it is known; elsewhere the tilde is
# left as it is.
_RANGE_WORD = {
    "en": " to ",
    "fr": " à ",
    "de": " bis ",
    "es": " a ",
    "it": " a ",
    "pt": " a ",
    "nl": " tot ",
    "ja": "から",
    "zh": "到",
}


def _build(code: str) -> Language:
    titles = _SKIP_TITLES["en"] + (_SKIP_TITLES.get(code, []) if code != "en" else [])
    settings: dict[str, Any] = dict(
        code=code,
        name=LANGUAGES[code],
        max_chunk_chars=chunk_chars(CHARS_PER_SECOND[_FAMILY.get(code, "alphabet")]),
        spaced=code not in _UNSPACED,
        full_stop=_FULL_STOP.get(code, "."),
        # Korean particles glue to the closing quote, so no space is added around quotes
        pad_quotes=code not in _UNSPACED and code != "ko",
        # Thai and Lao mark the end of a sentence with a space
        space_ends_sentence=code in {"th", "lo"},
        # the Greek question mark is the semicolon
        extra_sentence_ends=";\u037e" if code == "el" else "",
        range_word=_RANGE_WORD.get(code),
        # Spanish and Portuguese set speech tags between em dashes, which must not be voiced
        incise_dashes=code in {"es", "pt"},
        skip_sections=tuple(re.compile(title) for title in titles),
        **_QUOTES.get(code, {}),
    )
    return French(**settings) if code == "fr" else Language(**settings)


_BUILT = {code: _build(code) for code in LANGUAGES}
_SPOKEN = {
    code: dataclasses.replace(language, spoken_numbers=True) for code, language in _BUILT.items()
}


def get_language(code: str, *, spoken_numbers: bool = False) -> Language:
    """The text rules of language ``code``; an unknown code raises the project loader's error.
    For a project's own text, ``project_language`` gives them with its settings."""
    try:
        return (_SPOKEN if spoken_numbers else _BUILT)[code]
    except (KeyError, TypeError):
        # imported here: the project module imports this one
        from fullcast.project import ConfigError, _short

        raise ConfigError(
            f"language {_short(code)} is not supported; expected one of: {describe_languages()}"
        ) from None


def project_language(project: Any) -> Language:
    """The text rules of ``project``'s language with its ``[text]`` settings: what every step
    that makes the text sent or a take's key, or compares words heard with a line, must use."""
    spoken = getattr(project, "spoken_numbers", False)
    return get_language(project.language, spoken_numbers=spoken)


def says_numbers(code: str) -> bool:
    """Whether language ``code`` has rules to write numbers in words."""
    return type(get_language(code)).say_numbers is not Language.say_numbers
