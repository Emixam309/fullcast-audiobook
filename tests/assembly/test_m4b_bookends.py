"""book_item with the bookends: the book's order, their titles, a gap of 0 before the ending,
and the chapters whose voice sets the gain."""

import pytest

from fullcast.assembly import m4b
from fullcast.assembly.chapter import assemble_chapter, chapter_path
from plan_builder import english_work, narr, plan_of
from take_builder import store_plan

CHAPTERS = ("01", "02", "90", "92")


@pytest.fixture
def work(tmp_path):
    project = english_work(tmp_path)
    plans = {}
    for chapter in CHAPTERS:
        plan = plan_of(project, narr("0001", 0, "The orchard was white."), chapter=chapter)
        store_plan(project.root, plan)
        assemble_chapter(plan, project.root, relisten=False)
        plans[chapter] = plan
    return project, plans


def test_without_the_new_arguments_the_item_is_the_same(work):
    project, plans = work
    order = [plans[c] for c in CHAPTERS]
    assert m4b.book_item(project, "vol01", order) == m4b.book_item(
        project, "vol01", order, titles=None, gaps=None, measure=None
    )


def test_titles_gaps_and_measure_follow_the_book(work):
    project, plans = work
    order = [plans[c] for c in ("90", "01", "02", "92")]
    mixes = {c: m4b.MixEntry(project.root / f"{c}.mix.flac", 48000 * 3) for c in ("90", "92")}
    item = m4b.book_item(
        project, "vol01", order, mixes=mixes,
        titles={"90": "Opening", "92": "Credits"},
        gaps={"01": 2.0, "02": 2.0, "92": 0.0}, measure=["01", "02"],
    )  # fmt: skip
    assert [c.title for c in item.chapters] == ["Opening", "Chapter 1", "Chapter 2", "Credits"]
    assert item.gaps == (2.0, 2.0, 0.0)
    assert item.chapters[3].start_ms == item.chapters[2].end_ms  # no hole before the ending
    assert item.chapters[1].start_ms == item.chapters[0].end_ms + 2000
    voices = tuple(str(chapter_path(project.root, "vol01", c)) for c in ("01", "02"))
    assert item.measure_inputs == voices
    assert item.input_channels == (2, 1, 1, 2)
