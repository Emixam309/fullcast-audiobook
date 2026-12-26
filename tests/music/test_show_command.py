"""``fullcast music show TRACK``: catalogue, sheet and form; the detail behind the titles rule."""

from __future__ import annotations

import json

from fullcast import cli
from fullcast.music import paths
from music_builder import sound_library, write_settings, write_tracks

S = 48000


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def shown_track(project) -> None:
    """t0001, titled "The Mill on the Hill", with a sheet of text and an analysis."""
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S))
    sound_library(project)
    paths.sheet_path(project, "t0001").write_text(
        json.dumps({"format": 1, "description": "Secret flute by the water", "vocals": "none"}),
        "utf-8",
    )
    document = {
        "format": 1, "track": "t0001", "pcm_sha256": "d" * 64,
        "analyzer": {"name": "fullcast-form", "version": 1, "mode": "degraded"},
        "bpm": 120.0, "beats": [0, 24000], "downbeats": [],
        "sections": [{"start": 0, "end": 480000, "kind": "rise", "level_db": -3.0,
                      "slope_db_10s": 1.5, "brightness": 0.2}],
        "silences": [],
        "articulations": [{"at": 96000, "kind": "phrase", "confirmed": True, "novelty": 0.412},
                          {"at": 144000, "kind": "entry", "confirmed": False, "novelty": 0.1}],
        "repeats": [{"a": 96000, "b": 288000, "bars": 8, "score": 0.91, "gap_db": 1.2}],
        "key_moment": {"at": 480000, "reason": "end of the last rise"}, "uniform": False,
    }  # fmt: skip
    path = paths.analysis_path(project, "t0001")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), "utf-8")


def test_without_a_boundary_the_detail_shows(project, capsys):
    config = project.root / "project.toml"
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    from fullcast.project import Project

    project = Project.load(project.root)
    shown_track(project)
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert code == 0, said
    assert "The Mill on the Hill" in said and "Secret flute by the water" in said
    assert "described by the AI" not in said
    assert "mode degraded" in said and "unreliable" in said
    assert " *2.00 s  phrase, confirmed, novelty 0.412" in said
    assert "  3.00 s  entry, not confirmed, novelty 0.100" in said
    assert "2.00 s <-> 6.00 s  8 bars, score 0.91, gap 1.2 dB" in said
    assert "key moment: 10.00 s (end of the last rise)" in said


def test_past_the_boundary_only_ids_numbers_and_the_private_path(project, capsys):
    shown_track(project)
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert code == 0, said
    for planted in ("Mill on the Hill", "mill-on-the-hill", "invented-album", "Secret flute",
                    "outside-tracks"):  # fmt: skip
        assert planted not in said
    (line,) = [x for x in said.splitlines() if x.startswith("detail")]
    private = project.root / line.split(": ", 1)[1]
    assert private.is_file() and "Secret flute" in private.read_text("utf-8")
    assert "t0001" in said and "novelty 0.412" in said


def test_show_gives_the_bar_of_each_point_when_the_track_has_downbeats(project, capsys):
    shown_track(project)
    path = paths.analysis_path(project, "t0001")
    data = json.loads(path.read_text("utf-8"))
    data["analyzer"]["mode"] = "full"
    data["downbeats"] = [0, 96000, 192000, 288000]  # a bar every 2 s
    path.write_text(json.dumps(data), "utf-8")
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert " *2.00 s  bar 2  phrase" in said and "  3.00 s  bar 2  entry" in said
    assert "2.00 s  bar 2 <-> 6.00 s  bar 4  8 bars" in said


def test_show_gives_the_segments_with_their_length_label_and_bars(project, capsys):
    shown_track(project)
    path = paths.analysis_path(project, "t0001")
    data = json.loads(path.read_text("utf-8"))
    data["analyzer"]["mode"] = "full"
    data["downbeats"] = [0, 96000, 192000, 288000]
    data["segments"] = [{"start": 0, "end": 192000, "label": "intro"},
                        {"start": 192000, "end": 480000, "label": "chorus"}]  # fmt: skip
    path.write_text(json.dumps(data), "utf-8")
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert "segments (2, labels of the structure model):" in said
    assert "0.00 s  bar 1 - 4.00 s  bar 3  4.00 s  intro" in said
    assert "4.00 s  bar 3 - 10.00 s  bar 4  6.00 s  chorus" in said


def test_show_says_when_there_are_no_segments(project, capsys):
    shown_track(project)
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert "segments: none (analysed without the structure model)" in said


def test_show_says_which_sheet_the_ai_described(project, capsys):
    shown_track(project)
    paths.sheet_path(project, "t0001").write_text('{"format": 1, "described_by": "ai"}', "utf-8")
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert code == 0 and "0 grid span(s), described by the AI" in said
