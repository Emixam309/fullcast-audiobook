"""The ``music_instruments`` op on made-up signals (the model is never loaded in a test)."""

from __future__ import annotations

import ast
import io
import json
from pathlib import Path

import numpy as np
import pytest
from music_signals import pcm

from fullcast.worker import music_instruments as mi
from fullcast.worker.main import Channel, OpError, RequestContext, Worker
from fullcast.worker.models import ModelError
from fullcast.worker.music_files import RATE, pcm_sha256
from fullcast.worker.protocol import (
    OPS,
    MusicInstrumented,
    MusicInstrumentsItem,
    MusicInstrumentsParams,
    from_dict,
)

LABELS = {0: "Music", 1: "Piano", 2: "Violin, fiddle", 3: "Flute", 4: "Harp", 5: "Speech"}
REVISION = "a" * 40


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def model(tmp_path: Path) -> Path:
    folder = tmp_path / "models" / "instruments"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(
        json.dumps({"id2label": {str(k): v for k, v in LABELS.items()}}), "utf-8"
    )
    return folder


def test_windows_of_ten_seconds_every_five_the_short_tail_and_the_silence_left_out():
    loud = np.full(int(23 * mi.MODEL_RATE), 0.1, dtype=np.float32)
    starts, cut = mi.windows(loud)
    assert starts == [0.0, 5.0, 10.0, 15.0, 20.0]
    assert [len(w) // mi.MODEL_RATE for w in cut] == [10, 10, 10, 8, 3]
    assert mi.windows(loud[: int(22.9 * mi.MODEL_RATE)])[0] == [0.0, 5.0, 10.0, 15.0]
    quiet = loud.copy()
    quiet[: 10 * mi.MODEL_RATE] = 0.0005
    assert mi.windows(quiet)[0] == [5.0, 10.0, 15.0, 20.0]


def test_a_track_under_ten_seconds_has_one_window_and_under_three_none():
    loud = np.full(9 * mi.MODEL_RATE, 0.1, dtype=np.float32)
    starts, cut = mi.windows(loud)
    assert starts == [0.0] and len(cut[0]) == len(loud)
    assert mi.windows(loud[: 2 * mi.MODEL_RATE])[0] == []
    assert mi.windows(loud[:0])[0] == []


def test_the_three_instruments_with_the_highest_mean_from_the_threshold():
    probs = np.zeros((2, len(LABELS)))
    probs[:, 0] = 0.9  # not an instrument
    probs[:, 1] = [0.5, 0.3]
    probs[:, 2] = [0.2, 0.2]
    probs[:, 3] = [0.6, 0.6]
    probs[:, 4] = [0.08, 0.04]
    assert mi.instruments(probs, LABELS) == [
        ["Flute", 0.6],
        ["Piano", 0.4],
        ["Violin, fiddle", 0.2],
    ]
    probs[:, 1:] = 0.049
    probs[:, 4] = 0.05
    assert mi.instruments(probs, LABELS) == [["Harp", 0.05]]
    assert "Oboe" not in mi.INSTRUMENTS


class FakeEngine:
    """A model whose print of a window is its peak everywhere, and which hears a piano."""

    started: list[FakeEngine] = []

    def __init__(self, folder, *, cancel=None, fail=False):
        self.folder, self.alive, self.batches, self.fail = folder, True, [], fail
        FakeEngine.started.append(self)

    def measure(self, batch):
        if self.fail:
            raise ModelError("the instruments model stopped")
        self.batches.append(len(batch))
        prints = np.array([np.full(mi.PRINT_SIZE, np.abs(w).max()) for w in batch])
        probs = np.zeros((len(batch), len(LABELS)))
        probs[:, 1] = 0.4
        return prints, probs

    def stop(self):
        self.alive = False


SOUNDS: dict[str, np.ndarray] = {}


def decoding(tmp_path, ident: str, seconds: float, level=0.5, sha=None) -> MusicInstrumentsItem:
    path = tmp_path / "build/music/decoded" / f"{ident}.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")
    SOUNDS[path.name] = pcm(np.full((int(seconds * RATE), 2), level))
    return MusicInstrumentsItem(
        ident, f"build/music/decoded/{ident}.flac", sha or pcm_sha256(SOUNDS[path.name]),
        f"build/music/prints/{ident}.json", f"build/music/prints/{ident}.npy",
    )  # fmt: skip


def resample(mono: np.ndarray) -> np.ndarray:
    return mono[:: RATE // mi.MODEL_RATE]


def run(tmp_path, *items, model_dir=None, **engine) -> dict[str, dict]:
    FakeEngine.started = []
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    folder = model(tmp_path)
    mi.music_instruments(
        RequestContext(worker, "r1"),
        MusicInstrumentsParams(tuple(items)),
        model_dir=model_dir or (lambda name: str(folder)),
        revision=lambda: REVISION,
        engine=lambda f, cancel=None: FakeEngine(f, cancel=cancel, **engine),
        read=lambda path: SOUNDS[path.name],
        resample=resample,
    )
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def test_the_prints_of_the_windows_and_their_mean_are_written(tmp_path):
    item = decoding(tmp_path, "t0001", 100.0)
    found = run(tmp_path, item)
    assert from_dict(MusicInstrumented, found["t0001"]["data"]).windows == 20
    (engine,) = FakeEngine.started
    assert engine.batches == [16, 4]
    data = json.loads((tmp_path / item.output).read_text("utf-8"))
    assert data["format"] == 1 and data["track"] == "t0001"
    assert data["pcm_sha256"] == item.pcm_sha256
    assert data["model"] == {"name": "instruments", "revision": REVISION}
    assert data["instruments"] == [["Piano", 0.4]]
    assert data["starts"] == [5.0 * n for n in range(20)]
    assert len(data["print"]) == 768 and data["print"][0] == pytest.approx(0.5, abs=1e-3)
    rows = np.load(tmp_path / item.prints)
    assert rows.shape == (20, 768) and rows.dtype == np.float32
    assert not list((tmp_path / "build/music/prints").glob("*.part"))


def test_a_silent_track_has_no_print_and_loads_no_model(tmp_path):
    item = decoding(tmp_path, "t0001", 30.0, level=0.0)
    found = run(tmp_path, item)
    assert found["t0001"]["data"] == {"windows": 0}
    assert FakeEngine.started == []
    data = json.loads((tmp_path / item.output).read_text("utf-8"))
    assert data["instruments"] == [] and data["print"] is None and data["starts"] == []
    assert np.load(tmp_path / item.prints).shape == (0, 768)


def test_a_changed_decoding_and_a_missing_one_fail_alone(tmp_path):
    stale = decoding(tmp_path, "t0001", 8.0, sha="e" * 64)
    gone = decoding(tmp_path, "t0002", 8.0)
    (tmp_path / gone.source).unlink()
    short = decoding(tmp_path, "t0003", 8.0)
    found = run(tmp_path, stale, gone, short)
    assert found["t0001"]["code"] == "stale_input" and found["t0002"]["code"] == "missing_file"
    assert found["t0003"]["type"] == "result"
    assert not (tmp_path / stale.output).exists()


def test_a_model_that_stops_fails_its_track_only(tmp_path):
    found = run(tmp_path, decoding(tmp_path, "t0001", 8.0), fail=True)
    assert found["t0001"]["code"] == "failed"
    assert not (tmp_path / "build/music/prints/t0001.json").exists()


def test_an_image_without_the_model_asks_to_be_rebuilt(tmp_path):
    def model_dir(name):
        raise KeyError(name)

    with pytest.raises(OpError) as caught:
        run(tmp_path, decoding(tmp_path, "t0001", 8.0), model_dir=model_dir)
    assert caught.value.code == "not_implemented"
    assert "rebuild the image" in caught.value.message


def test_the_op_takes_the_gpu_and_the_worker_loads_no_library_of_the_card():
    assert OPS["music_instruments"].gpu is True
    tree = ast.parse(Path(mi.__file__).read_text("utf-8"))
    top = [ast.dump(n) for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not any("torch" in n or "transformers" in n or "librosa" in n for n in top)
