"""The plan as data: JSON round trip, worker message, needs, and the ``fullcast plan`` command."""

import json

import pytest

from fullcast import cli
from fullcast.engine.plan import Plan, PlanError, build_plan
from fullcast.engine.take import Take
from plan_builder import english_work, narr, plan_of, quote, tag, write_chapter


def sample_plan(tmp_path):
    project = english_work(tmp_path)
    return project, plan_of(
        project,
        narr("0001", 0, "Heading"),
        quote("0002", 1, '"You are late," '),
        tag("0003", 1, "said Ilse."),
        narr("0004", 2, "[note]", ignore=True),
    )


def test_a_plan_survives_a_json_round_trip(tmp_path):
    _, plan = sample_plan(tmp_path)
    text = json.dumps(plan.to_dict())
    assert Plan.from_dict(json.loads(text)) == plan


def test_a_take_with_an_unknown_field_is_refused():
    with pytest.raises(ValueError):
        Take.from_dict({"key": "x", "surprise": 1})


def test_iterating_a_plan_gives_its_takes_in_order(tmp_path):
    _, plan = sample_plan(tmp_path)
    assert list(plan) == list(plan.takes) and len(plan) == 3


def test_references_are_given_relative_to_the_project(tmp_path):
    _, plan = sample_plan(tmp_path)
    assert plan.takes[0].ref == "voices/narrator/calm.wav"
    assert plan.takes[1].ref_text == "Words of voices/ilse/calm.wav."


def test_a_take_converts_to_one_worker_message_with_all_its_seeds(tmp_path):
    from fullcast.engine.generate import worker_take
    from fullcast.engine.settings import PlanSettings

    _, plan = sample_plan(tmp_path)
    take = plan.takes[1]
    message = worker_take(take, PlanSettings())
    assert message.id == take.key and message.text == take.text
    assert message.output == f"build/takes/{take.key}.wav"
    assert message.reference == take.ref and message.reference_text == take.ref_text
    assert message.seeds == (42, 7, 3) and message.fallback_seeds == (11, 23, 57)
    assert (message.steps, message.cfg, message.lora) == (take.steps, take.cfg, None)
    # one way to build the message: the old one-seed form is gone
    assert not hasattr(take, "worker_fields")


def test_every_need_of_the_chapter_is_listed_in_one_error(tmp_path):
    project = english_work(tmp_path)
    (project.root / "voices" / "ilse" / "calm.wav").unlink()
    write_chapter(
        project,
        quote("0001", 1, '"Hello."'),
        quote("0002", 2, '"Hello."', voice="Nobody"),
        quote("0003", 3, '"Hello."', voice="Brann", family="joy"),
    )
    with pytest.raises(PlanError) as caught:
        build_plan(project, "vol01", "01")
    kinds = {need.kind for need in caught.value.needs}
    assert kinds == {"ref_file", "voice", "family"}


def test_the_plan_command_prints_counts(tmp_path, capsys):
    project, _ = sample_plan(tmp_path)
    code = cli.main(["plan", "vol01", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "3 take(s)" in out
    assert "steps 10: 1, 16: 2" in out
    assert "Ilse" in out  # voices are shown for a volume already read


def test_the_plan_command_shows_only_totals_past_read_up_to(tmp_path, capsys):
    project = english_work(tmp_path, read_up_to="vol00")
    write_chapter(project, quote("0001", 1, '"Hello there, Ilse."'))
    code = cli.main(["plan", "vol01", "01", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "1 take(s)" in out
    assert "Ilse" not in out and "Hello" not in out


def test_takes_grouped_by_step_count_once_per_key_in_first_use_order(tmp_path):
    from fullcast.engine.take import by_steps

    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Again."'),
        narr("0002", 2, "She waited."),
        quote("0003", 3, '"Again."'),
        quote("0004", 4, '"Now!"'),
    )
    groups = by_steps(plan)
    assert list(groups) == [10, 16, 25]
    assert [t.segment_ids for t in groups[10]] == [("0001",)]


def test_a_take_with_a_field_of_the_wrong_type_is_refused(tmp_path):
    _, plan = sample_plan(tmp_path)
    data = plan.takes[0].to_dict()
    for field, wrong in (
        ("steps", "10"),
        ("cfg", "2"),
        ("segment_ids", "0001"),
        ("ref_text", 3),
        ("timbre_only", 1),
        ("steps", True),
    ):
        with pytest.raises(ValueError):
            Take.from_dict({**data, field: wrong})
    assert Take.from_dict({**data, "cfg": 2}).cfg == 2.0


def test_needs_of_every_chapter_of_a_volume_come_in_one_error(tmp_path):
    from fullcast.engine.commands import plan_volume

    project = english_work(tmp_path)
    write_chapter(project, quote("0001", 1, '"Hello."', voice="Nobody"), chapter="01")
    write_chapter(project, quote("0001", 1, '"Hello."', voice="Brann", family="joy"), chapter="02")
    with pytest.raises(PlanError) as caught:
        plan_volume(project, "vol01")
    assert {need.kind for need in caught.value.needs} == {"voice", "family"}


def test_planning_a_chapter_that_does_not_exist_fails_clearly(tmp_path, capsys):
    project, _ = sample_plan(tmp_path)
    code = cli.main(["plan", "vol01", "07", "--project", str(project.root)])
    captured = capsys.readouterr()
    assert code == 1
    assert "07" in captured.err and "not a chapter to read" in captured.err
    assert "take(s)" not in captured.out


def test_planning_one_chapter_is_not_refused_for_the_needs_of_another(tmp_path, capsys):
    project = english_work(tmp_path)
    write_chapter(project, quote("0001", 1, '"Hello."'), chapter="01")
    write_chapter(project, quote("0001", 1, '"Hello."', voice="Nobody"), chapter="02")
    code = cli.main(["plan", "vol01", "01", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "1 chapter(s), 1 take(s)" in out
    assert cli.main(["plan", "vol01", "--project", str(project.root)]) == 1


def test_a_chapter_asked_without_its_leading_zero_is_planned(tmp_path, capsys):
    project, _ = sample_plan(tmp_path)
    code = cli.main(["plan", "vol01", "1", "--project", str(project.root)])
    assert code == 0
    assert "1 chapter(s), 3 take(s)" in capsys.readouterr().out
