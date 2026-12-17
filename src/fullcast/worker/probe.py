"""A diagnostic engine: a child process that holds a buffer on the GPU until stopped."""

from __future__ import annotations

import multiprocessing
from typing import Any

from fullcast.worker.protocol import ProbeOutput


def _hold(conn: Any, megabytes: int, gpu: bool) -> None:
    if gpu:
        import torch

        buffer = torch.empty(megabytes * 2**20, dtype=torch.uint8, device="cuda")
        buffer.fill_(1)
        torch.cuda.synchronize()
        device = torch.cuda.get_device_name(0)
        allocated = torch.cuda.memory_allocated() / 2**20
    else:
        buffer = bytearray(megabytes * 2**20)
        device, allocated = "cpu", float(len(buffer) / 2**20)
    conn.send({"device": device, "allocated_mb": allocated})
    try:
        conn.recv()  # "stop", or EOF when the worker goes away
    except EOFError:
        pass
    del buffer


class ProbeEngine:
    def __init__(self, megabytes: int, gpu: bool, start_timeout: float = 300.0) -> None:
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(
            target=_hold, args=(child, megabytes, gpu), name="probe-engine", daemon=True
        )
        self._process.start()
        child.close()
        if not self._conn.poll(start_timeout):
            self.stop()
            raise RuntimeError("probe engine did not start")
        try:
            reply = self._conn.recv()
        except EOFError:
            self.stop()
            raise RuntimeError("probe engine exited during start") from None
        self.output = ProbeOutput(device=reply["device"], allocated_mb=reply["allocated_mb"])

    def stop(self) -> None:
        try:
            self._conn.send("stop")
        except OSError:
            pass
        self._process.join(15)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(5)
        self._conn.close()
