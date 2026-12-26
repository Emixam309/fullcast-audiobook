"""``[text] numbers = "spoken"``: the text sent, the keys it changes and those it does not."""

import json

import pytest

from fullcast.engine.speech import prepare_again, speak
from fullcast.languages import get_language
from fullcast.project import Project, write_new_project
from fullcast.text.lexicon import Lexicon
from plan_builder import VOICES, english_work, narr, plan_of, quote, tag

ASKED = get_language("fr", spoken_numbers=True)
WRITTEN = get_language("fr")

LINES = (
    narr("0001", 0, "Le verger était blanc."),
    quote("0002", 1, "« Il est 15 h 30, »"),
    tag("0003", 1, "dit Ilse."),
    narr("0004", 2, "Un homme passa ; Ce fut tout."),
    narr("0005", 3, "Louis XIV régna 72 ans.", voice="Brann"),
    quote("0006", 4, "« Appelle le 06 12 34 56 78. »"),
)


def _work(tmp_path, *, asked):
    voices = json.loads(json.dumps(VOICES))
    voices["Brann"]["approved"] = True
    project = english_work(tmp_path, voices=voices)
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace('language = "en"', 'language = "fr"', 1)
    assert '# numbers = "spoken"' in text
    if asked:
        text = text.replace('# numbers = "spoken"', 'numbers = "spoken"')
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def test_without_the_setting_the_keys_are_those_of_before(tmp_path):
    plan = plan_of(_work(tmp_path, asked=False), *LINES)
    assert [(t.text, t.key) for t in plan.takes] == KEYS_BEFORE


def test_with_it_only_the_lines_that_hold_a_number_change(tmp_path):
    plan = plan_of(_work(tmp_path, asked=True), *LINES)
    before = dict(KEYS_BEFORE)
    assert [t.text for t in plan.takes if before.get(t.text) != t.key] == [
        "Il est quinze heures trente.",
        '"est quinze heures trente.", dit Ilse.',
        "Louis quatorze régna soixante-douze ans.",
    ]
    assert len(plan.takes) == len(KEYS_BEFORE)
    assert [t.original for t in plan.takes][3:5] == [LINES[3].text, LINES[4].text]


def test_a_number_the_lexicon_writes_is_sent_as_the_owner_wrote_it():
    lexicon = Lexicon.parse(
        "\\b1984\\b\t19 84\n\\bR2\\b\tR 2\n(\\d+) lieues\t\\1 lieux\n\\bLouis XV\\b\tLouis XV\n"
    )
    said = speak("En 1984, R2 fit 12 lieues pour Louis XV et 3 amis.", lexicon, ASKED)
    assert said == "En 19 84, R 2 fit douze lieux pour Louis XV et trois amis."
    assert prepare_again(said, ASKED) == said  # said again in front of a tag


def test_a_respelling_of_a_line_wins_over_the_words_of_a_number():
    pronounce = (("1984", "l'an 84"),)
    said = speak("Un soir de 1984, à 22 h.", Lexicon(), ASKED, pronounce)
    assert said == "Ain soir de l'an 84, à vingt-deux heures."


def test_a_number_opening_a_line_is_said_as_the_same_word_written():
    assert speak("1 an passa.", Lexicon(), ASKED) == speak("Un an passa.", Lexicon(), WRITTEN)


def test_one_lexicon_remembers_both_ways_apart():
    lexicon = Lexicon()
    assert speak("Il a 12 ans.", lexicon, WRITTEN) == "Il a 12 ans."
    assert speak("Il a 12 ans.", lexicon, ASKED) == "Il a douze ans."


@pytest.mark.parametrize("language", ["fr", "en"])
def test_a_new_work_asks_for_it_where_the_language_has_rules(tmp_path, language):
    root = write_new_project(tmp_path / "work", title="Orchard", language=language)
    lines = (root / "project.toml").read_text(encoding="utf-8").splitlines()
    assert ('numbers = "spoken"' in lines) == (language == "fr")
    assert Project.load(root).spoken_numbers is (language == "fr")


# computed with the code before the setting existed
KEYS_BEFORE = [
    ("Le verger était blanc.", "e73334e97b7a2b7239a054bea8846046"),
    ("Il est 15 h 30.", "d00ac7acdaa276fd802acf05f198a56f"),
    ('"est 15 h 30.", dit Ilse.', "f86c4c29e0c35e9e4bb9798b1b85d97c"),
    ("Ain homme passa. Ce fut tout.", "f5d1a5ec4568b9f2483e477ddf70d267"),
    ("Louis XIV régna 72 ans.", "5a1be7bb13d3d306b8b4c8c2cf593528"),
    ("Appelle le 06 12 34 56 78.", "aa5d3a6eb3d9dcfb7718858f92188ec5"),
]
