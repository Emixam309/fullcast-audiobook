"""``fullcast.music.analysis``: the strict reader, the grid, and the two library rules."""

from __future__ import annotations

import json

from fullcast.music import analysis, paths
from fullcast.music.analysis import grid_beats, load_analysis, parse_analysis, read_beats_file
from fullcast.music.check import RULES, check_library
from fullcast.music.sheets import GridSpan
from fullcast.worker import music_form
from music_builder import light, sound_library, write_settings, write_tracks

S = 48000


def document(track="t0001", mode="full", pcm="d" * 64) -> dict:
    return {
        "format": 1, "track": track, "pcm_sha256": pcm,
        "analyzer": {"name": "fullcast-form", "version": 1, "mode": mode},
        "bpm": 120.0, "beats": [0, 24000], "downbeats": [0],
        "sections": [{"start": 0, "end": 480000, "kind": "loud", "level_db": 0.0,
                      "slope_db_10s": 0.0, "brightness": 0.0}],
        "silences": [[100, 20000]],
        "articulations": [{"at": 0, "kind": "phrase", "confirmed": False, "novelty": 0.31}],
        "repeats": [{"a": 0, "b": 96000, "bars": 2, "score": 0.8, "gap_db": 1.5}],
        "key_moment": {"at": 96000, "reason": "end of the last rise"}, "uniform": False,
    }  # fmt: skip


def test_the_vocabulary_is_the_worker_s():
    assert analysis.MODES == music_form.MODES
    assert analysis.SECTION_KINDS == music_form.SECTION_KINDS
    assert analysis.ARTICULATION_KINDS == music_form.ARTICULATION_KINDS


def test_a_well_formed_analysis_is_read_with_every_field():
    problems: list[str] = []
    found = parse_analysis(document(), problems)
    assert problems == []
    assert found.analyzer == analysis.Analyzer("fullcast-form", 1, "full")
    assert found.articulations[0]["novelty"] == 0.31 and found.repeats[0]["gap_db"] == 1.5
    assert found.silences == ((100, 20000),)


def test_every_fault_is_named_at_once():
    bad = document()
    bad.update(format=1.0, extra=True, uniform="no")
    bad["articulations"][0]["kind"] = "bridge"
    bad["repeats"][0].pop("gap_db")
    problems: list[str] = []
    assert parse_analysis(bad, problems) is None
    text = " | ".join(problems)
    for part in ("unknown keys: extra", "format", "articulations[0]", "repeats[0]", "uniform"):
        assert part in text


def test_a_grid_gives_beats_and_downbeats_in_samples():
    beats, downbeats, bpm = grid_beats([GridSpan(1.0, 4.0, 120.0, 0.0, 4)])
    assert beats == [round(t * S) for t in (1.0, 1.5, 2.0, 2.5, 3.0, 3.5)]
    assert downbeats == [2 * S] and bpm == 120.0


def test_a_beats_file_belongs_to_its_decoding_and_without_beats_is_not_usable(tmp_path):
    path = tmp_path / "b.json"
    document = {"format": 1, "pcm_sha256": "d" * 64, "beats": [], "downbeats": [], "bpm": 0}
    path.write_text(json.dumps(document), "utf-8")
    assert not read_beats_file(path, "d" * 64).usable
    assert read_beats_file(path, "e" * 64) is None
    assert read_beats_file(tmp_path / "none.json", "d" * 64) is None


def test_the_reason_of_a_degraded_analysis_is_read_and_older_files_without_it_still_are():
    problems: list[str] = []
    with_reason = {**document(mode="degraded"), "degraded": "no_beats"}
    assert parse_analysis(with_reason, problems).degraded == "no_beats" and problems == []
    assert parse_analysis(document(mode="degraded"), problems).degraded == ""
    parse_analysis({**document(mode="full"), "degraded": "no_model"}, problems)
    assert problems and "degraded" in problems[0]


def library_with_analysis(project, mode="full", pcm="d" * 64):
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S))
    sound_library(project)
    path = paths.analysis_path(project, "t0001")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document(mode=mode, pcm=pcm)), "utf-8")


def test_rule_analysis_stale(project):
    library_with_analysis(project, pcm="e" * 64)
    found = check_library(project)
    assert [(f.code, f.level) for f in found] == [("analysis_stale", RULES["analysis_stale"])]
    assert "build/music/check/analysis_stale.txt" in found[0].text
    assert load_analysis(project, "t0001").pcm_sha256 == "e" * 64


def test_rule_analysis_degraded(project):
    library_with_analysis(project, mode="degraded")
    (finding,) = check_library(project)
    assert finding.code == "analysis_degraded" and finding.level == "warning"
    write_settings(project, light())  # bars only matter to transitions
    assert check_library(project) == []
    write_settings(project)
    library_with_analysis(project, mode="full")
    assert check_library(project) == []


def test_segments_are_read_and_an_analysis_written_before_them_still_is():
    problems: list[str] = []
    old = parse_analysis(document(), problems)
    assert problems == [] and old.segments is None
    segments = [{"start": 0, "end": 96000, "label": "intro"},
                {"start": 96000, "end": 480000, "label": "chorus"}]  # fmt: skip
    found = parse_analysis({**document(), "segments": segments}, problems)
    assert problems == [] and found.segments == tuple(segments)
    parse_analysis({**document(), "segments": [{"start": 0, "end": 9, "label": "drop"}]}, problems)
    assert problems and "segments[0]" in problems[0]


def test_segment_bounds_go_on_the_nearest_downbeat_within_the_tolerance():
    downbeats = [0, 96000, 192000, 288000]
    found = analysis.snap_segments(
        [(96000 + 20000, 400000, "verse"), (0, 96000 + 20000, "intro")], downbeats
    )
    assert found == [{"start": 0, "end": 96000, "label": "intro"},
                     {"start": 96000, "end": 400000, "label": "verse"}]  # fmt: skip
    far = analysis.snap_segments([(0, 140000, "intro"), (140000, 400000, "verse")], downbeats)
    assert far[0]["end"] == 140000  # 0.92 s from the nearest downbeat: left where it is
