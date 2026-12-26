"""French numbers in words: ``say_numbers`` ("15 h 30" -> "quinze heures trente").

Asked by a project (``[text] numbers = "spoken"``), never applied otherwise. Common cases only,
in the traditional spelling; whatever is not recognised is left whole, as written: telephone
numbers, dates with slashes, fractions, ranges, negative numbers, ``15:30``, ``3.5``, ``007``,
a number glued to letters (``R2``), a hidden name (``Monsieur XX``). These rules come
from the grammar. Measured once on the engine, on ten common cases: it said the digits and signs
exactly as the words (skills/reference/checks.md), so the gain is in the checks, which count the
letters really said.
"""

from __future__ import annotations

import re

LARGEST = 999_999_999_999
_UNITS = (
    "zéro un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze "
    "seize dix-sept dix-huit dix-neuf"
).split()
_TENS = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _below_100(n: int) -> str:
    if n < 20:
        return _UNITS[n]
    if n >= 80:
        return "quatre-vingts" if n == 80 else "quatre-vingt-" + _UNITS[n - 80]
    ten = min(n // 10, 6)
    rest = n - ten * 10
    if rest == 0:
        return _TENS[ten]
    return _TENS[ten] + (" et " if rest in (1, 11) else "-") + _UNITS[rest]


def _below_1000(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    if not hundreds:
        return _below_100(rest)
    head = "cent" if hundreds == 1 else _UNITS[hundreds] + " cent"
    if rest:
        return f"{head} {_below_100(rest)}"
    return head if hundreds == 1 else head + "s"


def _invariable(words: str) -> str:
    """ "quatre-vingts" and "deux cents" lose their s before "mille" and in an ordinal."""
    return words[:-1] if words.endswith(("vingts", "cents")) else words


def cardinal(n: int, *, feminine: bool = False) -> str:
    """``n`` (0 to ``LARGEST``) in words; ``feminine``: "une", "vingt et une"."""
    if n == 0:
        return _UNITS[0]
    parts = []
    for size, name in ((10**9, "milliard"), (10**6, "million")):
        count, n = divmod(n, size)
        if count:
            parts.append(f"{_below_1000(count)} {name}{'s' if count > 1 else ''}")
    thousands, n = divmod(n, 1000)
    if thousands:
        head = "" if thousands == 1 else _invariable(_below_1000(thousands)) + " "
        parts.append(head + "mille")
    if n:
        parts.append(_below_1000(n) + ("e" if feminine and _ends_in_one(n) else ""))
    return " ".join(parts)


def _ends_in_one(n: int) -> bool:
    """Whether ``n`` is said ending on "un", which agrees with what is counted."""
    return n % 10 == 1 and n % 100 not in (11, 71, 91)


def ordinal(n: int) -> str:
    """ "premier" (1), "deuxième", "vingt et unième", "deux centième"..."""
    if n == 1:
        return "premier"
    words = _invariable(cardinal(n))
    if words.endswith(("millions", "milliards")):
        words = words[:-1]
    if words.endswith("cinq"):
        return words + "uième"
    if words.endswith("neuf"):
        return words[:-1] + "vième"
    return words.removesuffix("e") + "ième"


_NUMERAL = re.compile(r"(?=.)(C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})")
_NUMERAL_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _numeral(letters: str) -> int | None:
    """The value of well-formed letters (XIV); None for anything else, and for a lone C or
    L (a letter: "partie C", "Ce", "Le")."""
    if letters in ("C", "L") or not _NUMERAL.fullmatch(letters):
        return None
    values = [_NUMERAL_VALUES[c] for c in letters]
    pairs = zip(values, [*values[1:], 0], strict=True)
    return sum(-v if v < after else v for v, after in pairs)


# What is written after a number: (singular, plural, feminine).
_MEASURES = {
    "%": ("pour cent", "pour cent", False),
    "€": ("euro", "euros", False),
    "$": ("dollar", "dollars", False),
    "£": ("livre", "livres", True),
    "°C": ("degré Celsius", "degrés Celsius", False),
    "°": ("degré", "degrés", False),
    "km/h": ("kilomètre-heure", "kilomètres-heure", False),
    "km": ("kilomètre", "kilomètres", False),
    "cm": ("centimètre", "centimètres", False),
    "mm": ("millimètre", "millimètres", False),
    "kg": ("kilo", "kilos", False),
    "m": ("mètre", "mètres", False),
    "g": ("gramme", "grammes", False),
}
# "1", "21" before a word: its gender decides "un" or "une". Told for the words of time and
# measure and the months; before any other word the number is left in digits.
_MASCULINE = frozenset(
    "an ans jour jours mois siècle siècles million millions milliard milliards mille janvier "
    "février mars avril mai juin juillet août septembre octobre novembre décembre".split()
) | {w for one, many, feminine in _MEASURES.values() if not feminine for w in (one, many)}
_FEMININE = frozenset(
    "année années semaine semaines heure heures minute minutes seconde secondes fois".split()
)
# Words that are no noun counted by the number before them.
_LINKS = frozenset("et ou à en dans sur pour par contre".split())
# Short forms holding a vowel that are no words; one without a vowel ("s", "ml", "km") is
# told by that. The titles stand before a name, never for a unit.
_SHORT_FORMS = frozenset(
    "min sec ha mol cal kcal Go Mo Ko To er re ère ème av ap apr janv fév févr avr juil oct nov "
    "déc".split()
)
_TITLES = frozenset("M MM Mme Mmes Mlle Mlles Dr Pr Mgr St".split())
# After a title of address, the letters of a numeral are a name kept hidden: "Monsieur XX".
# ("M." and a title without its capital are never taken for the name before a numeral.)
_CIVILITIES = frozenset(
    "monsieur madame mademoiselle m mme mlle docteur dr maître me professeur pr".split()
)
_SECTIONS = r"chapitre|tome|livre|volume|acte|partie|scène"

_S = "[ \u00a0\u202f]"
_NUMBER = rf"\d+(?:{_S}\d+)*"
_GROUPED = re.compile(rf"\d{{1,3}}(?:{_S}\d{{3}})+|\d+")
_FREE = r"(?<![\w.,:/+$€£#\-‐‑−–])"  # nothing glued before the number
_ENDS = r"(?!\w|[-‐‑−–/:.'’]\w)"  # nor after it
_NUMERAL_ENDS = r"(?!\w|['’]|[-‐‑.]\w)"
_TOKEN = re.compile(
    # left as written: numbers joined to one another (dates, fractions, ranges, 15:30, 3.5)
    rf"\d[\d \u00a0\u202f]*(?:{_S}?[-‐‑−–—/×]{_S}?|[:.])\d\S*"
    rf"|(?<!\w)(?P<no>[Nn])[°º]{_S}?(?P<no_n>{_NUMBER}){_ENDS}(?!{_S}?\d|,\d)"
    rf"|{_FREE}(?P<hour>\d{{1,3}}){_S}?h(?:{_S}?(?P<minute>\d\d))?{_ENDS}(?!{_S}?\d)"
    # hours in any other shape ("15 h 30-16 h")
    rf"|\d+{_S}?h\b\S*(?:{_S}\d\S*)?"
    rf"|{_FREE}(?P<nth>{_NUMBER})(?P<ending>er|re|ère|e|ème|nde?){_ENDS}"
    rf"|{_FREE}(?P<much>{_NUMBER})(?:,(?P<much_dec>\d{{1,3}}))?{_S}?"
    rf"(?P<measure>{'|'.join(map(re.escape, _MEASURES))}){_ENDS}"
    rf"|{_FREE}(?P<n>{_NUMBER})(?:,(?P<dec>\d{{1,3}}))?{_ENDS}(?!{_S}?[\d%€$£°]|,\d)"
    # any other number, with what is glued to it
    rf"|\d+(?:{_S}\d+)*\S*|\b[^\W\d]+\d\S*|[-−+]\d\S*"
    rf"|\b(?P<section>(?i:{_SECTIONS}){_S})(?P<section_n>[IVXLC]+){_NUMERAL_ENDS}"
    rf"|\b(?P<name>[A-ZÀ-ÖØ-ÞŒ]\w*{_S})(?P<name_n>Ier|Ire|[IVX]{{2,}}){_NUMERAL_ENDS}"
    rf"|(?<![\w-])(?P<numeral_nth>[IVXLC]+)(?:e|ème){_NUMERAL_ENDS}"
)
_AFTER_SECTION = re.compile(rf"\b(?i:{_SECTIONS}|page|numéro){_S}$")
_NEXT_WORD = re.compile(rf"{_S}([^\W\d_]+)")
_VOWEL = re.compile("[aeiouyàâäéèêëîïôöùûü]", re.IGNORECASE)
# what follows a number: other numbers it is linked to ("10 à 15 min"), then a word
_UNIT = re.compile(
    rf"(?P<linked>(?:{_S}(?:à|et|ou){_S}{_NUMBER}(?:,\d+)?)*){_S}(?P<word>[^\W\d_]+)(?![\w'’])"
)
_SENTENCE_START = re.compile(r"(?:^|[.!?][\"»”)]*\s)[\s\"«“„(—―–-]*$")


def _value(digits: str) -> int | None:
    """The number written ``digits``; None for what is no plain number (``007``, digits
    grouped otherwise than by thousands: a telephone number)."""
    bare = re.sub(_S, "", digits)
    if not _GROUPED.fullmatch(digits) or (len(bare) > 1 and bare[0] == "0"):
        return None
    return int(bare) if int(bare) <= LARGEST else None


def _decimal(n: int, decimals: str) -> str:
    """ "trois virgule zéro cinq": the zeros in front are said one by one."""
    rest = decimals.lstrip("0")
    zeros = ["zéro"] * (len(decimals) - len(rest))
    return " ".join([cardinal(n), "virgule", *zeros, *([cardinal(int(rest))] if rest else [])])


def _round_million(n: int) -> bool:
    return n > 0 and n % 10**6 == 0  # "deux millions d'euros", "deux millions de pages"


def _measured(digits: str, decimals: str | None, sign: str) -> str | None:
    n = _value(digits)
    if n is None:
        return None
    one, many, feminine = _MEASURES[sign]
    unit = one if n < 2 else many
    if decimals:
        return f"{_decimal(n, decimals)} {unit}"
    if _round_million(n) and sign != "%":
        return cardinal(n) + (" d'" if unit[0] == "e" else " de ") + unit
    return f"{cardinal(n, feminine=feminine)} {unit}"


def _hours(hour: str, minute: str | None) -> str | None:
    if len(hour) > 2 and hour[0] == "0" or int(minute or 0) > 59:
        return None
    n, minutes = int(hour), int(minute or 0)
    said = cardinal(n, feminine=True) + (" heure" if n < 2 else " heures")
    return f"{said} {cardinal(minutes, feminine=True)}" if minutes else said


def _ordinal(digits: str, ending: str) -> str | None:
    n = _value(digits)
    if ending in ("er", "re", "ère"):
        return None if n != 1 else "premier" if ending == "er" else "première"
    if ending in ("nd", "nde"):
        return None if n != 2 else "second" if ending == "nd" else "seconde"
    return ordinal(n) if n is not None and n > 1 else None


def _before_unknown_unit(match: re.Match[str]) -> bool:
    """Whether a unit or a short form the rules do not know follows the number ("12 s",
    "10 min", "3 e"): both are then left as written, never half converted."""
    found = _UNIT.match(match.string, match.end())
    if not found or found["word"] in _TITLES or found["word"] in _LINKS:
        return False
    word = found["word"]
    if found["linked"] and (word == "h" or word in _MEASURES):
        return match.string[found.end() : found.end() + 1] == "/"  # "10 à 15 km" is known
    if len(word) == 1:
        return word not in "aàyÀ"
    return word in _SHORT_FORMS or not _VOWEL.search(word)


def _plain(match: re.Match[str]) -> str | None:
    """A number alone, by the word after it: None where that word would decide what is said
    and its gender is not known ("21 pages", "2 000 000 habitants")."""
    n = _value(match["n"])
    if _before_unknown_unit(match):
        return None
    if n is None or match["dec"]:
        return None if n is None else _decimal(n, match["dec"])
    following = _NEXT_WORD.match(match.string, match.end())
    word = following.group(1) if following else ""
    if word == "mille":
        return _invariable(cardinal(n))
    if not word or word in _LINKS or _AFTER_SECTION.search(match.string[: match.start()]):
        return cardinal(n)
    if _round_million(n):
        return cardinal(n) if word in ("de", "d") else None
    year = 1100 <= n < 2100 and len(match["n"]) == 4
    if not _ends_in_one(n) or word in _MASCULINE or word in _FEMININE:
        return cardinal(n, feminine=word in _FEMININE)
    return cardinal(n) if year else None


def _said(match: re.Match[str]) -> str | None:
    """What is said for one match of ``_TOKEN``; None: left as written."""
    if match["no"]:
        n = _value(match["no_n"])
        return None if n is None else f"{match['no']}uméro {cardinal(n)}"
    if match["hour"]:
        if match["minute"] and _before_unknown_unit(match):
            return None  # "1 h 30 min"
        return _hours(match["hour"], match["minute"])
    if match["nth"]:
        return _ordinal(match["nth"], match["ending"])
    if match["much"]:
        return _measured(match["much"], match["much_dec"], match["measure"])
    if match["n"]:
        return _plain(match)
    if match["section"]:
        n = _numeral(match["section_n"])
        return None if n is None else match["section"] + cardinal(n)
    if match["name"]:
        if match["name"][:-1].casefold() in _CIVILITIES:
            return None
        if match["name_n"] in ("Ier", "Ire"):
            return match["name"] + ("premier" if match["name_n"] == "Ier" else "première")
        n = _numeral(match["name_n"])
        return None if n is None else match["name"] + cardinal(n)
    if match["numeral_nth"]:
        n = _numeral(match["numeral_nth"])
        return None if n is None or n == 1 else ordinal(n)
    return None


def say_numbers(text: str) -> str:
    """``text`` with its numbers, hours, measures and numerals (XIV) in words (module
    docstring). A number opening a sentence takes its capital, as if it had been written in
    words: "1 an" is then said as "Un an" is."""

    def replace(match: re.Match[str]) -> str:
        said = _said(match)
        if said is None:
            return match.group()
        written_in_words = match["no"] or match["section"] or match["name"]
        if not written_in_words and _SENTENCE_START.search(text[: match.start()]):
            return said[0].upper() + said[1:]
        return said

    return _TOKEN.sub(replace, text)
