"""What a later measure of the generation reads in the worker log, and the check models
loaded while the engine makes its first takes."""

import io
import json
import multiprocessing
import threading
import time

import fake_models
import pytest
from fake_synthesis import FakeBackend

from fullcast.worker import checks, synthesis
from fullcast.worker.judging import TakeJudge
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.models import ModelUsage
from fullcast.worker.protocol import EngineConfig, SynthesizeParams, Take


@pytest.fixture
def worker(tmp_path):
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices" / "a.wav").write_bytes(b"reference a")
    w = Worker(Channel(io.BytesIO(), io.BytesIO()), {}, root=tmp_path)
    yield w
    w.stop_engines()


def take(worker, key, text):
    import hashlib

    sha = hashlib.sha256((worker.root / "voices" / "a.wav").read_bytes()).hexdigest()
    return Take(id=key, text=text, output=f"build/takes/{key}.wav", reference="voices/a.wav",
                reference_text="Reference words.", seeds=(42, 7, 3), steps=16, cfg=2.0,
                voice="narrator", ref_sha=sha)  # fmt: skip


class TimedJudge:
    """A judge as the worker's: it warms its models up, says the seconds of each verdict in
    the models and the models' usage."""

    def __init__(self, inner, events, hold_loading=False):
        self.inner = inner
        self.events = events
        self.hold_loading = hold_loading  # the test says when the models are loaded
        self.local = threading.local()

    def warm_up(self):
        self.events.append("warm_up")

        def load():
            loaded.wait(10)
            self.events.append("loaded")

        loaded = self.loaded = threading.Event()
        if not self.hold_loading:
            loaded.set()
        thread = threading.Thread(target=load, daemon=True)
        thread.start()
        return thread

    def __call__(self, samples, rate, info):
        self.events.append("judge")
        self.local.timing = {"transcribe": 0.5, "embed": 0.25, "model_wait": 0.125}
        return self.inner(samples, rate, info)

    def last_timing(self):
        return getattr(self.local, "timing", None)

    def usage(self):
        judged = self.events.count("judge")
        return ModelUsage(2 * judged, 1.0 * judged, (("embed", 0.25 * judged),
                                                     ("transcribe", 0.5 * judged)))  # fmt: skip


def run(worker, backend, takes, cancel=None):
    params = SynthesizeParams(EngineConfig(16, 6, ()), tuple(takes), "en")
    ctx = RequestContext(worker, "r1", cancel or threading.Event())
    synthesis.synthesize(ctx, params, backend)


def test_the_check_models_are_warmed_up_once_the_engine_is_up_before_any_verdict(worker):
    # the first verdict came 19-24 s after the first group started: Whisper loaded then
    backend = FakeBackend({("Two.", 42): 0.5})
    events = []
    plain = backend.judge

    def judge(w):
        events.append(f"engines {len(backend.starts)}")
        return TimedJudge(plain(w), events, hold_loading=True)

    def opened(text, seed):
        judges[0].loaded.set()  # the models finish loading while the takes are judged

    backend.judge = lambda w: judges.append(judge(w)) or judges[-1]
    judges = []
    backend.on_judge = opened
    run(worker, backend, [take(worker, "k1", "One."), take(worker, "k2", "Two.")])
    assert events[:2] == ["engines 1", "warm_up"] and events.count("judge") == 3
    assert "loaded" in events  # the request ends only once the loading has ended


def test_a_request_waits_for_the_loading_it_started_before_it_ends(worker):
    # a release right after the request would miss check models still starting
    backend = FakeBackend()
    plain = backend.judge
    made = []

    def judge(w):
        made.append(TimedJudge(plain(w), [], hold_loading=True))
        return made[-1]

    backend.judge = judge
    done = threading.Event()
    request = threading.Thread(target=lambda: (run(worker, backend, [take(worker, "k1", "One.")]),
                                               done.set()))  # fmt: skip
    request.start()
    assert not done.wait(0.5)  # every take judged, the loading not over: still running
    made[0].loaded.set()
    request.join(10)
    assert done.is_set() and made[0].events[-1] == "loaded"


def test_each_try_and_the_run_are_timed_in_the_worker_log(worker, capsys):
    backend = FakeBackend({("Two.", 42): 0.5})
    plain = backend.judge
    backend.judge = lambda w: TimedJudge(plain(w), [])
    run(worker, backend, [take(worker, "k1", "One."), take(worker, "k2", "Two.")])
    log = capsys.readouterr().err.splitlines()
    tries = [json.loads(x.removeprefix("try timing ")) for x in log if x.startswith("try timing ")]
    assert len(tries) == 3
    for timing in tries:
        assert timing["steps"] == 16 and timing["audio_s"] == 0.5
        assert timing["transcribe_s"] == 0.5 and timing["embed_s"] == 0.25
        assert timing["model_wait_s"] == 0.125
        for name in ("engine_s", "queued_s", "judge_s", "verdict_s"):
            assert timing[name] >= 0
        assert all(isinstance(v, int | float) for v in timing.values())  # numbers only
        # the try that ends its line: its take stored off the engine's thread, timed
        kept = timing["accepted"] == 1
        assert ("gain_s" in timing) == kept and ("store_s" in timing) == kept
        if kept:
            assert 0 <= timing["gain_s"] <= timing["store_s"]
    assert sorted((t["try"], t["accepted"]) for t in tries) == [(1, 0), (1, 1), (2, 1)]
    (line,) = [x for x in log if x.startswith("synthesis stats ")]
    stats = json.loads(line.removeprefix("synthesis stats "))
    assert stats["model_calls"] == 6 and stats["model_busy_s"] == 3.0
    assert stats["transcribe_s"] == 1.5 and stats["embed_s"] == 0.75
    assert 0 <= stats["starved_share"] <= 1 and stats["first_verdict_s"] is not None
    assert stats["model_busy_share"] == round(3.0 / stats["wall_s"], 3)


class LoadingJudge(TimedJudge):
    """The fake judge, loading real check models (in their own process) that never finish
    loading."""

    def __init__(self, inner, worker):
        super().__init__(inner, [])
        self.taker = TakeJudge(lambda: checks.shared_models(worker, fake_models.endless))

    def warm_up(self):
        self.thread = self.taker.warm_up()
        return self.thread


def cancelled_while_loading(worker, backend, key="k1"):
    """A request cancelled at its first verdict while its check models never finish
    loading; (seconds it took, its judge)."""
    cancel = threading.Event()
    plain = backend.judge
    made = []
    backend.judge = lambda w: made.append(LoadingJudge(plain(w), w)) or made[-1]
    backend.on_judge = lambda text, seed: cancel.set()
    begun = time.monotonic()
    request = threading.Thread(target=run, args=(worker, backend, [take(worker, key, "One.")],
                                                 cancel), daemon=True)  # fmt: skip
    request.start()
    request.join(30)
    assert not request.is_alive(), "the cancelled request waited for the loading"
    return time.monotonic() - begun, made[0]


def test_a_cancel_during_a_loading_that_never_ends_returns_and_leaves_nothing(worker):
    # the request joined the loading thread with no time limit, on a cancel too: a pause
    # in the first seconds of a session waited for both models, a hung load for ever
    seconds, judge = cancelled_while_loading(worker, FakeBackend())
    assert seconds < 15
    assert not judge.thread.is_alive()
    assert checks.ENGINE_NAME not in worker._named  # no check models left
    first = [p for p in multiprocessing.active_children() if p.name == "check-models"]
    assert first == []  # its process ended (killed: the load would never end)
    # the next request starts a fresh check-model process
    backend = FakeBackend()
    started = []
    real = checks.shared_models

    def counted(w, factory=None):
        started.append(1)  # a start asked; the cancel may stop it while it starts
        return real(w, factory) if factory else real(w)

    checks.shared_models = counted
    try:
        _, again = cancelled_while_loading(worker, backend, "k2")
    finally:
        checks.shared_models = real
    assert len(started) == 1 and not again.thread.is_alive()
    assert checks.ENGINE_NAME not in worker._named


def test_a_kept_take_is_stored_off_the_thread_that_feeds_the_engine(worker, monkeypatch):
    # its gain, pure Python (about 0.6 s per minute of audio), held the run loop meanwhile
    from fullcast.engine import cache

    threads = []
    real = cache.store_take

    def store(*args, **kwargs):
        threads.append(threading.current_thread().name)
        return real(*args, **kwargs)

    monkeypatch.setattr(cache, "store_take", store)
    run(worker, FakeBackend(), [take(worker, "k1", "One."), take(worker, "k2", "Two.")])
    assert len(threads) == 2 and all(name.startswith("store") for name in threads)
    assert all(cache.is_made(worker.root, key) for key in ("k1", "k2"))
