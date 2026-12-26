"""``fullcast music ask`` and ``fullcast music record`` against the fake worker; ``check``
files the answers first."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.music import paths, sessions
from fullcast.music.registry import load_registry
from fullcast.review.requests import RequestStore
from music_builder import FakeSessions, light, sound_library, write_settings, write_tracks

S = 48000
LONG_AGO = "2026-12-01T10:00:00+00:00"


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def work(project, tmp_path, monkeypatch):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S))
    sound_library(project)
    entries = [{"id": f"x0000{n}", "kind": "loop", "track": "t0001", "from": (30 + n) * S,
                "to": n * S, "fade": {"samples": 240, "shape": "power"},
                "origin": "sections", "state": "proposed", "proposed_at": LONG_AGO}
               for n in (1, 2)]  # fmt: skip
    data = {"format": 1, "next": 3, "entries": entries}
    paths.registry_path(project).write_text(json.dumps(data), encoding="utf-8")
    fake = FakeSessions(tmp_path / "fake")
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return project


def submit_keep_and_refuse(project, request_id: str) -> None:
    store = RequestStore(project)
    store.submit(request_id, {"items": {"x00001": {"chosen": ["keep"]},
                                        "x00002": {"chosen": ["refuse"]}}})  # fmt: skip


def review_files(project) -> set[str]:
    return {p.as_posix() for p in (project.root / "review").rglob("*") if p.is_file()}


def test_ask_then_record_in_numbers_and_ids(work, capsys):
    code, said = music(work, "ask", capsys=capsys)
    assert code == 0, said
    assert "1 request(s) made" in said and "2 transition(s) of t0001" in said
    (request_id,) = RequestStore(work).ids()
    submit_keep_and_refuse(work, request_id)
    files = review_files(work)
    code, said = music(work, "record", capsys=capsys)
    assert code == 0, said
    assert said.strip().splitlines()[-1] == "1 kept, 1 refused, 0 skipped"
    assert "Mill" not in said and "invented-album" not in said
    events = [json.loads(x) for x in work.events_path.read_text("utf-8").splitlines()]
    (event,) = [e for e in events if e["kind"] == "music_answers_recorded"]
    assert (event["kept"], event["refused"], event["skipped"]) == (1, 1, 0)
    assert review_files(work) >= files  # nothing removed under review/
    code, said = music(work, "record", capsys=capsys)
    assert said.strip().splitlines()[-1] == "0 kept, 0 refused, 0 skipped"


def test_ask_asks_nothing_by_itself_where_plans_take_no_transitions(work, capsys):
    write_settings(work, light(described_by="owner"))
    code, said = music(work, "ask", capsys=capsys)
    assert code == 0 and "nothing to ask" in said and "[plans] transitions" in said
    assert list(RequestStore(work).ids()) == []
    code, said = music(work, "ask", "t0001", capsys=capsys)  # the owner named the track
    assert code == 0 and "1 request(s) made" in said


def test_check_files_a_submitted_answer_first(work, capsys):
    music(work, "ask", capsys=capsys)
    (request_id,) = RequestStore(work).ids()
    submit_keep_and_refuse(work, request_id)
    files = review_files(work)
    music(work, "check", capsys=capsys)
    registry = load_registry(work)
    assert [registry.get(i).state for i in ("x00001", "x00002")] == ["kept", "refused"]
    assert review_files(work) >= files
