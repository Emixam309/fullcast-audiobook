"""The Music tab's routes: the library's counts, the transitions to hear by track, the start of
``fullcast music record``; and the whole path from ``music ask`` to the register."""

from __future__ import annotations

import pytest
from music_ui_builder import open_request, post, sheet
from ui_client import call

from fullcast import cli
from fullcast.music.asking import ask
from fullcast.music.registry import load_registry
from fullcast.spoilers import Label
from fullcast.ui import music_api
from music_builder import (
    FakeSessions,
    cue,
    kept,
    light,
    plan_data,
    sound_library,
    write_decoded,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
)

S = 48000


def test_the_library_counts_and_a_track_not_decoded_has_no_address(server, project):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S), ("t0002", 30.0, None))
    write_decoded(project, "t0001")
    sheet(project, "t0001", vocals="sung")
    write_registry(project, kept("x00001"), kept("x00002", "jump", state="refused"))
    write_plan(project, plan_data(cue(), cue("two", segment="0002")))
    open_request(project, "t0001", ["x00041", "x00042"])

    body = call(server, "/api/music/library").json()
    assert body["counts"] == {"tracks": 2, "analyzed": 0, "degraded": 0, "with_sheet": 1,
                              "by_ai": 0, "sung": 1}  # fmt: skip
    assert body["transitions"] is True and body["ask_sheets"] is True
    first, second = body["tracks"]
    assert first["id"] == "t0001" and first["label"] == "t0001"  # the boundary: its id
    assert (first["seconds"], first["analysis"], first["sheet"], first["sung"]) == (
        60.0, "none", True, True)  # fmt: skip
    assert (first["kept"], first["refused"], first["to_listen"], first["uses"]) == (1, 1, 2, 2)
    assert first["to_relisten"] == 0 and first["url"].startswith("/media/")
    assert second["url"] is None and second["kept"] == second["to_listen"] == 0


def test_the_library_says_what_the_ai_described_and_what_the_work_chose(server, project):
    write_settings(project, light())
    write_tracks(project, ("t0001", 60.0, None), ("t0002", 30.0, None))
    sheet(project, "t0001", description="Quoll", described_by="ai")
    sheet(project, "t0002", description="Quoll")
    reply = call(server, "/api/music/library")
    body = reply.json()
    assert [t["by_ai"] for t in body["tracks"]] == [True, False]
    assert (body["counts"]["with_sheet"], body["counts"]["by_ai"]) == (2, 1)
    assert body["transitions"] is False and body["ask_sheets"] is False
    assert "Quoll" not in reply.body.decode("utf-8")


def test_the_open_requests_are_grouped_by_track(server, project):
    write_settings(project)
    write_tracks(project, ("t0012", None, None), ("t0013", None, None))
    one = open_request(project, "t0012", ["x00041", "x00042"])
    two = open_request(project, "t0013", ["x00043"])
    three = open_request(project, "t0012", ["x00044"])
    body = call(server, "/api/music/to-listen").json()
    assert [t["id"] for t in body["tracks"]] == ["t0012", "t0013"]
    first = body["tracks"][0]
    assert first["label"] == "t0012"
    assert [r["id"] for r in first["requests"]] == [one, three]
    assert [i["id"] for i in first["requests"][0]["items"]] == ["x00041", "x00042"]
    assert first["requests"][0]["items"][0]["variants"][0]["url"].startswith("/media/")
    assert [r["id"] for r in body["tracks"][1]["requests"]] == [two]


def test_record_starts_the_command_and_is_refused_while_a_production_runs(
    server, project, monkeypatch
):
    started = []
    monkeypatch.setattr(music_api.jobs, "start",
                        lambda p, args, key=None: started.append((args, key)) or "id")  # fmt: skip
    answer = post(server, "/api/music/record", {})
    assert answer.status == 202 and started == [(["music", "record"], "music:record")]
    monkeypatch.setattr(music_api.views, "work_at_work",
                        lambda p: {"volume": "vol01", "what": Label("production")})  # fmt: skip
    answer = post(server, "/api/music/record", {})
    assert answer.status == 409
    assert answer.json() == {"error": "another_running", "volume": "vol01", "what": "production"}
    assert len(started) == 1


@pytest.mark.parametrize("args", [[], ["ask"], ["record", "--request", "x"], ["record", "x"]])
def test_check_music_takes_record_alone(project, args):
    with pytest.raises(ValueError):
        music_api._check_music(project, args)
    music_api._check_music(project, ["record"])


def test_from_ask_to_the_register_through_the_page(server, project, tmp_path):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S))
    sound_library(project)
    entry = {"id": "x00001", "kind": "loop", "track": "t0001", "from": 40 * S, "to": 20 * S,
             "fade": {"samples": 240, "shape": "power"}, "origin": "sections",
             "state": "proposed", "proposed_at": "2026-12-01T10:00:00+00:00"}  # fmt: skip
    write_registry(project, entry)
    (made,) = ask(project, FakeSessions(tmp_path), out=print)

    (track,) = call(server, "/api/music/to-listen").json()["tracks"]
    (request,) = track["requests"]
    assert request["id"] == made
    (item,) = request["items"]
    media = item["variants"][0]["media"]
    body = {"items": {item["id"]: {"chosen": ["keep"], "defects": {media: []}}}}
    assert post(server, f"/api/requests/{made}/submit", body).status == 200
    assert call(server, "/api/music/to-listen").json()["tracks"] == []

    assert cli.main(["music", "record", "--project", str(project.root)]) == 0
    filed = load_registry(project).get("x00001")
    assert filed.state == "kept" and filed.verified is not None
    assert filed.verified["how"] == "same" and filed.request == made
