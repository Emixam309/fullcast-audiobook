"""Lexicon checks: forms a rule misses, wrong elisions, drop caps. Invented French text."""

from fullcast.annotation.lexicon_checks import LexiconChecker, fold
from fullcast.annotation.model import Annotation, Segment
from fullcast.languages import get_language
from fullcast.text.lexicon import Lexicon

FR = get_language("fr")


def annotation(*texts, kinds=None, paras=None) -> Annotation:
    segments = []
    for n, text in enumerate(texts):
        kind = kinds[n] if kinds else "narr"
        para = paras[n] if paras else n + 1
        voice = "narrator" if kind == "narr" else "Odile"
        segments.append(Segment(f"{n + 1:04d}", para, kind, text, voice=voice, family="calm"))
    return Annotation("vol01", "03", "fr", "x", tuple(segments))


def run(rules: str, *texts, language=FR, **kw):
    checker = LexiconChecker(Lexicon.parse(rules), language)
    return checker.findings(annotation(*texts, **kw))


def codes(findings):
    return [(f.check, f.where) for f in findings]


def test_fold_keeps_the_length_and_drops_accents():
    assert fold("Éloïse, çà") == "Eloise, ca"
    assert len(fold("œuvre")) == len("œuvre")


def test_a_form_with_an_accent_or_another_case_is_a_variant():
    found = run("\\bEloise\\b\tÉ-lo-ize\n", "Éloïse arriva. Puis ELOISE cria.")
    assert codes(found) == [("variant", "03/0001"), ("variant", "03/0001")]
    assert "Éloïse" in found[0].details and "ELOISE" in found[1].details


def test_the_same_form_twice_in_a_chapter_is_one_finding_with_a_count():
    found = run("\\bEloise\\b\tÉ-lo-ize\n", "Éloïse vint.", "Éloïse partit.")
    assert [(f.check, f.count) for f in found] == [("variant", 2)]


def test_span_covered_by_another_rule():
    # "Éloïse" has its own rule: the accentless one need not catch it
    rules = "\\bÉloïse\\b\tÉ-lo-ize\n\\bEloise\\b\tÉ-lo-ize\n"
    assert run(rules, "Éloïse vint.") == []


def test_form_already_as_the_rule_wants_it():
    # the rule writes the accent the text already has
    assert run("\\bTreant\\b\tTréant\n", "Le Tréant dormait.") == []


def test_lowercase_common_word_against_a_proper_name_rule():
    # "rose" the flower is not "Rose" the character
    assert run("\\bRose\\b\tRoze\n", "Une rose fanée.") == []
    assert codes(run("\\brose\\b\troze\n", "Une Rose fanée.")) == [("variant", "03/0001")]


def test_a_replacement_that_breaks_an_elision():
    found = run("\\buniversité\\b\tfaculté\n", "Il entra dans l’université.")
    assert codes(found) == [("elision", "03/0001")]
    assert "l’faculté" in found[0].details


def test_elision_is_judged_on_the_text_left_by_the_rules_before():
    # the first rule makes "la Lune", the second turns it into "la Ombre"
    rules = "\\bAstre\\b\tLune\n\\bLune\\b\tOmbre\n"
    found = run(rules, "Il vit la Astre.")
    assert [f.check for f in found] == ["elision"] and "la Ombre" in found[0].details


def test_rule_that_supplies_its_own_article():
    assert run("\\bl’Ancien\\b\tle Doyen\n", "Il parla à l’Ancien.") == []


def test_elision_check_is_skipped_for_a_language_without_rules():
    found = run("\\buniversity\\b\tfaculty\n", "Into l’university.", language=get_language("en"))
    assert [f.check for f in found] == []


def test_narration_starting_in_capitals():
    found = run("\\bOdile\\b\tO-dile\n", "Heading", "ODILE SUIVIT le chemin.", paras=[0, 1])
    assert codes(found) == [("capitals", "03/0002")]


def test_capitals_name_headings_and_numbers_in_letters():
    # "NAME: ..." (a character sheet) and "II." are written that way on purpose
    found = run("x\ty\n", "Heading", "ODILE : seize ans.", "II. Le retour", paras=[0, 1, 2])
    assert found == []


def test_capitals_shouts_inside_quotes():
    # words spoken without quotation marks (made a quote by the annotator) start in capitals
    found = run("x\ty\n", "Heading", "ARRÊTE TOUT ! ", kinds=["narr", "quote"], paras=[0, 1])
    assert found == []
    assert codes(run("x\ty\n", "Heading", "ARRÊTE TOUT ! ", paras=[0, 1])) == [
        ("capitals", "03/0002")
    ]


def test_capitals_chapter_heading_is_not_a_drop_cap():
    assert run("x\ty\n", "PROLOGUE", paras=[0]) == []


def test_nothing_without_rules():
    assert run("", "ODILE SUIVIT Éloïse.", paras=[1]) == []


def test_ignored_segments_are_not_checked():
    segments = (
        Segment("0001", 1, "narr", "Éloïse vint.", voice="narrator", family="calm", ignore=True),
    )
    checker = LexiconChecker(Lexicon.parse("\\bEloise\\b\tÉ\n"), FR)
    assert checker.findings(Annotation("vol01", "03", "fr", "x", segments)) == []


def test_keys_name_the_rule_and_the_form_not_the_place():
    one = run("\\bEloise\\b\tÉ-lo-ize\n", "Éloïse vint.")
    two = run("\\bEloise\\b\tÉ-lo-ize\n", "Rien.", "Puis Éloïse vint.")
    assert one[0].key == two[0].key


def test_a_leading_inline_flag_does_not_hide_a_rule_for_a_name():
    # "(?s)Rose" is about the name Rose: the flower stays silent
    assert run("(?s)Rose\tRoze\n", "Une rose fanée.") == []
    assert codes(run("(?s)rose\troze\n", "Une Rose fanée.")) == [("variant", "03/0001")]
    assert run("(?i:R)ose\tRoze\n", "Une rôse fanée.") == []


def test_a_slow_rule_is_named_by_its_line():
    ticks = iter(range(0, 10_000, 2))  # every reading of the clock: two seconds later
    checker = LexiconChecker(
        Lexicon.parse("fast\tx\n\\bOdile\\b\ty\n"), FR, clock=lambda: next(ticks)
    )
    checker.findings(annotation("Odile vint."))
    assert [line for _, line, _ in checker.slow_rules()] == [1, 2]
    assert LexiconChecker(Lexicon.parse("a\tb\n"), FR).slow_rules() == []


def test_rules_that_differ_only_by_punctuation_stay_two_findings():
    # same letters, different expressions: [Ee]loise and (?:E|e)loise
    found = run("[Ee]loise\tÉ-lo-ize\n(?:E|e)loise\tÉ-lo-ize\n", "Éloïse vint.")
    assert len(found) == 2 and found[0].key != found[1].key


def test_keys_of_punctuation_alone_do_not_collide():
    from fullcast.annotation.findings import finding_key

    assert finding_key("name", "Ilse", "!!!") != finding_key("name", "Ilse", "?")
    assert finding_key("name", "Ilse", "…") != finding_key("name", "Ilse", "")
    # spacing still does not count
    assert finding_key("name", "Ilse", "! !") == finding_key("name", "Ilse", "!  !")
