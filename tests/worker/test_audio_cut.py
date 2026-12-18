"""The cut_audio op: a window of a recording, mono, faded, with its levels."""

import io
import json

import numpy as np
import pytest

from fullcast.engine.wav import read_wav
from fullcast.worker import audio_cut
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import OPS, CutAudio, CutItem, CutParams, from_dict

RATE = 16000


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def tone(seconds, level=0.3, channels=2):
    t = np.arange(int(seconds * RATE)) / RATE
    mono = (np.sin(2 * np.pi * 220 * t) * level).astype(np.float32)
    return np.stack([mono] * channels, axis=1)


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    return Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


def run(worker, items, sounds):
    w, sink = worker
    for name in sounds:
        (w.root / name).write_bytes(b"")

    def read(path, start, end):
        samples = sounds[path.name]
        stop = None if end is None else int(end * RATE)
        return samples[int(start * RATE) : stop], RATE

    # pyloudnorm lives in the engine image only: the loudness step is left out here
    audio_cut.cut_audio(
        RequestContext(w, "r1"), CutParams(tuple(items)), read=read, evened=lambda s, r: s
    )
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def test_the_op_is_known_to_the_protocol():
    assert OPS["cut_audio"].params is CutParams
    assert OPS["cut_audio"].result is CutAudio


def test_a_window_is_written_mono_with_its_levels(worker, tmp_path):
    # one second of sound, one of silence, one of sound
    sound = np.concatenate([tone(1.0), tone(1.0, level=0.0), tone(1.0)])
    item = CutItem("w", "raw.flac", "out/window.wav", start=0.5, end=2.5, fade_out=0.04)
    results = run(worker, [item], {"raw.flac": sound})
    data = from_dict(CutAudio, results["w"]["data"])
    samples, rate = read_wav(tmp_path / "out" / "window.wav")
    assert rate == RATE and len(samples) == 2 * RATE
    assert data.seconds == pytest.approx(2.0) and data.channels == 2
    assert abs(samples[-1]) < 1e-3  # faded out
    levels = data.levels
    middle = levels[int(1.0 / data.frame)]
    assert levels[0] > -40 and middle < -100


def test_the_op_imports_no_host_casting_code_and_sends_no_take_check():
    import dataclasses
    import inspect

    from fullcast.worker import protocol

    # imports inside the function count too: the source of the whole module is read
    assert "fullcast.casting" not in inspect.getsource(audio_cut)
    assert "cut_end" not in [f.name for f in dataclasses.fields(protocol.CutAudio)]
    assert audio_cut.LEVEL_FRAME == 0.02


def test_a_missing_source_fails_its_item_alone(worker):
    items = [CutItem("a", "gone.wav", "a.wav"), CutItem("b", "raw.wav", "b.wav")]
    results = run(worker, items, {"raw.wav": tone(1.0)})
    assert results["a"]["code"] == "missing_file"
    assert results["b"]["type"] == "result"


def test_an_output_outside_the_project_is_refused(worker, tmp_path):
    item = CutItem("x", "raw.wav", "../elsewhere.wav")
    results = run(worker, [item], {"raw.wav": tone(1.0)})
    assert results["x"]["type"] == "item_error"
