"""``fullcast assemble``: chapters from their takes, counts on screen."""

from fullcast import cli
from fullcast.engine import cache
from plan_builder import english_work, narr, plan_of, quote, tag, write_chapter
from take_builder import store_plan

SEGMENTS = (
    narr("0001", 0, "The orchard was white."),
    quote("0002", 1, '"You are late," '),
    tag("0003", 1, "said Ilse."),
)


def test_the_command_assembles_each_chapter_and_prints_counts(tmp_path, capsys):
    project = english_work(tmp_path)
    for chapter in ("01", "02"):
        store_plan(project.root, plan_of(project, *SEGMENTS, chapter=chapter))
    assert cli.main(["assemble", "vol01", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "vol01/01: 3 takes, 0:04.3" in out and "vol01/02: 3 takes" in out
    assert "1 extract(s) to relisten (tag 1); new chapter: listen to it whole" in out
    assert (project.root / "build" / "chapters" / "vol01" / "02.timeline.json").is_file()
    for take in SEGMENTS:
        assert take.text.strip() not in out


def test_one_chapter_can_be_asked_by_its_number(tmp_path, capsys):
    project = english_work(tmp_path)
    store_plan(project.root, plan_of(project, *SEGMENTS, chapter="01"))
    write_chapter(project, *SEGMENTS, chapter="02")  # not made: not asked
    assert cli.main(["assemble", "vol01", "1", "--project", str(project.root)]) == 0
    assert "vol01/02" not in capsys.readouterr().out


def test_a_chapter_with_takes_missing_fails_with_their_count(tmp_path, capsys):
    project = english_work(tmp_path, read_up_to="vol00")
    plan = plan_of(project, *SEGMENTS)
    store_plan(project.root, plan)
    cache.forget_take(cache.take_audio(project.root, plan.takes[0].key))
    assert cli.main(["assemble", "vol01", "--project", str(project.root)]) == 1
    err = capsys.readouterr().err
    assert "1 take(s) not made" in err and plan.takes[0].key not in err
