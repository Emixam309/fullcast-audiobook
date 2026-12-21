"""Proposals: read back as written, unknown keys refused, the hidden ones in the store under a
name that carries neither voice nor volume."""

from __future__ import annotations

import json

import pytest

from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import (
    Made,
    Part,
    Proposal,
    RefProposal,
    find_proposal,
    load_proposal,
    new_proposal_path,
    save_proposal,
    window_of,
)
from scout_builder import clipped, scout_project, write_cast

A1 = "serie-s1_e01_0000085"


def proposal(volume=None) -> Proposal:
    parts = (Part(A1, (0.85, 2.0)), Part(A1, (0.85, 2.0), start=0.1, end=0.9, gap=0.2))
    return Proposal(
        voice="Ilse",
        dub="serie-s1",
        volume=volume,
        timbre_only=False,
        refs={"calm": RefProposal(parts, why="steady")},
        made={"calm": Made("serie-s1", "2026-12-21")},
    )


def test_a_proposal_is_read_back_as_written(tmp_path):
    path = tmp_path / "ilse.json"
    save_proposal(path, proposal())
    assert load_proposal(path) == proposal()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 1 and "volume" not in data
    assert data["refs"]["calm"]["parts"][1] == {
        "clip": A1, "window": [0.85, 2.0], "from": 0.1, "to": 0.9, "gap": 0.2,
    }  # fmt: skip


def test_an_unknown_key_is_refused(tmp_path):
    path = tmp_path / "ilse.json"
    save_proposal(path, proposal())
    data = json.loads(path.read_text(encoding="utf-8"))
    data["refs"]["calm"]["parts"][0]["start"] = 1.0
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ScoutError) as caught:
        load_proposal(path)
    assert caught.value.code == "proposal"


def test_a_hidden_proposal_is_found_by_its_content(tmp_path):
    project = scout_project(tmp_path)
    readable = new_proposal_path(project, "Ilse", None, hidden=False)
    assert readable == project.root / "media" / "proposals" / "ilse.json"
    assert new_proposal_path(project, "Ilse", "vol01", hidden=False).name == "ilse.vol01.json"
    hidden = new_proposal_path(project, "Ilse", "vol02", hidden=True)
    assert hidden.parent == project.root / "media-store" / "proposals"
    assert hidden.name == "prop-0001.json"  # neither the voice nor the volume
    save_proposal(hidden, proposal("vol02"))
    assert find_proposal(project, "Ilse", "vol02") == hidden
    assert find_proposal(project, "Ilse", None) is None
    save_proposal(readable, proposal())
    assert find_proposal(project, "Ilse", None) == readable


def test_the_window_of_a_clip_comes_from_clips_tsv(tmp_path, monkeypatch):
    project = scout_project(tmp_path, None)
    write_cast(project, ["Ilse"])
    clipped(project, monkeypatch, {"e01": [(1.0, 2.0, "Ilse", "We ride at dawn.")]})
    start, end = window_of(project, A1)
    assert start == pytest.approx(0.85) and end > start
    with pytest.raises(ScoutError) as caught:
        window_of(project, "serie-s1_e01_0001234")
    assert caught.value.code == "clip_unknown"
