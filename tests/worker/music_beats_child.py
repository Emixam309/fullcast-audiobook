"""Stand-in targets for the beats model's child process (importable by a spawned child).

Each writes ``<checkpoint>.loaded`` (its pid, the checkpoint and the device it was given),
then answers like ``serve_beats``. Nothing here loads a model."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def _loaded(checkpoint: str, device: str) -> None:
    record = {"pid": os.getpid(), "checkpoint": checkpoint, "device": device}
    Path(f"{checkpoint}.loaded").write_text(json.dumps(record), encoding="utf-8")


def serve(conn, checkpoint: str, device: str) -> None:
    """Beats every half second over 2 s, a downbeat every 4 beats."""
    _loaded(checkpoint, device)
    conn.send(("ready", None))
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message == "stop":
            return
        beats = [0.0, 0.5, 1.0, 1.5]
        conn.send(("ok", (beats, beats[::4])))


def dying(conn, checkpoint: str, device: str) -> None:
    """Ready, then gone at the first call."""
    _loaded(checkpoint, device)
    conn.send(("ready", None))
    conn.recv()
    os._exit(3)


def slow(conn, checkpoint: str, device: str) -> None:
    """Never ready within a test."""
    _loaded(checkpoint, device)
    time.sleep(60)
