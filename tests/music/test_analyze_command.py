"""``fullcast music analyze`` against the fake worker."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.events import read_events
from fullcast.music import paths, sessions, staging
from fullcast.music.analysis import load_analysis
from fullcast.music.library import TrackFile, add_files, update_library
from music_builder import FakeSessions, with_tracks, write_settings


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def work(project, tmp_path):
    """Two invented tracks outside the project, taken in as t0001 and t0002."""
    folder = tmp_path / "invented-album"
    folder.mkdir()
    files = [folder / "mill-on-the-hill.flac", folder / "harbour-song.flac"]
    for n, file in enumerate(files):
        file.write_bytes(bytes([n + 1]) * 2000)
    write_settings(project, with_tracks((folder.as_posix(), "auto")))
    found = [TrackFile(f.as_posix(), staging.sha256_of(f), f.stat().st_size) for f in files]
    update_library(project, lambda lib: add_files(lib, found, exists=lambda p: Path(p).exists())[0])
    return project


def use(monkeypatch, tmp_path, scenario="music-seconds=10") -> FakeSessions:
    fake = FakeSessions(tmp_path / scenario.replace("=", "-").replace(",", "_"), scenario)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


def kinds(project) -> list[str]:
    return [e["kind"] for e in read_events(project)]


def test_analyze_decodes_measures_then_writes_the_analysis(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in fake.requests()] == [
        "music_decode",
        "music_structure",
        "music_beats",
        "music_analyze",
        "music_hints",
    ]
    (item,) = fake.requests("music_analyze")[0]["params"]["items"]
    assert item["beats"] == "build/music/beats/t0001.json" and item["grid"] == []
    assert load_analysis(work, "t0001").analyzer.mode == "full"
    assert "t0001: analysed (full)" in said and "1 track(s) analysed (0 degraded)" in said
    assert "gpu_acquired" in kinds(work)  # the beats model takes the GPU lock
    (event,) = [e for e in read_events(work) if e["kind"] == "music_analyzed"]
    assert event["tracks"] == 1 and event["degraded"] == 0


def test_an_unchanged_track_is_not_analysed_twice_and_a_change_analyses_it_again(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    music(work, "analyze", "t0001", capsys=capsys)
    again = use(monkeypatch, tmp_path / "second")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0 and "0 track(s) analysed" in said
    assert [r["op"] for r in again.requests()] == ["music_structure"]  # asked again, nothing made
    # new beats from the model
    beats = paths.beats_path(work, "t0001")
    pcm = load_analysis(work, "t0001").pcm_sha256
    beats.write_text(json.dumps({"format": 1, "pcm_sha256": pcm, "beats": [0.0, 0.4, 0.8, 1.2, 1.6],
                                 "downbeats": [0.0, 1.6], "bpm": 150.0}), "utf-8")  # fmt: skip
    fake = use(monkeypatch, tmp_path / "third")
    music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == ["music_structure", "music_analyze"]
    assert load_analysis(work, "t0001").downbeats == (0, 76800)
    # a grid written by hand wins: manual, without the beats model
    sheet = paths.sheet_path(work, "t0001")
    sheet.parent.mkdir(parents=True, exist_ok=True)
    grid = [{"from_s": 0.0, "to_s": 8.0, "bpm": 120.0, "downbeat_s": 0.0, "beats_per_bar": 4}]
    sheet.write_text(json.dumps({"format": 1, "grid": grid}), "utf-8")
    fake = use(monkeypatch, tmp_path / "fourth")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == ["music_structure", "music_analyze"]
    assert "t0001: analysed (manual)" in said
    assert json.loads(sheet.read_text("utf-8"))["grid"] == grid  # never written over
    # the decoding changed
    library = paths.library_path(work)
    data = json.loads(library.read_text("utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = "e" * 64
    library.write_text(json.dumps(data), "utf-8")
    fake = use(monkeypatch, tmp_path / "fifth")
    music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == ["music_structure", "music_analyze", "music_hints"]
    assert load_analysis(work, "t0001").pcm_sha256 == "e" * 64


def test_no_gpu_analyses_degraded_without_the_gpu(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "analyze", "t0001", "--no-gpu", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in fake.requests()] == ["music_decode", "music_analyze", "music_hints"]
    assert "t0001: analysed (degraded)" in said and "unreliable" in said
    assert "gpu_acquired" not in kinds(work)


def test_an_image_without_the_beats_model_says_to_rebuild_it_and_goes_on_degraded(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path, "music-seconds=10,no-beats")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0, said
    assert "rebuild the image (docs/developing/engine.md, section 4)" in said
    assert load_analysis(work, "t0001").analyzer.mode == "degraded"


def test_a_beats_model_failure_stops_without_any_analysis(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path, "music-seconds=10,beats-error=weights refused by sum")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 1
    assert "weights refused by sum" in said and "--no-gpu" in said
    assert fake.requests("music_analyze") == []
    assert load_analysis(work, "t0001") is None


def test_all_takes_every_track_and_only_music_analysis_changes(work, tmp_path, monkeypatch,
                                                                capsys):  # fmt: skip
    use(monkeypatch, tmp_path)
    before = {p: p.read_bytes() for p in paths.music_dir(work).rglob("*") if p.is_file()
              and p.name != "library.json"}  # fmt: skip
    code, said = music(work, "analyze", "--all", capsys=capsys)
    assert code == 0 and "2 track(s) analysed" in said
    after = {p for p in paths.music_dir(work).rglob("*") if p.is_file()}
    new = {p.relative_to(work.root).as_posix() for p in after - set(before)} - {
        "music/.lock",
        "music/library.json",
    }
    assert new == {"music/analysis/t0001.json", "music/analysis/t0002.json"}
    assert all(p.read_bytes() == data for p, data in before.items())


def test_an_analysis_the_worker_made_badly_never_enters_music(work, tmp_path, monkeypatch,
                                                               capsys):  # fmt: skip
    use(monkeypatch, tmp_path, "music-seconds=10,analysis-bad=t0001")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert "t0001: the worker's analysis was refused" in said
    assert not paths.analysis_path(work, "t0001").exists()


def test_past_the_boundary_nothing_but_ids_and_numbers(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path, "music-seconds=10,item-error=t0001")
    code, said = music(work, "analyze", "--all", "--no-gpu", capsys=capsys)
    for planted in ("mill-on-the-hill", "harbour-song", "invented-album"):
        assert planted not in said
    assert "t0001: not decoded (failed)" in said


def test_an_unknown_track_is_refused_before_anything(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = music(work, "analyze", "t0099", capsys=capsys)
    assert code == 1 and fake.requests() == []


def test_nothing_named_is_refused(work, capsys):
    code, said = music(work, "analyze", capsys=capsys)
    assert code == 1 and "--all" in said


def test_a_degraded_analysis_is_measured_again_with_the_gpu(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first")
    music(work, "analyze", "t0001", "--no-gpu", capsys=capsys)
    assert load_analysis(work, "t0001").degraded == "no_model"
    fake = use(monkeypatch, tmp_path / "second")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == ["music_structure", "music_beats", "music_analyze"]
    assert load_analysis(work, "t0001").analyzer.mode == "full"


def test_a_track_without_a_pulse_says_so_and_is_not_measured_again(work, tmp_path, monkeypatch,
                                                                   capsys):  # fmt: skip
    use(monkeypatch, tmp_path / "first", "music-seconds=10,no-pulse")
    music(work, "analyze", "t0001", capsys=capsys)
    assert load_analysis(work, "t0001").degraded == "no_beats"
    fake = use(monkeypatch, tmp_path / "second")
    music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == ["music_structure"]


def test_a_decoding_made_again_alike_keeps_the_full_analysis(work, tmp_path, monkeypatch,
                                                             capsys):  # fmt: skip
    use(monkeypatch, tmp_path / "first")
    music(work, "analyze", "t0001", capsys=capsys)
    analysis = paths.analysis_path(work, "t0001")
    before = analysis.read_bytes()
    # the decoding is newer than the beats file, and then the beats file is gone
    decoded = paths.decoded_path(work, "t0001")
    later = paths.beats_path(work, "t0001").stat().st_mtime + 100
    os.utime(decoded, (later, later))
    fake = use(monkeypatch, tmp_path / "second")
    music(work, "analyze", "t0001", capsys=capsys)
    assert [r["op"] for r in fake.requests()] == [
        "music_structure"
    ] and analysis.read_bytes() == before
    paths.beats_path(work, "t0001").unlink()
    for name in ("third", "fourth"):
        fake = use(monkeypatch, tmp_path / name)
        words = ("--no-gpu",) if name == "third" else ()
        code, said = music(work, "analyze", "t0001", *words, capsys=capsys)
        assert [r["op"] for r in fake.requests()] == (
            [] if words else ["music_structure"]
        ) and analysis.read_bytes() == before, said


def test_no_gpu_never_replaces_a_full_analysis(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first")
    music(work, "analyze", "t0001", capsys=capsys)
    analysis = paths.analysis_path(work, "t0001")
    data = json.loads(analysis.read_text("utf-8"))
    data["analyzer"]["version"] = 0  # an older analyzer: to be made again
    analysis.write_text(json.dumps(data), "utf-8")
    paths.beats_path(work, "t0001").unlink()
    before = analysis.read_bytes()
    use(monkeypatch, tmp_path / "second")
    code, said = music(work, "analyze", "t0001", "--no-gpu", capsys=capsys)
    assert analysis.read_bytes() == before
    assert "1 analysis(es) left as they are" in said


def test_without_the_structure_layer_a_count_says_the_segments_are_missing(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path)
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0 and load_analysis(work, "t0001").segments is None
    assert "1 track(s) without segments" in said and "--build-arg STRUCTURE_MODEL=1" in said


def test_with_the_structure_layer_the_analysis_takes_its_grid_and_its_segments(
    work, tmp_path, monkeypatch, capsys
):
    fake = use(monkeypatch, tmp_path, "music-seconds=20,structure")
    code, said = music(work, "analyze", "t0001", capsys=capsys)
    assert code == 0, said
    assert [r["op"] for r in fake.requests()] == ["music_decode", "music_structure",
                                                  "music_analyze", "music_hints"]  # fmt: skip
    found = load_analysis(work, "t0001")
    assert found.analyzer.mode == "full" and found.bpm == 100.0
    assert found.downbeats[:3] == (0, 115200, 230400)
    # 9.5 s goes onto the downbeat at 9.6 s
    assert found.segments == ({"start": 0, "end": 460800, "label": "intro"},
                              {"start": 460800, "end": 960000, "label": "verse"})  # fmt: skip
    again = use(monkeypatch, tmp_path / "again", "music-seconds=20,structure")
    music(work, "analyze", "t0001", capsys=capsys)
    assert again.requests() == []


def test_an_analysis_without_segments_is_made_again_when_the_layer_comes_never_the_reverse(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    music(work, "analyze", "t0001", capsys=capsys)
    assert load_analysis(work, "t0001").segments is None
    use(monkeypatch, tmp_path / "second", "music-seconds=10,structure")
    music(work, "analyze", "t0001", capsys=capsys)
    assert load_analysis(work, "t0001").segments
    analysis = paths.analysis_path(work, "t0001")
    data = json.loads(analysis.read_text("utf-8"))
    data["analyzer"]["version"] = 0  # an older analyzer: to be made again
    analysis.write_text(json.dumps(data), "utf-8")
    paths.structure_path(work, "t0001").unlink()
    before = analysis.read_bytes()
    for words in (("--no-gpu",), ()):  # without the GPU, then with an image without the layer
        use(monkeypatch, tmp_path / f"run{len(words)}")
        code, said = music(work, "analyze", "t0001", *words, capsys=capsys)
        assert analysis.read_bytes() == before, said
        assert "1 analysis(es) left as they are" in said
