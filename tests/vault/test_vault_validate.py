"""Checks of an extract against its chapter's text and annotation (fullcast.vault.validate), and
the shared test work (vault_builder).

Every name, alias and voice key here is a test token (``tok``): no problem may ever hold one
(R4: a check line names a path, a line, a severity and a code, never a word of an extract).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from vault_builder import (
    Plant,
    Work,
    ahead,
    assert_absent,
    assert_only_planted,
    found_tokens,
    path_dump,
    planted,
    tok,
    view_dump,
)

from fullcast.casting.characters import Characters
from fullcast.languages import get_language
from fullcast.text.chapters import volume_chapters
from fullcast.vault.codes import ERROR, WARNING, Problem
from fullcast.vault.entities import Added, Registry
from fullcast.vault.extract import parse_extract
from fullcast.vault.reftext import chapter_annotation, reference_text, words
from fullcast.vault.store import extract_path, handle_key
from fullcast.vault.validate import (
    ChapterInputs,
    cast_names,
    chapter_inputs,
    check_names,
    check_quotes,
    check_voices,
    validate_extract,
)

V1, V3 = "vol01", "vol03"


def T(tag: str, chapter: str = "01", volume: str = V1) -> str:
    return tok(volume, chapter, tag)


class Checker:
    """Feeds the working extracts of a work, in order, to one registry, through the checks."""

    def __init__(self, work: Work) -> None:
        work.init()
        self.work = work
        project = work.project
        self.language = get_language(project.language)
        self.registry = Registry(handle_key(project), self.language)

    def check(self, volume: str, chapter: str, *, alone: bool = False) -> Added:
        project = self.work.project
        path = f"vault-store/{volume}/{chapter}.md"
        text = extract_path(project, volume, chapter).read_text(encoding="utf-8")
        extract, problems = parse_extract(text, path=path, volume=volume, chapter=chapter)
        assert extract is not None, [p.render() for p in problems]
        inputs = chapter_inputs(project, volume, chapter, self.language)
        added = validate_extract(
            self.registry, extract, inputs, path=path, language=self.language, alone=alone
        )
        for problem in added.problems:
            rendered = problem.render()
            assert not found_tokens(rendered), rendered
        return added


def found(added: Added) -> list[tuple[int, str, str]]:
    return [(p.line, p.code, p.severity) for p in added.problems]


def only(added: Added, *codes: str) -> list[tuple[int, str, str]]:
    return [(p.line, p.code, p.severity) for p in added.problems if p.code in codes]


NAME_CODES = ("name_from_cast", "name_not_in_text")
VOICE_CODES = ("voice_twice", "voice_unknown", "voice_without_note")


# --- the shared test work -----------------------------------------------------------------------


def test_the_work_loads_and_its_annotation_reads_back(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"Text {T('a')}.", voices=(T("v"),), reviewed=f"Fixed {T('b')}.")
    project = work.project
    assert project.read_up_to == "vol02"
    annotation = chapter_annotation(project, V1, "01")
    assert annotation is not None
    assert [s.text for s in annotation.segments][0] == f"Fixed {T('b')}."
    assert [s.voice for s in annotation.segments] == ["narrator", T("v")]
    assert (project.text_dir / V1 / "01.txt").read_text(encoding="utf-8") == f"Text {T('a')}."
    assert volume_chapters(project, V1) == ["01"]


def test_a_chapter_not_kept_or_not_annotated(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", "One.")
    work.chapter(V1, "02", "Two.", kept=False)
    work.chapter(V1, "03", "Three.", annotated=False)
    project = work.project
    assert volume_chapters(project, V1) == ["01"]
    assert volume_chapters(project, V1, checking=True) == ["01", "03"]
    assert chapter_annotation(project, V1, "03") is None


def test_the_work_in_another_language(tmp_path: Path):
    work = Work(tmp_path, language="fr", read_up_to=None)
    assert work.project.language == "fr"
    assert work.project.read_up_to is None


@pytest.mark.parametrize("code", ["en", "fr"])
def test_tok_and_planted_are_one_token(code):
    language = get_language(code)
    assert tok("vol03", "07", "a") == "Zq03c07a"
    assert planted("vol05", "01", 1) == "Zq05c01p1"
    for token in (tok("vol03", "07", "a"), tok("vol12", "100", "x2"), planted("vol05", "01", 1)):
        assert len(words(language, token)) == 1


def test_tok_refuses_a_planted_tag():
    with pytest.raises(ValueError):
        tok("vol03", "07", "p1")
    with pytest.raises(ValueError):
        tok("vol03", "07", "1a")


def test_found_tokens_ignores_case_and_tells_planted_ones():
    text = f"a {tok('vol03', '07', 'a').upper()}, b {planted('vol05', '01', 2).lower()}."
    assert found_tokens(text) == {("vol03", "07", "a"), ("vol05", "01", "p2")}
    assert ahead(["vol05"], text) == {"Zq05c01p2"}
    assert ahead(["vol03", "vol05"], text) == {"Zq03c07a", "Zq05c01p2"}


def test_assert_absent_fails_on_a_planted_token_as_on_another():
    assert_absent(["vol05"], f"{tok('vol03', '07', 'a')}")
    with pytest.raises(AssertionError):
        assert_absent(["vol05"], f"x {planted('vol05', '01', 1)}")
    with pytest.raises(AssertionError):
        assert_absent(["vol05"], f"x {tok('vol05', '01', 'a')}")


def test_assert_only_planted_wants_exactly_the_planted_tokens():
    plant = planted("vol05", "01", 1)
    assert_only_planted(["vol05"], [plant], f"x {plant} {tok('vol03', '01', 'a')}")
    with pytest.raises(AssertionError):  # the expected token is missing
        assert_only_planted(["vol05"], [plant], "nothing")
    with pytest.raises(AssertionError):  # one token more
        assert_only_planted(["vol05"], [plant], f"{plant} {tok('vol05', '01', 'a')}")


def test_the_work_writes_its_other_files(tmp_path: Path):
    work = Work(tmp_path)
    work.comparison(V1, "01", "ja", "one")
    work.comparison(V1, None, "en", "two")
    work.summary(V1, "01", "events", speakers="who", level=3)
    work.summary(V1, None, "story")
    work.cast({T("r"): [T("n")]})
    work.init()
    path = work.extract(V1, "01", f"## {T('a')} | character\n")
    assert work.line_of(V1, "01", T("a")) == 7
    root = work.root
    assert (root / "source" / V1 / "01_ja.txt").is_file()
    assert (root / "source" / V1 / "en.txt").is_file()
    assert (
        (root / "annotations" / V1 / "01_summary.md")
        .read_text(encoding="utf-8")
        .startswith("### Events")
    )
    assert "## Speakers" in (root / "annotations" / V1 / "volume_summary.md").read_text("utf-8")
    assert path.is_file()
    assert "vault-store/vol01/01.md" in path_dump(work)
    assert view_dump(work) == ""
    characters = Characters.load(work.project).characters.values()
    assert [c.aliases for c in characters] == [(T("n"),)]
    work.boundary("vol05")
    assert work.project.read_up_to == "vol05"
    work.boundary(None)
    assert work.project.read_up_to is None
    plant = Plant(planted("vol05", "01", 1), "fact", V1, "01", 9, T("a"))
    assert (plant.kind, plant.line) == ("fact", 9)


def test_line_of_finds_a_whole_token_only(tmp_path: Path):
    work = Work(tmp_path)
    work.init()
    short, long = T("a"), T("ab")
    work.extract(V1, "01", f"## {long} | character\n\n## {short} | character\n")
    assert (work.line_of(V1, "01", short), work.line_of(V1, "01", long)) == (9, 7)
    one, twelve = planted("vol05", "01", 1), planted("vol05", "01", 12)
    work.extract(V1, "01", f"## {twelve} | character\n\n## {one} | character\n")
    assert (work.line_of(V1, "01", one), work.line_of(V1, "01", twelve)) == (9, 7)
    assert found_tokens(long) == {(V1, "01", "ab")}
    assert ahead([V1], short) == {short}


@pytest.mark.parametrize("volume", ["vol3", "vol003", "v03"])
def test_a_volume_is_vol_and_two_digits(volume):
    with pytest.raises(ValueError):
        tok(volume, "01", "a")
    with pytest.raises(ValueError):
        planted(volume, "01", 1)


def test_run_calls_the_command_line(tmp_path: Path):
    work = Work(tmp_path)
    run = work.run("vault", "init")
    assert (run.code, run.out.strip(), run.err) == (0, "vault created: vault-store", "")
    assert work.run("vault", "nothing").code == 2


# --- names come from the text -------------------------------------------------------------------


def test_section_titled_with_a_cast_name_absent_from_the_text_is_refused(tmp_path: Path):
    """(N3) A title, an alias and the right-hand name of a rename, all names of characters.json
    learned in a later volume, absent from the chapter's text."""
    work = Work(tmp_path)
    late, late_alias = T("r", volume=V3), T("s", volume=V3)
    work.cast({late: [late_alias]})
    work.chapter(V1, "01", f"{T('a')} and {T('b')} met.")
    work.chapter(V1, "02", f"{T('c', '02')} came back.")
    work.extract(V1, "01", f"## {late} | character\n\n## {T('a')} | character\n")
    first = Checker(work).check(V1, "01")
    assert only(first, *NAME_CODES) == [(7, "name_from_cast", ERROR)]

    # an alias
    work.extract(V1, "02", f"## {T('c', '02')} | character\naliases: {late_alias}\n")
    second = Checker(work)
    second.check(V1, "01")
    assert only(second.check(V1, "02"), *NAME_CODES) == [(8, "name_from_cast", ERROR)]

    # the right-hand name of a rename
    work.extract(V1, "01", f"## {T('a')} | character\n")
    work.extract(
        V1, "02", f"## {late} | character\n\n## @identity\n- rename: [[{T('a')}]] > [[{late}]]\n"
    )
    third = Checker(work)
    third.check(V1, "01")
    line = work.line_of(V1, "02", "rename")
    assert only(third.check(V1, "02"), *NAME_CODES) == [(line, "name_from_cast", ERROR)]


def test_an_event_titled_with_a_cast_name_is_an_error(tmp_path: Path):
    work = Work(tmp_path)
    late = T("r", volume=V3)
    work.cast({late: []})
    work.chapter(V1, "01", "Nothing here.")
    work.extract(V1, "01", f"## {late} | event\n")
    assert only(Checker(work).check(V1, "01"), *NAME_CODES) == [(7, "name_from_cast", ERROR)]


@pytest.mark.parametrize("type_", ["character", "place", "term"])
def test_a_name_absent_from_the_text_is_refused(tmp_path: Path, type_):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"Here is {T('a')}.")
    work.extract(V1, "01", f"## {T('a')} | {type_}\n\n## {T('b')} | {type_}\n")
    assert only(Checker(work).check(V1, "01"), *NAME_CODES) == [(9, "name_not_in_text", ERROR)]


def test_an_event_label_absent_from_the_text_is_a_warning(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", "Nothing here.")
    work.extract(V1, "01", f"## {T('e')} | event\n")
    assert only(Checker(work).check(V1, "01"), *NAME_CODES) == [(7, "name_not_in_text", WARNING)]


def test_an_alias_absent_from_the_text_is_refused(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"Here is {T('a')}.")
    work.extract(V1, "01", f"## {T('a')} | character\naliases: {T('b')}\n")
    assert only(Checker(work).check(V1, "01"), *NAME_CODES) == [(8, "name_not_in_text", ERROR)]


def test_a_name_is_found_whatever_the_case_a_precision_set_aside(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"There was {T('a').lower()} at the gate, and {T('b').upper()}.")
    work.extract(
        V1,
        "01",
        f"## {T('a').upper()} (north gate) | character\naliases: {T('b')} (the other)\n",
    )
    assert Checker(work).check(V1, "01").problems == []


def test_a_name_only_in_the_reviewed_text_is_accepted(tmp_path: Path):
    """(F2) A name a review correction put in CC.json, that CC.txt does not have."""
    work = Work(tmp_path)
    work.chapter(V1, "01", "There was a misprint.", reviewed=f"There was {T('a')}.")
    work.extract(V1, "01", f"## {T('a')} | character\n")
    assert Checker(work).check(V1, "01").problems == []


@pytest.mark.parametrize("chapter", ["01", None])
def test_a_name_only_in_a_comparison_text_is_accepted(tmp_path: Path, chapter):
    """(F2) A name in the language of origin, from a comparison text of the chapter or volume."""
    work = Work(tmp_path)
    work.chapter(V1, "01", "There was someone.")
    work.comparison(V1, chapter, "ja", f"{T('a')} was there.")
    work.extract(V1, "01", f"## {T('a')} | place\n")
    assert Checker(work).check(V1, "01").problems == []


def test_a_name_only_in_the_text_of_another_chapter_is_refused(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", "Nobody is named here.")
    work.chapter(V1, "02", f"Here is {T('a')}.")
    work.extract(V1, "01", f"## {T('a')} | place\n")
    assert found(Checker(work).check(V1, "01")) == [(7, "name_not_in_text", ERROR)]


def test_a_name_only_in_the_comparison_text_of_another_chapter_is_refused(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", "Nobody is named here.")
    work.comparison(V1, "02", "ja", f"Here is {T('a')}.")
    work.extract(V1, "01", f"## {T('a')} | place\n")
    assert found(Checker(work).check(V1, "01")) == [(7, "name_not_in_text", ERROR)]


def test_a_name_cut_between_two_parts_is_refused(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"It ends with {T('a')}", annotated=False)
    work.comparison(V1, "01", "ja", f"{T('b')} begins it.")
    work.extract(V1, "01", f"## {T('a')} {T('b')} | place\n")
    assert found(Checker(work).check(V1, "01")) == [(7, "name_not_in_text", ERROR)]


def test_a_name_introduced_earlier_is_not_checked_again(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"{T('a')}, also called {T('b')}, and {T('c')}.")
    work.chapter(V1, "02", "Nobody is named here.")
    work.extract(V1, "01", f"## {T('a')} | character\naliases: {T('b')}\n\n## {T('c')} | place\n")
    work.extract(V1, "02", f"## {T('a')} | character\naliases: {T('b')}\n\n## {T('c')} | place\n")
    checker = Checker(work)
    assert checker.check(V1, "01").problems == []
    assert checker.check(V1, "02").problems == []


def test_a_former_name_is_not_checked_again(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"{T('a')}.")
    work.chapter(V1, "02", f"{T('b', '02')}.")
    work.chapter(V1, "03", "Nobody is named here.")
    work.extract(V1, "01", f"## {T('a')} | character\n")
    work.extract(
        V1, "02", f"## {T('b', '02')} | character\n\n## @identity\n"
        f"- rename: [[{T('a')}]] > [[{T('b', '02')}]]\n",
    )  # fmt: skip
    work.extract(V1, "03", f"## {T('a')} | character\n")
    checker = Checker(work)
    checker.check(V1, "01")
    assert checker.check(V1, "02").problems == []
    assert only(checker.check(V1, "03"), *NAME_CODES) == []


def test_nickname_section_is_not_asked_for_the_later_real_name(tmp_path: Path):
    """A nickname in the text titles the section, while characters.json already has the real
    name learned later, with the nickname among its aliases: nothing asks for the real name."""
    work = Work(tmp_path)
    real, nickname = T("r", volume=V3), T("n")
    work.cast({real: [nickname]})
    work.chapter(V1, "01", f"They called him {nickname}.", voices=(real,))
    work.extract(V1, "01", f"## {nickname} | character\nvoice: {real}\n")
    assert Checker(work).check(V1, "01").problems == []


def test_a_name_with_an_elided_article_only_where_the_text_has_that_article(tmp_path: Path):
    work = Work(tmp_path, language="fr")
    name = T("a")
    work.chapter(V1, "01", f"Il vit l\u2019{name} au loin.")
    work.chapter(V1, "02", f"Il vit {T('b', '02')} et {name}.")
    work.extract(V1, "01", f"## L'{name} | place\n")
    work.extract(V1, "02", f"## L'{T('b', '02')} | place\n\n## {name} | term\n")
    checker = Checker(work)
    assert checker.check(V1, "01").problems == []
    # in chapter 02 the text has no article: the elided name is refused, the bare one passes
    assert only(checker.check(V1, "02"), *NAME_CODES) == [(7, "name_not_in_text", ERROR)]


def test_alone_gives_warnings(tmp_path: Path):
    work = Work(tmp_path)
    late = T("r", volume=V3)
    work.cast({late: []})
    work.chapter(V1, "01", "Nobody is named here.")
    work.extract(V1, "01", f"## {late} | character\n\n## {T('b')} | place\n")
    added = Checker(work).check(V1, "01", alone=True)
    assert only(added, *NAME_CODES) == [
        (7, "name_from_cast", WARNING),
        (9, "name_not_in_text", WARNING),
    ]


def test_check_names_alone(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", "Nobody is named here.")
    work.init()
    project = work.project
    language = get_language("en")
    work.extract(V1, "01", f"## {T('b')} | place\n")
    text = extract_path(project, V1, "01").read_text(encoding="utf-8")
    extract, _ = parse_extract(text, path="x.md", volume=V1, chapter="01")
    assert extract is not None
    added = Registry(handle_key(project), language).add(extract, path="x.md")
    inputs = chapter_inputs(project, V1, "01", language)
    assert check_names(added, inputs, path="x.md", language=language) == [
        Problem("x.md", 7, "name_not_in_text")
    ]
    assert check_names(added, inputs, path="x.md", language=language, alone=True) == [
        Problem("x.md", 7, "name_not_in_text", WARNING)
    ]


# --- quotes -------------------------------------------------------------------------------------

QUOTED_TEXT = f"She said \u201cit\u2019s a {T('a')} day, the {T('b')} way\u201d and left."


def quote_work(tmp_path: Path, quote: str, **chapter) -> Work:
    work = Work(tmp_path)
    work.chapter(V1, "01", chapter.pop("text", QUOTED_TEXT), **chapter)
    work.extract(V1, "01", f"## {T('a')} | place\n- fact: a fact\n  quote: {quote}\n")
    return work


def quote_codes(work: Work) -> list[tuple[int, str, str]]:
    return only(Checker(work).check(V1, "01"), "bad_quote")


def test_a_quote_of_four_tokens_that_follow_each_other_is_accepted(tmp_path: Path):
    assert quote_codes(quote_work(tmp_path, f"it's a {T('a')} day")) == []


def test_a_quote_of_three_tokens_is_refused(tmp_path: Path):
    assert quote_codes(quote_work(tmp_path, f"a {T('a')} day")) == [(9, "bad_quote", ERROR)]


def test_a_quote_whose_tokens_do_not_follow_each_other_is_refused(tmp_path: Path):
    work = quote_work(tmp_path, f"it's a day {T('a')}")
    assert quote_codes(work) == [(9, "bad_quote", ERROR)]


def test_a_quote_with_other_quote_marks_spaces_and_apostrophes_is_accepted(tmp_path: Path):
    work = quote_work(tmp_path, f'"it\'s  a\u00a0{T("a")} day," the')
    assert quote_codes(work) == []


def test_a_quote_from_a_comparison_text_is_accepted(tmp_path: Path):
    work = quote_work(tmp_path, f"one two three {T('c')}", text="Nothing.")
    work.comparison(V1, "01", "ja", f"one two three {T('c')} four")
    assert quote_codes(work) == []


def test_a_quote_from_a_sentence_corrected_in_review_is_accepted(tmp_path: Path):
    work = quote_work(
        tmp_path, f"the {T('a')} came home", text="Nothing.", reviewed=f"So the {T('a')} came home."
    )
    assert quote_codes(work) == []


def test_a_quote_across_two_parts_is_refused(tmp_path: Path):
    work = quote_work(tmp_path, f"end of {T('a')} start of", text=f"The end of {T('a')}")
    work.comparison(V1, "01", "ja", "start of the comparison")
    assert quote_codes(work) == [(9, "bad_quote", ERROR)]


def test_a_quote_under_a_fact_an_alias_an_identity_and_a_time(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"{T('a')}.")
    work.chapter(V1, "02", f"{T('b', '02')}, or {T('c', '02')}.")
    work.extract(V1, "01", f"## {T('a')} | character\n")
    work.extract(
        V1,
        "02",
        f"## {T('b', '02')} | character\naliases: {T('c', '02')}\n  quote: not in the text\n"
        "- fact: one\n  quote: nor this one either\n\n"
        "## @chapter\n- time: later\n  quote: never said in it\n\n"
        f"## @identity\n- rename: [[{T('a')}]] > [[{T('b', '02')}]]\n  quote: nor here at all\n",
    )
    checker = Checker(work)
    checker.check(V1, "01")
    lines = [work.line_of(V1, "02", q) for q in ("not in", "nor this", "never said", "nor here")]
    assert only(checker.check(V1, "02"), "bad_quote") == [(n, "bad_quote", ERROR) for n in lines]


def test_check_quotes_alone(tmp_path: Path):
    work = quote_work(tmp_path, "too short")
    work.init()
    project = work.project
    language = get_language("en")
    text = extract_path(project, V1, "01").read_text(encoding="utf-8")
    extract, _ = parse_extract(text, path="x.md", volume=V1, chapter="01")
    assert extract is not None
    inputs = chapter_inputs(project, V1, "01", language)
    assert check_quotes(extract, inputs, path="x.md", language=language) == [
        Problem("x.md", 9, "bad_quote")
    ]


# --- voices -------------------------------------------------------------------------------------


def voice_work(tmp_path: Path, voices: tuple[str, ...], *bodies: str) -> tuple[Work, Checker]:
    work = Work(tmp_path)
    for n, body in enumerate(bodies, 1):
        chapter = f"{n:02d}"
        work.chapter(V1, chapter, " ".join(found_names(body)), voices=voices)
        work.extract(V1, chapter, body)
    return work, Checker(work)


def found_names(body: str) -> list[str]:
    return sorted(tok(*key) for key in found_tokens(body))


def test_a_voice_carried_by_a_voice_line(tmp_path: Path):
    _, checker = voice_work(tmp_path, (T("v"),), f"## {T('a')} | character\nvoice: {T('v')}\n")
    assert checker.check(V1, "01").problems == []


def test_a_voice_carried_by_a_title_like_it(tmp_path: Path):
    _, checker = voice_work(tmp_path, (T("v"),), f"## {T('v')} | character\n")
    assert checker.check(V1, "01").problems == []


def test_a_voice_carried_by_the_entity_that_carried_it(tmp_path: Path):
    _, checker = voice_work(
        tmp_path,
        (T("v"),),
        f"## {T('a')} | character\nvoice: {T('v')}\n",
        f"## {T('a')} | character\n",
    )
    checker.check(V1, "01")
    assert checker.check(V1, "02").problems == []


def test_a_voice_of_extras_declared_unnamed(tmp_path: Path):
    _, checker = voice_work(tmp_path, (T("v"),), f"## @chapter\nunnamed: {T('v')}\n")
    assert checker.check(V1, "01").problems == []


def test_a_voice_nobody_carries_is_voice_without_note(tmp_path: Path):
    _, checker = voice_work(
        tmp_path, (T("v"), T("w")), f"## {T('a')} | character\nvoice: {T('v')}\n"
    )
    assert only(checker.check(V1, "01"), *VOICE_CODES) == [(0, "voice_without_note", ERROR)]


def test_a_voice_whose_carrier_has_no_section_is_voice_without_note(tmp_path: Path):
    _, checker = voice_work(
        tmp_path,
        (T("v"),),
        f"## {T('a')} | character\nvoice: {T('v')}\n",
        f"## {T('b')} | character\n",
    )
    checker.check(V1, "01")
    assert only(checker.check(V1, "02"), *VOICE_CODES) == [(0, "voice_without_note", ERROR)]


def test_a_voice_in_two_voice_lines_is_voice_twice(tmp_path: Path):
    _, checker = voice_work(
        tmp_path,
        (T("v"),),
        f"## {T('a')} | character\nvoice: {T('v')}\n\n## {T('b')} | character\nvoice: {T('v')}\n",
    )
    assert found(checker.check(V1, "01")) == [(10, "voice_twice", ERROR)]


def test_a_voice_in_a_voice_line_and_unnamed_is_voice_twice(tmp_path: Path):
    _, checker = voice_work(
        tmp_path,
        (T("v"),),
        f"## {T('a')} | character\nvoice: {T('v')}\n\n## @chapter\nunnamed: {T('v')}\n",
    )
    assert found(checker.check(V1, "01")) == [(7, "voice_twice", ERROR)]


def test_a_voice_not_in_the_annotation_is_voice_unknown(tmp_path: Path):
    _, checker = voice_work(
        tmp_path,
        (),
        f"## {T('a')} | character\nvoice: {T('v')}\n\n## @chapter\nunnamed: {T('w')}\n",
    )
    assert only(checker.check(V1, "01"), *VOICE_CODES) == [
        (0, "voice_unknown", ERROR),
        (7, "voice_unknown", ERROR),
    ]


def test_the_narrator_declared_in_a_voice_line_is_voice_unknown(tmp_path: Path):
    _, checker = voice_work(tmp_path, ("narrator",), f"## {T('a')} | character\nvoice: narrator\n")
    assert found(checker.check(V1, "01")) == [(7, "voice_unknown", ERROR)]


def test_the_narrator_is_never_asked_for(tmp_path: Path):
    _, checker = voice_work(tmp_path, ("narrator",), f"## {T('a')} | character\n")
    assert checker.check(V1, "01").problems == []


def test_chapter_inputs(tmp_path: Path):
    work = Work(tmp_path)
    work.cast({T("r"): [T("s"), f"{T('t')} {T('u')}"]})
    work.chapter(V1, "01", "Words.", voices=(T("v"), "narrator", T("v")))
    work.chapter(V1, "02", "Words.", annotated=False)
    project, language = work.project, get_language("en")
    inputs = chapter_inputs(project, V1, "01", language)
    assert isinstance(inputs, ChapterInputs)
    assert inputs.voices == frozenset({T("v")})
    expected = frozenset({(T("r").lower(),), (T("s").lower(),), (T("t").lower(), T("u").lower())})
    assert inputs.cast == cast_names(project, language) == expected
    assert inputs.reference == reference_text(project, V1, "01")
    assert chapter_inputs(project, V1, "02", language).voices == frozenset()
    given = frozenset({("x",)})
    assert chapter_inputs(project, V1, "01", language, cast=given).cast == given


def test_cast_names_without_characters_json(tmp_path: Path):
    work = Work(tmp_path)
    assert cast_names(work.project, get_language("en")) == frozenset()


def test_check_voices_alone(tmp_path: Path):
    work, _ = voice_work(tmp_path, (T("v"),), f"## {T('a')} | character\n")
    project = work.project
    language = get_language("en")
    text = extract_path(project, V1, "01").read_text(encoding="utf-8")
    extract, _ = parse_extract(text, path="x.md", volume=V1, chapter="01")
    assert extract is not None
    inputs = chapter_inputs(project, V1, "01", language)
    added = Registry(handle_key(project), language).add(extract, path="x.md", voices=inputs.voices)
    assert check_voices(extract, added, inputs, path="x.md") == [
        Problem("x.md", 0, "voice_without_note")
    ]


# --- both members of a same with a section ------------------------------------------------------


def test_both_members_of_a_same_with_a_section_is_duplicate_section(tmp_path: Path):
    """From the chapter of a same on, its two entities are one: a section for each is two
    sections for one entity in one extract."""
    work = Work(tmp_path)
    work.chapter(V1, "01", f"{T('a')} and {T('b')}.")
    work.chapter(V1, "02", f"{T('a')} and {T('b')}.")
    work.extract(V1, "01", f"## {T('a')} | character\n\n## {T('b')} | character\n")
    work.extract(
        V1,
        "02",
        f"## {T('a')} | character\n\n## {T('b')} | character\n\n"
        f"## @identity\n- same: [[{T('a')}]] = [[{T('b')}]]\n",
    )
    checker = Checker(work)
    checker.check(V1, "01")
    assert found(checker.check(V1, "02")) == [(7, "duplicate_section", ERROR)]


def test_a_same_with_the_right_hand_section_alone_is_accepted(tmp_path: Path):
    work = Work(tmp_path)
    work.chapter(V1, "01", f"{T('a')} and {T('b')}.")
    work.chapter(V1, "02", f"{T('b')}.")
    work.extract(V1, "01", f"## {T('a')} | character\n\n## {T('b')} | character\n")
    work.extract(
        V1, "02", f"## {T('b')} | character\n\n## @identity\n- same: [[{T('a')}]] = [[{T('b')}]]\n"
    )
    checker = Checker(work)
    checker.check(V1, "01")
    assert checker.check(V1, "02").problems == []


# --- R4 -----------------------------------------------------------------------------------------


def test_no_problem_holds_the_refused_name(tmp_path: Path):
    """Every code of this file, in one extract: no problem line holds a test token."""
    work = Work(tmp_path)
    late = T("r", volume=V3)
    work.cast({late: []})
    work.chapter(V1, "01", "Nobody is named here.", voices=(T("v"), T("w")))
    work.extract(
        V1,
        "01",
        f"## {late} | character\nvoice: {T('v')}; {T('x')}\n"
        f"- fact: one\n  quote: three {T('q')}\n\n"
        f"## {T('b')} | place\n\n## {T('e')} | event\n\n"
        f"## @chapter\nunnamed: {T('v')}\n",
    )
    added = Checker(work).check(V1, "01")
    codes = {p.code for p in added.problems}
    assert codes >= {
        "name_from_cast",
        "name_not_in_text",
        "bad_quote",
        "voice_twice",
        "voice_unknown",
        "voice_without_note",
    }
    for rendered in [p.render() for p in added.problems]:
        assert not found_tokens(rendered), rendered
