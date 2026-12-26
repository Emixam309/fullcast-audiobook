"""The book takes its bookends in the book's order (opening, quote, text, ending), whatever
their numbers, and leaves them out without music."""

import json

import pytest

from fullcast import cli, produce
from fullcast.music import paths
from fullcast.project import Project
from music_builder import write_decoded, write_sections, write_settings, write_tracks
from test_produce import book, engine, ran, run, work  # noqa: F401 - fixtures

BOOKENDS = (
    'format = 1\n[credits]\nlines = ["Made with fullcast."]\n'
    '[vol01]\nopening_chapter = "90"\nquote_chapter = "91"\nending_chapter = "92"\n'
    'opening_track = "t0001"\nending_track = "t0002"\nquote = "No mill runs twice."\n'
    "opening_vocal_free = [[0.0, 9.0]]\n"
)


def unmerged(project, *chapters):
    text = project.config_path.read_text(encoding="utf-8").replace(
        "# unmerged_chapters = []", f"unmerged_chapters = [{', '.join(map(json.dumps, chapters))}]"
    )
    project.config_path.write_text(text, encoding="utf-8")
    return Project.load(project.root)


@pytest.fixture
def bookended(work):  # noqa: F811
    write_sections(work, "vol01", ("01", "One", True), ("02", "Two", True))
    write_settings(work)
    write_tracks(work, ("t0001", 60.0, 60 * 48000), ("t0002", 60.0, 60 * 48000))
    write_decoded(work, "t0001", "t0002")
    paths.bookends_path(work).write_text(BOOKENDS, encoding="utf-8")
    project = unmerged(work, "90", "91", "92")
    assert cli.main(["music", "bookends", "vol01", "--project", str(project.root)]) == 0
    return project


def voice(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def test_only_the_bookends_have_music_the_book_is_stereo_in_the_book_order(bookended, engine):  # noqa: F811
    outcome = run(bookended, engine)
    assert "music" in ran(outcome) and "m4b" in ran(outcome)
    made = book(bookended)
    titles = [c["title"] for c in made["chapters"]]
    assert titles == ["Opening", "Epigraph", "One", "Two", "Credits"]
    assert made["channels"] == 2 and made["input_channels"] == [2, 1, 1, 1, 2]
    assert made["inputs"][0].endswith("vol01/90.mix.flac")
    assert made["inputs"][-1].endswith("vol01/92.mix.flac")
    assert [voice(p) for p in made["measure_inputs"]] == ["01.wav", "02.wav"]


def test_without_music_the_bookends_are_left_out_and_each_way_remakes_the_book(
    bookended,
    engine,  # noqa: F811
):
    run(bookended, engine)
    stereo = book(bookended)
    stamp = paths.mix_path(bookended, "vol01", "92").stat().st_mtime_ns
    lines = []
    assert ran(run(bookended, engine, lines, no_music=True)) == ["m4b", "copy"]
    mono = book(bookended)
    assert [c["title"] for c in mono["chapters"]] == ["One", "Two"]
    assert mono["channels"] == 1 and len(mono["inputs"]) == 2
    assert any("3 bookend chapter(s) left out of the book" in line for line in lines)
    assert stereo["measure_inputs"] == mono["inputs"]  # the same gain with and without music
    assert ran(run(bookended, engine)) == ["m4b", "copy"] and book(bookended)["channels"] == 2
    assert paths.mix_path(bookended, "vol01", "92").stat().st_mtime_ns == stamp


def test_a_stale_bookends_plan_stops_the_chain_at_music(bookended, engine):  # noqa: F811
    run(bookended, engine)
    text = BOOKENDS.replace("[[0.0, 9.0]]", "[[0.0, 8.0]]")
    paths.bookends_path(bookended).write_text(text, encoding="utf-8")
    progress = produce.Progress()
    with pytest.raises(Exception):  # noqa: B017 - the music error, rendered
        produce.produce(bookended, "vol01", session=engine.session, out=lambda s: None,
                        progress=progress)  # fmt: skip
    assert progress.step == "music"


def test_an_instant_in_an_opening_is_a_guess_among_the_chapters_as_the_book_lays_them(
    bookended,
    engine,  # noqa: F811
):
    from fullcast.assembly.book_time import read_book

    run(bookended, engine)
    marks = [(c["start_ms"], c["end_ms"]) for c in book(bookended)["chapters"]]
    found = read_book(bookended, "vol01")
    assert [c.name for c in found.chapters] == ["90", "91", "01", "02", "92"]
    assert [(round(c.start * 1000), round(c.end * 1000)) for c in found.chapters] == marks
    opening, text = found.at(0.1), found.at(found.chapters[2].voice_start + 0.1)
    assert opening.approximate and not opening.inside and opening.chapter == "90"
    assert not text.approximate and text.chapter == "01"


def test_the_bookends_without_a_music_plan_are_in_no_book(bookended, engine):  # noqa: F811
    from fullcast.assembly.book_time import read_book

    run(bookended, engine)
    paths.bookends_plan_path(bookended, "vol01").unlink()
    assert [c.name for c in read_book(bookended, "vol01").chapters] == ["01", "02"]
