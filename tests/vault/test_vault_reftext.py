"""Reference text of a chapter and comparison by tokens (fullcast.vault.reftext)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fullcast.languages import get_language
from fullcast.project import Project
from fullcast.vault import VaultError
from fullcast.vault.reftext import (
    ReferenceText,
    chapter_annotation,
    has_run,
    name_words,
    reference_text,
    words,
)
from plan_builder import english_work, narr, quote, write_chapter

LANGUAGES = ("en", "fr")


# --- words: what Language.tokens gives the vault ------------------------------------------------


@pytest.mark.parametrize("code", LANGUAGES)
def test_elision_with_a_straight_apostrophe_splits(code):
    assert words(get_language(code), "l'homme") == ("l", "homme")


@pytest.mark.parametrize("code", LANGUAGES)
def test_elision_with_a_typographic_apostrophe_splits(code):
    assert words(get_language(code), "l\u2019homme") == ("l", "homme")


@pytest.mark.parametrize("code", LANGUAGES)
def test_hyphen_splits_like_a_space(code):
    language = get_language(code)
    assert words(language, "Varn-Oskel") == words(language, "Varn Oskel") == ("varn", "oskel")


@pytest.mark.parametrize("code", LANGUAGES)
def test_case_is_ignored(code):
    assert words(get_language(code), "VARN oskel") == words(get_language(code), "varn OSKEL")


@pytest.mark.parametrize("code", LANGUAGES)
def test_accents_are_kept(code):
    language = get_language(code)
    assert words(language, "Élsa") == ("élsa",)
    assert words(language, "Élsa") != words(language, "Elsa")


@pytest.mark.parametrize("code", LANGUAGES)
def test_a_ligature_differs_from_its_two_letters(code):
    language = get_language(code)
    assert words(language, "Brœk") == ("brœk",)
    assert words(language, "Broek") == ("broek",)


@pytest.mark.parametrize("code", LANGUAGES)
def test_french_quotes_leave_no_token(code):
    assert words(get_language(code), "« Varn »") == ("varn",)


@pytest.mark.parametrize("code", LANGUAGES)
def test_no_break_spaces_leave_no_token(code):
    assert words(get_language(code), "Varn\u00a0!\u202fOskel") == ("varn", "oskel")


@pytest.mark.parametrize("code", LANGUAGES)
def test_dashes_leave_no_token(code):
    assert words(get_language(code), "— Varn – Oskel —") == ("varn", "oskel")


@pytest.mark.parametrize("code", LANGUAGES)
def test_ellipses_leave_no_token(code):
    assert words(get_language(code), "Varn… Oskel...") == ("varn", "oskel")


@pytest.mark.parametrize("code", LANGUAGES)
def test_letters_and_digits_glued_stay_one_token(code):
    assert words(get_language(code), "Zq03c07a") == ("zq03c07a",)


@pytest.mark.parametrize("code", LANGUAGES)
def test_a_script_without_spaces_gives_one_token_per_character(code):
    assert words(get_language(code), "東京です") == ("東", "京", "で", "す")


# --- has_run --------------------------------------------------------------------------------


def test_run_is_found():
    assert has_run(("a", "b", "c", "d"), ("b", "c"))


def test_run_interrupted_by_a_word_is_not_found():
    assert not has_run(("a", "b", "x", "c"), ("b", "c"))


def test_empty_needle_is_never_found():
    assert not has_run(("a", "b"), ())


def test_needle_longer_than_haystack_is_not_found():
    assert not has_run(("a", "b"), ("a", "b", "c"))


# --- name_words ------------------------------------------------------------------------------


def test_final_parenthesis_is_set_aside():
    assert name_words(get_language("en"), "Guard (north gate)") == ("guard",)


def test_parenthesis_in_the_middle_is_kept():
    language = get_language("en")
    assert name_words(language, "Guard (north) Varn") == ("guard", "north", "varn")


def test_name_reduced_to_a_parenthesis_is_empty():
    assert name_words(get_language("en"), "(north gate)") == ()


# --- reference_text and chapter_annotation ---------------------------------------------------


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def work(tmp_path: Path) -> Project:
    return english_work(tmp_path)


def test_three_parts_in_order(tmp_path):
    project = work(tmp_path)
    write_chapter(
        project,
        narr("0001", 1, "Zqrev Alpha walked."),
        quote("0002", 2, "Zqrev Beta!"),
        volume="vol01",
        chapter="03",
    )
    write(project.text_dir / "vol01" / "03.txt", "Zqimp Gamma.")
    write(project.root / "source" / "vol01" / "en.txt", "Zqvol Whole.")
    write(project.root / "source" / "vol01" / "03_ja.txt", "Zqcmp Delta.")
    write(project.root / "source" / "vol01" / "04_ja.txt", "Zqother Epsilon.")

    reference = reference_text(project, "vol01", "03")

    assert reference.parts == (
        ("reviewed", ("zqrev", "alpha", "walked", "zqrev", "beta")),
        ("imported", ("zqimp", "gamma")),
        ("comparison", ("zqcmp", "delta")),
        ("comparison", ("zqvol", "whole")),
    )
    assert not reference.empty
    assert reference.has(("alpha", "walked"))
    assert not reference.has(("zqother",))


def test_missing_files_give_no_part(tmp_path):
    project = work(tmp_path)
    write(project.text_dir / "vol01" / "03.txt", "Zqimp Gamma.")

    reference = reference_text(project, "vol01", "03")

    assert reference.parts == (("imported", ("zqimp", "gamma")),)
    assert chapter_annotation(project, "vol01", "03") is None


def test_nothing_at_all_is_empty(tmp_path):
    reference = reference_text(work(tmp_path), "vol01", "03")
    assert reference.parts == ()
    assert reference.empty
    assert not reference.has(("anything",))


def test_a_run_across_two_parts_is_not_found():
    reference = ReferenceText((("imported", ("a", "b")), ("comparison", ("c", "d"))))
    assert reference.has(("a", "b"))
    assert reference.has(("c", "d"))
    assert not reference.has(("b", "c"))


def test_chapter_annotation_reads_the_reviewed_segments(tmp_path):
    project = work(tmp_path)
    write_chapter(project, narr("0001", 1, "Zqrev Alpha."), chapter="02")
    annotation = chapter_annotation(project, "vol01", "02")
    assert annotation is not None
    assert [s.text for s in annotation.segments] == ["Zqrev Alpha."]


# --- F2 --------------------------------------------------------------------------------------


def test_name_fixed_by_a_review_row_is_found(tmp_path):
    project = work(tmp_path)
    write(project.text_dir / "vol01" / "01.txt", "Then Varnoskl came in.")
    write_chapter(project, narr("0001", 1, "Then Varnoskel came in."), chapter="01")

    reference = reference_text(project, "vol01", "01")

    language = get_language(project.language)
    assert reference.has(name_words(language, "Varnoskel (the smith)"))


def test_quote_from_a_comparison_text_is_found(tmp_path):
    project = work(tmp_path)
    write(project.root / "source" / "vol01" / "01_de.txt", "Zqc1 der Schmied kam herein.")
    write(project.root / "source" / "vol02" / "de.txt", "Zqv2 das ganze Buch hier.")
    language = get_language(project.language)

    per_chapter = reference_text(project, "vol01", "01")
    whole_volume = reference_text(project, "vol02", "05")

    assert per_chapter.has(words(language, "der Schmied kam herein"))
    assert whole_volume.has(words(language, "das ganze Buch hier"))


def test_comparison_texts_are_chosen_by_chapter_and_language_code(tmp_path):
    project = work(tmp_path)
    source = project.root / "source" / "vol01"
    write(source / "07_en.txt", "Zqc07 chapter.")
    write(source / "en.txt", "Zqvol whole.")
    write(source / "08_en.txt", "Zqc08 next.")
    write(source / "07_notes1.txt", "Zqnotes one.")
    write(source / "en2.txt", "Zqen2 two.")
    write(source / "notes_fr.txt", "Zqnfr three.")

    reference = reference_text(project, "vol01", "07")

    assert reference.parts == (
        ("comparison", ("zqc07", "chapter")),
        ("comparison", ("zqvol", "whole")),
    )
    for token in ("zqc08", "zqnotes", "zqen2", "zqnfr"):
        assert not reference.has((token,))


def test_quote_with_other_quotation_marks_spaces_and_apostrophes_is_found(tmp_path):
    project = work(tmp_path)
    write(
        project.text_dir / "vol01" / "01.txt",
        "\u00ab\u00a0L\u2019homme de Varn-Oskel est l\u00e0\u202f!\u00a0\u00bb dit-elle.",
    )
    language = get_language(project.language)

    reference = reference_text(project, "vol01", "01")

    assert reference.has(words(language, '"L\'homme de Varn-Oskel est là !"'))
    assert reference.has(words(language, "\u201cl'homme de Varn Oskel est l\u00e0\u201d"))


def test_unreadable_annotation_raises_a_vault_error_without_its_text(tmp_path):
    project = work(tmp_path)
    path = project.annotations_dir / "vol01" / "01.json"
    write(path, '{"format": 1, "segments": [{"text": "Zqsecret Varnoskel"')

    with pytest.raises(VaultError) as caught:
        chapter_annotation(project, "vol01", "01")
    with pytest.raises(VaultError):
        reference_text(project, "vol01", "01")

    error = caught.value
    assert error.volume == "vol01"
    assert error.project is project
    assert error.__cause__ is None
    for shown in (str(error), error.render()):
        assert "zqsecret" not in shown.casefold()
        assert "varnoskel" not in shown.casefold()
