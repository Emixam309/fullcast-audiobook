"""The respelling table of a language: loaded after the project's lexicon.tsv, everywhere."""

import pytest

from check_builder import clean_chapter, french_project
from fullcast import cli
from fullcast.annotation.checks import check_volume
from fullcast.engine.speech import speak
from fullcast.languages import get_language
from fullcast.quality.audit import audit_take
from fullcast.quality.transcript import Transcript, Word
from fullcast.text import lexicon as lexicon_module
from fullcast.text.lexicon import Lexicon, LexiconError, language_table, table_path
from plan_builder import english_work, narr, plan_of, unmerged

FR = get_language("fr")
EN = get_language("en")


@pytest.fixture
def tables(tmp_path, monkeypatch):
    """A folder of tables standing in for the languages' own; returns a writer."""
    folder = tmp_path / "tables"
    folder.mkdir()
    monkeypatch.setattr(lexicon_module, "TABLES_DIR", folder)

    def write(code: str, body: str) -> None:
        (folder / f"{code}_respellings.tsv").write_text(body, encoding="utf-8")

    return write


def test_the_french_table_parses_and_holds_no_rule_line():
    path = table_path("fr")
    assert path.is_file()
    assert language_table("fr").rules == ()
    assert all(
        not line.strip() or line.startswith("#") for line in path.read_text("utf-8").splitlines()
    )


def test_a_language_without_a_table_has_an_empty_one():
    assert language_table("sw").rules == ()


def test_project_rule_then_table_then_language_rules(tmp_path, tables):
    project = french_project(tmp_path)
    (project.root / "lexicon.tsv").write_text(
        "\\bzorbel\\b\tquiffe\n\\bvardon\\b\tvardonne\n", encoding="utf-8"
    )
    tables("fr", "# table\n\\bquiffe\\b\tkiffe\tsees the project's output\n\\bvardon\\b\tvarr\n")
    lexicon = Lexicon.load(project)
    assert [r.origin for r in lexicon.rules] == ["", "", "fr_respellings.tsv", "fr_respellings.tsv"]
    # project rule, then the table on its output, then the language rule ("?" -> "??")
    assert speak("Le zorbel ?", lexicon, FR) == "Le kiffe??"
    # the project rewrote the word first: the table line no longer matches it
    assert speak("Le vardon ?", lexicon, FR) == "Le vardonne??"


def test_only_lines_with_a_table_word_change_their_sent_text_and_key(tmp_path, tables):
    project = unmerged(english_work(tmp_path), "01")
    segments = (
        narr("0001", 0, "The colonel came down the hill."),
        narr("0002", 1, "Rain fell on the orchard."),
    )
    before = plan_of(project, *segments).takes
    tables("en", "\\bcolonel\\b\tkernel\n")
    after = plan_of(project, *segments).takes
    assert "kernel" in after[0].text and after[0].key != before[0].key
    assert (after[1].text, after[1].key) == (before[1].text, before[1].key)


def test_the_audit_admits_a_word_heard_as_the_table_writes_it(tmp_path, tables):
    tables("en", "\\bcolonel\\b\tkernel\n")
    project = english_work(tmp_path)
    take = plan_of(project, narr("0001", 0, "Then the colonel came down the hill.")).takes[0]
    words = ("Then", "the", "kernel", "came", "down", "the", "hill.")
    heard = Transcript(
        " ".join(words),
        "en",
        tuple(Word(w, 0.3 * i, 0.3 * i + 0.25, 0.5) for i, w in enumerate(words)),
    )
    assert audit_take(take, heard, EN, Lexicon.load(project)) == []


def test_a_faulty_table_line_is_reported_with_its_number_and_file(tmp_path, tables, capsys):
    tables("fr", "# table\n\\bbon\\b\tbonne\n(ouvert\tx\n")
    with pytest.raises(LexiconError) as raised:
        language_table("fr")
    assert "line 3 bad_pattern" in str(raised.value)
    assert "fr_respellings.tsv" in str(raised.value)
    project = french_project(tmp_path)
    clean_chapter().line("Hugues", "Non.", "dit-elle.").write(project, "vol01", "01")
    errors = [f for f in check_volume(project, "vol01").errors if f.check == "lexicon_file"]
    assert [f.where for f in errors] == ["fr_respellings.tsv"]
    cli.main(["check", "vol01", "--project", str(project.root)])
    assert "fr_respellings.tsv" in capsys.readouterr().out
