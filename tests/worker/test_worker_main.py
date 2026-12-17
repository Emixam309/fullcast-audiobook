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


@pytest.mark.parametrize("op", ["synthesize", "transcribe", "align_text", "embed"])
def test_gpu_ops_answer_not_implemented_and_the_worker_goes_on(worker, op):
    worker.until("ready")
    params = {
        "synthesize": {"engine": {"steps": 10, "max_sequences": 6}, "takes": []},
        "transcribe": {"files": ["a.wav"]},
        "align_text": {"items": []},
        "embed": {"files": ["a.wav"]},
    }[op]
    worker.send("request", id="r1", op=op, params=params)
    error, _ = worker.until("error")
    assert (error["id"], error["code"]) == ("r1", "not_implemented")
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
