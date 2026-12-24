"""Helpers of the Music tab's tests: a sheet, an open transition request, a POST. Invented
content only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ui_client import call

from fullcast import cli
from fullcast.music import paths
from fullcast.project import Project
from fullcast.review.requests import RequestStore
from music_builder import EVEN, EVEN_IDS, mixable, write_annotation, write_sections, write_voice

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from transition_builder import transition_spec  # noqa: E402


def post(server, path: str, body: dict) -> object:
    return call(server, path, "POST", headers={"Content-Type": "application/json"},
                body=json.dumps(body).encode())  # fmt: skip


def sheet(project, track: str, **fields) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, **fields}), encoding="utf-8")


def open_request(project, track: str, sounds: list[str]) -> str:
    spec = transition_spec(project.root, sound=sounds[0])
    spec["title"] = f"Transitions of {track}"
    first = spec["items"][0]
    spec["items"] = []
    for sound in sounds:
        transition_spec(project.root, sound=sound)
        item = json.loads(json.dumps(first))
        item.update(id=sound, transition=sound)
        item["variants"][0].update(label=track, audio=f"build/music/listen/{sound}.flac")
        spec["items"].append(item)
    return RequestStore(project).create(spec)


BOOKENDS = """\
format = 1
[credits]
lines = ["Quollcredit made it."]
[{volume}]
opening_chapter = "70"
quote_chapter = "81"
ending_chapter = "95"
opening_track = "t0001"
opening_vocal_free = [[0.0, 9.0]]
announce = ["Quollannounce, an invented work."]
quote = "Quollquote."
ending_track = "t0001"
ending_vocal_free = [[0.0, 9.0]]
"""


def bookend_volume(project, volume: str = "vol01") -> Project:
    """Chapter 01 with a plan, 02 without one, and the three bookends written by the command,
    under numbers that say nothing of what they are."""
    mixable(project, volume, ("01",))
    write_annotation(project, EVEN_IDS, volume, "02")
    write_voice(project, EVEN, rate=48000, volume=volume, chapter="02")
    folder = project.text_dir / volume
    folder.mkdir(parents=True, exist_ok=True)
    for chapter in ("01", "02"):
        (folder / f"{chapter}.txt").write_text("Words.\n", encoding="utf-8")
    write_sections(project, volume, ("01", "One", True), ("02", "Two", True))
    paths.bookends_path(project).write_text(BOOKENDS.format(volume=volume), encoding="utf-8")
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace(
        "# unmerged_chapters = []", 'unmerged_chapters = ["70", "81", "95"]'), "utf-8")  # fmt: skip
    project = Project.load(project.root)
    assert cli.main(["music", "bookends", volume, "--project", str(project.root)]) == 0
    for chapter in ("70", "81", "95"):
        write_voice(project, [(0, 96000, ["0001"])], rate=48000, volume=volume, chapter=chapter)
    return project
