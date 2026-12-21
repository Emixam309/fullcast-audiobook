"""A bookend chapter goes through ``fullcast check`` and ``produce`` like any other chapter:
first one written by hand, then those written by ``fullcast music bookends``."""

import json

from check_builder import Chapter
from fullcast.annotation.checks import check_volume
from fullcast.engine.commands import plan_volume
from fullcast.music import bookends, paths
from fullcast.project import Project
from music_builder import write_sections, write_settings, write_tracks
from test_produce import book, engine, ran, run, with_library, work  # noqa: F401 - fixtures

LINES = ("An invented opening.", "Volume one.", "Read by nobody.")


def unmerged(project, *chapters):
    config = project.config_path
    listed = ", ".join(json.dumps(c) for c in chapters)
    text = config.read_text(encoding="utf-8").replace(
        "# unmerged_chapters = []", f"unmerged_chapters = [{listed}]"
    )
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def takes_of(project, chapter):
    plans = {p.chapter: p for p in plan_volume(project, "vol01")}
    return len(plans[chapter].takes)


def produced(project, engine):  # noqa: F811
    outcome = run(project, engine)
    assert "assemble" in ran(outcome) and "m4b" in ran(outcome)
    return book(project)


def test_a_bookend_chapter_written_by_hand_is_checked_and_produced(work, engine):  # noqa: F811
    chapter = Chapter()
    for line in LINES:
        chapter.narration(line)
    chapter.write(work, "vol01", "90")
    write_sections(work, "vol01", ("01", "One", True), ("02", "Two", True), ("90", "Opening", True))
    project = unmerged(work, "90")
    assert check_volume(project, "vol01").errors == []
    assert takes_of(project, "90") == len(LINES)  # one take per line
    made = produced(project, engine)
    assert [c["title"] for c in made["chapters"]] == ["One", "Two", "Opening"]


def test_the_chapters_written_by_the_command_are_checked_and_produced(work, engine):  # noqa: F811
    write_sections(work, "vol01", ("01", "One", True), ("02", "Two", True))
    write_settings(work)
    write_tracks(work, ("t0001", 10.0, None), ("t0002", 10.0, None))
    paths.bookends_path(work).write_text(
        'format = 1\n[credits]\nlines = ["Made with fullcast."]\n'
        '[credits.voices]\nOdile = "Odile: Jane Sample"\nNobody = "Nobody: John Sample"\n'
        '[vol01]\nopening_chapter = "90"\nquote_chapter = "91"\nending_chapter = "92"\n'
        'opening_track = "t0001"\nending_track = "t0002"\n'
        'quote = ["No mill runs twice.", "The Book of Mills", "Ada Example."]\n',
        encoding="utf-8",
    )
    project = unmerged(work, "90", "91", "92")
    bookends.write_chapters(project, "vol01")
    assert check_volume(project, "vol01").errors == []
    assert takes_of(project, "90") == 2 and takes_of(project, "92") == 2
    assert takes_of(project, "91") == 3  # one take per line of the quote
    made = produced(project, engine)
    # no bookends plan, so no music: the bookends are left out of the book (task 34)
    assert [c["title"] for c in made["chapters"]] == ["One", "Two"]


def test_the_music_step_mixes_the_opening_and_the_ending(work, engine):  # noqa: F811
    from fullcast import cli
    from fullcast.music import mixes
    from music_builder import write_decoded

    write_sections(work, "vol01", ("01", "One", True), ("02", "Two", True))
    write_settings(work)
    write_tracks(work, ("t0001", 60.0, 60 * 48000), ("t0002", 60.0, 60 * 48000))
    write_decoded(work, "t0001", "t0002")
    paths.bookends_path(work).write_text(
        'format = 1\n[credits]\nlines = ["Made with fullcast."]\n'
        '[vol01]\nopening_chapter = "90"\nending_chapter = "92"\n'
        'opening_track = "t0001"\nending_track = "t0002"\nopening_vocal_free = [[0.0, 9.0]]\n',
        encoding="utf-8",
    )
    project = unmerged(work, "90", "92")
    assert cli.main(["music", "bookends", "vol01", "--project", str(project.root)]) == 0
    made = produced(project, engine)
    assert [c["title"] for c in made["chapters"]] == ["Opening", "One", "Two", "Credits"]
    assert mixes.read_mix(project, "vol01", "90").kind == "opening"
    assert mixes.read_mix(project, "vol01", "92").kind == "ending"
    assert made["input_channels"] == [2, 1, 1, 2]


def test_an_early_start_of_the_ending_goes_through_produce(work, engine):  # noqa: F811
    from fullcast import cli
    from fullcast.music import mixes
    from music_builder import write_decoded

    write_sections(work, "vol01", ("01", "One", True), ("02", "Two", True))
    write_settings(work)
    write_tracks(work, ("t0002", 60.0, 60 * 48000))
    write_decoded(work, "t0002")
    paths.bookends_path(work).write_text(
        'format = 1\n[credits]\nlines = ["Made with fullcast."]\n'
        '[vol01]\nending_chapter = "92"\nending_track = "t0002"\nending_early_start_s = 12.0\n',
        encoding="utf-8",
    )
    project = unmerged(work, "92")
    assert cli.main(["music", "bookends", "vol01", "--project", str(project.root)]) == 0
    made = produced(project, engine)
    assert [c["title"] for c in made["chapters"]] == ["One", "Two", "Credits"]
    last = mixes.read_mix(project, "vol01", "02")  # the last chapter, without a plan, is mixed
    assert last.kind == "chapter" and mixes.read_mix(project, "vol01", "92").kind == "ending"
    started = [c for c in last.cues if c["kind"] == "ending_start"]
    assert bool(started) != ("early_start_impossible" in last.warnings)
