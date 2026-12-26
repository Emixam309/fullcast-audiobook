"""French numbers in words, asked by ``[text] numbers = "spoken"``; one test per rule."""

import dataclasses

import pytest

from fullcast.languages import LANGUAGES, get_language
from fullcast.languages.fr_numbers import cardinal, say_numbers


def check(cases):
    for written, said in cases.items():
        text = f"Il lut {written}, puis sortit."
        assert say_numbers(text) == f"Il lut {said}, puis sortit."
        assert say_numbers(say_numbers(text)) == say_numbers(text)


def test_cardinals_in_the_traditional_spelling():
    said = {
        0: "zéro",
        16: "seize",
        21: "vingt et un",
        70: "soixante-dix",
        71: "soixante et onze",
        80: "quatre-vingts",
        81: "quatre-vingt-un",
        91: "quatre-vingt-onze",
        99: "quatre-vingt-dix-neuf",
        200: "deux cents",
        201: "deux cent un",
        1000: "mille",
        1984: "mille neuf cent quatre-vingt-quatre",
        80_000: "quatre-vingt mille",
        200_000: "deux cent mille",
        2_000_000: "deux millions",
        80_000_000: "quatre-vingts millions",
        200_000_000: "deux cents millions",
        999_000_000_001: "neuf cent quatre-vingt-dix-neuf milliards un",
    }
    assert {n: cardinal(n) for n in said} == said


def test_thousands_grouped_by_a_space_are_one_number():
    check(
        {
            "12 500 pages": "douze mille cinq cents pages",
            "12\u00a0500 pages": "douze mille cinq cents pages",
            "1\u202f000\u202f003 pages": "un million trois pages",
            "200 mille": "deux cent mille",
        }
    )


def test_years_are_cardinals():
    check(
        {
            "en 1984": "en mille neuf cent quatre-vingt-quatre",
            "en 1981 encore": "en mille neuf cent quatre-vingt-un encore",
            "l'an 2024": "l'an deux mille vingt-quatre",
        }
    )


def test_decimals_with_a_comma():
    check(
        {
            "3,5": "trois virgule cinq",
            "0,25": "zéro virgule vingt-cinq",
            "3,05": "trois virgule zéro cinq",
        }
    )


def test_ordinals():
    check(
        {
            "le 1er mai": "le premier mai",
            "la 1re": "la première",
            "la 1ère": "la première",
            "la 2e": "la deuxième",
            "la 2ème": "la deuxième",
            "le 2nd": "le second",
            "la 2nde": "la seconde",
            "la 4e": "la quatrième",
            "la 5e": "la cinquième",
            "la 9e": "la neuvième",
            "la 21e": "la vingt et unième",
            "la 80e": "la quatre-vingtième",
            "la 200e": "la deux centième",
        }
    )


def test_signs_and_units_agree_with_the_number():
    check(
        {
            "100 %": "cent pour cent",
            "1 €": "un euro",
            "21 €": "vingt et un euros",
            "5$": "cinq dollars",
            "1 £": "une livre",
            "21 £": "vingt et une livres",
            "0 °C": "zéro degré Celsius",
            "90°": "quatre-vingt-dix degrés",
            "n° 5": "numéro cinq",
            "1 km": "un kilomètre",
            "1,5 km": "un virgule cinq kilomètre",
            "3 m": "trois mètres",
            "20 cm": "vingt centimètres",
            "2 mm": "deux millimètres",
            "80 kg": "quatre-vingts kilos",
            "1 g": "un gramme",
            "50 km/h": "cinquante kilomètres-heure",
            "2 000 000 €": "deux millions d'euros",
            "1 000 000 km": "un million de kilomètres",
        }
    )


def test_hours():
    check(
        {
            "15 h 30": "quinze heures trente",
            "15h30": "quinze heures trente",
            "15 h": "quinze heures",
            "15h00": "quinze heures",
            "08h05": "huit heures cinq",
            "1 h": "une heure",
            "21h": "vingt et une heures",
        }
    )


def test_numerals_after_a_part_of_a_book():
    check(
        {
            "le chapitre XIV": "le chapitre quatorze",
            "le Tome I": "le Tome un",
            "la partie X": "la partie dix",
            "ACTE II, SCÈNE V": "ACTE deux, SCÈNE cinq",
        }
    )


def test_numeral_ordinals():
    check(
        {
            "au XIXe siècle": "au dix-neuvième siècle",
            "au XXème siècle": "au vingtième siècle",
            "au Ve siècle": "au cinquième siècle",
        }
    )


def test_numerals_after_a_name():
    check(
        {
            "Louis XIV": "Louis quatorze",
            "Napoléon Ier": "Napoléon premier",
            "Élisabeth II": "Élisabeth deux",
        }
    )


@pytest.mark.parametrize(
    "title",
    ["Monsieur", "Madame", "Mademoiselle", "M.", "Mme", "Mlle", "Docteur", "Dr", "Maître", "Me",
     "Professeur", "Pr", "MONSIEUR", "le docteur", "monsieur"],
)  # fmt: skip
def test_a_hidden_name_after_a_title_is_no_number(title):
    for name in ("XX", "XXX", "XV"):
        check(
            {
                f"{title} {name}": f"{title} {name}",
                f"{title}\u00a0{name} rit.": f"{title}\u00a0{name} rit.",
            }
        )
    check({f"{title} Louis XIV": f"{title} Louis quatorze"})


@pytest.mark.parametrize(
    "written",
    [
        "06 12 34 56 78",
        "12/05/2024",
        "1/2",
        "1914-1918",
        "1914–1918",
        "10 - 20",
        "10-20",
        "10%-20%",
        "-5",
        "15:30",
        "15h-16h",
        "15 h 30-16 h",
        "24h/24",
        "3.5",
        "007",
        "R2",
        "A4",
        "15ans",
        "1914 300",
        "1,2,3",
        "1 000 000 000 000",
        "$5",
        "Monsieur X",
        "Ce",
        "Le",
        "la partie C",
        "la partie L'autre",
        "le chapitre IIII",
        "la partie MIX",
        "Louis XIV'",
        "XVe-XVIe",
    ],
)
def test_what_is_not_recognised_is_left_whole(written):
    check({written: written})


def test_one_before_a_word_of_unknown_gender_is_left_in_digits():
    check(
        {
            "21 pages": "21 pages",
            "1 homme": "1 homme",
            "2 000 000 habitants": "2 000 000 habitants",
            "1 fois": "une fois",
            "31 ans": "trente et un ans",
            "le 21 juin": "le vingt et un juin",
            "la page 21 du livre": "la page vingt et un du livre",
            "22 pages": "vingt-deux pages",
        }
    )


@pytest.mark.parametrize(
    "written",
    ["12 s", "10 min", "3 e", "5 ml", "3,5 ha", "50 km/s", "3 m²", "4 L", "1 h 30 min",
     "de 10 à 15 min", "10 min 30 s", "12 janv. au soir"],
)  # fmt: skip
def test_a_number_before_an_unknown_unit_is_left_whole_with_it(written):
    check({written: written})


def test_short_ordinary_words_after_a_number_are_no_unit():
    check(
        {
            "3 et 4": "trois et quatre",
            "12 à 15": "douze à quinze",
            "5 ou 6": "cinq ou six",
            "de 10 à 15 km": "de dix à quinze kilomètres",
            "de 10 à 12 h": "de dix à douze heures",
            "3 as": "trois as",
            "les 3 qu'il": "les trois qu'il",
            "en 1984 M. Dupré": "en mille neuf cent quatre-vingt-quatre M. Dupré",
        }
    )


def test_a_number_opening_a_sentence_takes_its_capital():
    assert say_numbers("3 partirent. 1 an passa.") == "Trois partirent. Un an passa."
    assert say_numbers("chapitre IV") == "chapitre quatre"


def test_only_french_has_rules_and_only_when_asked():
    text = "Louis XIV, 15 h 30."
    for code in LANGUAGES:
        plain, asked = get_language(code), get_language(code, spoken_numbers=True)
        assert dataclasses.replace(asked, spoken_numbers=False) == plain
        assert plain.as_said(text) == text
        assert (asked.as_said(text) != text) == (code == "fr")
