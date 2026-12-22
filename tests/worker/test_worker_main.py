"""The real worker loop, run on the host without torch (ops that need the GPU are not called)."""

import contextlib
import json
import queue
import re
import subprocess
import sys
import threading
import time

import pytest

import fullcast
from fullcast.worker.protocol import PROTOCOL_VERSION, encode


class Pipe:
    def __init__(self, tmp_path, *args: str) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "fullcast.worker.main", "--root", str(tmp_path), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.stderr = b""
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))
        self.lines.put(None)

    def _read_err(self):
        self.stderr = self.proc.stderr.read()

    def send(self, kind, **fields):
        self.proc.stdin.write(encode(kind, **fields))
        self.proc.stdin.flush()

    def send_raw(self, data: bytes):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def get(self, timeout=10.0):
        return self.lines.get(timeout=timeout)

    def until(self, kind, timeout=10.0):
        seen = []
        while True:
            message = self.get(timeout)
            assert message is not None, f"worker exited; saw {seen}"
            seen.append(message)
            if message["type"] == kind:
                return message, seen

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(10)


@pytest.fixture
def worker(tmp_path):
    pipe = Pipe(tmp_path)
    yield pipe
    pipe.close()


def test_ready_comes_first_with_versions(worker):
    ready = worker.get()
    assert ready["type"] == "ready"
    assert ready["protocol"] == PROTOCOL_VERSION
    assert ready["version"] == fullcast.__version__


@pytest.mark.parametrize("op", ["transcribe", "embed"])
def test_check_ops_fail_a_missing_file_alone_and_the_worker_goes_on(worker, op):
    worker.until("ready")
    worker.send("request", id="r1", op=op, params={"files": ["a.wav"]})
    error, _ = worker.until("item_error")
    assert (error["item"], error["code"]) == ("a.wav", "missing_file")
    assert worker.until("done")[0]["count"] == 1
    worker.send("shutdown")
    worker.until("bye")


def test_gpu_ops_answer_not_implemented_and_the_worker_goes_on(worker):
    worker.until("ready")
    worker.send("request", id="r1", op="align_text", params={"items": []})
    error, _ = worker.until("error")
    assert (error["id"], error["code"]) == ("r1", "not_implemented")
    worker.send("shutdown")
    worker.until("bye")
    assert worker.proc.wait(10) == 0


def test_synthesis_outside_the_engine_image_is_refused_and_the_worker_goes_on(worker):
    # the engine identity is checked before anything is made: never a take of another engine
    worker.until("ready")
    params = {"engine": {"steps": 10, "max_sequences": 6}, "takes": []}
    worker.send("request", id="r1", op="synthesize", params=params)
    error, _ = worker.until("error")
    assert (error["id"], error["code"]) == ("r1", "failed")
    worker.send("shutdown")
    worker.until("bye")
    assert worker.proc.wait(10) == 0


def test_unknown_op_bad_params_and_garbage_input(worker):
    worker.until("ready")
    worker.send_raw(b'this is not json\n{"v": 7, "type": "request"}\n\n')
    worker.send("request", id="r1", op="dance", params={})
    assert worker.until("error")[0]["code"] == "unknown_op"
    worker.send("request", id="r2", op="embed", params={"files": "a.wav"})
    error = worker.until("error")[0]
    assert (error["id"], error["code"]) == ("r2", "bad_request")
    worker.send("request", op="embed", params={})
    assert worker.until("error")[0]["code"] == "bad_request"


def test_probe_holds_an_engine_until_release(worker):
    worker.until("ready")
    worker.send("request", id="p", op="probe", params={"megabytes": 1, "gpu": False})
    done, seen = worker.until("done")
    kinds = [m["type"] for m in seen]
    assert kinds[0] == "progress" and seen[0]["phase"] == "loading"
    result = next(m for m in seen if m["type"] == "result")
    assert result["item"] == "probe" and result["data"]["device"] == "cpu"
    assert done == {"v": 1, "type": "done", "id": "p", "count": 1, "cancelled": False}
    worker.send("release")
    released = worker.until("released")[0]
    assert released["cuda_initialized"] is False


def test_cancel_ends_the_request_early(worker):
    worker.until("ready")
    worker.send("request", id="p", op="probe", params={"megabytes": 1, "gpu": False, "seconds": 30})
    worker.until("progress")
    worker.until("progress")  # working
    started = time.monotonic()
    worker.send("cancel", id="p")
    done = worker.until("done")[0]
    assert done["cancelled"] is True
    assert time.monotonic() - started < 10


def test_closing_stdin_ends_the_worker(worker):
    worker.until("ready")
    worker.proc.stdin.close()
    assert worker.proc.wait(10) == 0


def test_lost_heartbeat_ends_the_worker(tmp_path):
    pipe = Pipe(tmp_path, "--heartbeat-timeout", "0.5")
    try:
        pipe.until("ready")
        assert pipe.proc.wait(10) == 3
        assert b"no message from the host" in pipe.stderr or pipe.proc.returncode == 3
    finally:
        pipe.close()


def test_heartbeats_keep_the_worker_alive(tmp_path):
    pipe = Pipe(tmp_path, "--heartbeat-timeout", "0.5")
    try:
        pipe.until("ready")
        for _ in range(10):
            pipe.send("heartbeat")
            time.sleep(0.1)
        assert pipe.proc.poll() is None
    finally:
        pipe.close()


def test_library_prints_go_to_stderr_not_to_the_protocol(tmp_path):
    code = (
        "import os, subprocess, sys\n"
        "from fullcast.worker.main import Channel\n"
        "channel = Channel.from_stdio()\n"
        "print('library noise')\n"
        "os.write(1, b'raw fd noise\\n')\n"
        "subprocess.run([sys.executable, '-c', 'print(\"child noise\")'])\n"
        "channel.send('bye')\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30)
    assert result.stdout.splitlines() == [encode("bye").strip()]
    for noise in (b"library noise", b"raw fd noise", b"child noise"):
        assert noise in result.stderr


def test_exit_does_not_wait_for_an_engine_that_never_stops(tmp_path):
    from fullcast.worker.main import Channel, Worker

    class Stuck:
        def stop(self):
            time.sleep(3600)

    exits = []
    channel = Channel(reader=None, writer=None)
    worker = Worker(channel, {}, root=tmp_path, stop_grace=0.2, exit_process=exits.append)
    worker.add_engine(Stuck())
    threading.Thread(target=worker.exit_now, args=(3, "test"), daemon=True).start()
    deadline = time.monotonic() + 5
    while not exits and time.monotonic() < deadline:
        time.sleep(0.02)
    assert exits == [3]


# -- cancel before the request starts ------------------------------------------------------


def serve_lines(tmp_path, *messages, handlers=None):
    """Run the real loop in-process on a fixed input; return the output messages and worker."""
    import io

    from fullcast.worker.main import Channel, Worker

    reader = io.BytesIO(b"".join(encode(kind, **fields) for kind, fields in messages))
    writer = io.BytesIO()
    worker = Worker(
        Channel(reader, writer), handlers or {}, root=tmp_path, exit_process=lambda c: None
    )
    assert worker.serve() == 0
    out = [json.loads(line) for line in writer.getvalue().splitlines()]
    return out, worker


def counting_handler(calls):
    def handler(ctx, params):
        for name in params.files:
            if ctx.cancelled:
                break
            calls.append(name)
            ctx.result(name, {"vector": [0.0]})

    return handler


def test_a_cancel_sent_right_after_its_request_is_kept(tmp_path):
    calls = []
    files = {"files": [f"a{i}.wav" for i in range(20)]}
    out, worker = serve_lines(
        tmp_path,
        ("request", {"id": "r1", "op": "embed", "params": files}),
        ("cancel", {"id": "r1"}),
        ("shutdown", {}),
        handlers={"embed": counting_handler(calls)},
    )
    done = next(m for m in out if m["type"] == "done")
    assert done == {"v": 1, "type": "done", "id": "r1", "count": 0, "cancelled": True}
    assert calls == []
    assert worker._cancels == {}


def test_a_remembered_cancel_never_hits_a_later_request(tmp_path):
    calls = []
    files = {"files": ["a.wav", "b.wav"]}
    out, worker = serve_lines(
        tmp_path,
        ("cancel", {"id": "r2"}),  # for a request not sent yet: ignored, not stored
        ("request", {"id": "r1", "op": "embed", "params": files}),
        ("cancel", {"id": "r1"}),
        ("request", {"id": "r1", "op": "embed", "params": files}),  # same id, later
        ("request", {"id": "r2", "op": "embed", "params": files}),
        ("shutdown", {}),
        handlers={"embed": counting_handler(calls)},
    )
    dones = [m for m in out if m["type"] == "done"]
    assert [(d["id"], d["cancelled"], d["count"]) for d in dones] == [
        ("r1", True, 0),
        ("r1", False, 2),
        ("r2", False, 2),
    ]
    assert worker._cancels == {}


def test_request_and_cancel_back_to_back_over_a_pipe(tmp_path):
    for _ in range(3):
        pipe = Pipe(tmp_path)
        try:
            pipe.until("ready")
            pipe.send(
                "request", id="p", op="probe", params={"megabytes": 1, "gpu": False, "seconds": 30}
            )
            pipe.send("cancel", id="p")
            done = pipe.until("done", timeout=20)[0]
            assert done["cancelled"] is True
        finally:
            pipe.close()


def test_a_cancel_with_an_unhashable_id_does_not_stop_the_reader(worker):
    worker.until("ready")
    worker.send("cancel", id=["not", "hashable"])
    worker.send("cancel", id={"a": 1})
    worker.send("request", id="p", op="probe", params={"megabytes": 1, "gpu": False})
    done = worker.until("done", timeout=20)[0]
    assert done["count"] == 1


# -- what an engine leaves at the worker's exit --------------------------------------------


class QueueEngine:
    """An engine whose library made two spawn-context queues in the worker's own process (as
    nano-vllm's server does), held in a reference cycle once stopped."""

    def __init__(self):
        import multiprocessing

        context = multiprocessing.get_context("spawn")
        self.queues = (context.Queue(), context.Queue())
        self.myself = self  # a cycle: freed only by the garbage collector

    def stop(self):
        pass


def test_semaphores_of_stopped_engines_are_released_before_the_worker_exits(tmp_path, capsys):
    # the worker ends with os._exit: semaphores still owned then are reported leaked by the
    # resource tracker ("There appear to be 6 leaked semaphore objects")
    import gc
    import weakref

    from fullcast.worker.main import Channel, Worker

    gc.collect()
    worker = Worker(Channel(None, None), {}, root=tmp_path, exit_process=lambda c: None)
    engine = QueueEngine()
    gone = weakref.ref(engine)
    worker.add_engine(engine)
    del engine
    worker.exit_now(0, "test")
    assert gone() is None
    assert "QueueEngine" not in capsys.readouterr().err  # its own semaphores were released


def test_semaphores_still_held_at_the_exit_are_named_with_their_holders(tmp_path, capsys):
    from fullcast.worker.main import release_leftovers

    kept = QueueEngine()
    release_leftovers(budget=30.0)  # the test process's heap is large
    err = capsys.readouterr().err
    assert re.search(r"worker: \d+ multiprocessing semaphores still held at exit", err)
    # what to act on: the queues, and the type and module of what holds them
    assert re.search(r"\d+ Queue \(multiprocessing\.queues\) held by QueueEngine "
                     r"\(test_worker_main\)", err)  # fmt: skip
    assert "harmless" in err
    del kept


def test_the_lines_of_the_worker_log_never_run_together(monkeypatch):
    # print() writes the text and its newline apart: two threads glued two "try timing" lines
    import io

    from fullcast.worker.log import say

    out = io.StringIO()
    monkeypatch.setattr(sys, "stderr", out)
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    def write(name):
        for n in range(2000):
            say(f"{name} line {n} " + "x" * 40)

    try:
        threads = [threading.Thread(target=write, args=(name,)) for name in ("a", "b", "c")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(interval)
    lines = out.getvalue().splitlines()
    assert len(lines) == 6000
    assert all(re.fullmatch(r"[abc] line \d+ x{40}", line) for line in lines)


def test_the_worker_writes_its_log_lines_in_one_piece():
    from pathlib import Path

    import fullcast.worker as package

    for path in Path(package.__file__).parent.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "file=sys.stderr" not in text, path.name  # print(): text and newline apart


class Hostile:
    """An object whose attributes cannot be read, even its class."""

    @property
    def __class__(self):
        raise RuntimeError("no class")

    def __getattribute__(self, name):
        raise RuntimeError(f"no {name}")


class Gone:
    pass


def test_the_exit_diagnostic_survives_any_heap_and_keeps_to_its_budget():
    # it crashed on a dead weak proxy (isinstance on it raises ReferenceError)
    import weakref

    from fullcast.worker.main import release_leftovers

    target = Gone()
    dead = weakref.proxy(target)
    del target
    hostile = Hostile()
    kept = QueueEngine()
    begun = time.monotonic()
    release_leftovers(budget=1.0)
    assert time.monotonic() - begun < 4.0
    assert dead is not None and hostile is not None and kept is not None


class SlowFinalizer:
    """Garbage in a cycle whose finalizer blocks until the test lets it go. Made while the
    automatic collection is off (``finalizer_garbage``): only the exit's own collection, in
    the exit's thread, can run it, never a collection on the test's thread."""

    def __init__(self, release):
        self.myself = self
        self.release = release

    def __del__(self):
        self.release.wait(10)


@contextlib.contextmanager
def finalizer_garbage():
    import gc

    release = threading.Event()
    gc.disable()
    try:
        SlowFinalizer(release)
        yield
    finally:
        release.set()
        gc.enable()


def wait_for(exits, seconds=5):
    begun = time.monotonic()
    while not exits and time.monotonic() - begun < seconds:
        time.sleep(0.02)
    return time.monotonic() - begun


def test_the_worker_exits_by_its_deadline_whatever_a_finalizer_does(tmp_path):
    from fullcast.worker.main import Channel, Worker

    exits = []
    worker = Worker(Channel(None, None), {}, root=tmp_path, stop_grace=0.5,
                    exit_process=exits.append)  # fmt: skip
    with finalizer_garbage():
        threading.Thread(target=worker.exit_now, args=(3, "test"), daemon=True).start()
        took = wait_for(exits)
    assert exits[:1] == [3] and took < 2.0


def test_the_normal_end_exits_by_its_deadline_with_its_code(tmp_path):
    # after serve() returned, nothing armed a deadline: the exit could wait for ever
    import io

    from fullcast.worker.main import Channel, Worker

    exits = []
    reader = io.BytesIO(encode("shutdown"))
    worker = Worker(Channel(reader, io.BytesIO()), {}, root=tmp_path, stop_grace=0.5,
                    exit_process=exits.append)  # fmt: skip
    code = worker.serve()
    with finalizer_garbage():
        threading.Thread(target=worker.leave, args=(code,), daemon=True).start()
        took = wait_for(exits)
    assert exits[:1] == [0] and took < 2.0


# -- fix round 2: what can block an exit ---------------------------------------------------


class SlowStop:
    """An engine whose stop takes ``seconds``, or never returns (None) until released."""

    def __init__(self, seconds=None):
        self.seconds = seconds
        self.release = threading.Event()
        self.stopped = False

    def stop(self):
        if self.seconds is None:
            self.release.wait(30)
        else:
            time.sleep(self.seconds)
        self.stopped = True


def test_a_log_line_written_from_inside_a_write_does_not_block(monkeypatch):
    # a signal handler or a finalizer that logs while a line is being written, same thread
    from fullcast.worker import log
    from fullcast.worker.log import say

    monkeypatch.setattr(log, "_LOCK", log._new_lock())  # a lock of its own: never left held

    class Reentrant:
        def __init__(self):
            self.lines = []

        def write(self, text):
            if not self.lines:
                self.lines.append("first")
                say("from inside")
            self.lines.append(text)

        def flush(self):
            pass

    stream = Reentrant()
    monkeypatch.setattr(sys, "stderr", stream)
    done = threading.Event()
    threading.Thread(target=lambda: (say("outer"), done.set()), daemon=True).start()
    assert done.wait(5)
    assert "from inside\n" in stream.lines and "outer\n" in stream.lines


def test_exit_now_ends_even_when_another_thread_holds_the_log_for_ever(tmp_path):
    from fullcast.worker import log
    from fullcast.worker.main import Channel, Worker

    holding, release = threading.Event(), threading.Event()

    def hold():
        with log._LOCK:
            holding.set()
            release.wait(10)

    threading.Thread(target=hold, daemon=True).start()
    holding.wait(5)
    exits = []
    worker = Worker(Channel(None, None), {}, root=tmp_path, stop_grace=0.3,
                    exit_process=exits.append)  # fmt: skip
    try:
        threading.Thread(target=worker.exit_now, args=(3, "test"), daemon=True).start()
        took = wait_for(exits)
    finally:
        release.set()
    assert exits[:1] == [3] and took < 2.0


def serve_with_engine(tmp_path, engine, *, stop_grace, stop_bound, heartbeat=60.0):
    import io

    from fullcast.worker.main import Channel, Worker

    exits = []
    writer = io.BytesIO()
    worker = Worker(Channel(io.BytesIO(encode("shutdown")), writer), {}, root=tmp_path,
                    stop_grace=stop_grace, stop_bound=stop_bound, heartbeat_timeout=heartbeat,
                    exit_process=exits.append)  # fmt: skip
    worker.add_engine(engine)
    return worker, writer, exits


def test_a_slow_healthy_stop_is_let_finish_and_says_bye(tmp_path):
    # the short grace (15 s) cut a stop that its own timeouts allow (30 s for the engine)
    engine = SlowStop(0.6)
    worker, writer, exits = serve_with_engine(tmp_path, engine, stop_grace=0.2, stop_bound=3.0)
    assert worker.serve() == 0
    assert engine.stopped and exits == []
    assert b'"bye"' in writer.getvalue()


def test_a_stop_that_never_returns_is_ended_by_the_bound_with_its_code(tmp_path):
    engine = SlowStop(None)
    worker, writer, exits = serve_with_engine(tmp_path, engine, stop_grace=0.2, stop_bound=0.5)
    threading.Thread(target=worker.serve, daemon=True).start()
    took = wait_for(exits)
    engine.release.set()
    assert exits[:1] == [0] and took < 2.0


def test_the_watchdog_leaves_a_slow_normal_exit_alone(tmp_path):
    # no message from the host during a long stop turned a healthy exit into code 3
    engine = SlowStop(1.0)
    worker, _, exits = serve_with_engine(tmp_path, engine, stop_grace=5.0, stop_bound=5.0,
                                         heartbeat=0.2)  # fmt: skip
    assert worker.serve() == 0
    time.sleep(0.3)
    assert 3 not in exits


def test_the_longest_healthy_stop_fits_in_the_bound():
    from fullcast.engine import nano
    from fullcast.worker import main, models

    stops = (nano.STOP_TIMEOUT + nano.LOOP_JOIN + models.STOP_CALL_WAIT + models.STOP_JOIN
             + models.KILL_JOIN + main.LEFTOVER_BUDGET)  # fmt: skip
    assert main.STOP_BOUND > stops


def test_an_error_in_the_loop_still_ends_through_the_exit(tmp_path):
    # an exception out of serve() skipped os._exit: the interpreter's own exit, blocked
    # stdin thread included, with no deadline armed
    code = (
        "import sys\n"
        "from fullcast.worker import main\n"
        "def broken(self):\n"
        "    raise RuntimeError('broken loop')\n"
        "main.Worker.serve = broken\n"
        "leave = main.Worker.leave\n"
        "def leaving(self, code):\n"
        "    print(f'leaving with {code}', file=sys.stderr)\n"
        "    leave(self, code)\n"
        "main.Worker.leave = leaving\n"
        "main.main(['--root', sys.argv[1]])\n"
        "print('not reached', file=sys.stderr)\n"
    )
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path)], input=b"",
                            capture_output=True, timeout=60)  # fmt: skip
    assert result.returncode == 1
    assert b"RuntimeError: broken loop" in result.stderr
    assert b"leaving with 1" in result.stderr
    assert b"not reached" not in result.stderr


def test_the_diagnostic_never_takes_its_own_containers_for_a_holder():
    from fullcast.worker.main import _owners

    class Holder:
        def __init__(self, thing):
            self.thing = thing

    target = threading.Lock()
    scratch = {id(target): target}  # the diagnostic's own table, met first by a scan
    holder = Holder(target)
    found = _owners([target], time.monotonic(), 5.0, time.monotonic, [scratch])
    assert found.get(id(target)) is holder


def test_a_refusal_of_an_op_module_keeps_its_code_as_the_container_launches_the_worker(
    tmp_path, monkeypatch
):
    registry = tmp_path / "image"
    registry.mkdir()
    (registry / "pinned_models.py").write_text("MODELS = {}\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(registry))
    pipe = Pipe(tmp_path)
    try:
        pipe.until("ready")
        params = {"items": [{"id": "x", "audio": "a.wav"}]}
        pipe.send("request", id="r1", op="phonemes", params=params)
        error, _ = pipe.until("error")
        assert (error["id"], error["code"]) == ("r1", "not_implemented")
    finally:
        pipe.close()
