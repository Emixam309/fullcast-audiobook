"""The bookends plan (``music/plans/<vol>/bookends.json``), the source of a bookend chapter, and
the check's rules on the bookends of a volume."""

from __future__ import annotations

import hashlib
import json

from fullcast import cli
from fullcast.music import bookends, paths
from fullcast.music.check import RULES, check_volume
from fullcast.music.mixes import chapter_print, chapter_source
from fullcast.project import Project
from music_builder import (
    cue,
    plan_data,
    write_annotation,
    write_plan,
    write_sections,
    write_settings,
    write_tracks,
)

BOOKENDS = """\
format = 1
[credits]
lines = ["Made with fullcast."]
[credits.voices]
narrator = "Narration: Jane Sample"
Ilse = "Ilse: John Sample"
Nobody = "Nobody: Plantedname Sample"
[vol01]
opening_chapter = "90"
quote_chapter = "91"
ending_chapter = "92"
opening_track = "t0001"
opening_vocal_free = [[0.0, 12.4]]
announce = ["The Mill, an invented work.", "Volume one."]
quote = "No river runs twice past the same mill."
ending_track = "t0002"
ending_vocal_free = [[0.0, 8.0], [95.0, 110.2]]
ending_early_start_s = 12.0
"""


def unmerged(project, chapters='"90", "91", "92"'):
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace(
        "# unmerged_chapters = []", f"unmerged_chapters = [{chapters}]"
    )
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def volume(project, text=BOOKENDS):
    """Two text chapters (Ilse speaks in 02), their sections, the bookends of vol01."""
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    write_annotation(project, ["0001", "0002"], "vol01", "01")
    write_annotation(project, ["0001"], "vol01", "02", voice="Ilse")
    write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True))
    for chapter in ("01", "02"):
        (project.text_dir / "vol01" / f"{chapter}.txt").write_text("Words.\n", encoding="utf-8")
    paths.bookends_path(project).write_text(text, encoding="utf-8")
    return unmerged(project)


def run(project, *more):
    return cli.main(["music", "bookends", "vol01", "--project", str(project.root), *more])


def edit(project, old, new):
    path = paths.bookends_path(project)
    path.write_text(path.read_text("utf-8").replace(old, new), encoding="utf-8")


def plan_file(project):
    return json.loads(paths.bookends_plan_path(project, "vol01").read_text("utf-8"))


def codes(project, chapters=None):
    return [f.code for f in check_volume(project, "vol01", chapters) if f.level == "error"]


# -- the plan -----------------------------------------------------------------------------------


def test_the_command_writes_the_plan_with_its_parts(project):
    project = volume(project)
    assert run(project) == 0
    plan = plan_file(project)
    assert (plan["format"], plan["volume"]) == (1, "vol01")
    assert plan["parts"] == [
        {"chapter": "90", "kind": "opening", "track": "t0001", "vocal_free": [[0.0, 12.4]]},
        {"chapter": "92", "kind": "ending", "track": "t0002",
         "vocal_free": [[0.0, 8.0], [95.0, 110.2]]},
        {"chapter": "02", "kind": "ending_start", "track": "t0002", "before_end_s": 12.0},
    ]  # fmt: skip
    assert plan["from_sha256"] == bookends.from_digest(project, "vol01")
    assert not bookends.is_stale(project, "vol01")
    text = paths.bookends_plan_path(project, "vol01").read_text("utf-8")
    assert "Mill" not in text and "Sample" not in text and "Ilse" not in text


def test_a_file_without_the_new_keys_gives_the_same_bytes_as_before(project):
    """Values computed before ``closing_lines`` and the other keys existed (3ee349a)."""
    project = volume(project)
    assert run(project) == 0
    assert plan_file(project)["from_sha256"] == (
        "222d1e515be51ed8b0b1e5eeecdd4332f45cd89e129c90e1424e6052d2b04c26")  # fmt: skip
    plan = paths.bookends_plan_path(project, "vol01").read_bytes()
    assert hashlib.sha256(plan).hexdigest() == (
        "4dc1dbb0fa4a9741f3d0ffc9f75701e389de3f195b0a0c63f6b94913c8395711")  # fmt: skip
    chapters = hashlib.sha256()
    for number in ("90", "91", "92"):
        chapters.update((project.text_dir / "vol01" / f"{number}.txt").read_bytes())
        chapters.update((project.annotations_dir / "vol01" / f"{number}.json").read_bytes())
    assert chapters.hexdigest() == (
        "329680cd51b51885d7c8a834b0dad8149ddd4cd294bb2d3fd7d71655eef7a674")  # fmt: skip


def test_each_new_key_counts_in_the_digest(project):
    project = volume(project)
    seen = {bookends.from_digest(project, "vol01")}
    for old, new in (
        ("[credits.voices]", 'closing_lines = ["The end."]\n[credits.voices]'),
        ("[credits.voices]", 'voices_heading = ["The voices:"]\n[credits.voices]'),
        ("[credits.voices]", "voices_per_line = 3\n[credits.voices]"),
        ("[vol01]", "[vol01]\ncredits_lines = []"),
        ("[vol01]", "[vol01]\ncredits_closing_lines = []"),
        ("[vol01]", "[vol01]\ncredits_voices_heading = []"),
        ('mill."', 'mill.", "Ada Example."]'),
    ):
        edit(project, old, new)
        if "Ada" in new:
            edit(project, 'quote = "No', 'quote = ["No')
        seen.add(bookends.from_digest(project, "vol01"))
    assert len(seen) == 8


def test_no_ending_start_without_an_early_start(project):
    project = volume(project, BOOKENDS.replace("ending_early_start_s = 12.0", ""))
    assert run(project) == 0
    assert [p["kind"] for p in plan_file(project)["parts"]] == ["opening", "ending"]


def test_running_again_after_the_chapters_are_written_keeps_the_digest(project):
    project = volume(project)
    before = bookends.from_digest(project, "vol01")
    assert run(project) == 0  # the bookend chapters are written: not chapters of the text
    assert plan_file(project)["from_sha256"] == before
    first = paths.bookends_plan_path(project, "vol01").read_bytes()
    assert run(project) == 0
    assert paths.bookends_plan_path(project, "vol01").read_bytes() == first


def test_the_plan_goes_stale_when_what_it_is_made_from_changes(project):
    project = volume(project)
    assert run(project) == 0
    for change in (
        lambda: edit(project, "Volume one.", "Volume One."),  # announce
        lambda: edit(project, "Made with fullcast.", "Made with care."),  # a credit line
        lambda: (write_annotation(project, ["0001"], "vol01", "03"),
                 write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True),
                                ("03", "Three", True))),  # a chapter added to the text
        lambda: write_annotation(project, ["0001"], "vol01", "01", voice="Nobody"),  # a voice
    ):  # fmt: skip
        change()
        assert bookends.is_stale(project, "vol01")
        assert run(project, "--force") == 0  # the lines said changed with it
        assert not bookends.is_stale(project, "vol01")


def test_a_refusal_of_the_chapters_writes_no_plan(project):
    project = volume(project)
    write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True),
                   ("91", "Afterword", True))  # fmt: skip
    assert run(project) != 0
    assert not paths.bookends_plan_path(project, "vol01").exists()


# -- the source ---------------------------------------------------------------------------------


def test_the_source_of_a_bookend_and_of_the_last_chapter_of_the_text(project):
    project = volume(project)
    assert run(project) == 0
    opening = chapter_source(project, "vol01", "90")
    assert opening is not None and opening.plan is None
    assert [p["kind"] for p in opening.parts] == ["opening"]
    write_plan(project, plan_data(cue(), chapter="02"), chapter="02")
    last = chapter_source(project, "vol01", "02")
    assert last is not None and last.plan is not None
    assert [p["kind"] for p in last.parts] == ["ending_start"]
    assert chapter_source(project, "vol01", "91") is None  # the quote: no part
    write_plan(project, plan_data(cue(), chapter="91"), chapter="91")
    quote = chapter_source(project, "vol01", "91")
    assert quote is not None and quote.parts == ()


def test_a_chapter_print_follows_its_own_part_only(project):
    project = volume(project)
    assert run(project) == 0
    opening, ending = chapter_print(project, "vol01", "90"), chapter_print(project, "vol01", "92")
    edit(project, "[[0.0, 8.0], [95.0, 110.2]]", "[[0.0, 9.0]]")
    assert run(project) == 0
    assert chapter_print(project, "vol01", "90") == opening
    assert chapter_print(project, "vol01", "92") != ending
    edit(project, "[[0.0, 12.4]]", "[[0.0, 10.0]]")
    assert run(project) == 0
    assert chapter_print(project, "vol01", "90") != opening


def test_no_source_once_the_volume_has_no_part(project):
    project = volume(project)
    assert run(project) == 0
    paths.bookends_path(project).write_text("format = 1\n", encoding="utf-8")
    assert chapter_source(project, "vol01", "90") is None


# -- the rules ----------------------------------------------------------------------------------


def test_rules_of_task_31():
    expected = ("bookends_plan_missing", "bookends_plan_stale", "bookend_chapter_taken",
                "bookend_not_unmerged", "bookend_track_unknown")  # fmt: skip
    assert {code: RULES[code] for code in expected} == dict.fromkeys(expected, "error")


def test_rule_bookends_plan_missing(project):
    project = volume(project)
    assert "bookends_plan_missing" in codes(project)
    assert "bookends_plan_missing" not in codes(project, [])  # nothing of the bookends asked
    assert run(project) == 0
    assert "bookends_plan_missing" not in codes(project)


def test_rule_bookends_plan_stale(project):
    project = volume(project)
    assert run(project) == 0
    assert "bookends_plan_stale" not in codes(project)
    edit(project, "Made with fullcast.", "Made with care.")
    (stale,) = [f for f in check_volume(project, "vol01") if f.code == "bookends_plan_stale"]
    assert "run fullcast music bookends vol01 again" in stale.text


def test_rule_bookend_chapter_taken(project):
    project = volume(project)
    assert run(project) == 0
    assert "bookend_chapter_taken" not in codes(project)  # written by the command: its own
    (project.text_dir / "vol01" / "91.txt").unlink()
    (project.annotations_dir / "vol01" / "91.json").unlink()
    write_annotation(project, ["0001"], "vol01", "91")  # the book's now
    found = [f for f in check_volume(project, "vol01") if f.code == "bookend_chapter_taken"]
    assert [f.chapter for f in found] == ["91"]


def test_rule_bookend_not_unmerged(project):
    project = volume(project)
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('["90", "91", "92"]', '["90"]'), "utf-8")
    project = Project.load(project.root)
    found = [f for f in check_volume(project, "vol01") if f.code == "bookend_not_unmerged"]
    assert [f.chapter for f in found] == ["91", "92"]


def test_rule_bookend_track_unknown(project):
    project = volume(project)
    edit(project, 'ending_track = "t0002"', 'ending_track = "t0009"')
    found = [f for f in check_volume(project, "vol01") if f.code == "bookend_track_unknown"]
    assert [(f.chapter, "t0009" in f.text) for f in found] == [("92", True)]
