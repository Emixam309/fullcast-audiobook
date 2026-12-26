"""The media_transcribe op: timed words of bounded slices of a voice track, with stand-in
models in a real child process (the worker's shared model engine)."""

import io
import json
import sys
import wave
from pathlib import Path

import fake_models
import numpy as np
import pytest
from word_models import SECRET, dies_on_short, fails_on_short, words

from fullcast.quality.signal import Sound
from fullcast.worker import media_speech
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    OPS,
    MediaTranscribeParams,
    TranscribedSlice,
    TranscribeSlice,
    from_dict,
    to_dict,
)

RATE = 16000


def write_wav(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = (np.sin(np.arange(int(seconds * RATE)) / 10) * 8000).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(samples.tobytes())


def read_wav(path: Path) -> Sound:
    with wave.open(str(path), "rb") as source:
        data = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
        return Sound((data / 32768).astype(np.float32), source.getframerate())


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    w = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    yield w, sink
    w.stop_engines()


def run(worker, params, factory):
    w, sink = worker
    media_speech.media_transcribe(RequestContext(w, "r1"), params, reader=read_wav,
                                  factory=factory)  # fmt: skip
    return sink.messages()


def piece(name: str, start: float, end: float, audio: str = "build/media/voice.wav"):
    return TranscribeSlice(name, audio, start, end, f"build/private/media/{name}.json")


def test_the_payloads_round_trip():
    params = MediaTranscribeParams((piece("a", 0.0, 1.0),), "fr", detect_language=True)
    assert from_dict(MediaTranscribeParams, json.loads(json.dumps(to_dict(params)))) == params
    done = TranscribedSlice("o.json", 3, 0.75)
    assert from_dict(TranscribedSlice, json.loads(json.dumps(to_dict(done)))) == done
    assert TranscribedSlice("o.json", 0).language_probability is None
    assert OPS["media_transcribe"].key(params.items[0]) == "a"


def test_words_are_put_on_the_media_item_clock_and_written_where_asked(worker, tmp_path):
    write_wav(tmp_path / "build/media/voice.wav", 3.0)
    params = MediaTranscribeParams((piece("t0", 0.0, 1.0), piece("t1", 1.0, 2.5)), "fr")
    messages = run(worker, params, words)
    results = {m["item"]: from_dict(TranscribedSlice, m["data"])
               for m in messages if m["type"] == "result"}  # fmt: skip
    assert results["t1"] == TranscribedSlice("build/private/media/t1.json", 2, None)
    written = json.loads((tmp_path / "build/private/media/t1.json").read_text(encoding="utf-8"))
    assert written == {
        "format": 1,
        "start": 1.0,
        "end": 2.5,
        "words": [
            {"text": SECRET, "start": 1.1, "end": 1.4, "probability": 0.9},
            {"text": "two", "start": 1.5, "end": 1.8, "probability": 0.8},
        ],
    }
    assert not list((tmp_path / "build/private/media").glob("*.part"))
    # the words of the work are in the private file only
    assert SECRET not in json.dumps(messages)
    private = tmp_path / "build" / "private"
    for path in tmp_path.rglob("*"):
        if path.is_file() and not path.is_relative_to(private):
            assert SECRET not in path.read_text(encoding="utf-8", errors="replace")


def test_detect_language_fills_the_probability_of_the_language(worker, tmp_path):
    write_wav(tmp_path / "build/media/voice.wav", 2.0)
    params = MediaTranscribeParams((piece("t0", 0.5, 1.5),), "fr", detect_language=True)
    (result,) = [m for m in run(worker, params, fake_models.make) if m["type"] == "result"]
    assert from_dict(TranscribedSlice, result["data"]) == TranscribedSlice(
        "build/private/media/t0.json", 0, 0.9
    )


def test_a_missing_track_fails_its_item_and_a_dead_engine_fails_one_slice_only(worker, tmp_path):
    write_wav(tmp_path / "build/media/voice.wav", 3.0)
    items = (
        piece("gone", 0.0, 1.0, audio="build/media/gone.wav"),
        piece("t0", 0.0, 1.0),
        piece("t1", 1.0, 1.5),
        piece("t2", 1.5, 2.5),
    )
    messages = run(worker, MediaTranscribeParams(items, "fr"), dies_on_short)
    errors = {m["item"]: m["code"] for m in messages if m["type"] == "item_error"}
    assert errors == {"gone": "missing_file", "t1": "failed"}
    assert [m["item"] for m in messages if m["type"] == "result"] == ["t0", "t2"]
    assert not (tmp_path / "build/private/media/t1.json").exists()


def test_an_engine_that_keeps_dying_is_started_again_twice_at_most(worker, tmp_path):
    write_wav(tmp_path / "build/media/voice.wav", 3.0)
    items = tuple(piece(f"t{n}", n * 0.5, n * 0.5 + 0.5) for n in range(4))
    messages = run(worker, MediaTranscribeParams(items, "fr"), dies_on_short)
    errors = [(m["item"], m["message"]) for m in messages if m["type"] == "item_error"]
    assert [item for item, _ in errors] == ["t0", "t1", "t2", "t3"]
    assert "too often" in errors[3][1] and "too often" not in errors[2][1]


# -- WorkerSession.media_transcribe, against the fake worker ---------------------------------------

FAKE = Path(__file__).resolve().parent.parent / "fake_worker.py"


def open_session(project, tmp_path, scenario=""):
    from fullcast.container import ProcessLauncher
    from fullcast.gpu import GpuLock
    from fullcast.session import Timings, WorkerSession

    timings = Timings(start_timeout=10, hang_timeout=5.0, load_timeout=5.0,
                      heartbeat_interval=0.2, worker_heartbeat_timeout=5, tick=0.02,
                      control_poll=0.02, release_timeout=5, shutdown_timeout=5,
                      status_interval=0)  # fmt: skip
    command = [sys.executable, str(FAKE), "--state", str(tmp_path / "state")]
    if scenario:
        command += ["--scenario", scenario]
    lock = GpuLock(tmp_path / "lock" / "gpu.lock", tmp_path / "lock" / "queue", poll=0.02,
                   ticket_ttl=5.0, touch_interval=0.05)  # fmt: skip
    return WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                         lock=lock, timings=timings)  # fmt: skip


def test_the_session_sends_the_language_and_takes_the_gpu(project, tmp_path):
    (project.root / "build/media").mkdir(parents=True)
    (project.root / "build/media/voice.flac").write_bytes(b"x")
    items = [TranscribeSlice("t0", "build/media/voice.flac", 0.0, 120.0,
                             "build/private/media/t0.json")]  # fmt: skip
    with open_session(project, tmp_path) as session:
        (result,) = session.media_transcribe(items, "fr", detect_language=True)
        assert session.lock.held
    assert isinstance(result.data, TranscribedSlice)
    assert (project.root / "build/private/media/t0.json").is_file()
    path = tmp_path / "state" / "requests.jsonl"
    (request,) = [json.loads(line) for line in path.read_text().splitlines()]
    assert request["op"] == "media_transcribe"
    assert (request["params"]["language"], request["params"]["detect_language"]) == ("fr", True)


def test_an_item_error_of_the_session_stays_out_of_every_output(project, tmp_path, capsys):
    (project.root / "build/media").mkdir(parents=True)
    (project.root / f"build/media/{SECRET}.flac").write_bytes(b"x")
    items = [TranscribeSlice("t0", f"build/media/{SECRET}.flac", 0.0, 120.0,
                             "build/private/media/t0.json")]  # fmt: skip
    with open_session(project, tmp_path, f"item-error=t0,secret={SECRET}") as session:
        (result,) = session.media_transcribe(items, "fr")
    assert SECRET in result.error
    shown = capsys.readouterr()
    assert SECRET not in shown.out + shown.err
    private = project.build_dir / "private"
    for path in project.root.rglob("*"):
        if path.is_file() and not path.is_relative_to(private):
            assert SECRET not in path.read_text(encoding="utf-8", errors="replace")


class CountedEngines:
    """``checks.ModelEngine`` counted; ``refuse`` lists the starts (from 1) that fail."""

    def __init__(self, refuse=()):
        self.starts, self.refuse = 0, set(refuse)

    def __call__(self, *args, **kwargs):
        from fullcast.worker.models import ModelEngine, ModelError

        self.starts += 1
        if self.starts in self.refuse:
            raise ModelError(f"{SECRET} a long trace of the child")
        return ModelEngine(*args, **kwargs)


def test_slices_that_fail_on_a_live_engine_cost_no_restart(worker, tmp_path, monkeypatch):
    from fullcast.worker import checks

    engines = CountedEngines()
    monkeypatch.setattr(checks, "ModelEngine", engines)
    write_wav(tmp_path / "build/media/voice.wav", 8.0)
    lengths = [1.0, 0.5, 1.0, 0.5, 1.0, 0.5, 1.0, 0.5, 0.7, 0.8]  # four short slices fail
    items, start = [], 0.0
    for n, length in enumerate(lengths):
        items.append(piece(f"t{n}", start, start + length))
        start += length
    messages = run(worker, MediaTranscribeParams(tuple(items), "fr"), fails_on_short)
    errors = [m["item"] for m in messages if m["type"] == "item_error"]
    assert errors == ["t1", "t3", "t5", "t7"]
    assert len([m for m in messages if m["type"] == "result"]) == 6
    assert engines.starts == 1
    loading = [m for m in messages if m["type"] == "progress" and m["phase"] == "loading"]
    assert [m["done"] for m in loading] == [0, 0]  # the start, then its first call


def test_a_restart_that_fails_is_a_short_item_error(worker, tmp_path, monkeypatch):
    from fullcast.worker import checks

    engines = CountedEngines(refuse={2})
    monkeypatch.setattr(checks, "ModelEngine", engines)
    write_wav(tmp_path / "build/media/voice.wav", 4.0)
    items = (piece("t0", 0.0, 0.5), piece("t1", 0.5, 1.5), piece("t2", 1.5, 2.5))
    messages = run(worker, MediaTranscribeParams(items, "fr"), dies_on_short)
    errors = {m["item"]: m["message"] for m in messages if m["type"] == "item_error"}
    assert set(errors) == {"t0", "t1"}
    assert errors["t1"] == media_speech.RESTART_FAILED and SECRET not in json.dumps(messages)
    assert [m["item"] for m in messages if m["type"] == "result"] == ["t2"]
    assert engines.starts == 3
