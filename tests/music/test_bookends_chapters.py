"""``fullcast music bookends VOL``: the bookend chapters written from ``music/bookends.toml``."""

from __future__ import annotations

import dataclasses
import json
import shutil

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


def test_the_default_announcement_of_a_work_of_one_book_is_its_title_alone(project):
    project = volume(project)
    path = project.root / "music" / "bookends.toml"
    kept = [line for line in path.read_text("utf-8").splitlines() if "announce" not in line]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    said = [spoken_lines(p, "vol01")["opening"]
            for p in (project, dataclasses.replace(project, single_volume=True))]  # fmt: skip
    assert said == [[project.title, "Volume 1"], [project.title]]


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


def edit(project, old, new):
    path = paths.bookends_path(project)
    text = path.read_text("utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def everything(project):
    plans = (project.root / "music" / "plans" / "vol01").iterdir()
    return files(project) | {p: p.read_bytes() for p in plans}


def retouched(project):
    """The bookends of vol01 written, then the tone of a credit changed by hand."""
    project = volume(project)
    assert bookends(project) == 0
    annotation = project.annotations_dir / "vol01" / "92.json"
    annotation.write_text(annotation.read_text("utf-8").replace('"calm"', '"joy"'), "utf-8")
    return project, annotation


def test_a_bookend_as_written_follows_the_file_without_force(project):
    project = volume(project)
    assert bookends(project) == 0
    (project.annotations_dir / "vol01" / "91.json").unlink()  # the text alone is still ours
    shutil.rmtree(project.root / "build", ignore_errors=True)
    edit(project, "Made with fullcast.", "Made with care.")
    assert bookends(project) == 0
    assert (project.text_dir / "vol01" / "92.txt").read_text("utf-8").startswith("Made with care.")
    assert (project.annotations_dir / "vol01" / "91.json").is_file()


def test_a_retouched_bookend_is_kept_while_its_lines_do_not_change(project, capsys):
    project, annotation = retouched(project)
    before = annotation.read_bytes()
    written = paths.bookends_written_path(project, "vol01").read_bytes()
    shutil.rmtree(project.root / "build", ignore_errors=True)
    edit(project, 'ending_track = "t0002"', 'ending_track = "t0002"\nending_vocal_free = [[1, 9]]')
    capsys.readouterr()
    assert bookends(project) == 0
    assert "annotations/vol01/92.json: retouched by hand, kept" in capsys.readouterr().out
    assert annotation.read_bytes() == before
    assert paths.bookends_written_path(project, "vol01").read_bytes() == written
    plan = json.loads(paths.bookends_plan_path(project, "vol01").read_text("utf-8"))
    assert plan["parts"][-1]["vocal_free"] == [[1.0, 9.0]]


def test_a_retouched_bookend_whose_lines_change_is_refused_unless_forced(project, capsys):
    project, annotation = retouched(project)
    edit(project, "Made with fullcast.", "Made with care.")
    before = everything(project)
    capsys.readouterr()
    assert bookends(project) != 0
    said = capsys.readouterr().err
    assert "annotations/vol01/92.json" in said and "text/vol01" not in said
    assert everything(project) == before
    force = ["music", "bookends", "vol01", "--force", "--project", str(project.root)]
    assert cli.main(force) == 0
    assert '"joy"' not in annotation.read_text("utf-8")
    edit(project, "Made with care.", "Made again.")
    assert bookends(project) == 0  # --force took the digest again


def test_force_writes_over_the_refused_bookends_only(project, capsys):
    project, ending = retouched(project)
    opening = project.annotations_dir / "vol01" / "90.json"
    as_written = opening.read_bytes()
    opening.write_text(opening.read_text("utf-8").replace('"calm"', '"joy"'), "utf-8")
    mine = opening.read_bytes()
    edit(project, "Made with fullcast.", "Made with care.")  # the ending alone changes
    capsys.readouterr()
    assert bookends(project) != 0
    said = capsys.readouterr().err
    assert "vol01/92.json" in said and "vol01/90" not in said
    force = ["music", "bookends", "vol01", "--force", "--project", str(project.root)]
    assert cli.main(force) == 0
    assert "annotations/vol01/90.json: retouched by hand, kept" in capsys.readouterr().out
    assert opening.read_bytes() == mine and '"joy"' not in ending.read_text("utf-8")
    opening.unlink()  # both files deleted: the way back to what bookends.toml gives
    (project.text_dir / "vol01" / "90.txt").unlink()
    assert bookends(project) == 0
    assert opening.read_bytes() == as_written
    assert (project.text_dir / "vol01" / "90.txt").is_file()


def test_bookends_written_before_the_digests_were_kept(project):
    project, annotation = retouched(project)
    written = paths.bookends_written_path(project, "vol01")
    prints = written.read_bytes()
    written.unlink()
    before = everything(project)
    assert bookends(project) != 0  # nothing says who wrote it, and it differs
    assert everything(project) == before
    annotation.write_text(annotation.read_text("utf-8").replace('"joy"', '"calm"'), "utf-8")
    assert bookends(project) == 0  # as it would be written: its digest is taken
    assert written.read_bytes() == prints


# -- the lines of the ending ----------------------------------------------------------------

FULL = """\
format = 1
[credits]
lines = ["Written by nobody."]
voices_heading = ["The voices:"]
voices_per_line = 3
closing_lines = ["All synthetic.", "Unofficial."]
[credits.voices]
A = "A by Ann."
B = "B by Bea."
C = "C by Cid."
D = "D by Dan."
E = "E by Eve."
[vol01]
quote_chapter = "91"
quote = ["No river runs twice.", "The Book of Mills", "Ada Example."]
ending_chapter = "92"
ending_track = "t0002"
"""


def full_volume(project, more="", voices="ABCDE"):
    project = volume(project, text=FULL + more)
    for number, voice in enumerate(voices, 1):  # each heard in one chapter
        write_annotation(project, ["0001"], "vol01", f"{number:02d}", voice=voice)
    sections = [(f"{n:02d}", f"Part {n}", True) for n in range(1, len(voices) + 1)]
    write_sections(project, "vol01", *sections)
    return project


def ending_part(project):
    plan = json.loads(paths.bookends_plan_path(project, "vol01").read_text("utf-8"))
    return next(p for p in plan["parts"] if p["kind"] == "ending")


def test_the_ending_in_its_full_order(project):
    project = full_volume(project)
    assert spoken_lines(project, "vol01")["ending"] == [
        "Written by nobody.", "The voices:", "A by Ann. B by Bea. C by Cid.",
        "D by Dan. E by Eve.", "All synthetic.", "Unofficial."]  # fmt: skip
    assert bookends(project) == 0
    assert ending_part(project)["together"] == [1, 3]
    quote = load_annotation(project.annotations_dir / "vol01" / "91.json")
    assert [s.text for s in quote.segments] == [
        "No river runs twice.", "The Book of Mills", "Ada Example."]  # fmt: skip


def test_a_volume_replaces_the_lists_of_the_credits(project):
    more = ('credits_lines = ["The end of volume one.", "Music by Max."]\n'
            "credits_closing_lines = []\ncredits_voices_heading = []\n")  # fmt: skip
    project = full_volume(project, more)
    assert spoken_lines(project, "vol01")["ending"] == [
        "The end of volume one.", "Music by Max.", "A by Ann. B by Bea. C by Cid.",
        "D by Dan. E by Eve."]  # fmt: skip
    assert bookends(project) == 0
    assert "together" not in ending_part(project)  # no heading, nothing held


def test_the_heading_is_not_said_without_a_voice(project):
    project = full_volume(project, voices="XY")
    assert spoken_lines(project, "vol01")["ending"] == [
        "Written by nobody.", "All synthetic.", "Unofficial."]  # fmt: skip
