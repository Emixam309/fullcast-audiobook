"""Uses of a track seen in a video source: the context of a media item, ``music/usage/``."""

from __future__ import annotations

import json

import pytest
from recognize_builder import PLANTED, project_with_media_items

from fullcast.music import media_source
from fullcast.music.paths import MusicError
from fullcast.music.recognize import context_path, merge_cues, recognize, write_context
from fullcast.music.usage import load_usage, usage_path, uses_for
from music_builder import FakeSessions

HIDDEN = "Quillmarrow"  # said in e02, a media item of vol02 (past the boundary)


def fake_lines(project, media_item, *, for_volume):
    assert media_source.admitted(project, media_item, for_volume)
    said = HIDDEN if media_item.code == "e02" else "Hold the gate"
    line = media_source.Line
    return [line(1.0, 2.0, ("Ann",), "Far before", "speakers"),
            line(8.0, 10.0, ("Bo",), "Here they come!", "speakers"),
            line(15.0, 18.0, ("Ann",), f"{said}!", "speakers"),
            line(50.0, 52.0, ("Bo",), "Much later", "speakers")]  # fmt: skip


def use(volume, **extra):
    return {"volume": volume, "source": "serie-s1", "media_item": "e01", "start": 12.0, "end": 40.0,
            "track_from": 5.0, "scene_kind": "fight", "mood": "tense", "intensity": "high",
            "fight": True, "who": ["Ann"], "summary": "A stand at the gate.",
            "confidence": "high", **extra}  # fmt: skip


def write_usage(project, track, *uses):
    path = usage_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "track": track, "uses": list(uses)}), "utf-8")


def test_the_context_of_each_use_is_written_under_build_private_only(tmp_path, monkeypatch):
    project = project_with_media_items(tmp_path)
    monkeypatch.setattr(media_source, "lines", fake_lines)
    before = {p for p in project.root.rglob("*") if p.is_file()}
    said: list[str] = []
    recognize(project, FakeSessions(tmp_path), "serie-s1", out=said.append)
    text = context_path(project, "serie-s1", "e01").read_text(encoding="utf-8")
    assert "## t0001 at 0:12-0:40" in text and "track_from 5.0" in text
    assert "Hold the gate!" in text and "Here they come!" in text  # during, and 4 s before
    assert "Far before" not in text and "Much later" not in text  # beyond the 5 s margin
    assert "Ann 1" in text
    private = project.root / "build" / "private"
    for path in {p for p in project.root.rglob("*") if p.is_file()} - before:
        if HIDDEN in path.read_text(encoding="utf-8", errors="ignore"):
            assert private in path.parents, path
    assert context_path(project, "serie-s1", "e02").is_file()
    assert not any(HIDDEN in line or PLANTED in line for line in said)


def test_an_media_item_not_admitted_for_the_volume_asked_has_no_context(tmp_path, monkeypatch):
    project = project_with_media_items(tmp_path)
    monkeypatch.setattr(media_source, "lines", fake_lines)
    recognize(project, FakeSessions(tmp_path), "serie-s1", out=lambda line: None)
    context_path(project, "serie-s1", "e02").unlink()
    assert write_context(project, "serie-s1", "e02", "vol01") is None
    assert not context_path(project, "serie-s1", "e02").exists()


def test_uses_for_a_volume_never_give_a_later_one(project):
    write_usage(project, "t0001", use("vol03"), use("vol04", summary=HIDDEN))
    write_usage(project, "t0002", use("vol04", summary=HIDDEN))
    found = uses_for(project, "vol03")
    assert list(found) == ["t0001"] and [u.volume for u in found["t0001"]] == ["vol03"]
    assert len(uses_for(project, "vol04")["t0001"]) == 2


def test_an_unknown_key_is_refused_by_its_place_never_its_value(project):
    write_usage(project, "t0001", use("vol01", scene=HIDDEN))
    with pytest.raises(MusicError) as refused:
        load_usage(project, "t0001")
    assert "uses 1 scene: unknown key" in refused.value.problems
    assert HIDDEN not in str(refused.value) + " ".join(refused.value.problems)


def test_a_passage_asked_and_not_found_again_keeps_its_request():
    asked = {"start": 10.0, "end": 30.0, "track": "t0001", "track_offset": 0.0, "votes": 8,
             "pass": "tolerant", "band": "rest", "confirmed": None, "request": "r0003",
             "item": "p1"}  # fmt: skip
    hint = {**asked, "start": 60.0, "end": 70.0, "request": None, "item": None}
    merged = merge_cues([asked, hint], [], "tolerant", "rest")
    assert merged == [asked]
