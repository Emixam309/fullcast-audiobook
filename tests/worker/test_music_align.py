"""An edit of a source measured on the media item (``music_align``), on synthetic sounds."""

from __future__ import annotations

import io
import json

import numpy as np
from music_signals import pcm

from fullcast.worker import music_align as ma
from fullcast.worker import music_candidates as mc
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.protocol import MusicAlignItem, MusicAlignParams

M = ma.MEL_RATE
S = 48000
BEATS = np.arange(0.0, 60.0, 0.5)


def notes(seconds: float, seed: int = 3) -> np.ndarray:
    """Chords of three random tones, a new one every quarter of a second (mono, 16 kHz)."""
    rng = np.random.default_rng(seed)
    step = M // 4
    t = np.arange(step) / M
    parts = []
    for _ in range(int(seconds * 4)):
        freqs = rng.uniform(200.0, 4000.0, 3)
        parts.append(sum(np.sin(2 * np.pi * f * t) for f in freqs) * rng.uniform(0.05, 0.2))
    return np.concatenate(parts).astype(np.float32)


def heard(signal: np.ndarray, seed: int = 9) -> np.ndarray:
    """As a source mixes it: quieter, smoothed, under noise."""
    smooth = np.convolve(signal, np.ones(3) / 3, mode="same") * 0.4
    return (smooth + np.random.default_rng(seed).normal(0.0, 0.005, len(smooth))).astype(np.float32)


def measure(media_item, track, kind, at, until, from_, to):
    return ma.align_edit(ma.spectrum(media_item), ma.spectrum(track), BEATS, kind, at, until,
                         from_, to)  # fmt: skip


TRACK = notes(60)


def part(a: float, b: float) -> np.ndarray:
    return TRACK[int(a * M) : int(b * M)]


def test_a_jump_and_a_loop_are_confirmed_on_the_beats_from_rough_points():
    jump = heard(np.concatenate([part(0, 20), part(35, 55)]))
    found = measure(jump, TRACK, "jump", 20.3, 19.6, 19.8, 35.4)
    assert found.confirmed and not found.ambiguous
    assert (found.from_s, found.to_s) == (20.0, 35.0)
    loop = heard(np.concatenate([part(0, 30), part(10, 40)]))
    found = measure(loop, TRACK, "loop", 30.4, 29.7, 29.6, 10.3)
    assert found.confirmed and (found.from_s, found.to_s) == (30.0, 10.0)
    assert measure(loop, TRACK, "loop", 30.4, 29.7, 29.6, 10.3) == found  # same input, same result


def test_an_entry_is_confirmed_where_the_track_starts():
    other = heard(notes(10, seed=11))
    entry = np.concatenate([other, heard(part(25, 45))])
    found = measure(entry, TRACK, "entry", 10.2, 10.2, None, 25.3)
    assert found.confirmed and found.from_s is None and found.to_s == 25.0


def test_no_edit_and_an_unrelated_sound_are_not_confirmed():
    straight = heard(part(0, 40))
    assert not measure(straight, TRACK, "jump", 20.3, 19.6, 19.8, 35.4).confirmed
    unrelated = heard(notes(40, seed=21))
    found = measure(unrelated, TRACK, "jump", 20.3, 19.6, 19.8, 35.4)
    assert not found.confirmed and not found.ambiguous


def test_a_repeated_section_taken_for_a_loop_is_ambiguous():
    y = notes(10, seed=5)
    track = np.concatenate([notes(10, seed=4), y, y, notes(10, seed=6)])
    found = measure(heard(track), track, "loop", 22.0, 21.5, 21.5, 11.5)
    assert not found.confirmed and found.ambiguous


# -- from_source and the op --------------------------------------------------------------------


def analysis(arts_every_s: float = 1.0) -> dict:
    return {
        "format": 1, "analyzer": {"name": "fullcast-form", "version": 1, "mode": "full"},
        "bpm": 120.0, "beats": list(range(0, 60 * S, S // 2)),
        "downbeats": list(range(0, 60 * S, 2 * S)),
        "sections": [{"start": 0, "end": 60 * S, "kind": "loud", "level_db": -6.0,
                      "slope_db_10s": 0.0, "brightness": 0.0}],
        "silences": [], "repeats": [], "key_moment": None, "uniform": False,
        "articulations": [{"at": round(t * S), "kind": "phrase", "confirmed": True,
                           "novelty": 0.5} for t in np.arange(0, 60, arts_every_s)],
    }  # fmt: skip


SAMPLES = pcm(np.repeat(np.repeat(TRACK, 3)[:, None], 2, axis=1))  # 48 kHz stereo


def test_from_source_keeps_the_measured_jump():
    c = mc.from_source("jump", 20 * S, 35 * S, analysis(), SAMPLES)
    depart, arrive = mc._points(c)
    assert (c.kind, c.origin, c.fade_samples, c.pre_roll) == ("jump", "source", mc.CUT,
                                                              mc.PRE_ROLL)  # fmt: skip
    assert arrive - depart == 15 * S
    assert mc.from_source("entry", None, 70 * S, analysis(), SAMPLES) is None


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def run(tmp_path, specs: dict[str, dict]) -> tuple[dict, list]:
    for name in ("build/music/decoded/t0001.flac", "build/media/e01.rest.flac"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"fLaC")
    media_item = heard(np.concatenate([part(0, 20), part(35, 55)]))
    asked = []

    def read(path, rate):
        asked.append((path.name, rate))
        return media_item if path.name.startswith("e01") else TRACK

    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    items = tuple(MusicAlignItem(k, json.dumps(v)) for k, v in specs.items())
    ma.music_align(RequestContext(worker, "r1"), MusicAlignParams(items), read=read,
                   read_pcm=lambda path: SAMPLES)  # fmt: skip
    said = {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}
    return said, asked


def spec(**more) -> dict:
    track = {
        "track": "t0001",
        "decoded": "build/music/decoded/t0001.flac",
        "pcm_sha256": pcm_sha256(SAMPLES),
        "analysis": analysis(),
        "forbidden_arrivals": [],
        "forward_only": False,
        "taken": [],
        "kept_loops": [],
    }
    track.update(more.pop("track", {}))
    return {"track": track, "media_item": "build/media/e01.rest.flac", "kind": "jump",
            "at_s": 20.3, "until_s": 19.6, "from": 19.8, "to": 35.4, **more}  # fmt: skip


def test_the_op_gives_a_candidate_once_per_file_and_keeps_the_common_rules(tmp_path):
    said, asked = run(tmp_path, {
        "a": spec(), "b": spec(track={"forbidden_arrivals": [[30, 40]]}),
        "c": spec(track={"analysis": analysis(arts_every_s=30.0)}),
        "d": spec(track={"pcm_sha256": "0" * 64}), "e": spec(media_item="../outside.flac"),
    })  # fmt: skip
    a = said["a"]["data"]
    assert a["confirmed"] and [c["origin"] for c in a["candidates"]] == ["source"]
    assert a["to_sample"] - a["from_sample"] == 15 * S
    assert said["b"]["data"]["confirmed"] and not said["b"]["data"]["candidates"]
    assert a["candidates"][0]["on_articulation"] is True
    (off,) = said["c"]["data"]["candidates"]  # no articulation near its points: proposed, said
    assert off["on_articulation"] is False
    assert said["d"]["code"] == "stale_input" and said["e"]["code"] == "bad_request"
    assert sorted(asked) == [("e01.rest.flac", M), ("t0001.flac", M)]
