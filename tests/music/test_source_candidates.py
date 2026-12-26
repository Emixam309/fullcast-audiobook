"""Edits a video source makes with a track, confirmed on the media item, offered as candidates."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.music import media_source, paths, recognize, sessions, staging
from fullcast.music.library import TrackFile, add_files, update_library
from fullcast.music.registry import Registry, load_registry, update_registry
from music_builder import FakeSessions, with_tracks, write_settings

S = 48000
MEDIA_ITEM = media_source.MediaItem("serie-s1", "e07", "vol09", "en")  # past the last volume read


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def use(monkeypatch, tmp_path, scenario="music-seconds=60") -> FakeSessions:
    fake = FakeSessions(tmp_path / scenario.replace("=", "-").replace(",", "_"), scenario)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


def cue(start, end, offset, track="t0001"):
    return {"start": start, "end": end, "track": track, "track_offset": offset, "votes": 30,
            "pass": "strict"}  # fmt: skip


def with_cues(project, *cues):
    path = recognize.cues_path(project, MEDIA_ITEM.source, MEDIA_ITEM.code)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "cues": list(cues)}), "utf-8")


@pytest.fixture
def work(project, tmp_path, monkeypatch):
    folder = tmp_path / "invented-album"
    folder.mkdir()
    file = folder / "mill-on-the-hill.flac"
    file.write_bytes(b"\x01" * 2000)
    write_settings(project, with_tracks((folder.as_posix(), "auto")))
    found = [TrackFile(file.as_posix(), staging.sha256_of(file), file.stat().st_size)]
    update_library(project, lambda lib: add_files(lib, found, exists=lambda p: Path(p).exists())[0])
    rest = project.root / "build" / "media" / "serie-s1" / "e07.rest.flac"
    rest.parent.mkdir(parents=True)
    rest.write_bytes(b"fLaC")
    monkeypatch.setattr(media_source, "media_items", lambda project, source=None: [MEDIA_ITEM])
    monkeypatch.setattr(media_source, "rest_track", lambda project, media_item: rest)
    monkeypatch.setattr(media_source, "available", lambda project: True)
    return project


@pytest.fixture
def analysed(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "analyse")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0, said
    return work


def test_a_jump_of_the_offset_is_a_loop_or_a_jump_and_two_tracks_are_no_edit(project):
    with_cues(project, cue(10, 30, 0), cue(30.5, 50, 2), cue(50.5, 60, 0, "t0002"))
    (loop,) = recognize.source_edits(project, MEDIA_ITEM.source, MEDIA_ITEM.code)
    assert loop == {"track": "t0001", "kind": "loop", "at_s": 30.5, "until_s": 30.0,
                    "from": 20.0, "to": 2.0}  # fmt: skip
    with_cues(project, cue(10, 30, 0), cue(30.5, 50, 40), cue(80, 90, 12))
    edits = recognize.source_edits(project, MEDIA_ITEM.source, MEDIA_ITEM.code)
    kinds = [(e["kind"], e["from"], e["to"]) for e in edits]
    assert kinds == [("jump", 20.0, 40.0), ("entry", None, 12.0)]


def test_a_confirmed_edit_enters_the_register_as_proposed_from_the_source(
    analysed, tmp_path, monkeypatch, capsys
):
    with_cues(analysed, cue(10, 30, 0), cue(30.5, 50, 5))
    fake = use(monkeypatch, tmp_path)
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in fake.requests()] == ["music_candidates", "music_align"]
    (item,) = fake.requests()[1]["params"]["items"]
    spec = json.loads(item["spec"])
    assert spec["media_item"] == "build/media/serie-s1/e07.rest.flac"
    assert spec["track"]["pcm_sha256"] and spec["track"]["analysis"]
    (entry,) = [e for e in load_registry(analysed).entries if e.origin == "source"]
    assert (entry.kind, entry.state, entry.from_, entry.to) == ("loop", "proposed", 20 * S, 5 * S)
    assert "serie-s1: 1 edit(s) found, 1 confirmed, 0 ambiguous" in said
    assert "left out by the rules" not in said
    assert "mill" not in said.lower() and "vol09" not in said  # ids, codes and numbers only


@pytest.mark.parametrize("how", ["no", "ambiguous"])
def test_an_edit_not_confirmed_stays_out(analysed, tmp_path, monkeypatch, capsys, how):
    with_cues(analysed, cue(10, 30, 0), cue(30.5, 50, 5))
    use(monkeypatch, tmp_path, f"music-seconds=60,music-align={how}")
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert not [e for e in load_registry(analysed).entries if e.origin == "source"]


def test_a_confirmed_edit_left_out_by_the_rules_is_counted(analysed, tmp_path, monkeypatch,
                                                           capsys):  # fmt: skip
    with_cues(analysed, cue(10, 30, 0), cue(30.5, 50, 5))
    use(monkeypatch, tmp_path, "music-seconds=60,music-align=left-out")
    code, said = music(analysed, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert "1 edit(s) found, 1 confirmed, 0 ambiguous, 1 confirmed left out by the rules" in said


def test_a_track_without_an_analysis_is_said_once_whatever_the_sources(work, tmp_path, monkeypatch,
                                                                      capsys):  # fmt: skip
    other = replace(MEDIA_ITEM, source="serie-s2")
    monkeypatch.setattr(
        media_source, "media_items",
        lambda project, source=None: [e for e in (MEDIA_ITEM, other) if source in (None, e.source)],
    )  # fmt: skip
    use(monkeypatch, tmp_path)
    code, said = music(work, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert said.count("t0001: no analysis of its decoding in place") == 1


def test_a_track_without_an_analysis_is_skipped_with_the_command(work, tmp_path, monkeypatch,
                                                                 capsys):  # fmt: skip
    with_cues(work, cue(10, 30, 0), cue(30.5, 50, 5))
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "candidates", "t0001", capsys=capsys)
    assert code == 0, said
    assert "music_align" not in [r["op"] for r in fake.requests()]
    assert "run fullcast music analyze t0001" in said
    assert not paths.registry_path(work).exists()


def test_another_measure_of_a_refused_edit_never_comes_back(analysed, tmp_path, monkeypatch,
                                                           capsys):  # fmt: skip
    with_cues(analysed, cue(10, 30, 0), cue(30.5, 50, 5))
    use(monkeypatch, tmp_path / "first")
    music(analysed, "candidates", "t0001", capsys=capsys)

    def refuse(reg: Registry) -> Registry:
        done = [replace(e, state="refused", decided_at="2026-12-21T10:00:00+00:00")
                if e.origin == "source" else e for e in reg.entries]  # fmt: skip
        return replace(reg, entries=tuple(done))

    update_registry(analysed, refuse)
    with_cues(analysed, cue(10, 30.5, 0), cue(31, 50, 5))  # the same edit, 0.5 s further
    use(monkeypatch, tmp_path / "second")
    code, said = music(analysed, "candidates", "t0001", "--again", capsys=capsys)
    assert code == 0, said
    (refused,) = [e for e in load_registry(analysed).entries if e.origin == "source"]
    assert refused.state == "refused"
