"""A speech tag is generated behind the last words of the line before it, then cut off."""

import pytest

from fullcast.engine.carrier import carrier_words
from fullcast.languages import get_language
from plan_builder import english_work, narr, plan_of, quote, tag


def test_a_short_tag_alone_is_generated_behind_the_last_four_words_of_its_line(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"The gate froze again this morning," '),
        tag("0002", 1, "said Ilse."),
    )
    take = plan.takes[1]
    assert take.carrier == '"froze again this morning."'
    assert take.tag_text == "said Ilse."
    assert take.text == '"froze again this morning.", said Ilse.'
    assert take.original == '"froze again this morning.", said Ilse.'


def test_a_tag_starting_with_a_capital_follows_its_carrier_without_a_comma(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Wait!" '), tag("0002", 1, "Ilse frowned."))
    assert plan.takes[1].text == '"Wait!" Ilse frowned.'


def test_a_plain_take_has_no_carrier_and_its_text_is_its_own(tmp_path):
    project = english_work(tmp_path)
    take = plan_of(project, quote("0001", 1, '"Hello."')).takes[0]
    assert (take.carrier, take.tag_text) == ("", "")


def test_a_thought_in_brackets_after_a_line_is_not_a_tag(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Fine." '), tag("0002", 1, "(And the socks.)"))
    assert plan.takes[1].carrier == ""


def test_a_tag_that_starts_a_scene_has_no_carrier(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Fine." '), tag("0002", 1, "she said.", scene=True))
    assert plan.takes[1].carrier == ""


def test_a_tag_after_a_line_of_its_own_voice_has_no_carrier(tmp_path):
    project = english_work(tmp_path)
    # the pause keeps the two pieces apart: only the own-voice rule refuses the carrier
    plan = plan_of(
        project,
        quote("0001", 1, '"Fine," ', voice="Ilse"),
        tag("0002", 1, "I said.", voice="Ilse", pov="Ilse", pause_before=0.5),
    )
    assert [t.segment_ids for t in plan] == [("0001",), ("0002",)]
    assert plan.takes[1].carrier == ""


def test_a_tag_after_a_narrator_line_has_no_carrier(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Fine," ', voice="narrator"),
        tag("0002", 1, "I said.", voice="Ilse", pov="Ilse"),
    )
    assert plan.takes[1].carrier == ""


def test_a_tag_after_an_ignored_line_has_no_carrier(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Fine," ', ignore=True), tag("0002", 1, "she said."))
    assert plan.takes[0].carrier == ""


def test_a_carrier_never_holds_text_of_another_paragraph(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Fine."'), tag("0002", 2, "she said."))
    assert plan.takes[1].carrier == ""


def test_a_tag_read_by_a_pov_character_gets_a_carrier(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Who goes there," ', voice="Brann"),
        tag("0002", 1, "I stammered.", voice="Ilse", pov="Ilse"),
    )
    assert plan.takes[1].carrier == '"Who goes there."'


def test_the_carrier_takes_the_respelt_words_of_the_line(tmp_path):
    project = english_work(tmp_path)
    (project.root / "lexicon.tsv").write_text("\\bIlse\\b\tIlsa\n", encoding="utf-8")
    plan = plan_of(
        project, quote("0001", 1, '"Hush, Ilse," ', voice="Brann"), tag("0002", 1, "he said.")
    )
    assert plan.takes[1].carrier == '"Hush, Ilsa."'


def test_languages_without_spaces_carry_one_second_of_the_line():
    japanese = get_language("ja")
    # 8 characters per second for Japanese: the last 8 characters, end mark included
    assert carrier_words('"今日は寒い朝ですね、本当に。"', japanese) == "ですね、本当に。"


def test_a_tag_followed_by_a_very_short_narration_gets_a_carrier(tmp_path):
    # the short groups were the ones mumbled: "said Ilse. She smiled." is five words
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Come in," ', voice="Brann"),
        tag("0002", 1, "said Ilse. "),
        narr("0003", 1, "She smiled."),
    )
    assert plan.takes[1].segment_ids == ("0002", "0003")
    assert plan.takes[1].carrier == '"Come in."'


def test_a_run_short_enough_to_carry_is_measured_in_time_without_spaces():
    from fullcast.engine.carrier import is_short_run

    japanese = get_language("ja")
    assert is_short_run("と言った。", japanese)
    assert not is_short_run("と言った。" + "彼女は窓を開けて外を見た。" * 2, japanese)
    assert is_short_run("said Ilse. She smiled.", get_language("en"))
    assert not is_short_run("said Ilse. She smiled at him.", get_language("en"))


def test_pronounce_of_a_tag_applies_to_the_tag_only(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Ann is here," ', voice="Brann"),
        tag("0002", 1, "said Ann.", pronounce=(("Ann", "Anne"),)),
    )
    take = plan.takes[1]
    assert take.carrier == '"Ann is here."'
    assert take.tag_text == "said Anne."
    assert take.text == '"Ann is here.", said Anne.'


def test_the_lexicon_is_applied_once_to_the_carrier_and_once_to_the_tag(tmp_path):
    project = english_work(tmp_path)
    # a rule that would grow again if applied twice
    (project.root / "lexicon.tsv").write_text("\\bIlse\\b\tIlse-a\n", encoding="utf-8")
    plan = plan_of(
        project, quote("0001", 1, '"Come, Ilse," ', voice="Brann"), tag("0002", 1, "he said.")
    )
    take = plan.takes[1]
    assert take.carrier == '"Come, Ilse-a."'
    assert take.text == '"Come, Ilse-a.", he said.'
    assert take.text.startswith(take.carrier) and take.text.endswith(take.tag_text)


def test_the_carrier_is_said_as_its_line_with_the_line_own_pronounce(tmp_path):
    # the carrier must sound like the line it was cut from, or the cut finds other words
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Ask Ann," ', voice="Brann", pronounce=(("Ann", "Anne"),)),
        tag("0002", 1, "said Ilse."),
    )
    assert plan.takes[0].text == "Ask Anne."
    assert plan.takes[1].carrier == '"Ask Anne."'
    assert plan.takes[1].text == '"Ask Anne.", said Ilse.'


@pytest.mark.parametrize(
    "code, tag, comma",
    [
        ("en", "said Ilse.", True),
        ("en", "Ilse frowned.", False),
        ("ja", "とイルゼは言った。", False),
    ],
)
def test_the_tag_is_found_again_behind_its_carrier(code, tag, comma):
    # the audit judges a tag on its own book words; it cut the carrier off by hand, with an
    # assumption on its quotation marks, away from the code that writes them
    from fullcast.engine.carrier import tag_of, with_carrier

    language = get_language(code)
    original = with_carrier('"words of the line"', tag, language, comma)
    assert tag_of(original, language).lstrip(", ") == tag.lstrip(", ")


@pytest.mark.parametrize("mark", [";", ":", ","])
def test_a_tag_ending_on_a_pause_mark_is_sent_with_a_full_stop_alone(tmp_path, mark):
    # "said Ilse;." was sent to the engine: the stop was added after the book's mark
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"The gate froze again this morning," '),
        tag("0002", 1, f"said Ilse{mark}"),
    )
    take = plan.takes[1]
    assert take.tag_text == "said Ilse."
    assert take.text.endswith(", said Ilse.")
