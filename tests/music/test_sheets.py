"""``fullcast.music.sheets``: what the owner says of each track, read and refused."""

from __future__ import annotations

import json

import pytest

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.sheets import (
    VOCALS,
    GridSpan,
    Sheet,
    load_sheet,
    load_sheets,
    sheet_digest,
)
from music_builder import write_settings

FULL = {
    "format": 1,
    "description": "A slow theme on a lone flute.",
    "mood": ["calm", "warm"],
    "energy": 2,
    "vocals": "choir",
    "use_for": ["a quiet morning"],
    "avoid_for": ["a fight"],
    "theme_of": ["the miller"],
    "reserved_for": "the last scene at the mill",
    "forbidden_arrivals": [[12.5, 12.5], [40.0, 44.0]],
    "forward_only": True,
    "same_theme_as": ["t0002"],
    "excerpt_of": "t0003",
    "distinct_from": ["t0004", "t0005"],
    "grid": [{"from_s": 0.0, "to_s": 60.0, "bpm": 132.0, "downbeat_s": 0.25,
              "beats_per_bar": 4}],
    "notes": "Invented.",
}  # fmt: skip


def write_sheet(project, track: str, data) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_a_track_without_a_sheet_has_an_empty_sheet(project):
    write_settings(project)
    assert load_sheet(project, "t0001") == Sheet()
    assert Sheet().vocals == "unknown" and VOCALS == ("none", "sung", "choir", "unknown")
    assert load_sheets(project) == {}


def test_every_field_is_read(project):
    write_settings(project)
    write_sheet(project, "t0001", FULL)
    sheet = load_sheet(project, "t0001")
    assert sheet == Sheet(
        description="A slow theme on a lone flute.", mood=("calm", "warm"), energy=2,
        vocals="choir", use_for=("a quiet morning",), avoid_for=("a fight",),
        theme_of=("the miller",), reserved_for="the last scene at the mill",
        forbidden_arrivals=((12.5, 12.5), (40.0, 44.0)), forward_only=True,
        same_theme_as=("t0002",), excerpt_of="t0003", distinct_from=("t0004", "t0005"),
        grid=(GridSpan(0.0, 60.0, 132.0, 0.25, 4),), notes="Invented.",
    )  # fmt: skip
    assert load_sheets(project) == {"t0001": sheet}


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"colour": "blue"}, "colour: unknown key"),
        ({"vocals": "humming"}, "vocals: expected one of none, sung, choir, unknown"),
        ({"energy": 4}, "energy: expected an integer from 1 to 3"),
        ({"energy": True}, "energy: expected an integer from 1 to 3"),
        ({"format": 1.0}, "format: expected 1"),
    ],
)
def test_a_wrong_field_is_refused_with_the_path(project, change, named):
    write_settings(project)
    write_sheet(project, "t0001", {**FULL, **change})
    with pytest.raises(MusicError) as raised:
        load_sheet(project, "t0001")
    assert "music/sheets/t0001.json" in str(raised.value).replace("\\", "/")
    assert any(named in p for p in raised.value.problems), raised.value.problems
    with pytest.raises(MusicError):
        load_sheets(project)


def test_every_problem_of_a_sheet_is_named_at_once(project):
    write_settings(project)
    write_sheet(project, "t0001", {"format": 1, "vocals": "x", "energy": 0, "mood": "calm",
                                   "grid": [{"from_s": 5, "to_s": 2, "bpm": 90,
                                             "downbeat_s": 5, "beats_per_bar": 4}]})  # fmt: skip
    with pytest.raises(MusicError) as raised:
        load_sheet(project, "t0001")
    assert len(raised.value.problems) == 4, raised.value.problems


def test_the_digest_follows_vocals_only():
    assert sheet_digest(Sheet(vocals="none")) != sheet_digest(Sheet(vocals="sung"))
    assert sheet_digest(Sheet(description="a")) == sheet_digest(Sheet(description="b"))
