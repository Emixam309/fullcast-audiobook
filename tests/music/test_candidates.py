"""``fullcast music candidates`` against the fake worker: the candidates enter the register."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.music import paths, sessions, staging
from fullcast.music.candidates import state_path
from fullcast.music.library import TrackFile, add_files, update_library
from fullcast.music.registry import Registry, load_registry, update_registry
from music_builder import FakeSessions, with_tracks, write_settings


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def work(project, tmp_path):
    folder = tmp_path / "invented-album"
    folder.mkdir()
    file = folder / "mill-on-the-hill.flac"
    file.write_bytes(b"\x01" * 2000)
    write_settings(project, with_tracks((folder.as_posix(), "auto")))
    found = [TrackFile(file.as_posix(), staging.sha256_of(file), file.stat().st_size)]
    update_library(project, lambda lib: add_files(lib, found, exists=lambda p: Path(p).exists())[0])
    return project


def use(monkeypatch, tmp_path, scenario="music-seconds=60") -> FakeSessions:
    fake = FakeSessions(tmp_path / scenario.replace("=", "-").replace(",", "_"), scenario)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


@pytest.fixture
def analysed(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "analyse")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0, said
    return work


def test_candidates_enter_the_register_each_with_its_origin(analysed, tmp_path, monkeypatch,
                                                          capsys):  # fmt: skip
    fake = use(monkeypatch, tmp_path, "music-seconds=60,candidates-mixed")
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in fake.requests()] == ["music_candidates"]
    loop, stop = load_registry(analysed).entries
    assert (loop.kind, loop.origin, loop.state, loop.from_, loop.to) == (
        "loop", "sections", "proposed", 20 * 48000, 10 * 48000)  # fmt: skip
    assert (stop.kind, stop.origin, stop.silence_after_s) == ("stop", "silence", 1.5)
    assert "t0001: 2 candidate(s) added" in said
    assert "mill" not in said.lower()  # ids and numbers only
    assert json.loads(state_path(analysed).read_text("utf-8"))["tracks"]["t0001"]


def test_an_unchanged_track_is_not_passed_again_unless_its_analysis_changes(
    analysed, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    music(analysed, "candidates", "t0001", capsys=capsys)
    second = use(monkeypatch, tmp_path / "second")
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0 and second.requests() == []
    assert "1 track(s) unchanged" in said
    path = paths.analysis_path(analysed, "t0001")
    document = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**document, "uniform": True}), "utf-8")
    third = use(monkeypatch, tmp_path / "third")
    music(analysed, "candidates", "t0001", capsys=capsys)
    assert [r["op"] for r in third.requests()] == ["music_candidates"]


def test_again_passes_it_but_nothing_in_the_register_comes_back(analysed, tmp_path, monkeypatch,
                                                                 capsys):  # fmt: skip
    use(monkeypatch, tmp_path / "first")
    music(analysed, "candidates", "t0001", capsys=capsys)

    def refuse(reg: Registry) -> Registry:
        first = replace(reg.entries[0], state="refused", decided_at="2026-12-21T10:00:00+00:00")
        return replace(reg, entries=(first, *reg.entries[1:]))

    update_registry(analysed, refuse)
    before = paths.registry_path(analysed).read_bytes()
    again = use(monkeypatch, tmp_path / "again", "music-seconds=60,candidates-fade=4800")
    code, said = music(analysed, "candidates", "t0001", "--again", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in again.requests()] == ["music_candidates"]
    (taken,) = json.loads(again.requests()[0]["params"]["items"][0]["spec"])["taken"]
    assert taken["state"] == "refused"
    assert "t0001: 0 candidate(s) added" in said
    assert paths.registry_path(analysed).read_bytes() == before  # a refusal never comes back


def test_a_track_without_an_analysis_is_said_and_left(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert "t0001: no analysis of its decoding in place" in said
    assert [r["op"] for r in fake.requests()] == ["music_decode"]
    assert not paths.registry_path(work).exists()


def test_a_failed_track_is_counted_by_code(analysed, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path, "music-seconds=60,item-error=t0001")
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert "failed: 1 track(s) without candidates (t0001)" in said
    assert not paths.registry_path(analysed).exists()
