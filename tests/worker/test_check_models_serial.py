"""The check models answer one call at a time, cleanly stopped.

Measured on a real chapter: Whisper and ECAPA side by side, next to the synthesis engine,
made each call much slower (transcription 1.54 s per try instead of 0.71-0.77, embedding
0.89 s instead of 0.13-0.16) and generation slower. One call at a time, as before; the
loading and the timing stay.
"""

import functools
import itertools
import threading
import time
from concurrent import futures

import fake_models
import numpy as np
import pytest

from fullcast.quality.signal import Sound
from fullcast.worker.models import ModelEngine, ModelError


def test_the_check_models_never_run_two_calls_at_once():
    engine = ModelEngine(fake_models.CountingModels)
    try:
        sound = Sound(np.zeros(10, np.float32), 16000)
        with futures.ThreadPoolExecutor(6) as pool:
            calls = [pool.submit(engine.transcribe, sound, "en") for _ in range(6)]
            calls += [pool.submit(engine.embed, [np.ones(3, np.float32)], 16000)
                      for _ in range(6)]  # fmt: skip
            for call in calls:
                call.result(timeout=30)
        assert engine._call("peak") == 1
    finally:
        engine.stop()


def test_calls_from_many_threads_each_get_their_own_answer_unchanged():
    engine = ModelEngine(fake_models.EchoModels)
    rng = np.random.default_rng(3)
    sounds = [Sound(rng.standard_normal(4000 + i).astype(np.float32), 24000) for i in range(24)]
    local = fake_models.EchoModels()
    try:
        with futures.ThreadPoolExecutor(6) as pool:
            heard = list(pool.map(lambda s: engine.transcribe(s, "fr", detect_language=True),
                                  sounds))  # fmt: skip
            vectors = list(pool.map(lambda s: engine.embed([s.samples], s.rate)[0], sounds))
        assert heard == [local.transcribe(s, "fr", detect_language=True) for s in sounds]
        for vector, s in zip(vectors, sounds, strict=True):
            assert vector.tobytes() == local.embed([s.samples], s.rate)[0].tobytes()
    finally:
        engine.stop()


def test_the_busy_time_and_the_model_seconds_are_counted_but_not_the_loading(tmp_path):
    ticks = itertools.count(0.0, 1.0)
    gate = tmp_path / "gate"
    gate.write_text("open")
    engine = ModelEngine(functools.partial(fake_models.GatedModels, str(gate)),
                         clock=lambda: next(ticks))  # fmt: skip
    try:
        engine.preload()
        assert engine.usage().calls == 0 and engine.usage().busy_s == 0.0
        engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en")
        engine.embed([np.zeros(3, np.float32)], 16000)
        usage = engine.usage()
        assert usage.calls == 2 and usage.busy_s == 2.0  # one tick per call, start to answer
        assert usage.seconds("transcribe") > 0 and usage.seconds("embed") > 0
        assert usage.seconds("preload") == 0.0
        assert engine.last_seconds == usage.seconds("embed")
    finally:
        engine.stop()


def test_preload_loads_the_models_in_their_process(tmp_path):
    gate = tmp_path / "gate"
    engine = ModelEngine(functools.partial(fake_models.GatedModels, str(gate)))
    try:
        engine.preload()
        assert (tmp_path / "loaded").read_text() == "yes"
    finally:
        engine.stop()


def test_once_dead_the_engine_fails_every_later_call_at_once():
    engine = ModelEngine(fake_models.dying)
    sound = Sound(np.zeros(10, np.float32), 16000)
    try:
        with pytest.raises(ModelError, match="stopped"):
            engine.transcribe(sound, "en")
        with futures.ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(engine.embed, [sound.samples], 16000) for _ in range(2)]
            for call in calls:
                with pytest.raises(ModelError, match="stopped"):
                    call.result(timeout=30)
        assert engine.alive is False
    finally:
        engine.stop()


def test_a_stopped_engine_ends_its_process_by_itself():
    # the worker log said "leaked semaphore objects": a child that did not end within the
    # grace was killed, leaving what it held unreleased
    engine = ModelEngine(fake_models.make)
    engine.transcribe(Sound(np.zeros(10, np.float32), 16000), "en")
    engine.stop()
    assert engine._process.exitcode == 0  # returned on "stop", not killed
    assert engine._conn.closed and not engine.alive


def test_a_stop_during_a_load_that_never_ends_kills_it_at_once_and_fails_the_load():
    engine = ModelEngine(fake_models.endless)
    failed = []

    def load():
        try:
            engine.preload()
        except ModelError as exc:
            failed.append(str(exc))

    thread = threading.Thread(target=load)
    thread.start()
    time.sleep(0.3)
    begun = time.monotonic()
    engine.stop()
    thread.join(10)
    assert time.monotonic() - begun < 10  # not the 15 s given to a child asked to stop
    assert not thread.is_alive() and failed and not engine._process.is_alive()
