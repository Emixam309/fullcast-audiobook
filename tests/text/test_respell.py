"""fullcast lexicon respell: a foreign word respelt by the rules of a language pair, printed
as lexicon lines; no file is written."""

import pytest

from check_builder import french_project
from fullcast import cli
from fullcast.text import respell as respell_module
from fullcast.text.lexicon import Lexicon
from fullcast.text.respell import RespellError, lexicon_lines, load_rules, respell


@pytest.fixture(scope="module")
def ja():
    return load_rules("ja", "fr")


@pytest.mark.parametrize(
    ("word", "said"),
    [
        ("sakura", "sakoura"),  # u
        ("kitsune", "kitsouné"),  # ts kept, e
        ("ninja", "ninndja"),  # n before a consonant, j
        ("geisha", "guésha"),  # ei, g, sh kept
        ("matcha", "mattcha"),  # ch
        ("tsunami", "tsounami"),
        ("shogun", "shogoun"),  # final n kept
        ("kendo", "kénndo"),
        ("onsen", "onnsén"),
        ("judo", "djoudo"),
        ("genki", "guénnki"),
        ("kasane", "kassané"),  # s between vowels
        ("asagao", "assagao"),
        ("ramen", "ramén"),
        ("origami", "origami"),
        ("onna", "onna"),  # n before n
        ("konnyaku", "konnyakou"),
        ("kinyobi", "kinyobi"),  # y is a vowel
        ("anko", "annko"),
        ("shin'en", "shin'én"),  # n before an apostrophe
        ("shin’en", "shin’én"),  # the typographic apostrophe
        ("hon-ya", "honn-ya"),  # n before a hyphen
        ("Sendai", "Sénndai"),
        ("Ginza", "Guinnza"),
        ("Eigo", "Égo"),
    ],
)
def test_each_rule(ja, word, said):
    assert respell(word, ja) == said


def test_several_words_are_respelt_each_on_its_own(ja):
    assert respell("Tokyo sensei", ja) == "Tokyo sénnsé"
    # the n ending a word is final, whatever the next word starts with
    assert respell("ramen kudasai", ja) == "ramén koudassai"
    assert lexicon_lines(["Tokyo sensei"], ja) == ["\\bTokyo\\ sensei\\b\tTokyo sénnsé"]


def test_lines_by_case_length_and_without_duplicates(ja):
    lines = lexicon_lines(["judo", "Sendai", "origami", "judo", "Judo"], ja)
    assert lines == [
        "\\borigami\\b\torigami",
        "\\bOrigami\\b\tOrigami",
        "\\bSendai\\b\tSénndai",
        "\\bjudo\\b\tdjoudo",
        "\\bJudo\\b\tDjoudo",
    ]


def test_the_lines_are_lexicon_lines(ja):
    lexicon = Lexicon.parse("\n".join(lexicon_lines(["sensei", "shin'en"], ja)))
    text = "Sensei spoke of the shin'en, and the sensei left."
    assert lexicon.apply(text) == "Sénnsé spoke of the shin'én, and the sénnsé left."


def test_a_pair_is_a_data_file(tmp_path, monkeypatch):
    monkeypatch.setattr(respell_module, "TABLES_DIR", tmp_path)
    (tmp_path / "aa_to_bb.tsv").write_text("# invented\nx\tks\nq(?!u)\tk\n", encoding="utf-8")
    assert respell("Xaqo qu", load_rules("aa", "bb")) == "Ksako qu"
    with pytest.raises(RespellError) as caught:
        load_rules("ja", "fr")
    assert caught.value.code == "no_pair" and "aa_to_bb" in str(caught.value)


def test_the_command_prints_the_lines_and_writes_nothing(tmp_path, capsys):
    root = french_project(tmp_path).root
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    code = cli.main(["lexicon", "respell", "--from", "ja", "judo", "Sendai",
                     "--project", str(root)])  # fmt: skip
    out, err = capsys.readouterr()
    assert code == 0
    assert out.splitlines() == [
        "\\bSendai\\b\tSénndai",
        "\\bjudo\\b\tdjoudo",
        "\\bJudo\\b\tDjoudo",
    ]
    assert "fullcast lexicon try" in err
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_an_unknown_pair_is_refused(tmp_path, capsys):
    root = french_project(tmp_path).root
    code = cli.main(["lexicon", "respell", "--from", "zz", "Zorbel", "--project", str(root)])
    out, err = capsys.readouterr()
    assert code == 1 and out == ""
    assert "no_pair" in err and "ja_to_fr" in err and "Zorbel" not in err.splitlines()[0]
