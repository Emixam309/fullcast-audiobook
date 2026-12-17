"""The real worker loop, run on the host without torch (ops that need the GPU are not called)."""

import json
import queue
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
