"""The ``music_hints`` op on made-up signals (the reading of the decoding faked)."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from music_signals import pcm

from fullcast.worker import music_hints, music_io
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import RATE, pcm_sha256
from fullcast.worker.music_fingerprint import normalized
from fullcast.worker.protocol import (
    MusicChromaMatch,
    MusicHinted,
    MusicHintsItem,
    MusicHintsParams,
    MusicKnown,
    from_dict,
)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def tone(level: float, seconds: float = 4.0) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return pcm(np.stack([level * np.sin(2 * np.pi * 440 * t)] * 2, axis=1))


def clicks(a_second: int, seconds: float = 4.0) -> np.ndarray:
    """Short bursts of noise, ``a_second`` of them each second."""
    signal = np.zeros(int(seconds * RATE))
    burst = np.random.default_rng(7).uniform(-0.5, 0.5, RATE // 100)
    for start in range(RATE // 4, len(signal) - len(burst), RATE // a_second):
        signal[start : start + len(burst)] = burst
    return pcm(np.stack([signal] * 2, axis=1))


SOUNDS: dict[str, np.ndarray] = {}  # the samples of each made-up decoding, by file name


def read(path) -> np.ndarray:
    return SOUNDS[path.name]


def onsets(path) -> list[float]:
    """A plain onset picker standing in for librosa's: where 10 ms of the signal turn loud."""
    mono = read(path)[:, 0].astype(np.float64)
    loud = [np.abs(mono[k : k + 480]).max() > 3000 for k in range(0, len(mono), 480)]
    return [k / 100 for k in range(1, len(loud)) if loud[k] and not loud[k - 1]]


def chroma(tmp_path, name: str, values: np.ndarray) -> str:
    path = tmp_path / "build/music/fingerprints" / f"{name}.chroma.npy"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, normalized(values))
    return path.relative_to(tmp_path).as_posix()


def item(tmp_path, ident: str, samples: np.ndarray, *, sha=None, chroma_at="") -> MusicHintsItem:
    path = tmp_path / "build/music/decoded" / f"{ident}.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")
    SOUNDS[path.name] = samples
    return MusicHintsItem(ident, path.relative_to(tmp_path).as_posix(),
                          sha or pcm_sha256(samples), chroma_at)  # fmt: skip


def run(tmp_path, *items, known=(), **adapters) -> dict[str, dict]:
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    music_hints.music_hints(RequestContext(worker, "r1"), MusicHintsParams(items, known),
                            **{"read": read, "onsets": onsets, **adapters})  # fmt: skip
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def hinted(message: dict) -> MusicHinted:
    return from_dict(MusicHinted, message["data"])


def test_a_louder_track_has_more_lufs_and_a_busier_one_more_attacks(tmp_path):
    found = run(tmp_path, item(tmp_path, "t0001", tone(0.05)), item(tmp_path, "t0002", tone(0.5)),
                item(tmp_path, "t0003", clicks(1)), item(tmp_path, "t0004", clicks(4)))  # fmt: skip
    quiet, loud, slow, busy = (hinted(found[f"t000{n}"]) for n in range(1, 5))
    assert round(loud.lufs - quiet.lufs) == 20  # ten times the amplitude
    assert -10 < loud.lufs < 0  # on the full scale, not on the integers
    assert busy.attacks_per_s > 2 * slow.attacks_per_s > 0
    assert quiet.twins is None  # no chroma: not known


def test_a_silent_track_has_no_loudness(tmp_path):
    found = run(tmp_path, item(tmp_path, "t0001", tone(0.0)))
    assert found["t0001"]["data"]["lufs"] is None
    assert hinted(found["t0001"]).attacks_per_s == 0.0


def test_another_decoding_is_stale(tmp_path):
    found = run(tmp_path, item(tmp_path, "t0001", tone(0.5), sha="0" * 64))
    assert found["t0001"]["code"] == "stale_input"


def test_twins_are_the_known_and_the_items_at_0_9_or_more(tmp_path):
    rng = np.random.default_rng(1)
    base, other = rng.random((12, 400)), rng.random((12, 400))

    def near(share: float) -> np.ndarray:  # correlation with base about ``share``
        a, b = normalized(base), normalized(other)
        return share * a + np.sqrt(1 - share**2) * b

    known = (MusicKnown("t0003", chroma(tmp_path, "t0003", near(0.93))),
             MusicKnown("t0004", chroma(tmp_path, "t0004", near(0.8))),
             MusicKnown("t0005", "build/music/fingerprints/t0005.chroma.npy"))  # gone  # fmt: skip
    found = run(
        tmp_path,
        item(tmp_path, "t0001", tone(0.5), chroma_at=chroma(tmp_path, "t0001", base)),
        item(tmp_path, "t0002", tone(0.4), chroma_at=chroma(tmp_path, "t0002", near(0.97))),
        known=known,
    )
    one = hinted(found["t0001"]).twins
    assert [m.other for m in one] == ["t0002", "t0003"]  # closest first
    assert isinstance(one[0], MusicChromaMatch) and 0.96 < one[0].correlation < 0.98
    assert "t0001" in [m.other for m in hinted(found["t0002"]).twins]  # both sides


def test_a_pair_at_the_threshold_is_given(tmp_path, monkeypatch):
    monkeypatch.setattr(music_hints, "correlation", lambda a, b: 0.9)
    path = chroma(tmp_path, "t0002", np.random.default_rng(2).random((12, 40)))
    found = run(
        tmp_path,
        item(tmp_path, "t0001", tone(0.5), chroma_at=path),
        known=(MusicKnown("t0002", path),),
    )
    assert [m.other for m in hinted(found["t0001"]).twins] == ["t0002"]


def test_the_real_onset_adapter_counts_attacks(tmp_path):
    pytest.importorskip("librosa")
    soundfile = pytest.importorskip("soundfile")
    path = tmp_path / "clicks.flac"
    soundfile.write(str(path), clicks(2), RATE, subtype="PCM_16", format="FLAC")
    assert 6 <= len(music_io.onset_times(path)) <= 10
