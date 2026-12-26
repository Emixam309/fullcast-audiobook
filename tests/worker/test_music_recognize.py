"""Tracks recognized in a synthetic media item (strict pass), and the music_recognize op."""

from __future__ import annotations

import io
import json

import numpy as np
from music_signals import noise

from fullcast.worker import music_fingerprint as mf
from fullcast.worker import music_recognize as mr
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    MusicKnown,
    MusicRecognized,
    MusicRecognizeItem,
    MusicRecognizeParams,
    from_dict,
)

RATE = mf.RATE


def tune(seconds: float, seed: int) -> np.ndarray:
    """A made-up tune: a plucked chord of three random tones every quarter second."""
    rng = np.random.default_rng(seed)
    notes = rng.uniform(150.0, 3500.0, size=(int(seconds * 4) + 1, 3))
    t = np.arange(round(seconds * RATE)) / RATE
    chord = notes[(t * 4).astype(int)]
    pluck = np.exp(-12.0 * ((t * 4) % 1.0) / 4)
    return (0.5 * pluck * np.sin(2.0 * np.pi * chord * t[:, None]).sum(axis=1) / 3.0).astype(
        np.float32
    )


TRACKS = {"t0001": tune(90.0, 11), "t0002": tune(90.0, 12), "t0003": tune(90.0, 13)}
ABSENT = {"t0009": tune(90.0, 19)}


def piece(track: str, at_s: float, seconds: float) -> np.ndarray:
    whole = TRACKS[track]
    return whole[round(at_s * RATE) : round((at_s + seconds) * RATE)]


def media_item(parts: list) -> tuple[np.ndarray, list[tuple[float, str, float, float]]]:
    """Glue noise (seconds) and pieces (track, where in it, seconds); give the sound and the
    expected passages (media item start, track, track offset, seconds)."""
    sound, expected, now = [], [], 0.0
    for seed, part in enumerate(parts):
        if isinstance(part, float):
            sound.append(noise(part, 0.05, seed=seed, rate=RATE))
            now += part
        else:
            track, at_s, seconds = part
            sound.append(piece(track, at_s, seconds))
            expected.append((now, track, at_s, seconds))
            now += seconds
    return np.concatenate(sound).astype(np.float32), expected


def prints(tracks: dict) -> dict:
    return {k: mf.fingerprint(v, RATE) for k, v in tracks.items()}


def test_the_strict_pass_finds_each_passage_its_track_its_start_and_its_offset():
    sound, expected = media_item(
        [13.3, ("t0001", 21.7, 30.0), 9.1, ("t0002", 3.2, 25.0), 11.6, ("t0003", 40.5, 20.0), 7.0]
    )
    found = mr.recognize(sound, prints({**TRACKS, **ABSENT}), RATE)
    assert [p["track"] for p in found] == ["t0001", "t0002", "t0003"]
    for p, (start, track, offset, seconds) in zip(found, expected, strict=True):
        assert p["track"] == track and abs(p["start"] - start) < 1.0
        assert abs(p["track_offset"] - offset) < 1.0
        assert abs(p["end"] - (start + seconds)) < 1.0
        assert p["votes"] >= mr.VOTES_MIN and p["pass"] == "strict"


def test_noise_alone_holds_no_passage():
    assert mr.recognize(noise(60.0, 0.05, seed=4, rate=RATE), prints(TRACKS), RATE) == []


def test_one_track_taken_up_again_elsewhere_gives_two_passages():
    sound, expected = media_item([6.0, ("t0002", 10.0, 20.0), 8.0, ("t0002", 55.0, 20.0), 5.0])
    found = mr.recognize(sound, prints(TRACKS), RATE)
    assert [p["track"] for p in found] == ["t0002", "t0002"]
    assert [round(p["track_offset"]) for p in found] == [10, 55]
    assert abs(found[1]["start"] - expected[1][0]) < 1.0


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def test_the_op_writes_the_cues_file_with_numbers_and_ids_only(tmp_path):
    sound, _ = media_item([10.0, ("t0001", 5.0, 30.0), 10.0])
    (tmp_path / "rest.flac").write_bytes(b"")
    for track, values in prints(TRACKS).items():
        path = tmp_path / f"build/music/fingerprints/{track}.npy"
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, values)
    known = tuple(MusicKnown(t, f"build/music/fingerprints/{t}.npy") for t in TRACKS)
    output = "build/music/sources/s1/e01.cues.json"
    items = (
        MusicRecognizeItem("e01", "rest.flac", output),
        MusicRecognizeItem("e02", "gone.flac", "build/music/sources/s1/e02.cues.json"),
    )
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    mr.music_recognize(
        RequestContext(worker, "r1"), MusicRecognizeParams(items, known), read=lambda p: sound
    )
    results = {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}
    assert from_dict(MusicRecognized, results["e01"]["data"]) == MusicRecognized(output, 1)
    assert results["e02"]["code"] == "missing_file"
    written = json.loads((tmp_path / output).read_text(encoding="utf-8"))
    assert set(written) == {"format", "source", "media_item", "cues"}
    assert (written["format"], written["source"], written["media_item"]) == (1, "s1", "e01")
    (cue,) = written["cues"]
    assert set(cue) == {"start", "end", "track", "track_offset", "votes", "pass", "confirmed"}
    assert cue["track"] == "t0001" and cue["confirmed"] is None
    assert not list(tmp_path.glob("build/music/sources/s1/*.part"))


def test_the_tolerant_pass_also_hears_a_track_kept_low_under_another():
    loud, low = piece("t0001", 0.0, 40.0), piece("t0002", 10.0, 40.0)
    sound = np.concatenate([noise(6.0, 0.05, seed=1, rate=RATE), loud + 0.1 * low])
    strict = mr.recognize(sound.astype(np.float32), prints(TRACKS), RATE)
    tolerant = mr.recognize(sound.astype(np.float32), prints(TRACKS), RATE, tolerant=True)
    assert {p["track"] for p in strict} == {"t0001"}
    assert {p["track"] for p in tolerant} == {"t0001", "t0002"}
    assert all(p["pass"] == "tolerant" for p in tolerant)
    (under,) = [p for p in tolerant if p["track"] == "t0002"]
    assert abs(under["start"] - 6.0) < 1.0
    assert abs(under["track_offset"] - 10.0) < 0.5
    quiet = noise(30.0, 0.05, seed=3, rate=RATE)
    assert mr.recognize(quiet, prints(TRACKS), RATE, tolerant=True) == []


def test_the_op_leaves_out_the_tolerant_passages_with_too_few_votes(tmp_path, monkeypatch):
    def hint(start: float, votes: int) -> dict:
        return {"start": start, "end": start + 10.0, "track": "t0001", "track_offset": 0.0,
                "votes": votes, "pass": "tolerant"}  # fmt: skip

    hints = [hint(0.0, 12), hint(20.0, 7), hint(40.0, 10), hint(60.0, 9)]
    monkeypatch.setattr(mr, "recognize", lambda *args, **kwargs: hints)
    (tmp_path / "rest.flac").write_bytes(b"")
    output = "build/music/sources/s1/e01.cues.json"
    items = (MusicRecognizeItem("e01", "rest.flac", output),)
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    mr.music_recognize(
        RequestContext(worker, "r1"), MusicRecognizeParams(items, (), True), read=lambda p: None
    )
    written = json.loads((tmp_path / output).read_text(encoding="utf-8"))
    assert [c["votes"] for c in written["cues"]] == [12, 10]
    assert written["left_out_votes"] == 2
    (result,) = [m for m in sink.messages() if m["type"] == "result"]
    assert from_dict(MusicRecognized, result["data"]) == MusicRecognized(output, 2)
