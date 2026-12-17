"""Neighbours of one voice in one paragraph are read in one take, with the old exceptions."""

from plan_builder import english_work, narr, plan_of, quote, tag, unmerged


def ids(plan):
    return [take.segment_ids for take in plan]


def test_a_sentence_cut_without_a_change_of_voice_is_read_in_one_take(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        narr("0001", 0, "The gate was shut. "),
        narr("0002", 0, "Nobody came."),
    )
    assert ids(plan) == [("0001", "0002")]
    assert plan.takes[0].text == "The gate was shut. Nobody came."


def test_merged_take_keeps_the_emotion_of_the_longest_piece(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"No," ', family="calm"),
        quote("0002", 1, '"I will never open that gate again!"', family="anger"),
    )
    assert plan.takes[0].ref.endswith("anger.wav")


def test_merged_take_keeps_the_first_piece_when_the_later_is_not_longer(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"I will never open that gate again," ', family="anger"),
        quote("0002", 1, '"no."', family="calm"),
    )
    assert plan.takes[0].ref.endswith("anger.wav")


def test_other_voice_or_other_paragraph_is_never_merged(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Hello." '),
        quote("0002", 1, '"Hello."', voice="Brann"),
        quote("0003", 2, '"Again."', voice="Brann"),
    )
    assert ids(plan) == [("0001",), ("0002",), ("0003",)]


def test_a_scene_start_cuts_a_merge(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, narr("0001", 0, "Dusk. "), narr("0002", 0, "Dawn.", scene=True))
    assert ids(plan) == [("0001",), ("0002",)]


def test_a_wanted_pause_cuts_a_merge(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, narr("0001", 0, "Dusk. "), narr("0002", 0, "Dawn.", pause_before=2.0))
    assert ids(plan) == [("0001",), ("0002",)]


def test_another_forced_reference_cuts_a_merge(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"We buried him." '),
        quote("0002", 1, '"Under the old tree."', ref="grave"),
    )
    assert ids(plan) == [("0001",), ("0002",)]


def test_an_incantation_is_never_read_in_one_breath_with_a_plain_sentence(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Watch me first." '),
        quote("0002", 1, '"O winds of the north, gather!"', register="incantation"),
    )
    assert ids(plan) == [("0001",), ("0002",)]


def test_two_shouts_of_one_voice_are_merged(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Run!" ', register="shout"),
        quote("0002", 1, '"Now!"', register="shout"),
    )
    assert ids(plan) == [("0001", "0002")]


def test_an_ignored_line_between_two_pieces_keeps_them_apart(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        narr("0001", 0, "One. "),
        narr("0002", 0, "[note] ", ignore=True),
        narr("0003", 0, "Two."),
    )
    assert ids(plan) == [("0001",), ("0003",)]
    assert [(s.segment_ids, s.reason) for s in plan.skipped] == [(("0002",), "ignored")]


def test_a_chapter_that_must_not_merge_gives_one_take_per_segment(tmp_path):
    project = unmerged(english_work(tmp_path), "00")
    segments = (narr("0001", 0, "Book one. "), narr("0002", 0, "Read by A."))
    assert ids(plan_of(project, *segments, chapter="00")) == [("0001",), ("0002",)]
    assert ids(plan_of(project, *segments, chapter="01")) == [("0001", "0002")]


def test_unmerged_chapters_must_be_a_list_of_chapter_numbers(tmp_path):
    import pytest

    from fullcast.project import ConfigError

    with pytest.raises(ConfigError):
        unmerged(english_work(tmp_path), "opening")


def test_a_speech_tag_merged_with_the_narration_after_it_gets_no_carrier(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Come in," '),
        tag("0002", 1, "said Ilse. "),
        narr("0003", 1, "She opened the gate."),
    )
    assert ids(plan) == [("0001",), ("0002", "0003")]
    assert plan.takes[1].carrier == ""
