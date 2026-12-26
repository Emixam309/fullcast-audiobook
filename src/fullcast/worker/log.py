"""The worker log (the worker's stderr): one line per call, whole.

Several threads of the worker write to it (the run loop, the storing thread, the judging
threads, the loading thread). ``print`` writes the text and its newline apart, so two lines
written at once ran together and a line-by-line reader lost both. Each line goes out here in
one write, under one lock. The lock is re-entrant: a signal handler or a finalizer run on a
thread that is writing a line may write one too without blocking for ever. Standard library
only.
"""

from __future__ import annotations

import sys
import threading

_new_lock = threading.RLock
_LOCK = _new_lock()


def say(text: str) -> None:
    """Write ``text`` and its newline to the worker log in one piece. With the host gone the log
    has no reader and the write fails: the stop that says so must go on."""
    with _LOCK:
        stream = sys.stderr
        try:
            stream.write(text + "\n")
            stream.flush()
        except OSError:
            pass
