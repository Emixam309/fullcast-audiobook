"""``fullcast music extract`` and ``fullcast music check --sounds`` against the fake worker."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.music import paths, placing, sessions
from fullcast.music.registry import load_registry
from music_builder import FakeSessions, sound_library, write_settings, write_tracks

S = 48000
LONG_AGO = "2026-12-01T10:00:00+00:00"


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def use(monkeypatch, tmp_path, scenario="music-seconds=60") -> FakeSessions:
    fake = FakeSessions(tmp_path / scenario.replace("=", "-"), scenario)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S), ("t0002", 60.0, 60 * S))
    sound_library(project)
    return project


def test_extract_writes_the_passage_under_build_and_prints_its_path(work, tmp_path, monkeypatch,
                                                                    capsys):  # fmt: skip
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "extract", "t0001", "--from", "12.5", "--to", "20", capsys=capsys)
    assert code == 0, said
    expected = f"build/music/listen/t0001-{int(12.5 * S)}-{20 * S}.flac"
    assert said.strip().splitlines()[-1] == expected
    assert (work.root / expected).is_file()
    (request,) = fake.requests("music_splice")
    spec = json.loads(request["params"]["items"][0]["spec"])
    assert (spec["mode"], spec["from"], spec["to"]) == ("extract", int(12.5 * S), 20 * S)
    assert "Mill" not in said  # an id, never a title


def test_extract_refuses_a_passage_outside_the_track(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "extract", "t0001", "--from", "50", "--to", "70", capsys=capsys)
    assert code != 0 and "outside t0001" in said
    assert fake.requests("music_splice") == []
    assert not paths.listen_dir(work).exists()


def kept(ident: str, track: str) -> dict:
    heard = {"media": f"review/requests/r0001/media/{ident}.flac", "pcm_sha256": "a" * 64,
             "form": "splice", "splices": [480000], "before_s": 10.0, "after_s": 10.0,
             "geometry": placing.GEOMETRY, "pcm": {track: "d" * 64}}  # fmt: skip
    return {"id": ident, "kind": "jump", "track": track, "from": 20 * S, "to": 30 * S,
            "fade": {"samples": 240, "shape": "power"}, "origin": "sections", "state": "kept",
            "proposed_at": LONG_AGO, "decided_at": LONG_AGO, "listen": heard}  # fmt: skip


@pytest.mark.parametrize(("scenario", "line", "code"), [
    ("music-verify=tolerance", "sounds: 2 transition(s) verified (2 by tolerance), 0 to hear "
                               "again, 0 not checked", 0),
    ("music-verify=failed", "sounds: 0 transition(s) verified (0 by tolerance), 2 to hear "
                            "again", 1),
])  # fmt: skip
def test_check_sounds_says_in_numbers_what_was_verified(work, tmp_path, monkeypatch, capsys,
                                                        scenario, line, code):  # fmt: skip
    data = {"format": 1, "next": 3, "entries": [kept("x00001", "t0001"), kept("x00002", "t0002")]}
    paths.registry_path(work).write_text(json.dumps(data), encoding="utf-8")
    use(monkeypatch, tmp_path, scenario)
    got, said = music(work, "check", "--sounds", capsys=capsys)
    assert line in said and got == code, said
    assert all(e.verified or e.failed for e in load_registry(work).entries)
