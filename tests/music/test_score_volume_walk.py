"""The ``score-volume`` skill walked through: its commands, in the order of its steps, on a
two-chapter volume with a library, sheets and a kept transition. The test writes the plans in
place of the ``music-planner`` agent; the plans are checked on the estimate, then on the
assembled voices before the mixes; at the end every planned chapter has a fresh mix and the
book is stereo."""

import json
import re
from pathlib import Path

from fullcast import cli, produce
from fullcast.music import mixes, paths
from music_builder import (
    cue,
    kept,
    plan_data,
    sound_library,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
)
from plugin_text import commands_in, front_matter
from test_produce import book, engine, work  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "score-volume" / "SKILL.md"
S = 48000
# what the walk does not run: the way out without music, the mix of a volume already
# assembled (the alternative to produce), and lines given as examples of other chapters
LEFT_OUT = {"--no-music", "render"}


def steps_commands() -> list[list[str]]:
    body = front_matter(SKILL)[1]
    steps = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", body, re.S | re.M).group(1)
    found = []
    for words in commands_in(steps):
        placeholders = [w for w in words if w.startswith("<") and w != "<vol>"]
        if LEFT_OUT & set(words) or placeholders or "..." in words:
            continue
        if not found or words != found[-1]:  # the same check said twice in a row runs once
            found.append(words)
    return found


def library(project):
    write_settings(project)
    write_tracks(project, ("t0001", 21.0, 21 * S), ("t0002", 10.0, 10 * S))
    sound_library(project)
    write_registry(project, kept("x00001", kind="loop"))


def plans_in_place_of_the_agent(project, batch):
    """What the agent would write: a plan per chapter of the batch, the second chapter on
    the other track; the first takes the kept loop."""
    for chapter in batch:
        if chapter == "01":
            laid = cue(path=["x00001"], why="An invented reason, the loop holds the scene.")
        else:
            laid = cue(track="t0002")
        data = plan_data(laid, chapter=chapter)
        write_plan(project, data, chapter=chapter)


def test_the_steps_of_the_skill_give_a_volume_its_music(work, engine, monkeypatch, capsys):  # noqa: F811
    library(work)
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    commands = steps_commands()
    # the check on the estimate, the voices up to the extracts, the check on the true
    # instants, then the mixes
    assert commands == [
        ["music", "brief", "<vol>"],
        ["music", "check", "--volume", "<vol>"],
        ["produce", "<vol>", "--until", "relisten"],
        ["music", "check", "--volume", "<vol>"],
        ["produce", "<vol>"],
    ], commands
    assembled = False
    for words in commands:
        argv = ["vol01" if w == "<vol>" else w for w in words]
        code = cli.main([*argv, "--project", str(work.root)])
        out = capsys.readouterr()
        assert code == 0, (argv, out.out, out.err)
        if argv[:2] == ["music", "check"] and assembled:  # the true instants now
            assert "estimated" not in out.out + out.err, out.out
        assembled = assembled or "relisten" in argv
        if argv[:2] == ["music", "brief"]:
            folder = work.root / "build" / "private" / "music" / "vol01"
            assert "x00001 loop" in (folder / "tracks.md").read_text(encoding="utf-8")
            batches = json.loads((folder / "batches.json").read_text(encoding="utf-8"))
            for batch in batches["batches"]:  # one batch after the other
                plans_in_place_of_the_agent(work, batch)
    for chapter in ("01", "02"):
        assert paths.plan_path(work, "vol01", chapter).is_file()
        assert mixes.is_fresh(work, "vol01", chapter), chapter
    assert book(work)["channels"] == 2
