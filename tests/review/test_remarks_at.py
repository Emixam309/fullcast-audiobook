"""``fullcast remarks at``: the take heard at an instant of the book, a remark left on it."""

import json
import os

import pytest

from book_builder import book_work, finished
from fullcast import cli
from fullcast.assembly import m4b
from fullcast.assembly.book_time import read_book
from fullcast.assembly.chapter import chapter_path, read_chapter
from fullcast.review.remarks import RemarkLog

STORY = ("Zq", "Ilse", "Brann", "narrator", "orchard", "Chapter")


@pytest.fixture
def project(tmp_path):
    project = book_work(tmp_path, chapters=("01", "02"))
    for volume in ("vol01", "vol03"):
        finished(project, read_book(project, volume).seconds, volume)
    return project


def at(project, *args):
    return cli.main(["remarks", "at", *args, "--project", str(project.root)])


def instant(project, volume, index):
    lines = [read_chapter(chapter_path(project.root, volume, c)) for c in ("01", "02")]
    take = lines[1].takes[index]
    return str(round(lines[0].samples / lines[0].rate + 2.0 + take.start + 0.5, 3)), take


def test_the_take_is_named_with_its_words_and_a_note_is_left_as_the_page_does(project, capsys):
    seconds, take = instant(project, "vol01", 2)
    assert at(project, "vol01", seconds, "--note", "Too fast.") == 0
    out = capsys.readouterr().out
    assert "chapter 02" in out and "take 3 of 6" in out and take.key in out
    assert "voice: Ilse" in out and 'text: "You are Zq late,"' in out
    assert "#/volume/vol01/takes/02" in out and "note:" not in out
    (remark,) = RemarkLog(project).records()
    assert remark["id"] in out
    assert {k: v for k, v in remark.items() if k not in ("id", "at", "done")} == {
        "volume": "vol01", "chapter": "02", "segment_id": take.segment_ids[0], "take": take.key,
        "mark": take.mark, "text": "Too fast."}  # fmt: skip


def test_a_note_keeps_why_its_take_is_not_certain(project, capsys):
    path = m4b.book_path(project, "vol01")
    os.utime(path, (1_600_000_000, 1_600_000_000))  # older than its chapters
    between = str(read_book(project, "vol01").chapters[0].end + 0.5)
    assert at(project, "vol01", between, "--note", "A click.") == 0
    RemarkLog(project).add("vol01", "01", "0002", "An older remark.")
    noted, plain = RemarkLog(project).records()
    assert noted["doubts"] == ["older_book", "approximate"] and "doubts" not in plain
    capsys.readouterr()
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    noted, plain = capsys.readouterr().out.splitlines()
    assert "[take not certain: the book was older than its chapters; the nearest one" in noted
    assert plain.endswith("vol01 01 0002: An older remark.")


def test_past_the_reading_ids_and_numbers_only_and_no_note(project, capsys):
    seconds, take = instant(project, "vol03", 2)
    assert at(project, "vol03", seconds) == 0
    seen = capsys.readouterr()
    assert "chapter 02" in seen.out and "take 3 of 6" in seen.out and take.key in seen.out
    assert at(project, "vol03", seconds, "--note", "Too fast.") == 1
    refused = capsys.readouterr()
    assert "past read_up_to" in refused.err and refused.out == ""
    assert not [word for word in STORY if word in seen.out + seen.err + refused.err]
    assert RemarkLog(project).records() == []


def test_an_instant_past_the_end_is_refused(project, capsys):
    assert at(project, "vol01", "9:00:00") == 1
    assert "past the end of the book" in capsys.readouterr().err
    assert json.dumps(RemarkLog(project).records()) == "[]"
