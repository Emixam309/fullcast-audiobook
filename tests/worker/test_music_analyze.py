"""The ``music_analyze`` op on a synthetic track (the reading and the fallback faked)."""

from __future__ import annotations

import io
import json

import numpy as np
from music_signals import bar_tones, pcm

from fullcast.music.analysis import ANALYZER, read_analysis
from fullcast.worker import music_analyze, music_form
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.protocol import (
    MusicAnalyzed,
    MusicAnalyzeItem,
    MusicAnalyzeParams,
    MusicGridSpan,
    from_dict,
)

BAR_S = 2.0
TRACK = pcm(np.stack([bar_tones([220.0, 247.0, 262.0, 294.0] * 4, BAR_S)] * 2, axis=1))
GRID = (MusicGridSpan(0.0, 32.0, 120.0, 0.0, 4),)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def fallback(path):
    return [k * 0.5 for k in range(64)]


def item(tmp_path, *, beats="", grid=(), sha=None, structure="") -> MusicAnalyzeItem:
    source = tmp_path / "build/music/decoded/t0001.flac"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"fLaC")
    return MusicAnalyzeItem("t0001", "build/music/decoded/t0001.flac",
                            sha or pcm_sha256(TRACK), "build/music/analysis/t0001.json", beats,
                            grid, structure)  # fmt: skip


def run(tmp_path, *items):
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    music_analyze.music_analyze(RequestContext(worker, "r1"), MusicAnalyzeParams(items),
                                read=lambda path: TRACK, fallback=fallback)  # fmt: skip
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def beats_file(tmp_path, beats, downbeats, pcm=None) -> str:
    path = tmp_path / "build/music/beats/t0001.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"format": 1, "pcm_sha256": pcm or pcm_sha256(TRACK), "beats": beats,
                "downbeats": downbeats, "bpm": 120.0}  # fmt: skip
    path.write_text(json.dumps(document), encoding="utf-8")
    return "build/music/beats/t0001.json"


def test_beats_come_from_the_grid_then_the_model_then_the_fallback(tmp_path):
    resolve = lambda p: tmp_path / p  # noqa: E731
    full = beats_file(tmp_path, [0.0, 0.5, 1.0, 1.5, 2.0], [0.0, 2.0])
    manual = music_analyze.beats_for(item(tmp_path, beats=full, grid=GRID), fallback=fallback,
                                     resolve=resolve)  # fmt: skip
    assert manual.mode == "manual" and manual.downbeats[:2] == (0, 96000)
    assert len(manual.beats) == 64 and manual.bpm == 120.0
    model = music_analyze.beats_for(item(tmp_path, beats=full), fallback=fallback,
                                    resolve=resolve)  # fmt: skip
    assert model == music_form.Beats((0, 24000, 48000, 72000, 96000), (0, 96000), 120.0, "full")
    alone = music_analyze.beats_for(item(tmp_path), fallback=fallback, resolve=resolve)
    assert alone.mode == "degraded" and alone.downbeats == () and alone.bpm == 120.0


def test_no_pulse_and_no_model_are_told_apart(tmp_path):
    resolve = lambda p: tmp_path / p  # noqa: E731
    empty = item(tmp_path, beats=beats_file(tmp_path, [], []))
    found = music_analyze.beats_for(empty, fallback=fallback, resolve=resolve)
    assert found.mode == "degraded"
    assert music_analyze.degraded_reason(empty, resolve) == "no_beats"
    assert music_analyze.degraded_reason(item(tmp_path), resolve) == "no_model"
    # a beats file of another decoding is no beats file
    other = item(tmp_path, beats=beats_file(tmp_path, [0.0, 0.5], [0.0], pcm="0" * 64))
    assert music_analyze.beats_for(other, fallback=fallback, resolve=resolve).mode == "degraded"
    assert music_analyze.degraded_reason(other, resolve) == "no_model"
    beats_file(tmp_path, [], [])
    results = run(tmp_path, empty)
    assert results["t0001"]["type"] == "result"
    document = json.loads((tmp_path / "build/music/analysis/t0001.json").read_text("utf-8"))
    assert document["degraded"] == "no_beats"


def test_the_analysis_has_every_key_its_mode_and_the_samples_digest(tmp_path):
    results = run(tmp_path, item(tmp_path, grid=GRID))
    data = from_dict(MusicAnalyzed, results["t0001"]["data"])
    assert data.mode == "manual" and data.bpm == 120.0
    path = tmp_path / "build/music/analysis/t0001.json"
    document = json.loads(path.read_text("utf-8"))
    assert list(document) == ["format", "track", "pcm_sha256", "analyzer", "bpm", "beats",
                              "downbeats", "sections", "silences", "articulations", "repeats",
                              "key_moment", "uniform"]  # fmt: skip
    assert document["analyzer"] == {"name": ANALYZER[0], "version": ANALYZER[1],
                                    "mode": "manual"}  # fmt: skip
    assert document["pcm_sha256"] == pcm_sha256(TRACK)
    assert document["articulations"] and document["repeats"]
    assert set(document["articulations"][0]) == {"at", "kind", "confirmed", "novelty"}
    assert set(document["repeats"][0]) == {"a", "b", "bars", "score", "gap_db"}
    found, problems = read_analysis(path)  # the host's strict reader takes it
    assert problems == [] and found.analyzer.mode == "manual"


def test_without_grid_nor_beats_the_analysis_is_degraded(tmp_path):
    results = run(tmp_path, item(tmp_path))
    assert from_dict(MusicAnalyzed, results["t0001"]["data"]).mode == "degraded"
    document = json.loads((tmp_path / "build/music/analysis/t0001.json").read_text("utf-8"))
    assert document["analyzer"]["mode"] == "degraded" and document["downbeats"] == []


def test_a_decoding_whose_samples_changed_is_stale(tmp_path):
    results = run(tmp_path, item(tmp_path, sha="0" * 64))
    assert results["t0001"]["code"] == "stale_input"
    assert not (tmp_path / "build/music/analysis/t0001.json").exists()


def structure_file(tmp_path, beats, downbeats, segments) -> str:
    path = tmp_path / "build/music/structure/t0001.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"format": 1, "track": "t0001", "pcm_sha256": pcm_sha256(TRACK),
                "model": {"name": "harmonix-all", "revision": "0" * 40}, "bpm": 120.0,
                "beats": beats, "downbeats": downbeats, "segments": segments}  # fmt: skip
    path.write_text(json.dumps(document), encoding="utf-8")
    return "build/music/structure/t0001.json"


def test_the_structure_model_gives_the_whole_grid_and_the_segments_on_its_downbeats(tmp_path):
    downbeats = [k * 96000 for k in range(16)]  # a bar every 2 s
    beats = [k * 24000 for k in range(64)]
    segments = [{"start": 0, "end": 400000, "label": "intro"},  # 8.33 s: onto 8 s
                {"start": 400000, "end": 1000000, "label": "chorus"},  # 20.83 s: too far, stays
                {"start": 1000000, "end": 1536000, "label": "end"}]  # fmt: skip
    given = structure_file(tmp_path, beats, downbeats, segments)
    full = beats_file(tmp_path, [0.0, 0.7], [0.0])  # the beats model is not used then
    results = run(tmp_path, item(tmp_path, beats=full, structure=given))
    assert from_dict(MusicAnalyzed, results["t0001"]["data"]).mode == "full"
    document = json.loads((tmp_path / "build/music/analysis/t0001.json").read_text("utf-8"))
    assert document["downbeats"] == downbeats and document["beats"] == beats
    assert document["segments"] == [{"start": 0, "end": 384000, "label": "intro"},
                                    {"start": 384000, "end": 1000000, "label": "chorus"},
                                    {"start": 1000000, "end": 1536000, "label": "end"}]  # fmt: skip
    # a grid of the owner wins; the segments go on its downbeats
    results = run(tmp_path, item(tmp_path, grid=GRID, structure=given))
    document = json.loads((tmp_path / "build/music/analysis/t0001.json").read_text("utf-8"))
    assert document["analyzer"]["mode"] == "manual" and document["segments"][0]["end"] == 384000
