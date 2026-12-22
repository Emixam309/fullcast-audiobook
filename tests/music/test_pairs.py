"""A computed pair is between recordings: copies count once, five are listed, the strong
variants are the ones to ask."""

from __future__ import annotations

import json

import pytest
from test_show_command import S, music, shown_track

from fullcast.music import hints, paths
from music_builder import write_tracks

PCM = "d" * 64
TRACKS = tuple(f"t{n:04d}" for n in range(1, 9))


def put(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), "utf-8")


def variant(track: str, score: float, at_s: float = 1.0) -> dict:
    return {"track": track, "score": score, "transposition": 0, "at_s": at_s, "other_at_s": 2.0}


def twin(track: str, correlation: float) -> dict:
    return {"track": track, "correlation": correlation}


def measured(project, *, variants=(), twins=()) -> None:
    put(hints.hints_path(project, "t0001"), {
        "format": 1, "track": "t0001", "pcm_sha256": PCM,
        "energy": {"lufs": -18.0, "attacks_per_s": 2.0}, "sung": None,
        "twins": list(twins), "variants": list(variants),
    })  # fmt: skip


def copies(project, track: str, original: str) -> None:
    """``track`` is a copy of the recording ``original``, as the library says."""
    path = paths.library_path(project)
    data = json.loads(path.read_text("utf-8"))
    next(t for t in data["tracks"] if t["id"] == track)["same_as"] = original
    path.write_text(json.dumps(data), "utf-8")


@pytest.fixture
def several(project):
    shown_track(project)
    write_tracks(project, *((t, 10.0, 10 * S) for t in TRACKS))
    return project


def of(found: list, key: str = "score") -> list[tuple[str, float]]:
    return [(v["track"], v[key]) for v in found]


def test_the_copies_of_a_recording_count_once_with_their_best(several):
    copies(several, "t0003", "t0002")
    put(paths.sheet_path(several, "t0004"), {"format": 1, "same_as": ["t0002"]})
    measured(several, variants=[variant("t0003", 0.7, 9.0), variant("t0002", 0.5),
                                variant("t0004", 0.4), variant("t0005", 0.45)],
             twins=[twin("t0004", 0.97), twin("t0002", 0.92)])  # fmt: skip
    found = hints.variants(several, "t0001")
    assert of(found) == [("t0003", 0.7), ("t0005", 0.45)] and found[0]["at_s"] == 9.0
    assert of(hints.twins(several, "t0001"), "correlation") == [("t0004", 0.97)]


def test_on_a_tie_the_smallest_id_is_kept(several):
    copies(several, "t0003", "t0002")
    measured(several, variants=[variant("t0003", 0.5), variant("t0002", 0.5)],
             twins=[twin("t0003", 0.95), twin("t0002", 0.95)])  # fmt: skip
    assert of(hints.variants(several, "t0001")) == [("t0002", 0.5)]
    assert of(hints.twins(several, "t0001"), "correlation") == [("t0002", 0.95)]


@pytest.mark.parametrize(
    ("holder", "named"),
    [("t0001", "t0003"), ("t0003", "t0001"), ("t0006", "t0002"), ("t0002", "t0006"),
     ("t0006", "t0003"), ("t0003", "t0006")],
)  # fmt: skip
def test_an_answer_on_one_copy_closes_the_pair_for_all(several, holder, named):
    copies(several, "t0003", "t0002")
    copies(several, "t0006", "t0001")
    measured(several, variants=[variant("t0002", 0.7), variant("t0005", 0.45)],
             twins=[twin("t0002", 0.95)])  # fmt: skip
    put(paths.sheet_path(several, holder), {"format": 1, "distinct_from": [named]})
    assert of(hints.variants(several, "t0001")) == [("t0005", 0.45)]
    assert hints.twins(several, "t0001") == []


@pytest.mark.parametrize(("score", "ask"), [(0.59, False), (0.6, True), (0.61, True)])
def test_a_variant_is_to_ask_from_the_threshold(several, score, ask):
    measured(several, variants=[variant("t0002", score)], twins=[twin("t0003", 0.9)])
    assert hints.VARIANT_ASK == 0.6
    assert [v["ask"] for v in hints.variants(several, "t0001")] == [ask]
    assert [t["ask"] for t in hints.twins(several, "t0001")] == [True]


def show(project, capsys) -> str:
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert code == 0, said
    return said


def line(said: str, head: str) -> str:
    return next(row for row in said.splitlines() if row.startswith(f"  {head}:"))


def test_show_lists_five_and_counts_the_others(several, capsys):
    scores = (0.8, 0.55, 0.5, 0.45, 0.4, 0.33)
    measured(several, variants=[variant(t, s) for t, s in zip(TRACKS[1:], scores, strict=False)],
             twins=[twin(t, 0.95) for t in TRACKS[1:7]])  # fmt: skip
    said = show(several, capsys)
    same = line(said, "same melody")
    assert same.count("t000") == 5 and "t0007" not in same
    assert same.endswith(", and 1 more from 0.33")
    assert "t0002 (0.80, same key, at 1 s here and 2 s there, to ask)" in same
    assert same.count("to ask") == 1
    twins = line(said, "twins")
    assert twins.count("t000") == 5 and twins.endswith(", and 1 more from 0.95 (1 to ask)")


def test_show_says_when_some_of_the_others_are_to_ask(several, capsys):
    scores = (0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.4)
    measured(several, variants=[variant(t, s) for t, s in zip(TRACKS[1:], scores, strict=True)])
    assert line(show(several, capsys), "same melody").endswith(", and 2 more from 0.40 (1 to ask)")


def test_five_are_listed_without_a_count(several, capsys):
    measured(several, variants=[variant(t, 0.4) for t in TRACKS[1:6]])
    assert "more" not in line(show(several, capsys), "same melody")
