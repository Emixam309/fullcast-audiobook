"""The transcribe and embed ops, with stand-in models in a real child process."""

import io
import json
import wave
from pathlib import Path

import fake_models
import numpy as np
import pytest

from fullcast.quality.signal import Sound
from fullcast.worker import checks
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.models import ModelEngine, ModelError, find_snapshot
from fullcast.worker.protocol import EmbedParams, TranscribeParams


def write_wav(path: Path, seconds: float, rate: int = 16000) -> None:
    samples = (np.sin(np.arange(int(seconds * rate)) / 10) * 8000).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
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


def run(op, worker, params):
    w, sink = worker
    op(RequestContext(w, "r1"), params, reader=read_wav, factory=fake_models.make)
    return sink.messages()


def test_transcribe_answers_each_file_and_a_missing_one_fails_alone(worker, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    write_wav(tmp_path / "b.wav", 0.25, rate=24000)
    params = TranscribeParams(("a.wav", "gone.wav", "b.wav"), language="fr", detect_language=True)
    messages = run(checks.transcribe, worker, params)
    results = {m["item"]: m for m in messages if m["type"] in ("result", "item_error")}
    assert results["a.wav"]["data"]["text"] == "8000 at 16000"
    assert results["a.wav"]["data"]["language_probs"] == [{"code": "fr", "probability": 0.9}]
    assert results["b.wav"]["data"]["text"] == "6000 at 24000"
    assert results["gone.wav"]["code"] == "missing_file"
    phases = [m["phase"] for m in messages if m["type"] == "progress"]
    assert phases[0] == "loading" and phases[-1] == "working"


def test_embed_gives_one_vector_per_file_and_shares_the_engine(worker, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    messages = run(checks.embed, worker, EmbedParams(("a.wav",)))
    (result,) = [m for m in messages if m["type"] == "result"]
    assert result["data"]["vector"] == [8000.0, 16000.0]
    engine = worker[0]._named[checks.ENGINE_NAME]
    run(checks.transcribe, worker, TranscribeParams(("a.wav",)))
    assert worker[0]._named[checks.ENGINE_NAME] is engine and engine.calls == 2


def test_release_stops_the_model_engine(worker, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    run(checks.transcribe, worker, TranscribeParams(("a.wav",)))
    engine = worker[0]._named[checks.ENGINE_NAME]
    worker[0].stop_engines()
    assert not engine._process.is_alive()
    assert worker[0]._named == {}


def test_an_unreadable_file_fails_alone(worker, tmp_path):
    (tmp_path / "bad.wav").write_bytes(b"not audio")
    write_wav(tmp_path / "a.wav", 0.5)
    messages = run(checks.transcribe, worker, TranscribeParams(("bad.wav", "a.wav")))
    kinds = {m["item"]: m["type"] for m in messages if "item" in m}
    assert kinds == {"bad.wav": "item_error", "a.wav": "result"}


def test_a_failed_call_leaves_the_engine_working():
    engine = ModelEngine(fake_models.make)
    try:
        with pytest.raises(ModelError, match="empty audio"):
            engine.transcribe(Sound(np.zeros(0, np.float32), 16000), "en")
        assert engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en").text == "10 at 16000"
    finally:
        engine.stop()


def test_models_that_cannot_load_are_a_clear_error():
    with pytest.raises(ModelError, match="no GPU in this test"):
        ModelEngine(fake_models.broken)


def test_a_cached_snapshot_is_found_at_the_pinned_revision_under_any_owner(tmp_path):
    moved = tmp_path / "models--former-owner--whisper-turbo" / "snapshots" / "abc123"
    moved.mkdir(parents=True)
    (tmp_path / "models--someone--whisper-turbo" / "snapshots" / "other").mkdir(parents=True)
    assert find_snapshot(tmp_path, "new-owner/whisper-turbo", "abc123") == moved
    assert find_snapshot(tmp_path, "new-owner/whisper-turbo", "zzz") is None


def test_a_model_error_on_one_file_is_an_item_error(worker, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    write_wav(tmp_path / "empty.wav", 0.0)  # the stand-in model fails on empty audio
    messages = run(checks.transcribe, worker, TranscribeParams(("empty.wav", "a.wav")))
    by_item = {m["item"]: m for m in messages if "item" in m}
    assert (
        by_item["empty.wav"]["type"] == "item_error"
        and "empty audio" in by_item["empty.wav"]["message"]
    )
    assert by_item["a.wav"]["type"] == "result"


def test_a_dead_model_engine_is_replaced(worker, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    run(checks.transcribe, worker, TranscribeParams(("a.wav",)))
    first = worker[0]._named[checks.ENGINE_NAME]
    first._process.kill()
    first._process.join(10)
    messages = run(checks.transcribe, worker, TranscribeParams(("a.wav",)))
    assert [m["type"] for m in messages if "item" in m][-1] == "result"
    second = worker[0]._named[checks.ENGINE_NAME]
    assert second is not first and first not in worker[0]._engines


def test_engines_started_at_once_are_started_once(tmp_path):
    import threading
    import time

    w = Worker(Channel(io.BytesIO(), Sink()), {}, root=tmp_path)
    starts = []

    class Slow:
        alive = True

        def stop(self):
            pass

    def start():
        starts.append(1)
        time.sleep(0.2)
        return Slow()

    got = []
    threads = [threading.Thread(target=lambda: got.append(w.engine("x", start))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(starts) == 1 and len({id(g) for g in got}) == 1


def test_an_engine_that_died_in_a_call_is_dead_at_once():
    engine = ModelEngine(fake_models.dying)
    try:
        with pytest.raises(ModelError):
            engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en")
        assert engine.alive is False  # even before the process is reaped
    finally:
        engine.stop()
