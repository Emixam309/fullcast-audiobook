"""The Volume part of the Music tab: the state of each chapter's plan, its cues and extracts,
counts only past the boundary, and the start of ``fullcast music render``."""

from __future__ import annotations

from music_ui_builder import bookend_volume, post
from ui_client import call

from fullcast.music import paths
from fullcast.music.mixes import chapter_print, part_path, write_mix
from fullcast.spoilers import Label
from fullcast.ui import jobs, music_api
from fullcast.worker.protocol import MusicRendered, RenderedCue
from music_builder import (
    EVEN,
    EVEN_IDS,
    cue,
    mixable,
    plan_data,
    write_annotation,
    write_plan,
    write_voice,
)

RENDERED = MusicRendered(
    "build/chapters/vol01/07.mix.flac.part", 1_900_000, 0, 0,
    (RenderedCue("mill", "cue", 0, "t0001", "d" * 64, 96000, 480000, 480000, 0.0, (), -2.0),),
    0.25, ("gap_short:0",), (),
)  # fmt: skip


def rendered(project, volume: str, chapter: str) -> None:
    part = part_path(project, volume, chapter)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"fLaC mix")
    write_mix(project, volume, chapter, RENDERED, chapter_print(project, volume, chapter))


def five_chapters(project, volume: str = "vol01", why: str = "An invented reason.") -> None:
    """Chapter 01 without plan, 02 with an error, 03 checked, 04 mixed, 05 mixed then
    changed; an extract to hear again in 04."""
    mixable(project, volume, ("02", "03", "04", "05"), why=why)
    write_annotation(project, EVEN_IDS, volume, "01")
    write_voice(project, EVEN, rate=48000, volume=volume, chapter="01")
    write_plan(project, plan_data(cue(track="t0009", why=why), volume=volume, chapter="02"),
               volume, "02")  # fmt: skip
    rendered(project, volume, "04")
    rendered(project, volume, "05")
    write_plan(project, plan_data(cue(gain_db=-4.0, why=why), volume=volume, chapter="05"),
               volume, "05")  # fmt: skip
    extract = paths.relisten_dir(project, volume, "04") / "001-entry.flac"
    extract.parent.mkdir(parents=True, exist_ok=True)
    extract.write_bytes(b"fLaC")


def test_the_five_states_the_cues_and_the_extracts(server, project):
    five_chapters(project)
    body = call(server, "/api/volumes/vol01/music").json()
    assert body["restricted"] is False
    chapters = {c["chapter"]: c for c in body["chapters"]}
    states = {k: c["plan"] for k, c in chapters.items()}
    assert states == {"01": "none", "02": "written", "03": "checked", "04": "rendered",
                      "05": "stale"}  # fmt: skip
    assert chapters["02"]["errors"] >= 1 and chapters["03"]["errors"] == 0
    four = chapters["04"]
    assert four["coverage"] == 0.25
    assert four["cues"] == [{"track": "t0001", "label": "t0001", "start_s": 2.0,
                             "end": "track_end"}]  # fmt: skip
    assert chapters["03"]["cues"][0]["start_s"] is None  # no mix: no place in it
    assert [e["name"] for e in four["relisten"]] == ["001-entry.flac"]
    assert four["relisten"][0]["url"].startswith("/media/")
    assert chapters["01"]["cues"] == [] and chapters["01"]["relisten"] == []


def music_of(server, volume: str = "vol01") -> dict:
    return {
        c["chapter"]: c for c in call(server, f"/api/volumes/{volume}/music").json()["chapters"]
    }


def test_a_bookend_is_shown_as_one_with_its_state(server, project):
    project = bookend_volume(project)
    rendered(project, "vol01", "70")
    found = music_of(server)
    assert {n: (c["bookend"], c["plan"]) for n, c in found.items()} == {
        "01": (None, "checked"), "02": (None, "none"), "70": ("opening", "rendered"),
        "81": ("quote", "silent"), "95": ("ending", "checked")}  # fmt: skip
    assert [c["track"] for c in found["70"]["cues"]] == ["t0001"]
    assert found["70"]["coverage"] == 0.25 and found["70"]["problem"] is None

    write_voice(project, [(0, 120000, ["0001"])], rate=48000, chapter="70")  # assembled again
    assert music_of(server)["70"]["plan"] == "stale"

    settings = paths.bookends_path(project)
    text = settings.read_text("utf-8")
    settings.write_text(text.replace("Quollannounce", "Another announce"), "utf-8")
    found = music_of(server)
    changed = "bookends_plan_stale"
    assert [found[n]["problem"] for n in ("70", "81", "95")] == [changed, None, changed]
    assert found["70"]["plan"] == "written" and found["01"]["plan"] == "checked"
    assert found["70"]["cues"] == []  # its plan may name another track than the one set

    settings.write_text(text.replace('ending_track = "t0001"', 'ending_track = "t0099"'), "utf-8")
    assert music_of(server)["95"]["problem"] == "bookend_track_unknown"


def test_the_bookends_past_the_boundary_are_a_count(server, project):
    project = bookend_volume(project, "vol05")
    rendered(project, "vol05", "70")
    answer = call(server, "/api/volumes/vol05/music")
    assert answer.json() == {"chapters": 5, "bookends": 3, "plans": 1, "mixed": 1, "fresh": 1,
                             "volume": "vol05", "restricted": True}  # fmt: skip
    assert b"uoll" not in answer.body and b"t0001" not in answer.body


def test_past_the_boundary_counts_only(server, project):
    five_chapters(project, "vol05", why="kiwiwhy")
    body = call(server, "/api/volumes/vol05/music").json()
    assert body == {"chapters": 5, "bookends": 0, "plans": 4, "mixed": 2, "fresh": 1,
                    "volume": "vol05", "restricted": True}  # fmt: skip


def test_render_starts_the_command_and_is_refused_while_a_production_runs(
    server, project, monkeypatch
):
    five_chapters(project)
    started = []
    monkeypatch.setattr(music_api.jobs, "start",
                        lambda p, args, key=None: started.append((args, key)) or "id")  # fmt: skip
    answer = post(server, "/api/volumes/vol01/music/render", {"chapter": "04"})
    assert answer.status == 202
    assert started == [(["music", "render", "vol01", "04"], "music:render")]
    assert post(server, "/api/volumes/vol01/music/render", {"chapter": "4a"}).status == 400
    assert post(server, "/api/volumes/vol09/music/render", {"chapter": "04"}).status == 404
    monkeypatch.setattr(music_api.views, "work_at_work",
                        lambda p: {"volume": "vol01", "what": Label("production")})  # fmt: skip
    answer = post(server, "/api/volumes/vol01/music/render", {"chapter": "04"})
    assert answer.status == 409
    assert answer.json() == {"error": "another_running", "volume": "vol01", "what": "production"}
    assert len(started) == 1


def test_the_allowed_task_takes_render_with_a_volume_and_a_chapter_only(project):
    write_annotation(project, EVEN_IDS, "vol01", "04")
    check = jobs._allowed["music"]
    check(project, ["record"])
    check(project, ["render", "vol01", "04"])
    for args in (["render", "vol01"], ["render", "vol09", "04"], ["render", "vol01", "x4"],
                 ["render", "vol01", "04", "--all"], ["record", "vol01"]):  # fmt: skip
        try:
            check(project, args)
        except ValueError:
            continue
        raise AssertionError(args)
