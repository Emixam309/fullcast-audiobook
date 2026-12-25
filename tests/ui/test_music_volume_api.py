"""The Volume part of the Music tab: the state of each chapter's plan, its cues and extracts,
counts only past the boundary, and the start of ``fullcast music render``."""

from __future__ import annotations

from music_ui_builder import bookend_volume, post
from ui_client import call

from fullcast.music import paths
from fullcast.music.mixes import chapter_print, part_path, write_mix
from fullcast.spoilers import Label
from fullcast.ui import jobs, music_api, music_places
from fullcast.worker.protocol import MusicRendered, RenderedCue
from music_builder import (
    EVEN,
    EVEN_IDS,
    cue,
    kept,
    mixable,
    plan_data,
    write_annotation,
    write_plan,
    write_registry,
    write_tracks,
    write_voice,
)

S = 48000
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
    assert four["cues"] == [{"track": "t0001", "label": "t0001", "start_s": 2.0, "end_s": 10.0,
                             "splices": [], "taken": [], "kept": None, "sung": False,
                             "end": "track_end"}]  # fmt: skip
    assert four["seconds"] == 39.583
    assert chapters["03"]["cues"][0]["start_s"] is None  # no mix: no place in it
    # not the names the rendering gives: told by its name alone
    assert [set(e) for e in four["relisten"]] == [{"name", "url"}]
    assert [e["name"] for e in four["relisten"]] == ["001-entry.flac"]
    assert four["relisten"][0]["url"].startswith("/media/")
    assert chapters["01"]["cues"] == [] and chapters["01"]["relisten"] == []


def laid(ident: str, start: int, end: int, track_to: int, path: tuple = (), **more) -> RenderedCue:
    """A cue of a mix, its points in seconds."""
    given = {"kind": "cue", "chain": 0, "track": "t0001", **more}
    return RenderedCue(ident, given["kind"], given["chain"], given["track"], "d" * 64, start * S,
                       end * S, track_to * S, 0.0, path, -2.0)  # fmt: skip


def spliced_chapter(project) -> None:
    """Chapter 07: a cue that takes a loop, then one that starts and stops inside its track."""
    mixable(project)
    write_tracks(project, ("t0001", 60.0, 60 * S))
    write_registry(project, kept("x00001"), kept("x00002", "entry"), kept("x00003", "stop"))
    end = {"how": "stop", "transition": "x00003"}
    write_plan(project, plan_data(cue(path=["x00001"]), cue("quollcue", segment="0002",
                                                            enter="x00002", end=end)))  # fmt: skip
    part = part_path(project, "vol01", "07")
    part.write_bytes(b"fLaC mix")
    cues = (laid("mill", 5, 75, 60, ("x00001",)), laid("quollcue", 100, 120, 25, chain=1))
    mix = MusicRendered("x", 130 * S, 0, 0, cues, 0.7, (), ())
    write_mix(project, "vol01", "07", mix, chapter_print(project, "vol01", "07"))
    folder = paths.relisten_dir(project, "vol01", "07")
    folder.mkdir(parents=True)
    for number, kind in enumerate(
        ("entry", "splice", "end", "entry", "splice", "splice", "end"), 1
    ):
        (folder / f"{number:02d}-{kind}.flac").write_bytes(b"fLaC")


def test_the_splices_of_a_mix_and_what_each_extract_is_of(server, project):
    spliced_chapter(project)
    chapter = music_of(server)["07"]
    assert chapter["seconds"] == 130.0
    first, second = chapter["cues"]
    # 20 s of the track, then from its 10th second to its end
    assert (first["start_s"], first["splices"], first["end_s"]) == (5.0, [25.0], 75.0)
    assert (first["taken"], first["kept"]) == (["loop"], "ok")
    assert (second["splices"], second["taken"], second["kept"]) == (
        [100.0, 120.0], ["enter", "stop"], "ok")  # fmt: skip
    told = [(e["kind"], e["cue"], e["at_s"], e["mark_s"], e["seconds"])
            for e in chapter["relisten"]]  # fmt: skip
    assert told == [("entry", 0, 5.0, 5.0, 20.0), ("splice", 0, 25.0, 5.0, 20.0),
                    ("end", 0, 75.0, 15.0, 20.0), ("entry", 1, 100.0, 5.0, 20.0),
                    ("enter", 1, 100.0, 5.0, 20.0), ("stop", 1, 120.0, 5.0, 15.0),
                    ("end", 1, 120.0, 15.0, 20.0)]  # fmt: skip
    assert {e["label"] for e in chapter["relisten"]} == {"t0001"}

    # the plan changed since: its cues have no place yet
    write_plan(project, plan_data(cue(path=["x00001"], gain_db=-3.0)))
    chapter = music_of(server)["07"]
    assert chapter["seconds"] is None
    assert [c["start_s"] for c in chapter["cues"]] == [None]
    assert all("kind" not in e for e in chapter["relisten"])  # its transitions are not known


def test_a_splice_no_longer_sounding_as_heard_is_said(server, project):
    spliced_chapter(project)
    failed = {**kept("x00001")["verified"], "at": "2026-12-02T10:00:00+00:00", "reason": "sound"}
    write_registry(project, kept("x00001", failed=failed), kept("x00002", "entry"),
                   kept("x00003", "stop"))  # fmt: skip
    chapter = music_of(server)["07"]
    assert [c["kept"] for c in chapter["cues"]] == ["to_relisten", "ok"]
    assert {"level": "warning", "code": "transition_to_relisten", "cue": 0} in chapter["findings"]


def test_an_extract_is_as_long_as_the_rendering_makes_it():
    from fullcast.worker import music_render

    made = {"entry": music_render.ENTRY, "splice": music_render.SPLICE,
            "end": music_render.END, "line": music_render.LINE}  # fmt: skip
    assert made == {k: tuple(s * S for s in pair) for k, pair in music_places.AROUND.items()}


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
