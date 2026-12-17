"""The GPU lock: one byte lock plus a queue of tickets, shared with other tools on the machine."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from fullcast.gpu import GpuLock, default_lock_paths, lock_paths
from fullcast.project import GpuSettings

HOLDER = """
import sys, time
from pathlib import Path
from fullcast.gpu import GpuLock
lock = GpuLock(Path(sys.argv[1]), Path(sys.argv[2]), poll=0.02, ticket_ttl=5.0, touch_interval=0.05)
assert lock.acquire()
print(f"held {time.time_ns()}", flush=True)
sys.stdin.readline()   # hold until the test closes stdin
print(f"free {time.time_ns()}", flush=True)
lock.release()
"""


def fast_lock(tmp_path: Path, **kwargs) -> GpuLock:
    options = {"poll": 0.02, "ticket_ttl": 5.0, "touch_interval": 0.05, **kwargs}
    return GpuLock(tmp_path / "gpu.lock", tmp_path / "queue", **options)


def start_holder(tmp_path: Path) -> subprocess.Popen:
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(tmp_path / "gpu.lock"), str(tmp_path / "queue")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout.readline().startswith("held")
    return holder


def abort_after(seconds: float):
    deadline = time.monotonic() + seconds
    return lambda: time.monotonic() > deadline


def test_acquire_and_release_leave_no_ticket(tmp_path):
    lock = fast_lock(tmp_path)
    assert lock.acquire()
    assert lock.held
    assert list((tmp_path / "queue").iterdir()) == []
    lock.release()
    assert not lock.held
    lock.release()  # twice is harmless


def test_lock_file_is_never_written(tmp_path):
    lock = fast_lock(tmp_path)
    with lock:
        pass
    assert (tmp_path / "gpu.lock").read_bytes() == b""


def test_a_second_process_waits_for_the_holder(tmp_path):
    holder = start_holder(tmp_path)
    try:
        waiter = fast_lock(tmp_path)
        assert waiter.acquire(should_abort=abort_after(0.3)) is False
        assert list((tmp_path / "queue").iterdir()) == []  # aborted: ticket removed
    finally:
        holder.stdin.close()
        holder.wait(10)
    assert waiter.acquire(should_abort=abort_after(5))
    waiter.release()


def test_an_older_live_ticket_goes_first(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    older = queue / f"{time.time_ns() - 1_000_000}_999999"
    older.touch()
    lock = fast_lock(tmp_path)
    waits = []
    assert lock.acquire(should_abort=abort_after(0.3), on_wait=lambda: waits.append(1)) is False
    assert waits == [1]  # announced once
    assert older.exists()
    older.unlink()
    assert lock.acquire(should_abort=abort_after(2))
    lock.release()


def test_stale_tickets_are_removed_and_ignored(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    stale = queue / f"{time.time_ns() - 10**12}_1"
    stale.touch()
    old = time.time() - 120
    os.utime(stale, (old, old))
    lock = fast_lock(tmp_path, ticket_ttl=60.0)
    assert lock.acquire(should_abort=abort_after(2))
    lock.release()
    assert not stale.exists()


def test_foreign_files_in_the_queue_are_left_alone(tmp_path):
    queue = tmp_path / "queue"
    queue.mkdir()
    (queue / "notes.txt").write_text("x", encoding="utf-8")
    lock = fast_lock(tmp_path)
    assert lock.acquire(should_abort=abort_after(2))
    lock.release()
    assert (queue / "notes.txt").exists()


def test_ticket_is_touched_by_a_thread_while_the_loop_sleeps(tmp_path):
    """A slow step between two polls must not let the ticket age out and lose the turn."""
    queue = tmp_path / "queue"
    queue.mkdir()
    blocker = queue / f"{time.time_ns() - 1_000_000}_999999"
    blocker.touch()
    lock = fast_lock(tmp_path, poll=10.0, ticket_ttl=60.0, touch_interval=0.05)
    stop = threading.Event()
    thread = threading.Thread(target=lambda: lock.acquire(should_abort=stop.is_set))
    thread.start()
    try:
        time.sleep(0.3)
        mine = [p for p in queue.iterdir() if p != blocker]
        assert len(mine) == 1
        name = mine[0].name
        ns, pid = name.split("_")
        assert int(ns) > 0 and int(pid) == os.getpid()
        first = mine[0].stat().st_mtime_ns
        time.sleep(0.3)
        assert mine[0].stat().st_mtime_ns > first
    finally:
        stop.set()
        blocker.unlink()
        thread.join(15)


def test_tickets_are_served_in_order(tmp_path):
    """Holder, then A queued, then B queued: A gets the lock before B."""
    holder = start_holder(tmp_path)
    procs = []
    try:
        for _ in range(2):
            proc = subprocess.Popen(
                [sys.executable, "-c", HOLDER, str(tmp_path / "gpu.lock"), str(tmp_path / "queue")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            procs.append(proc)
            deadline = time.monotonic() + 10
            while len(list((tmp_path / "queue").iterdir())) < len(procs):
                assert time.monotonic() < deadline
                time.sleep(0.02)
        holder.stdin.close()
        holder.wait(10)
        first, second = procs
        assert first.stdout.readline().startswith("held")
        time.sleep(0.3)
        assert second.poll() is None
        first.stdin.close()
        assert second.stdout.readline().startswith("held")
        second.stdin.close()
    finally:
        for proc in (holder, *procs):
            if proc.poll() is None:
                proc.kill()
            proc.wait(10)


def test_lock_falls_with_the_process(tmp_path):
    holder = start_holder(tmp_path)
    holder.kill()
    holder.wait(10)
    lock = fast_lock(tmp_path)
    assert lock.acquire(should_abort=abort_after(5))
    lock.release()


def test_default_paths_are_per_user_and_shared(tmp_path):
    lock, queue = default_lock_paths()
    assert lock.name == "gpu.lock"
    assert queue.parent == lock.parent
    assert "fullcast" in lock.parts
    assert lock_paths(GpuSettings()) == (lock, queue)


def test_configured_paths_are_used(tmp_path):
    settings = GpuSettings(lock_file=tmp_path / "v", queue_dir=tmp_path / "q")
    assert lock_paths(settings) == (tmp_path / "v", tmp_path / "q")
    alone = GpuSettings(lock_file=tmp_path / "v")
    assert lock_paths(alone) == (tmp_path / "v", tmp_path / "v.queue")


@pytest.mark.skipif(sys.platform != "win32", reason="the old tool's byte lock is Windows only")
def test_same_byte_as_the_old_tool_is_locked(tmp_path):
    """The old tool locks 1 byte at the position of a file opened in "a+" mode."""
    import msvcrt

    lock = fast_lock(tmp_path)
    assert lock.acquire()
    try:
        other = open(tmp_path / "gpu.lock", "a+")  # noqa: SIM115
        with pytest.raises(OSError):
            msvcrt.locking(other.fileno(), msvcrt.LK_NBLCK, 1)
        other.close()
    finally:
        lock.release()
