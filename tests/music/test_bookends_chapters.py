"""``fullcast music bookends VOL``: the bookend chapters written from ``music/bookends.toml``."""

from __future__ import annotations

import pytest

from fullcast import cli
from fullcast.annotation.model import load_annotation
from fullcast.music import paths
from fullcast.music.bookends import spoken_lines, text_chapters
from fullcast.project import Project
from music_builder import write_annotation, write_sections, write_settings, write_tracks

BOOKENDS = """\
format = 1
[credits]
lines = ["Made with fullcast."]
[credits.voices]
narrator = "Narration: Jane Sample"
Ilse = "Ilse: John Sample"
Nobody = "Nobody: Plantedname Sample"
[{volume}]
opening_chapter = "90"
quote_chapter = "91"
ending_chapter = "92"
opening_track = "t0001"
announce = ["The Mill, an invented work.", "Volume one."]
quote = "No river runs twice past the same mill."
ending_track = "t0002"
"""


def unmerged(project, chapters='"90", "91", "92"'):
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace(
        "# unmerged_chapters = []", f"unmerged_chapters = [{chapters}]"
    )
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def volume(project, name="vol01", text=BOOKENDS):
    """Two text chapters (Ilse speaks in 02), their sections, the bookends of ``name``."""
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    write_annotation(project, ["0001", "0002"], name, "01")
    write_annotation(project, ["0001"], name, "02", voice="Ilse")
    write_sections(project, name, ("01", "One", True), ("02", "Two", True))
    for chapter in ("01", "02"):
        (project.text_dir / name / f"{chapter}.txt").write_text("Words.\n", encoding="utf-8")
    paths.bookends_path(project).write_text(text.format(volume=name), encoding="utf-8")
    return unmerged(project)


def bookends(project, name="vol01"):
    return cli.main(["music", "bookends", name, "--project", str(project.root)])


def files(project, name="vol01"):
    found = [*(project.text_dir / name).iterdir(), *(project.annotations_dir / name).iterdir()]
    return {p: p.read_bytes() for p in found}


def test_the_three_chapters_are_written(project, capsys):
    project = volume(project)
    assert bookends(project) == 0
    assert (project.text_dir / "vol01" / "90.txt").read_text("utf-8") == (
        "The Mill, an invented work.\n\nVolume one.\n")  # fmt: skip
    assert (project.text_dir / "vol01" / "91.txt").read_text("utf-8") == (
        "No river runs twice past the same mill.\n")  # fmt: skip
    ending = load_annotation(project.annotations_dir / "vol01" / "92.json")
    assert [s.voice for s in ending.segments] == ["narrator"] * 3
    assert [s.para for s in ending.segments] == [0, 1, 2]
    table = (project.text_dir / "vol01" / "chapters.toml").read_text("utf-8")
    assert table.count('reason = "bookend"') == 3 and 'title = "Epigraph"' in table
    assert text_chapters(project, "vol01") == ["01", "02"]
    assert "90 (opening), 91 (quote), 92 (ending)" in capsys.readouterr().out


def test_the_credits_name_only_the_voices_heard_in_the_volume(project):
    project = volume(project)
    # the narrator says two segments, Ilse one; Nobody none
    assert spoken_lines(project, "vol01")["ending"] == [
        "Made with fullcast.", "Narration: Jane Sample", "Ilse: John Sample"]  # fmt: skip


def test_a_number_taken_by_the_book_is_refused(project, capsys):
    project = volume(project)
    write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True),
                   ("91", "Afterword", True))  # fmt: skip
    before = files(project)
    assert bookends(project) != 0
    assert "chapter(s) 91 of vol01 belong to the book" in capsys.readouterr().err
    assert files(project) == before


def test_a_bookend_read_with_merged_lines_is_refused_with_the_line_to_add(project, capsys):
    project = volume(project)
    config = project.config_path
    text = config.read_text("utf-8")
    config.write_text(text.replace('["90", "91", "92"]', '["90"]'), "utf-8")
    project = Project.load(project.root)
    before = files(project)
    assert bookends(project) != 0
    said = capsys.readouterr().err
    assert "91, 92" in said and "under [engine]" in said
    assert 'unmerged_chapters = ["90", "91", "92"]' in said
    assert files(project) == before
    assert 'unmerged_chapters = ["90"]' in config.read_text("utf-8")  # never written


def test_running_again_changes_no_byte(project):
    project = volume(project)
    assert bookends(project) == 0
    before = files(project)
    assert bookends(project) == 0
    assert files(project) == before


def test_past_the_boundary_the_screen_shows_numbers_and_paths(project, capsys):
    project = volume(project, "vol05")
    assert bookends(project, "vol05") == 0
    said = capsys.readouterr()
    out = said.out + said.err
    assert "Mill" not in out and "Sample" not in out and "Ilse" not in out
    assert "text/vol05/90.txt" in out


@pytest.mark.parametrize("missing", ["bookends", "part"])
def test_without_a_part_for_the_volume_nothing_is_written(project, missing):
    project = volume(project)
    if missing == "bookends":
        paths.bookends_path(project).unlink()
    else:
        paths.bookends_path(project).write_text("format = 1\n", "utf-8")
    before = files(project)
    assert bookends(project) == 0
    assert files(project) == before


def test_a_retouched_bookend_is_refused_then_written_over_with_force(project, capsys):
    project = volume(project)
    assert bookends(project) == 0
    annotation = project.annotations_dir / "vol01" / "92.json"
    retouched = annotation.read_text("utf-8").replace('"calm"', '"joy"')
    annotation.write_text(retouched, encoding="utf-8")
    before = files(project)
    capsys.readouterr()
    assert bookends(project) != 0
    assert "annotations/vol01/92.json" in capsys.readouterr().err
    assert files(project) == before
    assert cli.main(["music", "bookends", "vol01", "--force", "--project", str(project.root)]) == 0
    assert '"joy"' not in annotation.read_text("utf-8")
