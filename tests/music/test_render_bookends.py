"""``render_volume`` on a volume with bookends (fake worker): the opening and the ending are
rendered from their part of the bookends plan; a line past the track's end is refused."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.music import paths
from fullcast.music.check import RULES, check_volume
from fullcast.music.jobs import chapter_job
from fullcast.music.mixes import is_fresh, read_mix
from fullcast.music.paths import MusicError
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

S = 48000
BOOKENDS = """\
format = 1
[credits]
lines = ["Made with fullcast."]
[credits.voices]
narrator = "Narration: Jane Sample"
[vol01]
opening_chapter = "90"
quote_chapter = "91"
ending_chapter = "92"
opening_track = "t0001"
opening_vocal_free = [[0.0, 12.4]]
announce = ["The Mill, an invented work.", "Volume one."]
quote = "No river runs twice past the same mill."
ending_track = "t0002"
ending_vocal_free = [[0.0, 8.0], [40.0, 50.0]]
"""
TWO_LINES = [(0, 2 * S, ["0001"]), (2 * S + S // 2, 5 * S, ["0002"])]


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict]] = []

    def emit(self, kind, volume=None, **fields):
        self.seen.append((kind, fields))


def bookend_volume(project, ending_seconds: float = 60.0) -> Project:
    """Two text chapters, the bookends of vol01 written by the command, the opening and the
    ending assembled (two lines each), both tracks decoded."""
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S),
                 ("t0002", ending_seconds, round(ending_seconds * S)))  # fmt: skip
    write_decoded(project, "t0001", "t0002")
    for chapter in ("01", "02"):
        write_annotation(project, ["0001"], "vol01", chapter)
        (project.text_dir / "vol01" / f"{chapter}.txt").parent.mkdir(parents=True, exist_ok=True)
        (project.text_dir / "vol01" / f"{chapter}.txt").write_text("Words.\n", encoding="utf-8")
    write_sections(project, "vol01", ("01", "One", True), ("02", "Two", True))
    paths.bookends_path(project).write_text(BOOKENDS, encoding="utf-8")
    config = project.config_path
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "# unmerged_chapters = []", 'unmerged_chapters = ["90", "91", "92"]'
        ),
        encoding="utf-8",
    )
    project = Project.load(project.root)
    assert cli.main(["music", "bookends", "vol01", "--project", str(project.root)]) == 0
    for chapter in ("90", "92"):
        write_voice(project, TWO_LINES, rate=S, chapter=chapter)
    return project


def render(project, tmp_path, events=None):
    lines: list[str] = []
    fake = FakeSessions(tmp_path)
    report = render_volume(project, "vol01", None, open_session=fake, out=lines.append,
                           events=events or Events())  # fmt: skip
    return report, lines, fake


def test_the_opening_and_the_ending_are_rendered_from_their_part(project, tmp_path):
    project = bookend_volume(project)
    job = chapter_job(project, "vol01", "90")
    assert (job["kind"], job["voice_lufs"], job["continue_from"]) == ("opening", -22.0, None)
    assert job["voice"]["takes"] == [list(t[:2]) + [t[2]] for t in TWO_LINES]
    assert job["part"] == {"track": "t0001", "vocal_free": [[0.0, 12.4]]}
    report, lines, fake = render(project, tmp_path)
    assert report.rendered == ("90", "92")  # the quote has no part, the text no plan
    requests = fake.requests("music_render")
    kinds = [json.loads(i["job"])["kind"] for r in requests for i in r["params"]["items"]]
    assert kinds == ["opening", "ending"]
    opening = read_mix(project, "vol01", "90")
    assert (opening.kind, opening.samples, opening.voice_offset) == ("opening", 60 * S, 0)
    assert read_mix(project, "vol01", "92").kind == "ending"
    assert read_mix(project, "vol01", "91") is None
    assert is_fresh(project, "vol01", "90") and is_fresh(project, "vol01", "92")
    shown = "\n".join(lines)
    assert "Mill" not in shown and "Sample" not in shown and "narrator" not in shown
    again, _, _ = render(project, tmp_path)
    assert again.rendered == () and again.kept == ("90", "92")


def test_rule_bookend_line_overflow(project, tmp_path):
    project = bookend_volume(project, ending_seconds=4.0)
    assert RULES["bookend_line_overflow"] == "error"
    found = [f for f in check_volume(project, "vol01") if f.code == "bookend_line_overflow"]
    assert [(f.level, f.chapter, f.estimated) for f in found] == [("error", "92", False)]
    assert "Mill" not in found[0].text
    events = Events()
    with pytest.raises(MusicError):
        render(project, tmp_path, events=events)
    assert not paths.mix_path(project, "vol01", "92").exists()
    assert not paths.mix_path(project, "vol01", "90").exists()
    assert events.seen == [("music_plan_refused", {"chapter": 92, "errors": 1})]
