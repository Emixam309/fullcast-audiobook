"""The check models' start, loading and stop around a request: never waited for on a cancel,
bounded on a normal end, and what the request's statistics read of them."""

import io
import itertools
import multiprocessing
import sys
import threading
import time
from types import SimpleNamespace

import fake_models
import numpy as np
import pytest
from fake_synthesis import FakeBackend

from fullcast.quality.signal import Sound
from fullcast.worker import checks, judging, synthesis
from fullcast.worker.judging import TakeJudge
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.models import ModelEngine, ModelError, ModelUsage
from fullcast.worker.protocol import EngineConfig, SynthesizeParams


@pytest.fixture
def worker(tmp_path):
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices" / "a.wav").write_bytes(b"reference a")
    w = Worker(Channel(io.BytesIO(), io.BytesIO()), {}, root=tmp_path)
    yield w
    w.stop_engines()
    for process in multiprocessing.active_children():
        if process.name == "check-models":
            process.kill()


def check_children():
    return [p for p in multiprocessing.active_children() if p.name == "check-models"]


def ended_within(seconds, call, *args, **kwargs):
    done = threading.Event()

    def target():
        call(*args, **kwargs)
        done.set()

    threading.Thread(target=target, daemon=True).start()
    return done.wait(seconds)


def test_a_cancel_during_the_start_of_the_check_models_does_not_wait_for_it(worker):
    # the cancel waited on the worker's start lock while the models' process started (up to
    # its 300 s start timeout)
    loading = TakeJudge(lambda: checks.shared_models(worker, fake_models.hanging)).warm_up()
    # a real child process is spawned: the code gives no event for "spawned", so poll, bounded
    # by 30 s (a spawn on a loaded Windows machine takes a few seconds)
    deadline = time.monotonic() + 30
    while not check_children() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert check_children(), "the check models never began to start"
    assert ended_within(10, synthesis._end_loading, worker, loading, wait=False)
    loading.join(5)
    assert not loading.is_alive()
    assert checks.ENGINE_NAME not in worker._named
    # the killed child is reaped by multiprocessing in its own time: poll, bounded by 10 s
    deadline = time.monotonic() + 10
    while check_children() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert check_children() == []


def test_a_normal_end_waits_for_the_loading_no_longer_than_its_bound(worker):
    # injected clock: the bound passes at once, the loading never ends
    loading = TakeJudge(lambda: checks.shared_models(worker, fake_models.endless)).warm_up()
    ticks = itertools.chain([0.0], itertools.repeat(synthesis.LOADING_WAIT + 1))
    assert ended_within(20, synthesis._end_loading, worker, loading, wait=True,
                        clock=lambda: next(ticks))  # fmt: skip
    assert not loading.is_alive()
    assert checks.ENGINE_NAME not in worker._named


def test_a_cancel_before_the_loading_thread_ran_never_starts_the_models(worker, monkeypatch):
    gate = threading.Event()
    started = []

    class Late(threading.Thread):
        def run(self):
            gate.wait(10)
            super().run()

    # the loading thread only: it runs once the gate opens
    only = SimpleNamespace(Thread=Late, Event=threading.Event, Lock=threading.Lock,
                           local=threading.local)  # fmt: skip
    monkeypatch.setattr(judging, "threading", only)
    loading = TakeJudge(lambda: started.append(1)).warm_up()
    threading.Timer(0.3, gate.set).start()
    assert ended_within(10, synthesis._end_loading, worker, loading, wait=False)
    loading.join(5)
    assert started == [] and not loading.is_alive()


def test_an_answer_that_cannot_be_sent_fails_its_call_and_the_engine_goes_on():
    engine = ModelEngine(fake_models.unpicklable)
    try:
        sound = Sound(np.zeros(10, np.float32), 16000)
        with pytest.raises(ModelError, match="cannot send the result"):
            engine.transcribe(sound, "en")
        assert engine.embed([np.ones(3, np.float32)], 16000)[0].tolist() == [3.0, 16000.0]
        assert engine.alive
    finally:
        engine.stop()


class Replaced:
    """A judge whose check models were replaced between two requests: the old engine's
    usage first, the new one's after."""

    def __init__(self, inner):
        self.inner = inner
        self.asked = 0

    def __call__(self, samples, rate, info):
        return self.inner(samples, rate, info)

    def usage(self):
        self.asked += 1
        if self.asked == 1:  # the dead engine, which had worked a lot
            return ModelUsage(2, 50.0, (("embed", 9.0), ("transcribe", 40.0)), engine=101)
        return ModelUsage(5, 3.0, (("embed", 0.5), ("transcribe", 2.0)), engine=202)


def test_the_statistics_come_from_the_check_models_in_use(worker, capsys):
    from test_synthesis_timing import take

    backend = FakeBackend()
    plain = backend.judge
    backend.judge = lambda w: Replaced(plain(w))
    params = SynthesizeParams(EngineConfig(16, 6), (take(worker, "k1", "One."),), "en")
    synthesis.synthesize(RequestContext(worker, "r1", threading.Event()), params, backend)
    line = [x for x in capsys.readouterr().err.splitlines() if x.startswith("synthesis stats")]
    stats = __import__("json").loads(line[-1].split(" ", 2)[2])
    assert (stats["model_calls"], stats["model_busy_s"]) == (5, 3.0)
    assert (stats["transcribe_s"], stats["embed_s"]) == (2.0, 0.5)


def test_the_count_of_answers_is_exact_from_several_threads(worker):
    # results come from the run loop and from the storing thread at once
    ctx = RequestContext(worker, "r1", threading.Event())

    def answer():
        for _ in range(2000):
            ctx.item_error("x", "failed", "m")

    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        threads = [threading.Thread(target=answer) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(interval)
    assert ctx.count == 16000


# -- stopping: an idle child ends by itself, a stuck one is ended at once --------------------


def test_an_idle_child_ends_by_itself_on_a_stop(capsys):
    engine = ModelEngine(fake_models.make)
    engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en")
    engine.stop()
    assert engine._process.exitcode == 0
    assert "check models:" not in capsys.readouterr().err


def test_a_call_about_to_end_is_let_finish_then_the_child_ends_by_itself(tmp_path, capsys):
    # a stop came while a verdict's call was running: the child was killed at once, and the
    # resource tracker reported what it held as leaked
    import functools

    gate = tmp_path / "gate"
    engine = ModelEngine(functools.partial(fake_models.GatedModels, str(gate)))
    answers = []
    call = threading.Thread(target=lambda: answers.append(
        engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en")))  # fmt: skip
    call.start()
    time.sleep(0.2)  # the call is in the child, waiting for its gate
    threading.Timer(0.3, gate.write_text, args=("open",)).start()
    begun = time.monotonic()
    engine.stop()
    call.join(5)
    assert time.monotonic() - begun < 5
    assert answers and engine._process.exitcode == 0
    assert "check models:" not in capsys.readouterr().err


def test_a_child_stuck_in_a_call_is_ended_after_a_short_wait_and_says_so(monkeypatch, capsys):
    from fullcast.worker import models

    monkeypatch.setattr(models, "STOP_CALL_WAIT", 0.3)
    engine = ModelEngine(fake_models.endless)
    loading = threading.Thread(target=lambda: pytest.raises(ModelError, engine.preload),
                               daemon=True)  # fmt: skip
    loading.start()
    time.sleep(0.2)
    begun = time.monotonic()
    engine.stop()
    assert time.monotonic() - begun < 5
    assert not engine._process.is_alive()
    err = capsys.readouterr().err
    assert "check models: ended at once: a call was still running when they were stopped" in err
    assert "did not end by itself" not in err


def test_late_hearing_after_release_starts_no_child(worker, monkeypatch):
    from functools import partial

    from fullcast.worker.nano_backend import NanoBackend

    real = checks.shared_models
    factory = partial(fake_models.GatedModels, str(worker.root / "gate"))
    monkeypatch.setattr(checks, "shared_models", lambda w, **kw: real(w, factory, **kw))
    judge = NanoBackend().judge(worker)
    judge.warm_up().join(10)
    assert check_children()
    worker.stop_engines()
    with pytest.raises(ModelError):
        judge._transcribe_later(lambda models: pytest.fail("late transcription"))
    assert not check_children()


@pytest.mark.parametrize(
    "name,files",
    [
        (
            "whisper",
            "config.json model.bin tokenizer.json preprocessor_config.json vocabulary.json",
        ),
        (
            "ecapa",
            "hyperparams.yaml classifier.ckpt embedding_model.ckpt mean_var_norm_emb.ckpt "
            "label_encoder.txt",
        ),
        (
            "voxcpm2",
            "audiovae.pth config.json model.safetensors special_tokens_map.json "
            "tokenizer.json tokenizer_config.json",
        ),
    ],
)
def test_interrupted_snapshot(tmp_path, monkeypatch, name, files):
    from fullcast.engine import nano
    from fullcast.worker import models

    snapshot = tmp_path / "models--owner--speech" / "snapshots" / "rev"
    snapshot.mkdir(parents=True)
    (snapshot / files.split()[0]).write_bytes(b"x")
    calls = []

    def download(key, cache):
        calls.append(key)
        return str(snapshot)  # offline fallback can return a partial snapshot

    pins = SimpleNamespace(
        MODELS={name: SimpleNamespace(repo_id="owner/speech", revision="rev")}, resolve=download
    )
    for module in (models, nano):
        monkeypatch.setattr(module, "_pins", lambda: pins)

    def load():
        return (
            nano.model_folder(tmp_path) if name == "voxcpm2" else models.model_dir(name, tmp_path)
        )

    with pytest.raises(ModelError, match="incomplete .* connect to the network"):
        load()
    for path in files.split():
        (snapshot / path).write_bytes(b"x")
    assert load() == str(snapshot)
    assert calls == [name]


def test_a_model_never_downloaded_and_unreachable_is_said_in_one_line(tmp_path, monkeypatch):
    from fullcast.worker import models

    def offline(key, cache):
        raise OSError("no network\nresponse: 503")

    pins = SimpleNamespace(
        MODELS={"whisper": SimpleNamespace(repo_id="owner/speech", revision="rev")},
        resolve=offline,
    )
    monkeypatch.setattr(models, "_pins", lambda: pins)
    with pytest.raises(ModelError) as raised:
        models.model_dir("whisper", tmp_path)
    assert "not in the model cache" in str(raised.value) and "\n" not in str(raised.value)


def test_a_signal_during_an_engine_start_stops_the_engines_at_once(worker):
    # the signal handler runs on the thread that holds the start lock (the engine's start):
    # stop_engines must not wait on that lock (it would wait for the 15 s grace)
    import threading

    class Engine:
        stopped = False

        def stop(self):
            Engine.stopped = True

    worker.engine("other", Engine)  # an engine already running, to be stopped cleanly
    done = threading.Event()

    def start():
        worker.stop_engines()  # as on_signal -> exit_now, on this same thread
        done.set()
        return Engine()

    thread = threading.Thread(target=lambda: worker.engine("speech", start), daemon=True)
    thread.start()
    assert done.wait(3), "stop_engines waited on the start lock its own thread holds"
    assert Engine.stopped
