"""Windows does not go to sleep during ``fullcast produce``, nor while a job holds the GPU.

Two holders, each with a ``KeepAwake``: the command ``produce``, from its start to its end
(steps without the GPU, pauses and the whole of a queue included), and ``GpuLock``
(``fullcast.gpu``), for exactly as long as it holds the lock. Within a process they share one
``Request``, made for the first holder and taken back after the last.

The request is ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)``: the system
stays up, the screen may still turn off. Windows ties the request to the thread that made it,
so one daemon thread makes it, waits, and takes it back, whichever threads the holders run in;
if the process is killed, Windows drops the request with the thread. On any other system
nothing is called.

It is a help, never a condition of the work: a call that fails is ignored.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
KEEP = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
LET_GO = ES_CONTINUOUS

# Set by ``tests/conftest.py`` for the whole run and the processes it starts, so that no test
# changes the state of the machine. Not a setting.
TEST_VARIABLE = "_FULLCAST_TESTS_NEVER_KEEP_AWAKE"


def system_call(state: int) -> None:
    """``SetThreadExecutionState`` for the calling thread (Windows only)."""
    if TEST_VARIABLE in os.environ:
        return
    import ctypes

    function = ctypes.WinDLL("kernel32").SetThreadExecutionState
    function.argtypes = [ctypes.c_uint32]
    function.restype = ctypes.c_uint32
    function(state)


class Request:
    """What keeps the machine awake while it has at least one holder. Neither method waits,
    neither raises."""

    def __init__(
        self, call: Callable[[int], object] = system_call, *, platform: str = sys.platform
    ) -> None:
        self._call = call
        self._platform = platform
        self._holders: set[object] = set()
        self._done: threading.Event | None = None
        self._lock = threading.RLock()  # re-entrant: an interruption may land inside it

    def add(self, holder: object) -> None:
        if self._platform != "win32":
            return
        with self._lock:
            self._holders.add(holder)
            if self._done is not None:
                return
            done = threading.Event()
            try:
                threading.Thread(
                    target=self._hold, args=(done,), name="keep-awake", daemon=True
                ).start()
            except RuntimeError:  # no thread to be had: the work goes on without it
                return
            self._done = done

    def remove(self, holder: object) -> None:
        """Harmless for what is no holder."""
        with self._lock:
            self._holders.discard(holder)
            if not self._holders and self._done is not None:
                self._done.set()
                self._done = None

    def _hold(self, done: threading.Event) -> None:
        try:
            self._call(KEEP)
            done.wait()
            self._call(LET_GO)
        except Exception:  # noqa: BLE001 - ctypes raises many kinds
            pass


_shared = Request()  # the one of this process


class KeepAwake:
    """One holder: ``start`` keeps the machine awake until ``stop``, or for a ``with`` block.
    Started twice, it still holds once; ``stop`` is harmless when not started."""

    def __init__(self, request: Request | None = None) -> None:
        self._request = request if request is not None else _shared

    def start(self) -> None:
        self._request.add(self)

    def stop(self) -> None:
        self._request.remove(self)

    def __enter__(self) -> KeepAwake:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
