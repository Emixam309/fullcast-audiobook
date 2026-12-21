"""The early start of the ending: ``placing.early_start``, and on the host (fake worker) the
last chapter of the text carrying it, the ending going on from it, the order of the
rendering, the gap before the ending and the check's warning."""

from __future__ import annotations

import json

from fullcast import cli
from fullcast.music import bookends, paths
from fullcast.music.check import RULES, check_volume
from fullcast.music.jobs import chapter_job
from fullcast.music.mixes import ending_continuation, gap_before, is_fresh, read_mix
from fullcast.music.placing import RATE, Limits, Placed, Placement, Take, Voice, early_start
from fullcast.music.render import render_volume
from fullcast.project import Project
from music_builder import (
    FakeSessions,
    write_annotation,
    write_decoded,
    write_sections,
    write_settings,
    write_tracks,
    write_voice,
)

S = RATE
LIMITS = Limits(anchor_tolerance=3 * S, min_gap=int(2.5 * S), relaunch_pause=3 * S,
                intro_max=10 * S, outro_max=10 * S)  # fmt: skip
VOICE = Voice(40 * S, (Take(0, 10 * S, ("a",)), Take(11 * S, 25 * S, ("b",)),
                       Take(26 * S, 40 * S, ("c",))))  # fmt: skip


def placement(*chains: tuple[int, int]) -> Placement:
    return Placement(0, VOICE.samples, 0, tuple(Placed(a, b, a, 0) for a, b in chains), ())


def test_the_ending_starts_in_the_pause_nearest_to_its_wanted_start():
    assert early_start(VOICE, placement(), 12 * S, LIMITS) == 26 * S  # 28 s wanted
    assert early_start(VOICE, placement(), 30 * S, LIMITS) == 10 * S  # 10 s wanted


def test_no_early_start_while_a_cue_still_sounds():
    assert early_start(VOICE, placement((0, 22 * S)), 12 * S, LIMITS) == 26 * S
    assert early_start(VOICE, placement((0, 24 * S)), 12 * S, LIMITS) is None


def test_no_early_start_when_asked_for_none():
    assert early_start(VOICE, placement(), 0, LIMITS) is None


# -- on the host ----------------------------------------------------------------------------

BOOKENDS = """\
format = 1
[credits]
lines = ["Made with fullcast."]
[vol01]
opening_chapter = "90"
ending_chapter = "92"
opening_track = "t0001"
opening_vocal_free = [[0.0, 12.4]]
announce = ["The Mill, an invented work."]
ending_track = "t0002"
ending_vocal_free = [[0.0, 8.0], [40.0, 50.0]]
ending_early_start_s = 12.0
"""
TWO_LINES = [(0, 2 * S, ["0001"]), (2 * S + S // 2, 5 * S, ["0002"])]
LAST = [(0, 10 * S, ["0001"]), (11 * S, 20 * S, ["0002"])]


class Events:
    def emit(self, kind, volume=None, **fields):
        pass


def early_volume(project, last=LAST) -> Project:
    """Two text chapters (02 assembled, without a plan), an opening and an ending assembled,
    an early start of 12 s."""
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S), ("t0002", 60.0, 60 * S))
    write_decoded(project, "t0001", "t0002")
    for chapter in ("01", "02"):
        write_annotation(project, ["0001", "0002"], "vol01", chapter)
        text = project.text_dir / "vol01" / f"{chapter}.txt"
        text.parent.mkdir(parents=True, exist_ok=True)
        text.write_text("Words.\n", encoding="utf-8")
    write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True))
    paths.bookends_path(project).write_text(BOOKENDS, encoding="utf-8")
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    text = text.replace("# unmerged_chapters = []", 'unmerged_chapters = ["90", "92"]')
    config.write_text(text, encoding="utf-8")
    project = Project.load(project.root)
    assert cli.main(["music", "bookends", "vol01", "--project", str(project.root)]) == 0
    for chapter in ("90", "92"):
        write_voice(project, TWO_LINES, rate=S, chapter=chapter)
    write_voice(project, last, rate=S, chapter="02")
    return project


def render(project, tmp_path, chapters=None):
    lines: list[str] = []
    fake = FakeSessions(tmp_path)
    report = render_volume(project, "vol01", chapters, open_session=fake, out=lines.append,
                           events=Events())  # fmt: skip
    jobs = [json.loads(i["job"]) for r in fake.requests("music_render")
            for i in r["params"]["items"]]  # fmt: skip
    return report, jobs, lines


def test_the_last_chapter_carries_the_start_of_the_ending(project, tmp_path):
    project = early_volume(project)
    job = chapter_job(project, "vol01", "02")  # a mix without a plan of its own
    assert job["chains"] == [] and job["ending_start"] == {"track": "t0002", "before_end_s": 12.0}
    report, jobs, _ = render(project, tmp_path)
    assert report.rendered == ("90", "02", "92")
    (cue,) = read_mix(project, "vol01", "02").cues
    assert (cue["kind"], cue["start_sample"], cue["track_to"]) == ("ending_start", 10 * S, 10 * S)
    assert ending_continuation(project, "vol01") == (10 * S, -20.0)
    ending = jobs[-1]
    assert (ending["kind"], ending["continue_from"], ending["continue_gain_db"]) == (
        "ending", 10 * S, -20.0)  # fmt: skip
    text = paths.bookends_path(project).read_text("utf-8")
    paths.bookends_path(project).write_text(text + "ending_gap_s = 1.5\n", encoding="utf-8")
    assert gap_before(project, "vol01", "92") == 0.0  # never a silence inside the song
    assert gap_before(project, "vol01", "90") == 2.0
    assert is_fresh(project, "vol01", "92")


def test_the_ending_is_mixed_again_when_the_last_chapter_changes(project, tmp_path):
    project = early_volume(project)
    render(project, tmp_path)
    write_voice(project, [(0, 8 * S, ["0001"]), (9 * S, 20 * S, ["0002"])], rate=S,
                chapter="02")  # fmt: skip
    report, jobs, _ = render(project, tmp_path / "again", chapters=["92"])
    assert report.rendered == ("02", "92")  # asked alone, the ending brings the last chapter
    assert jobs[-1]["continue_from"] == 12 * S
    again, _, _ = render(project, tmp_path / "third")
    assert again.rendered == () and set(again.kept) == {"02", "90", "92"}


def test_rule_early_start_impossible(project, tmp_path):
    assert RULES["early_start_impossible"] == "warning"
    project = early_volume(project, last=[(0, 20 * S, ["0001", "0002"])])  # no pause
    found = [f for f in check_volume(project, "vol01") if f.code == "early_start_impossible"]
    assert [(f.level, f.chapter) for f in found] == [("warning", "02")]
    assert "Mill" not in found[0].text and "t0002" not in found[0].text
    report, jobs, lines = render(project, tmp_path)
    assert report.rendered == ("90", "02", "92")  # a positive early start is no longer refused
    assert read_mix(project, "vol01", "02").warnings == ("early_start_impossible",)
    assert jobs[-1]["continue_from"] is None
    assert gap_before(project, "vol01", "92") == 0.0  # the default of ending_gap_s
    assert gap_before(project, "vol01", "90") == 2.0
    text = paths.bookends_path(project).read_text("utf-8")
    paths.bookends_path(project).write_text(text + "ending_gap_s = 1.5\n", encoding="utf-8")
    assert gap_before(project, "vol01", "92") == 1.5
    assert not bookends.is_stale(project, "vol01") and is_fresh(project, "vol01", "92")
    assert all("Mill" not in line for line in lines)
