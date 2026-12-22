"""Sung or not, proposed from the voice separated (fake worker)."""

from __future__ import annotations

import pytest
from recognize_builder import PLANTED, project_with_episodes

from fullcast.music import paths
from fullcast.music.check import check_library
from fullcast.music.vocals import load_proposal, proposal_path, propose
from music_builder import FakeSessions


def snapshot(folder):
    return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_track_with_a_voice_is_proposed_sung_with_its_passages_without_singing(tmp_path):
    project = project_with_episodes(tmp_path)
    before = snapshot(paths.music_dir(project))
    factory = FakeSessions(tmp_path, "music-seconds=60,music-voice-share=0.3")
    said: list[str] = []
    assert propose(project, factory, ["t0001"], out=said.append) == {"t0001": True}
    proposal = load_proposal(project, "t0001")
    assert proposal["sung"] is True and proposal["voice_share"] == 0.3
    assert proposal["vocal_free"] == [[0.0, 8.0]]
    assert proposal_path(project, "t0001").parent == project.root / "build" / "music" / "vocals"
    (separated,) = factory.requests("separate")
    assert separated["params"]["items"][0]["end"] == 60.0  # the whole track, in one item
    assert not (project.root / "build" / "music" / "vocals" / "tmp").exists()
    after = snapshot(paths.music_dir(project))  # no sheet, no bookends: the catalogue only
    assert {p.name for p in set(after) - set(before)} <= {".lock"}
    assert {p.name for p in before if after[p] != before[p]} <= {"library.json"}
    assert not any(PLANTED in line for line in said)
    assert propose(project, factory, ["t0001"], out=said.append) == {}  # up to date


def test_a_track_without_a_voice_is_not_sung(tmp_path):
    project = project_with_episodes(tmp_path)
    factory = FakeSessions(tmp_path, "music-seconds=60")
    assert propose(project, factory, ["t0002"], out=lambda line: None) == {"t0002": False}
    assert load_proposal(project, "t0002")["vocal_free"] == [[0.0, 60.0]]


@pytest.mark.parametrize(("seconds", "passages"), [(1.75, []), (2.25, [[0.0, 2.25]])])
def test_a_passage_without_singing_lasts_two_seconds_or_more(tmp_path, seconds, passages):
    project = project_with_episodes(tmp_path)
    factory = FakeSessions(tmp_path, f"music-seconds={seconds}")  # no voice: one run, the track
    propose(project, factory, ["t0002"], out=lambda line: None)
    assert load_proposal(project, "t0002")["vocal_free"] == passages


def test_rule_vocals_proposal_unread(tmp_path):
    project = project_with_episodes(tmp_path)
    propose(project, FakeSessions(tmp_path), ["t0002"], out=lambda line: None)
    found = [f for f in check_library(project) if f.code == "vocals_proposal_unread"]
    assert [f.level for f in found] == ["warning"]
    assert "t0002" in found[0].text and "t0001" not in found[0].text
