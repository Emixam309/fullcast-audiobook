"""Worker sessions on the fake worker, for the tests outside ``tests/test_session.py``: its
shrunk timings and a GPU lock in a test folder (the same values as that file's)."""

from __future__ import annotations

from pathlib import Path

from fullcast.gpu import GpuLock
from fullcast.session import Timings

FAKE_WORKER = Path(__file__).resolve().parent / "fake_worker.py"
FAST = Timings(
    start_timeout=10,
    hang_timeout=1.0,
    load_timeout=3.0,
    heartbeat_interval=0.2,
    worker_heartbeat_timeout=5,
    tick=0.02,
    control_poll=0.02,
    release_timeout=5,
    shutdown_timeout=5,
    status_interval=0,
)


def gpu_lock(folder: Path) -> GpuLock:
    """The GPU lock of a test, its files in ``folder``."""
    return GpuLock(folder / "gpu.lock", folder / "queue", poll=0.02, ticket_ttl=5.0,
                   touch_interval=0.05)  # fmt: skip
