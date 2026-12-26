"""The tolerant pass, its confirmations by ear, and the uses (fake worker)."""

from __future__ import annotations

import json

from recognize_builder import PLANTED, project_with_media_items

from fullcast.music import paths
from fullcast.music.recognize import (
    ask_confirmations,
    load_cues,
    recognize,
    record_confirmations,
    usages,
    write_cues,
)
from fullcast.review.requests import RequestStore
from music_builder import FakeSessions


def quiet(line: str) -> None:
    pass


def test_the_tolerant_pass_reads_the_track_without_voices_and_marks_its_passages(tmp_path):
    project = project_with_media_items(tmp_path)
    factory = FakeSessions(tmp_path)
    assert recognize(project, factory, "serie-s1", tolerant=True, out=quiet) == {"e01": 1, "e02": 1}
    asked = factory.requests("music_recognize")[-1]["params"]
    assert asked["tolerant"] is True
    assert all(i["source"].endswith("rest.flac") for i in asked["items"])
    (cue,) = load_cues(project, "serie-s1", "e01")
    assert (cue["pass"], cue["band"], cue["confirmed"]) == ("tolerant", "rest", None)
    assert usages(project, "serie-s1", "e01") == []  # a hint, not a use


def test_the_full_mix_not_kept_skips_the_media_item_with_the_command_to_run(tmp_path):
    project = project_with_media_items(tmp_path)
    said: list[str] = []
    counts = recognize(project, FakeSessions(tmp_path), "serie-s1", ["e01"], tolerant=True,
                       full_mix=True, out=said.append)  # fmt: skip
    assert counts == {}
    assert any("fullcast media prepare serie-s1 e01" in line for line in said)


def test_confirmations_by_ear_and_no_pass_loses_them(tmp_path):
    project = project_with_media_items(tmp_path)
    factory = FakeSessions(tmp_path)
    recognize(project, factory, "serie-s1", out=quiet)
    recognize(project, factory, "serie-s1", tolerant=True, out=quiet)
    assert [c["pass"] for c in load_cues(project, "serie-s1", "e01")] == ["strict", "tolerant"]

    said: list[str] = []
    made = ask_confirmations(project, factory, "serie-s1", out=said.append)
    assert len(made) == 2  # one request per media item
    store = RequestStore(project)
    hidden = [r for r in made if store.load(r).volume == "vol02"]
    assert len(hidden) == 1 and store.load(hidden[0]).anonymous
    texts = [*said, *(p.read_text(encoding="utf-8") for p in store.base.rglob("*.json"))]
    texts += [p.read_text(encoding="utf-8") for p in paths.sources_dir(project).rglob("*.json")]
    assert not any(PLANTED in t for t in texts)
    assert ask_confirmations(project, factory, "serie-s1", out=quiet) == []  # held by a request
    answers = {}
    for request_id in made:
        (item,) = store.load(request_id).items
        assert item.select == "none" and len(item.variants) == 2
        assert item.defects == ("not this track",)
        refuse = store.load(request_id).volume == "vol02"
        media_item = item.variants[0].media
        answers[request_id] = refuse
        store.submit(request_id, {"items": {item.id: {
            "defects": {media_item: ["not this track"] if refuse else []}}}})  # fmt: skip
    assert record_confirmations(project, out=quiet) == {"confirmed": 1, "refused": 1, "waiting": 0}
    assert all(store.load(r).closed_at for r in made)
    assert [c["pass"] for c in usages(project, "serie-s1", "e01")] == ["strict", "tolerant"]
    assert [c["pass"] for c in usages(project, "serie-s1", "e02")] == ["strict"]

    recognize(project, factory, "serie-s1", tolerant=True, out=quiet)  # found again
    recognize(project, factory, "serie-s1", out=quiet)
    tolerant = [c for c in load_cues(project, "serie-s1", "e01") if c["pass"] == "tolerant"]
    assert [c["confirmed"] for c in tolerant] == [True]
    path = paths.sources_dir(project) / "serie-s1" / "e01.cues.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["cues"] = [c for c in data["cues"] if c["pass"] == "tolerant"]
    data["cues"][0]["start"] = 500.0  # no longer found: an answer is still kept
    data["cues"][0]["end"] = 520.0
    path.write_text(json.dumps(data), encoding="utf-8")
    recognize(project, factory, "serie-s1", tolerant=True, out=quiet)
    found = [c["confirmed"] for c in load_cues(project, "serie-s1", "e01")]
    assert sorted(found, key=str) == [None, True]
    assert all(store.folder(r).is_dir() for r in made)


def strict_cue(start: float, end: float) -> dict:
    return {"start": start, "end": end, "track": "t0002", "track_offset": 0.0, "votes": 40,
            "pass": "strict", "band": "rest", "confirmed": None}  # fmt: skip


def test_no_hint_where_the_strict_pass_found_something_and_the_counts_are_said(tmp_path):
    project = project_with_media_items(tmp_path)
    factory = FakeSessions(tmp_path, "music-seconds=10,music-weak=3")
    # the fake worker's hint is 60-88 s: inside a strict passage in e01, away from it in e02
    write_cues(project, "serie-s1", "e01", [strict_cue(50.0, 100.0)])
    write_cues(project, "serie-s1", "e02", [strict_cue(10.0, 60.0)])  # touching is not overlap
    said: list[str] = []
    counts = recognize(project, factory, "serie-s1", tolerant=True, out=said.append)
    assert counts == {"e01": 0, "e02": 1}
    assert [c["pass"] for c in load_cues(project, "serie-s1", "e01")] == ["strict"]
    left = "left out: {} on a strict passage, 3 with too few votes"
    assert f"e01: 0 passage(s), 0.0 min; {left.format(1)}" in said
    assert f"e02: 1 passage(s), 0.5 min; {left.format(0)}" in said

    (request_id,) = ask_confirmations(project, factory, "serie-s1", out=quiet)  # the kept one
    assert RequestStore(project).load(request_id).volume == "vol02"


def test_a_hint_that_half_overlaps_a_strict_passage_is_left_out_whole(tmp_path):
    project = project_with_media_items(tmp_path)
    write_cues(project, "serie-s1", "e01", [strict_cue(40.0, 70.0)])
    counts = recognize(project, FakeSessions(tmp_path), "serie-s1", ["e01"], tolerant=True,
                       out=quiet)  # fmt: skip
    assert counts == {"e01": 0}  # the tolerant pass has no shortest duration to keep a part by
    assert [c["pass"] for c in load_cues(project, "serie-s1", "e01")] == ["strict"]
