"""fullcast.music.recognize and ``fullcast music recognize``, on the fake worker."""

from __future__ import annotations

import hashlib
import json

import pytest

import fake_media_session
from fullcast import cli
from fullcast.music import paths, sessions
from fullcast.music.recognize import cues_path, fingerprint_path, load_cues, recognize
from media_builder import add_source, media_project
from music_builder import FakeSessions, write_settings

PLANTED = "Wolfsbane"


def project_with_media_items(tmp_path):
    """Media items e01 (vol01, read), e02 (vol02, hidden) prepared, e03 (vol02) not prepared;
    two tracks whose titles and file names hold the planted word."""
    project = media_project(tmp_path, read_up_to="vol01")
    add_source(project, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", "vol02"))
    folder = project.root.parent / "media-media_items" / "serie-s1"
    (folder / "e02.mkv").rename(folder / f"e02 {PLANTED}.mkv")
    with pytest.MonkeyPatch.context() as patch:
        fake_media_session.install(patch)
        assert cli.main(["media", "prepare", "serie-s1", "e01-e02",
                         "--project", str(project.root)]) == 0  # fmt: skip
    write_settings(project)
    tracks = tmp_path / "tracks"
    tracks.mkdir()
    entries = []
    for number in (1, 2):
        path = tracks / f"{PLANTED} theme {number}.flac"
        path.write_bytes(b"fLaC" + bytes([number]))
        entries.append({
            "id": f"t000{number}", "name": path.name, "folder": "tracks",
            "title": f"{PLANTED} Theme {number}",
            "files": [{"path": path.as_posix(), "size": path.stat().st_size,
                       "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}],
        })  # fmt: skip
    paths.library_path(project).write_text(
        json.dumps({"format": 1, "next": 3, "tracks": entries}), encoding="utf-8"
    )
    return project


def test_fingerprints_first_then_each_prepared_media_item_on_its_track_without_voices(tmp_path):
    project = project_with_media_items(tmp_path)
    factory = FakeSessions(tmp_path)
    said = []
    counts = recognize(project, factory, "serie-s1", out=said.append)
    assert counts == {"e01": 1, "e02": 1}
    ops = [r["op"] for r in factory.requests()]
    assert ops == ["music_fingerprint", "music_recognize"]
    assert all(fingerprint_path(project, t).is_file() for t in ("t0001", "t0002"))
    asked = factory.requests("music_recognize")[0]["params"]
    assert [i["id"] for i in asked["items"]] == ["e01", "e02"]
    assert all(i["source"].endswith("rest.flac") for i in asked["items"])
    assert {k["id"] for k in asked["known"]} == {"t0001", "t0002"}
    assert cues_path(project, "serie-s1", "e01") == (
        project.root / "build" / "music" / "sources" / "serie-s1" / "e01.cues.json"
    )
    assert load_cues(project, "serie-s1", "e01")[0]["track"] == "t0001"
    assert any("e03" in line and "fullcast media prepare serie-s1 e03" in line for line in said)

    recognize(project, factory, "serie-s1", ["e01"], out=said.append)
    assert len(factory.requests("music_fingerprint")) == 1  # nothing fingerprinted again


def test_the_command_prints_numbers_and_ids_only(tmp_path, monkeypatch, capsys):
    project = project_with_media_items(tmp_path)
    capsys.readouterr()
    monkeypatch.setattr(sessions, "default_session", lambda: FakeSessions(tmp_path))
    code = cli.main(["music", "recognize", "serie-s1", "--project", str(project.root)])
    assert code == 0
    shown = capsys.readouterr()
    written = [p.read_text(encoding="utf-8") for p in paths.sources_dir(project).rglob("*.json")]
    for text in (shown.out, shown.err, *written):
        assert PLANTED not in text
    assert "e02: 1 passage(s)" in shown.out
    assert "2 media item(s) searched, 2 passage(s) found" in shown.out


def test_media_items_are_named_as_the_media_commands_name_them(tmp_path):
    project = project_with_media_items(tmp_path)
    factory = FakeSessions(tmp_path)
    recognize(project, factory, "serie-s1", ["e01-e02"], out=lambda line: None)
    asked = factory.requests("music_recognize")[-1]["params"]
    assert [i["id"] for i in asked["items"]] == ["e01", "e02"]
    recognize(project, factory, "serie-s1", ["e02", "e01"], out=lambda line: None)
    asked = factory.requests("music_recognize")[-1]["params"]
    assert [i["id"] for i in asked["items"]] == ["e01", "e02"]
