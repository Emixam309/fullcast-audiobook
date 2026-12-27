"""The book around the encoding: chapters and their times, titles, tags, cover, archives."""

import dataclasses
import os

import pytest

from fullcast.assembly import m4b
from fullcast.assembly.chapter import AssemblyError, assemble_chapter, chapter_path
from fullcast.project import Project
from plan_builder import english_work, narr, plan_of, quote
from take_builder import store_plan

SEGMENTS = (narr("0001", 0, "The orchard was white."), quote("0002", 1, '"You are late."'))


@pytest.fixture
def work(tmp_path):
    project = english_work(tmp_path)
    plans = [plan_of(project, *SEGMENTS, chapter=c) for c in ("01", "02")]
    for plan in plans:
        store_plan(project.root, plan)
        assemble_chapter(plan, project.root, relisten=False)
    return project, plans


def test_chapter_marks_follow_the_timelines_with_the_gap_between(work):
    project, plans = work
    item = m4b.book_item(project, "vol01", plans)
    seconds = [m4b.chapter_seconds(project, "vol01", p.chapter) for p in plans]
    first, second = item.chapters
    assert (first.start_ms, first.end_ms) == (0, round(seconds[0] * 1000))
    assert second.start_ms == round((seconds[0] + m4b.GAP_SECONDS) * 1000)
    assert second.end_ms == round((seconds[0] + m4b.GAP_SECONDS + seconds[1]) * 1000)
    assert [c.title for c in item.chapters] == ["Chapter 1", "Chapter 2"]  # no chapters.toml
    assert item.inputs == tuple(str(chapter_path(project.root, "vol01", c)) for c in ("01", "02"))
    assert item.output == "build/m4b/vol01.m4b.part" and item.language == "eng"
    assert item.work.startswith("build/private/")  # chapter titles are story text
    tags = dict((t.key, t.value) for t in item.tags)
    assert tags["album"] == "Orchard" and tags["title"] == "Orchard - vol01"
    assert tags["genre"] == "Audiobook" and tags["track"] == "1"
    assert item.cover is None


def test_a_work_of_several_volumes_names_its_series_and_the_place_in_it(work):
    project, plans = work
    alone = m4b.book_item(project, "vol01", plans).tags
    assert "grouping" not in [t.key for t in alone]
    (project.text_dir / "vol02").mkdir(parents=True)
    tags = m4b.book_item(project, "vol01", plans).tags
    assert [(t.key, t.value) for t in tags if t not in alone] == [("grouping", "Orchard #1")]
    assert m4b.series_tag(project, "vol02").value == "Orchard #2"


def test_a_work_of_one_book_names_no_volume(work, tmp_path):
    project, plans = work
    project = dataclasses.replace(project, single_volume=True, output_dir=tmp_path / "library")
    tags = dict((t.key, t.value) for t in m4b.book_item(project, "vol01", plans).tags)
    assert tags["title"] == tags["album"] == "Orchard"
    assert "track" not in tags and "grouping" not in tags
    assert m4b.library_path(project, "vol01").name == "Orchard.m4b"
    (project.text_dir / "vol02").mkdir(parents=True)  # a series from now on
    tags = dict((t.key, t.value) for t in m4b.book_tags(project, "vol01"))
    assert tags["title"] == "Orchard - vol01" and tags["track"] == "1"
    assert m4b.library_path(project, "vol01").name == "Orchard - vol01.m4b"


def test_titles_and_book_title_come_from_chapters_toml(work):
    project, plans = work
    folder = project.text_dir / "vol01"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "chapters.toml").write_text(
        'book_title = "The Glass Orchard"\n\n'
        '[[section]]\nnumber = "01"\ntitle = "Frost"\nkept = true\nfile = "01.txt"\n\n'
        '[[section]]\nnumber = "02"\ntitle = "Thaw"\nkept = true\nfile = "02.txt"\n',
        encoding="utf-8",
    )
    item = m4b.book_item(project, "vol01", plans)
    assert [c.title for c in item.chapters] == ["Frost", "Thaw"]
    assert dict((t.key, t.value) for t in item.tags)["title"] == "The Glass Orchard"


def test_the_cover_is_found_by_volume(work):
    project, plans = work
    (project.root / "covers").mkdir()
    assert m4b.find_cover(project, "vol01") is None
    (project.root / "covers" / "vol01.png").write_bytes(b"png")
    assert m4b.find_cover(project, "vol01") == project.root / "covers" / "vol01.png"
    assert m4b.book_item(project, "vol01", plans).cover == "covers/vol01.png"


def test_a_chapter_not_assembled_from_the_current_takes_is_refused(work):
    project, plans = work
    first = plans[0]
    retaken = type(first)(first.volume, first.chapter, first.takes[:1])
    with pytest.raises(AssemblyError, match="not assembled from the current takes"):
        m4b.book_item(project, "vol01", [retaken, plans[1]])
    chapter_path(project.root, "vol01", "02").unlink()
    with pytest.raises(AssemblyError, match="do not match"):
        m4b.book_item(project, "vol01", plans)


def test_an_existing_book_is_archived_never_overwritten(tmp_path):
    final = tmp_path / "vol01.m4b"
    final.write_bytes(b"old")
    os.utime(final, (1_700_000_000, 1_700_000_000))
    for body in (b"new", b"newer"):
        part = tmp_path / "vol01.m4b.part"
        part.write_bytes(body)
        m4b.install(part, final)
    archived = sorted((tmp_path / "archive").iterdir())
    assert sorted(p.read_bytes() for p in archived) == [b"new", b"old"]
    assert all(p.suffix == ".m4b" for p in archived)
    assert final.read_bytes() == b"newer"
    assert not part.exists()


def test_two_archives_with_the_same_time_keep_both(tmp_path):
    final = tmp_path / "vol01.m4b"
    for body in (b"one", b"two", b"three"):
        if final.exists():
            os.utime(final, (1_700_000_000, 1_700_000_000))
        part = tmp_path / "x.part"
        part.write_bytes(body)
        m4b.install(part, final)
    assert sorted(p.read_bytes() for p in (tmp_path / "archive").iterdir()) == [b"one", b"two"]


def test_the_library_copy_is_named_after_the_work_and_archives_the_old_one(tmp_path):
    project = english_work(tmp_path)
    config = project.config_path
    library = tmp_path / "library"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            '# output_dir = "../library"', f'output_dir = "{library.as_posix()}"'
        ),
        encoding="utf-8",
    )
    project = Project.load(project.root)
    book = project.root / "build" / "m4b" / "vol01.m4b"
    book.parent.mkdir(parents=True)
    book.write_bytes(b"first")
    dest, archived = m4b.copy_to_library(project, "vol01", book)
    assert dest == library / "Orchard - vol01.m4b" and archived is None
    book.write_bytes(b"second")
    dest, archived = m4b.copy_to_library(project, "vol01", book)
    assert dest.read_bytes() == b"second" and archived.read_bytes() == b"first"
    assert archived.parent == library / "archive"


def test_the_library_copy_follows_the_name_pattern(tmp_path):
    project = english_work(tmp_path)
    library = tmp_path / "library"
    pattern = "Volume {number:02d}/{title} - Volume {number:02d}.m4b"
    project = dataclasses.replace(project, output_dir=library, output_name=pattern)
    book = tmp_path / "book.m4b"
    book.write_bytes(b"first")
    dest, archived = m4b.copy_to_library(project, "vol07", book)
    assert dest == library / "Volume 07" / "Orchard - Volume 07.m4b" and archived is None
    book.write_bytes(b"second")
    dest, archived = m4b.copy_to_library(project, "vol07", book)
    assert dest.read_bytes() == b"second" and archived.read_bytes() == b"first"
    assert archived.parent == library / "archive"
    assert archived.name.startswith("Orchard - Volume 07.")


def test_a_title_becomes_a_safe_file_name():
    assert m4b.safe_name('A: "B"/C?') == "A B C"


def test_a_book_the_same_as_the_one_in_place_is_not_archived(tmp_path):
    final = tmp_path / "vol01.m4b"
    final.write_bytes(b"book")
    stamp = final.stat().st_mtime_ns
    part = tmp_path / "vol01.m4b.part"
    part.write_bytes(b"book")
    assert m4b.install(part, final) is None
    assert not part.exists() and final.stat().st_mtime_ns == stamp
    assert not (tmp_path / "archive").exists()
