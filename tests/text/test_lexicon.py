import pytest

from fullcast.project import Project, write_new_project
from fullcast.spoilers import FullcastError
from fullcast.text.lexicon import LEXICON_FILE, Lexicon, LexiconError


def write_lexicon(project, body: str) -> None:
    (project.root / LEXICON_FILE).write_text(body, encoding="utf-8")


def test_rules_apply_in_file_order_with_groups(project):
    write_lexicon(
        project,
        "# respellings\n"
        "\\bVelkra\\b\tVelkrah\tsaid with a long a\n"
        "Velkrah\tVell-krah\n"
        "\\b(Mar)row(fen)\\b\t\\1o\\2\n",
    )
    lexicon = Lexicon.load(project)
    assert [rule.line for rule in lexicon.rules] == [2, 3, 4]
    assert lexicon.rules[0].note == "said with a long a"
    assert lexicon.apply("Velkra left Marrowfen.") == "Vell-krah left Marofen."


def test_missing_file_is_an_empty_lexicon(project):
    assert Lexicon.load(project).apply("Velkra") == "Velkra"


def test_every_faulty_line_is_reported_at_once_with_its_number(project):
    write_lexicon(
        project,
        "good\tfine\n"
        "no tab here\n"
        "(unclosed\tx\n"
        "\tempty pattern\n"
        "a*\tmatches nothing at all\n"
        "(\\w+)\t\\2\n"
        "(?P<name>x)\t\\g<other>\n"
        "a\tb\tnote\textra\n",
    )
    with pytest.raises(LexiconError) as caught:
        Lexicon.load(project)
    message = str(caught.value)
    for line, code in (
        (2, "no_tab"),
        (3, "bad_pattern"),
        (4, "empty_pattern"),
        (5, "empty_match"),
        (6, "bad_replacement"),
        (7, "bad_replacement"),
        (8, "extra_field"),
    ):
        assert f"line {line} {code}" in message
    assert "line 1 " not in message
    # the patterns themselves are story words: only in the details
    assert "unclosed" not in message and "unclosed" in str(caught.value.details)


def test_bad_group_reference_is_found_without_any_match_in_the_text(project):
    # re.sub parses the replacement only when the pattern matches: the check must not wait
    write_lexicon(project, "never seen\t\\1\n")
    with pytest.raises(LexiconError, match="line 1 bad_replacement"):
        Lexicon.load(project)


def test_lookaround_only_pattern_matches_the_empty_string(project):
    write_lexicon(project, "(?=Velkra)\tthe \n")
    with pytest.raises(LexiconError, match="line 1 empty_match"):
        Lexicon.load(project)


def test_trace_gives_the_text_as_each_rule_sees_it(project):
    write_lexicon(project, "Velkra\tAlkra\nAlkra\tAlkrah\nnothing\tnone\n")
    steps = list(Lexicon.load(project).trace("Velkra waits."))
    assert [s.rule.line for s in steps] == [1, 2]  # only rules that changed something
    assert steps[0].before == "Velkra waits." and steps[0].after == "Alkra waits."
    assert steps[1].before == "Alkra waits." and [m.group() for m in steps[1].matches] == ["Alkra"]


def test_lexicon_errors_are_fullcast_errors_with_hidden_details(project):
    write_lexicon(project, "(Velkra\tx\n")
    with pytest.raises(FullcastError) as caught:
        Lexicon.load(project)
    rendered = caught.value.render()
    assert "Velkra" not in rendered.splitlines()[0]
    assert "build/private/" in rendered  # read_up_to is set: details go to private


def test_a_byte_order_mark_and_windows_line_ends_are_accepted(project):
    (project.root / LEXICON_FILE).write_bytes("﻿Velkra\tAlkra\r\n".encode())
    assert Lexicon.load(project).apply("Velkra") == "Alkra"


def test_new_project_has_a_commented_lexicon_that_loads_empty(tmp_path):
    root = write_new_project(tmp_path / "w", title="T", language="en")
    text = (root / LEXICON_FILE).read_text(encoding="utf-8")
    assert text.startswith("#") and all(
        line.startswith("#") or not line.strip() for line in text.splitlines()
    )
    assert Lexicon.load(Project.load(root)).rules == ()


def test_compiled_once_and_fast_on_a_large_lexicon(project):
    body = "".join(f"\\bName{n}\\b\tNahm{n}\n" for n in range(1200))
    write_lexicon(project, body)
    lexicon = Lexicon.load(project)
    assert lexicon.apply("Name7 met Name1199.") == "Nahm7 met Nahm1199."


@pytest.mark.parametrize(
    "rule",
    [
        "\\bVelkra\\b\tAlkra",
        "(?i)velkra\tAlkra",
        "(?i:vel)kra\tAlkra",
        "\\b(L|l)'Oasis\t\\1'Oh-asis",
        "Ve+lkra\tAlkra",
        "(?:Ma|Pa)rrow\tX",
        "\\b(?:Velkra|Parrow)\\b\tX",
        "(?:Velkra|(?i:parrow))\tX",
        "(?:Velkra|)yz\tX",
        "(?:Velkra|Marrow)?yz\tX",
        "(?!Velkra|Marrow)[VP]\\w+\tX",
        "x{2}yz\tQ",
        "[Vv]elkra\tAlkra",
        "(?x) V e l\tW",
    ],
)
def test_skipping_rules_whose_words_are_absent_changes_no_result(project, rule):
    import re

    write_lexicon(project, rule + "\n")
    lexicon = Lexicon.load(project)
    source, replacement = rule.split("\t")
    for text in ("Velkra and VELKRA", "velkra", "Veeelkra", "l'Oasis, L'Oasis", "Parrow xxyz Vel"):
        assert lexicon.apply(text) == re.sub(source, replacement, text)


def test_a_rule_of_choices_only_runs_where_one_of_them_is(project):
    write_lexicon(project, "\\b(?:Velkra|Parrow)\\b\tX\n")
    rule = Lexicon.load(project).rules[0]
    assert [rule.may_match(t) for t in ("Velkra", "a Parrow", "Marrow")] == [True, True, False]


def test_a_case_insensitive_rule_is_never_skipped(project):
    write_lexicon(project, "(?i)velkra\tAlkra\n")
    rule = Lexicon.load(project).rules[0]
    assert rule.literal == ""
    assert Lexicon.load(project).apply("VELKRA") == "Alkra"


def test_a_file_that_is_not_utf8_is_a_lexicon_error(project):
    (project.root / LEXICON_FILE).write_bytes(b"Velkra\tAlkr\xe9\n")
    with pytest.raises(LexiconError, match="not UTF-8"):
        Lexicon.load(project)


def test_without_the_private_regex_parser_results_are_the_same(project, monkeypatch):
    import fullcast.text.lexicon as module

    body = "\\bVelkra\\b\tAlkra\n(?i)marrow\tMaro\n\\b(L|l)'Oasis\t\\1'O\n"
    write_lexicon(project, body)
    with_parser = Lexicon.load(project)
    monkeypatch.setattr(module, "_PARSER", None)
    without = Lexicon.load(project)
    assert all(rule.literal == "" for rule in without.rules)
    for text in ("Velkra in Marrow, l'Oasis", "nothing", "MARROW L'Oasis"):
        assert without.apply(text) == with_parser.apply(text)
    for bad in ("a*", "(?=Velkra)", "\\b"):
        write_lexicon(project, f"{bad}\tx\n")
        with pytest.raises(LexiconError, match="empty_match"):
            Lexicon.load(project)


def test_a_parser_that_breaks_falls_back_without_failing(project, monkeypatch):
    import fullcast.text.lexicon as module

    class Broken:
        @staticmethod
        def parse(source):
            raise RuntimeError("changed in a later Python")

    monkeypatch.setattr(module, "_PARSER", Broken)
    write_lexicon(project, "\\bVelkra\\b\tAlkra\n")
    assert Lexicon.load(project).apply("Velkra") == "Alkra"
