"""Rendering plans that take kept transitions, against the fake worker: verified, then rendered
as heard, or refused with the list of what no longer sounds as heard."""

from __future__ import annotations

import json

import pytest

from fullcast.music import paths, placing
from fullcast.music.library import load_library
from fullcast.music.mixes import is_fresh, read_mix
from fullcast.music.paths import MusicError
from fullcast.music.registry import load_registry, status
from fullcast.music.render import render_volume
from music_builder import (
    EVEN,
    EVEN_IDS,
    FakeSessions,
    S,
    cue,
    kept,
    plan_data,
    write_annotation,
    write_decoded,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

LOOP = "x00001"


def ready(project, *cues: dict, entries: list[dict] | None = None):
    write_settings(project)
    write_tracks(project, ("t0001", 30.0, 30 * S), ("t0002", 20.0, 20 * S))
    write_decoded(project, "t0001", "t0002")
    write_annotation(project, EVEN_IDS)
    write_voice(project, EVEN, rate=S)
    write_registry(project, *(entries if entries is not None else [kept(LOOP)]))
    write_plan(project, plan_data(*(cues or [cue(path=[LOOP])])))
    return project


def render(project, fake):
    lines: list[str] = []
    report = render_volume(project, "vol01", None, open_session=fake, out=lines.append)
    return report, lines


def job_of(fake) -> dict:
    (request,) = fake.requests("music_render")
    return json.loads(request["params"]["items"][0]["job"])


def test_a_plan_with_a_loop_is_checked_and_rendered(project, tmp_path):
    ready(project)
    fake = FakeSessions(tmp_path)
    report, _ = render(project, fake)
    assert report.rendered == ("07",) and not fake.requests("music_splice")
    job = job_of(fake)
    assert job["chains"][0]["legs"][0]["path"] == [LOOP]
    assert job["proofs"][LOOP]["decode_changed"] is False and "unheard" not in job
    (rendered,) = read_mix(project, "vol01", "07").cues
    assert rendered["end_sample"] - rendered["start_sample"] == 40 * S  # 30 s and a 10 s return
    assert rendered["path"] == [LOOP]


def test_a_transition_kept_without_a_sound_heard_is_played_as_it_is(project, tmp_path):
    ready(project, entries=[kept(LOOP, listen=None, verified=None)])  # an imported decision
    fake = FakeSessions(tmp_path)
    report, _ = render(project, fake)
    assert report.rendered == ("07",) and not fake.requests("music_splice")
    job = job_of(fake)
    assert job["chains"][0]["legs"][0]["path"] == [LOOP]
    assert LOOP not in job["proofs"] and job["unheard"] == [LOOP]
    assert load_registry(project).get(LOOP).failed is None


def test_a_new_geometry_with_the_same_sound_is_verified_alone_and_rendered(project, tmp_path):
    old = kept(LOOP)
    old["verified"]["geometry"] = placing.GEOMETRY - 1  # the sound was proved by another one
    ready(project, entries=[old])
    fake = FakeSessions(tmp_path)  # the sound made again is the same (verdict same)
    report, _ = render(project, fake)
    (check,) = fake.requests("music_splice")
    assert json.loads(check["params"]["items"][0]["spec"])["mode"] == "verify"
    entry = load_registry(project).get(LOOP)
    assert entry.verified["geometry"] == placing.GEOMETRY and entry.failed is None
    assert status(entry, load_library(project)) == "ok"
    assert report.rendered == ("07",) and len(fake.requests("music_render")) == 1


def test_a_changed_sound_makes_the_transition_to_relisten_and_refuses_the_chapter(
    project, tmp_path
):
    ready(project)
    render(project, FakeSessions(tmp_path / "first"))
    mix = paths.mix_path(project, "vol01", "07")
    before = mix.read_bytes(), paths.mix_info_path(project, "vol01", "07").read_text("utf-8")
    data = json.loads(paths.library_path(project).read_text(encoding="utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = "e" * 64  # decoded again: another sound
    paths.library_path(project).write_text(json.dumps(data), encoding="utf-8")
    fake = FakeSessions(tmp_path / "second", "music-verify=failed")
    lines: list[str] = []
    with pytest.raises(MusicError) as refused:
        render_volume(project, "vol01", None, open_session=fake, out=lines.append)
    said = "\n".join(lines) + refused.value.render()
    assert f"transition_to_relisten vol01/07 cue mill: {LOOP}" in said
    entry = load_registry(project).get(LOOP)
    assert entry.state == "kept" and entry.failed["reason"]
    assert status(entry, load_library(project)) == "to_relisten"
    assert not fake.requests("music_render")
    after = mix.read_bytes(), paths.mix_info_path(project, "vol01", "07").read_text("utf-8")
    assert after == before  # the old mix stays as it was


def test_a_splice_the_worker_refuses_is_failed_and_refuses_the_chapter(project, tmp_path):
    ready(project)
    render(project, FakeSessions(tmp_path / "first"))
    before = paths.mix_path(project, "vol01", "07").read_bytes()
    write_plan(project, plan_data(cue(path=[LOOP], gain_db=-2.0)))  # to render again
    lines: list[str] = []
    with pytest.raises(MusicError) as refused:
        render_volume(project, "vol01", None, open_session=FakeSessions(
            tmp_path / "second", f"music-refuse={LOOP}"), out=lines.append)  # fmt: skip
    assert LOOP in refused.value.render() and any(LOOP in line for line in lines)
    entry = load_registry(project).get(LOOP)
    assert entry.state == "kept" and entry.listen == kept(LOOP)["listen"]
    assert status(entry, load_library(project)) == "to_relisten"
    assert paths.mix_path(project, "vol01", "07").read_bytes() == before
    assert not is_fresh(project, "vol01", "07")


def test_a_plan_citing_an_entry_heard_again_and_kept_renders_the_new_one(project, tmp_path):
    ready(project, entries=[kept(LOOP), kept("x00002", supersedes=LOOP)])
    fake = FakeSessions(tmp_path)
    report, lines = render(project, fake)
    assert report.rendered == ("07",)
    assert any(line.startswith("warning transition_superseded") for line in lines)
    job = job_of(fake)
    assert job["chains"][0]["legs"][0]["path"] == ["x00002"] and set(job["proofs"]) == {"x00002"}


def test_a_crossing_and_a_stop_give_the_legs_of_one_chain(project, tmp_path):
    entries = [kept("x00001", "cross"), kept("x00002", "stop", track="t0002", **{"from": 15 * S})]
    first = cue("storm", end={"how": "cross", "transition": "x00001"})
    second = {
        "id": "calm",
        "track": "t0002",
        "enter": "x00001",
        "end": {"how": "stop", "transition": "x00002"},
        "why": "An invented reason.",
    }
    ready(project, first, second, entries=entries)
    fake = FakeSessions(tmp_path)
    assert render(project, fake)[0].rendered == ("07",)
    (chain,) = job_of(fake)["chains"]
    assert [(leg["cue"], leg["enter"], leg["end"]["transition"]) for leg in chain["legs"]] == [
        ("storm", None, "x00001"), ("calm", "x00001", "x00002")]  # fmt: skip
    cues = read_mix(project, "vol01", "07").cues
    assert [c["end_sample"] - c["start_sample"] for c in cues] == [25 * S, 13 * S]
