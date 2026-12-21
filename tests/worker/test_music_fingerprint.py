"""Sound fingerprints (landmarks) on synthetic music, and the music_fingerprint op."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from music_signals import noise

from fullcast.worker import music_fingerprint as mf
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    MusicFingerprinted,
    MusicFingerprintItem,
    MusicFingerprintParams,
    MusicKnown,
    from_dict,
)

RATE = mf.RATE


def tune(seconds: float, rate: int = RATE, seed: int = 3) -> np.ndarray:
    """A made-up tune: a plucked chord of three random tones every quarter second, over a
    faint noise of its own; the same music at any sampling rate."""
    rng = np.random.default_rng(seed)
    notes = rng.uniform(150.0, 3500.0, size=(int(seconds * 4) + 1, 3))
    t = np.arange(round(seconds * rate)) / rate
    chord = notes[(t * 4).astype(int)]
    pluck = np.exp(-12.0 * ((t * 4) % 1.0) / 4)
    out = pluck * np.sin(2.0 * np.pi * chord * t[:, None]).sum(axis=1) / 3.0
    return (0.5 * out + noise(seconds, 0.001, seed=rate, rate=rate)).astype(np.float32)


def resampled(signal: np.ndarray, rate: int, to_rate: int) -> np.ndarray:
    times = np.arange(round(len(signal) * to_rate / rate)) / to_rate
    return np.interp(times, np.arange(len(signal)) / rate, signal).astype(np.float32)


def test_two_editions_of_one_recording_match_at_no_offset():
    first = mf.fingerprint(tune(30.0), RATE)
    other = resampled(tune(30.0, rate=16000), 16000, RATE) * 10 ** (-3 / 20)
    share, offset_s = mf.match(first, mf.fingerprint(other, RATE), RATE)
    assert first.shape[1] == 2 and len(first) > 100
    assert share >= mf.MATCH_SHARE_MIN and abs(offset_s) < 0.5


def test_two_different_tunes_stay_under_the_threshold():
    share, _ = mf.match(
        mf.fingerprint(tune(30.0, seed=3), RATE), mf.fingerprint(tune(30.0, seed=4), RATE), RATE
    )
    assert share < mf.MATCH_SHARE_MIN


def test_an_excerpt_is_found_in_its_track_where_it_starts():
    whole = tune(60.0)
    start = 21.3
    excerpt = whole[round(start * RATE) : round((start + 12.0) * RATE)]
    share, offset_s = mf.match(mf.fingerprint(excerpt, RATE), mf.fingerprint(whole, RATE), RATE)
    assert share >= 0.20  # unaligned to the frames: about a quarter of its hashes
    assert abs(offset_s - start) < 0.1


def test_silence_has_no_fingerprint_and_matches_nothing():
    empty = mf.fingerprint(np.zeros(RATE * 5, dtype=np.float32), RATE)
    assert empty.shape == (0, 2)
    assert mf.match(empty, mf.fingerprint(tune(10.0), RATE), RATE) == (0.0, 0.0)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def test_the_op_writes_each_print_and_compares_it_with_the_known_and_the_earlier(tmp_path):
    sounds = {"a.flac": tune(20.0), "b.flac": tune(20.0, seed=5), "c.flac": tune(20.0)}
    for name in [*sounds, "known.flac"]:
        (tmp_path / name).write_bytes(b"")
    known = tmp_path / "build/music/fingerprints/t0009.npy"
    known.parent.mkdir(parents=True)
    np.save(known, mf.fingerprint(tune(20.0, seed=5), RATE))
    items = tuple(
        MusicFingerprintItem(f"t000{i}", name, f"build/music/fingerprints/t000{i}.npy")
        for i, name in enumerate([*sounds, "gone.flac"], start=1)
    )
    params = MusicFingerprintParams(
        items, (MusicKnown("t0009", "build/music/fingerprints/t0009.npy"),)
    )
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    mf.music_fingerprint(RequestContext(worker, "r1"), params, read=lambda p: sounds[p.name],
                         chroma=lambda p: np.ones((12, 4)))  # fmt: skip
    results = {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}
    done = {k: from_dict(MusicFingerprinted, m["data"]) for k, m in results.items() if "data" in m}
    assert [m.other for m in done["t0001"].matches] == []
    assert [m.other for m in done["t0002"].matches] == ["t0009"]
    assert [m.other for m in done["t0003"].matches] == ["t0001"]
    assert done["t0003"].matches[0].share > 0.9 and done["t0003"].matches[0].offset_s == 0.0
    assert results["t0004"]["code"] == "missing_file"
    written = np.load(tmp_path / "build/music/fingerprints/t0001.npy")
    assert len(written) == done["t0001"].hashes > 0
    assert not list(tmp_path.glob("build/music/fingerprints/*.part"))


# -- the chroma of the first minute ---------------------------------------------------------


def tones(seed: int, columns: int = 600) -> np.ndarray:
    """A made-up chroma: 12 rows of positive energies, as librosa gives."""
    return np.random.default_rng(seed).random((12, columns))


def test_a_chroma_correlates_with_itself_rescaled_and_not_with_another():
    own = mf.normalized(tones(1))
    assert mf.correlation(own, mf.normalized(0.3 * tones(1)[:, :580])) > mf.CHROMA_MIN
    assert mf.correlation(own, mf.normalized(tones(2))) < mf.CHROMA_MIN
    assert mf.correlation(own, own[:, :0]) == 0.0


def test_the_same_tune_gives_the_same_chroma_and_another_does_not():
    pytest.importorskip("librosa")
    from fullcast.worker import music_io

    rate = mf.CHROMA_RATE
    first = music_io.chroma_cqt(tune(60.0, rate=rate), rate, mf.CHROMA_HOP)
    other = resampled(tune(60.0, rate=16000), 16000, rate) * 10 ** (-6 / 20)
    again = music_io.chroma_cqt(other, rate, mf.CHROMA_HOP)
    different = music_io.chroma_cqt(tune(60.0, rate=rate, seed=4), rate, mf.CHROMA_HOP)
    own = mf.normalized(first)
    assert mf.correlation(own, mf.normalized(again)) > mf.CHROMA_MIN
    assert mf.correlation(own, mf.normalized(different)) < mf.CHROMA_MIN


def test_the_op_writes_each_chroma_and_reports_the_close_ones(tmp_path):
    chromas = {"a.flac": tones(1), "b.flac": tones(2), "c.flac": 0.5 * tones(1)}
    for name in chromas:
        (tmp_path / name).write_bytes(b"")
    folder = tmp_path / "build/music/fingerprints"
    folder.mkdir(parents=True)
    np.save(folder / "t0009.npy", np.zeros((0, 2), dtype=np.int64))
    np.save(folder / "t0009.chroma.npy", mf.normalized(tones(2)))
    np.save(folder / "t0003.npy", mf.fingerprint(tune(5.0), RATE))  # kept: only its chroma
    items = tuple(
        MusicFingerprintItem(f"t000{i}", name, f"build/music/fingerprints/t000{i}.npy")
        for i, name in enumerate(chromas, start=1)
    )
    params = MusicFingerprintParams(
        items, (MusicKnown("t0009", "build/music/fingerprints/t0009.npy"),)
    )
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    read = []
    mf.music_fingerprint(RequestContext(worker, "r1"), params,
                         read=lambda p: read.append(p.name) or tune(5.0),
                         chroma=lambda p: chromas[p.name])  # fmt: skip
    done = {m["item"]: from_dict(MusicFingerprinted, m["data"])
            for m in sink.messages() if m["type"] == "result"}  # fmt: skip
    assert [m.other for m in done["t0001"].chroma_matches] == []
    assert [m.other for m in done["t0002"].chroma_matches] == ["t0009"]
    assert [m.other for m in done["t0003"].chroma_matches] == ["t0001"]
    assert done["t0003"].chroma_matches[0].correlation > 0.99
    assert read == ["a.flac", "b.flac"]
    assert (folder / "t0001.chroma.npy").is_file() and not list(folder.glob("*.part"))
