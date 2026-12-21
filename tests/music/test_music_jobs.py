"""``chapter_job``: a chapter's plan resolved, everything the rendering will read."""

from __future__ import annotations

import os

import pytest

from fullcast.assembly.chapter import chapter_path
from fullcast.music import paths
from fullcast.music.jobs import chapter_job
from fullcast.music.paths import MusicError
from fullcast.music.placing import Take, Voice, voice_from_job, voice_to_job
from music_builder import cue, plan_data, write_plan, write_settings, write_tracks, write_voice

TAKES = [(0, 48000, ["0001"]), (57600, 144000, ["0002", "0003"])]  # at 24 kHz


def ready(project, *cues, tracks=(("t0001", 120.0, 5760000),)):
    write_settings(project)
    write_tracks(project, *tracks)
    write_plan(project, plan_data(*cues))
    return write_voice(project, TAKES)


def test_the_job_carries_levels_placing_tracks_and_chains(project):
    audio = ready(project, cue("mill", segment="0002", gain_db=-3.0, relay=True,
                               anchor={"track_s": 2.0, "pass": 1}))  # fmt: skip
    job = chapter_job(project, "vol01", "07")
    assert (job["format"], job["kind"], job["volume"], job["chapter"]) == (1, "chapter", "vol01",
                                                                            "07")  # fmt: skip
    assert job["levels"] == {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
                             "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0,
                             "bookend_level_lu": 0.0, "bookend_duck_db": -10.0}  # fmt: skip
    assert job["placing"] == {"anchor_tolerance_s": 3.0, "min_gap_s": 2.5,
                              "relaunch_pause_s": 3.0, "intro_max_s": 10.0,
                              "outro_max_s": 10.0}  # fmt: skip
    assert job["tracks"] == {"t0001": {"decoded": "build/music/decoded/t0001.flac",
                                       "pcm_sha256": "d" * 64, "samples": 5760000,
                                       "sung": False}}  # fmt: skip
    assert job["transitions"] == {} and job["proofs"] == {}
    assert job["relisten"] == "build/music/relisten/vol01/07"
    assert job["chains"] == [{
        "at": {"segment": "0002", "edge": "start"}, "anchor": {"track_s": 2.0, "pass": 1},
        "lead_in_s": 0.0, "relay": True,
        "legs": [{"cue": "mill", "track": "t0001", "enter": None, "path": [], "gain_db": -3.0,
                  "end": {"how": "track_end", "transition": None, "fade_s": None,
                          "shape": "ramp"}}],
    }]  # fmt: skip
    assert job["voice"]["audio"] == "build/chapters/vol01/07.wav"
    assert job["voice"]["size"] == os.path.getsize(audio)


def test_the_voice_is_given_at_48_khz_as_the_host_read_it(project):
    ready(project, cue())
    voice = chapter_job(project, "vol01", "07")["voice"]
    assert (voice["rate"], voice["file_samples"], voice["samples"]) == (24000, 144000, 288000)
    assert voice["takes"] == [[0, 96000, ["0001"]], [115200, 288000, ["0002", "0003"]]]
    expected = Voice(288000, (Take(0, 96000, ("0001",)), Take(115200, 288000, ("0002", "0003"))))
    assert voice_from_job(voice) == expected
    assert voice_from_job({"samples": expected.samples, "takes": voice_to_job(expected)}) == (
        expected
    )


def test_a_voice_and_timeline_that_do_not_match_are_refused(project):
    audio = ready(project, cue())
    audio.write_bytes(b"\0" * 10)  # another size than the timeline says
    with pytest.raises(MusicError):
        chapter_job(project, "vol01", "07")


def test_a_chapter_not_assembled_is_refused(project):
    ready(project, cue())
    chapter_path(project.root, "vol01", "07").unlink()
    with pytest.raises(MusicError):
        chapter_job(project, "vol01", "07")


def test_no_plan_is_refused(project):
    ready(project, cue())
    paths.plan_path(project, "vol01", "07").unlink()
    with pytest.raises(MusicError, match="no plan"):
        chapter_job(project, "vol01", "07")


def test_every_path_is_relative_to_the_project(project):
    ready(project, cue())
    job = chapter_job(project, "vol01", "07")
    found = [job["voice"]["audio"], job["relisten"],
             *(t["decoded"] for t in job["tracks"].values())]  # fmt: skip
    for path in found:
        assert not os.path.isabs(path) and "\\" not in path and ".." not in path.split("/")
        assert (project.root / path).resolve().is_relative_to(project.root.resolve())


def test_a_track_not_decoded_is_estimated_from_its_probe(project):
    ready(project, cue(), cue("other", track="t0002", segment="0003"),
          tracks=(("t0001", 120.0, 5760000), ("t0002", 2.5, None)))  # fmt: skip
    tracks = chapter_job(project, "vol01", "07")["tracks"]
    assert "estimated" not in tracks["t0001"]
    assert tracks["t0002"]["estimated"] is True
    assert tracks["t0002"]["samples"] == 120000
    assert tracks["t0002"]["pcm_sha256"] is None


def test_an_unknown_track_is_refused(project):
    ready(project, cue(track="t0009"))
    with pytest.raises(MusicError, match="t0009"):
        chapter_job(project, "vol01", "07")


def test_a_project_without_music_is_refused(project):
    with pytest.raises(MusicError, match="fullcast music init"):
        chapter_job(project, "vol01", "07")


def test_sung_follows_the_sheet(project):
    ready(project, cue("mill"))
    assert chapter_job(project, "vol01", "07")["tracks"]["t0001"]["sung"] is False
    sheet = paths.sheet_path(project, "t0001")
    sheet.parent.mkdir(parents=True)
    sheet.write_text('{"format": 1, "vocals": "sung"}', encoding="utf-8")
    assert chapter_job(project, "vol01", "07")["tracks"]["t0001"]["sung"] is True
    sheet.write_text('{"format": 1, "vocals": "choir"}', encoding="utf-8")
    assert chapter_job(project, "vol01", "07")["tracks"]["t0001"]["sung"] is False
