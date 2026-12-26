"""The music step of ``fullcast produce``, ``--no-music``, and the book in its two modes."""

import argparse
import json

import pytest

from check_builder import clean_chapter, french_project
from fullcast import produce
from fullcast.assembly import m4b
from fullcast.events import read_events
from fullcast.music import mixes, paths
from fullcast.produce_state import ProduceError, State
from music_builder import cue, plan_data, write_decoded, write_plan, write_settings, write_tracks
from test_frozen_book import ENCODE_REQUEST, M4B_PRINT, encode_request, frozen_volume
from test_generate import Engine
from test_produce import book, engine, ran, run, with_library, work  # noqa: F401 - fixtures

PLANTED = ("Zanzibarine", "Mill on the Hill", "the-mill-on-the-hill", "invented-album")


def with_music(project, why="An invented reason."):
    """Settings, one decoded 10 s track and a plan of one cue at the first segment of 01."""
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * 48000))
    write_decoded(project, "t0001")
    write_plan(project, plan_data(cue(why=why), chapter="01"), chapter="01")
    return project


def bad_plan(project):
    write_plan(project, plan_data(cue(why=" "), chapter="01"), chapter="01")


def mix_of(project, chapter="01"):
    return paths.mix_path(project, "vol01", chapter)


def test_a_volume_without_music_stays_identical_to_the_byte(work, engine, tmp_path):  # noqa: F811
    # the m4b step's print on the frozen volume, nothing produced between freeze and measure
    assert produce.FINGERPRINTS["m4b"](frozen_volume(work, engine)) == M4B_PRINT
    # the encode request of another volume without music/, produced whole by the new chain
    other = tmp_path / "other"
    other.mkdir()
    project = french_project(other)
    clean_chapter().write(project, "vol01", "01")
    clean_chapter("Le vent tomba.").write(project, "vol01", "02")
    project = with_library(project, other / "library")
    lines = []
    outcome = run(project, Engine(project, other), lines)
    assert ran(outcome) == list(produce.STEPS)
    assert "music: no music/ folder; the book is made of the voice alone" in lines
    assert encode_request(project) == ENCODE_REQUEST


def test_a_volume_with_a_plan_makes_a_stereo_book_with_its_mix(work, engine):  # noqa: F811
    with_music(work)
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == list(produce.STEPS)
    steps = list(produce.STEPS)
    assert steps.index("relisten") < steps.index("music") < steps.index("m4b")
    assert mixes.is_fresh(work, "vol01", "01") and not mix_of(work, "02").exists()
    made = book(work)
    assert made["channels"] == 2 and made["rate"] == 48000
    assert made["inputs"][0].endswith("01.mix.flac") and made["inputs"][1].endswith("02.wav")
    assert made["input_channels"] == [2, 1]
    assert [p.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for p in made["measure_inputs"]] == [
        "01.wav", "02.wav"]  # fmt: skip
    info = mixes.read_mix(work, "vol01", "01")
    assert made["chapters"][0]["start_ms"] == 0
    assert made["chapters"][0]["end_ms"] == round(info.samples / 48)
    assert any("about 3 dB above" in line for line in lines)
    # run again: every step skipped
    assert ran(run(work, engine)) == []
    # the plan changed: music, then m4b, nothing else
    write_plan(work, plan_data(cue(gain_db=-4.0), chapter="01"), chapter="01")
    assert ran(run(work, engine)) == ["music", "m4b"]


def test_no_music_then_a_plain_run_runs_the_music_step(work, engine):  # noqa: F811
    with_music(work)
    bad_plan(work)
    progress = produce.Progress()
    with pytest.raises(Exception) as refused:  # noqa: B017 - the music error, rendered
        produce.produce(work, "vol01", session=engine.session, out=lambda s: None,
                        progress=progress)  # fmt: skip
    assert progress.step == "music" and "--no-music" in refused.value.render()
    assert not m4b.book_path(work, "vol01").exists()

    lines = []
    outcome = run(work, engine, lines, no_music=True)
    assert "music" not in ran(outcome) and "m4b" in ran(outcome)
    assert "note: --no-music: the music step is left out; the book is made of the voice " \
           "alone" in lines  # fmt: skip
    assert "channels" not in book(work) or book(work)["channels"] == 1
    assert State.load(work.root, "vol01").fingerprint("music") is None
    assert [e["kind"] for e in read_events(work)].count("music_skipped") == 1

    # left faulty: the plain run refuses again, never "inputs unchanged"
    with pytest.raises(Exception):  # noqa: B017
        run(work, engine)
    # corrected: it renders, and the book is made again in stereo
    write_plan(work, plan_data(cue(), chapter="01"), chapter="01")
    outcome = run(work, engine)
    assert ran(outcome)[:2] == ["music", "m4b"] and book(work)["channels"] == 2
    # --no-music after a book with music: mono again, nothing mixed again
    stamp = mix_of(work).stat().st_mtime_ns
    assert ran(run(work, engine, no_music=True)) == ["m4b", "copy"]
    assert book(work)["channels"] == 1 and mix_of(work).stat().st_mtime_ns == stamp
    assert ran(run(work, engine)) == ["m4b", "copy"] and book(work)["channels"] == 2


def test_a_stale_mix_is_refused_by_the_m4b_step(work, engine):  # noqa: F811
    with_music(work)
    run(work, engine)
    write_plan(work, plan_data(cue(gain_db=-4.0), chapter="01"), chapter="01")
    ctx = produce._Run(work, "vol01", produce.Options(), open_session=engine.session,
                       out=lambda s: None, clock=lambda: 1, sleep=lambda s: None,
                       progress=produce.Progress())  # fmt: skip
    with pytest.raises(ProduceError, match="or produce with --no-music"):
        produce.RUNNERS["m4b"](ctx)


def test_the_options_of_no_music(work, engine):  # noqa: F811
    with pytest.raises(ProduceError, match="--no-music"):
        run(work, engine, no_music=True, until="music")
    lines = []
    run(work, engine, lines, no_music=True, dry_run=True)
    assert any(line.startswith("note: --no-music") for line in lines)
    args = argparse.Namespace(
        volume="vol01",
        chapters=None,
        voices=None,
        retake=None,
        no_auto_retakes=False,
        no_music=True,
        until=None,
        project=None,
    )
    assert "--no-music" in produce.resume_command(args)


def test_nothing_validated_is_blocked_by_a_cleaning(work, engine):  # noqa: F811
    from fullcast import cli

    with_music(work)
    run(work, engine)
    assert cli.main(["music", "clean", "vol01", "--mixes", "--yes",
                     "--project", str(work.root)]) == 0  # fmt: skip
    assert not mix_of(work).exists()
    assert ran(run(work, engine))[:2] == ["music", "m4b"]
    assert mixes.is_fresh(work, "vol01", "01") and book(work)["channels"] == 2


def test_some_chapters_mix_only_those_and_make_no_book(work, engine):  # noqa: F811
    with_music(work)
    write_plan(work, plan_data(cue(), chapter="02"), chapter="02")
    outcome = run(work, engine, chapters=("1",))
    assert ran(outcome)[-1] == "music"
    assert mixes.is_fresh(work, "vol01", "01") and not mix_of(work, "02").exists()
    assert not m4b.book_path(work, "vol01").exists()


def test_past_read_up_to_the_music_step_says_numbers_ids_and_paths(tmp_path):
    project = french_project(tmp_path, read_up_to="vol00")
    clean_chapter().write(project, "vol01", "01")
    project = with_library(project, tmp_path / "library")
    with_music(project, why="Zanzibarine weeps.")
    lines = []
    run(project, Engine(project, tmp_path), lines)
    said = "\n".join(lines) + project.events_path.read_text("utf-8")
    said += json.dumps(json.loads((project.root / "build/produce/vol01.json").read_text("utf-8")))
    assert any(line.startswith("music: ") for line in lines)
    for word in PLANTED:
        assert word not in said


def test_a_submitted_answer_not_yet_recorded_reruns_the_music_step(work, engine):  # noqa: F811
    from fullcast.music.registry import load_registry
    from music_builder import kept, submitted, write_registry

    with_music(work)
    loop = {"from": 4 * 48000, "to": 3 * 48000}
    write_registry(work, kept("x00001", **loop))
    write_plan(work, plan_data(cue(path=["x00001"]), chapter="01"), chapter="01")
    run(work, engine)
    assert ran(run(work, engine)) == []
    # heard again in the page and kept there; the answer is not filed yet
    again = kept("x00002", state="proposed", supersedes="x00001", decided_at=None,
                 verified=None, **loop)  # fmt: skip
    write_registry(work, kept("x00001", **loop), again)
    submitted(work, "x00002")
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome)[:2] == ["music", "m4b"]
    assert load_registry(work).get("x00002").state == "kept"
    assert mixes.read_mix(work, "vol01", "01").cues[0]["path"] == ["x00002"]
    assert ran(run(work, engine)) == []


def test_an_instant_is_looked_for_in_the_chapters_as_the_book_lays_them(work, engine):  # noqa: F811
    from fullcast.assembly.book_time import read_book

    with_music(work)
    run(work, engine)
    marks = [(c["start_ms"], c["end_ms"]) for c in book(work)["chapters"]]
    found = read_book(work, "vol01")
    assert [(round(c.start * 1000), round(c.end * 1000)) for c in found.chapters] == marks
    assert found.made and not found.older
