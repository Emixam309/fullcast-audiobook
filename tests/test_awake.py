"""Windows is kept awake during ``produce`` and while the GPU lock is held. The system call is
a fake."""

import ctypes
import subprocess
import sys
import threading
import time

import pytest

from fullcast import awake, cli, produce
from fullcast.awake import KEEP, LET_GO, KeepAwake, Request
from fullcast.container import ProcessLauncher
from fullcast.gpu import GpuLock
from fullcast.session import WorkerSession
from session_builder import FAKE_WORKER, FAST


class System:
    """Records each call with the thread that made it."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def __call__(self, state: int) -> None:
        self.calls.append((state, threading.get_ident()))

    def states(self, count: int) -> list[int]:
        """The states asked for, once ``count`` calls came (they come from another thread)."""
        deadline = time.monotonic() + 5
        while len(self.calls) < count and time.monotonic() < deadline:
            time.sleep(0.005)
        return [state for state, _ in self.calls]


@pytest.fixture
def system():
    return System()


def lock_of(tmp_path, call, platform="win32") -> GpuLock:
    return GpuLock(tmp_path / "gpu.lock", tmp_path / "queue", poll=0.02,
                   awake=KeepAwake(Request(call, platform=platform)))  # fmt: skip


def session_of(project, tmp_path, system) -> WorkerSession:
    command = [sys.executable, str(FAKE_WORKER), "--state", str(tmp_path / "state")]
    return WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                         lock=lock_of(tmp_path, system), timings=FAST)  # fmt: skip


def test_the_values_are_those_of_windows():
    assert (KEEP, LET_GO) == (0x80000001, 0x80000000)  # the system, not the display (0x2)


def test_set_once_with_the_lock_and_given_back_by_the_same_thread(tmp_path, system):
    lock = lock_of(tmp_path, system)
    assert lock.acquire() and lock.acquire()
    assert system.states(1) == [KEEP]
    lock.release()
    lock.release()
    assert system.states(2) == [KEEP, LET_GO]
    assert len({thread for _, thread in system.calls}) == 1
    assert system.calls[0][1] != threading.get_ident()


def test_a_lock_not_taken_asks_for_nothing(tmp_path, system):
    holder = lock_of(tmp_path, lambda state: None)
    assert holder.acquire()
    try:
        assert not lock_of(tmp_path, system).acquire(should_abort=lambda: True)
    finally:
        holder.release()
    assert system.calls == []


def test_nothing_is_called_elsewhere_than_on_windows(tmp_path, system):
    before = threading.active_count()
    keeper = KeepAwake(Request(system, platform="linux"))
    keeper.start()
    assert threading.active_count() == before
    keeper.stop()
    assert system.calls == []


def test_a_call_that_fails_does_not_stop_the_work(tmp_path):
    asked = threading.Event()

    def broken(state):
        asked.set()
        raise OSError("no such function")

    lock = lock_of(tmp_path, broken)
    assert lock.acquire()
    assert asked.wait(5)
    lock.release()
    assert not lock.held


def test_a_session_keeps_awake_only_while_it_holds_the_gpu(project, tmp_path, system):
    with session_of(project, tmp_path, system) as session:
        assert system.calls == []
        session.hold_gpu()
        assert system.states(1) == [KEEP]
        with session.gpu_released():
            assert system.states(2) == [KEEP, LET_GO]
        session.hold_gpu()
        assert system.states(3) == [KEEP, LET_GO, KEEP]
    assert system.states(4) == [KEEP, LET_GO, KEEP, LET_GO]


@pytest.mark.parametrize("error", [ValueError, KeyboardInterrupt])
def test_given_back_when_the_work_is_cut(project, tmp_path, system, error):
    with pytest.raises(error):
        with session_of(project, tmp_path, system) as session:
            session.hold_gpu()
            raise error
    assert system.states(2) == [KEEP, LET_GO]


def test_given_back_when_a_second_interrupt_cuts_the_closing(
    project, tmp_path, system, monkeypatch
):
    def interrupted():
        raise KeyboardInterrupt

    session = session_of(project, tmp_path, system)
    with pytest.raises(KeyboardInterrupt):
        with session:
            session.hold_gpu()
            monkeypatch.setattr(session, "_kill_worker", interrupted)
            raise KeyboardInterrupt
    assert system.states(2) == [KEEP, LET_GO]


# -- the whole of produce --------------------------------------------------------------------


@pytest.fixture
def shared(system, monkeypatch):
    """The request of this process, on the fake system."""
    monkeypatch.setattr(awake, "_shared", Request(system, platform="win32"))
    return system


def gpu_job(tmp_path):
    """A GPU lock as the sessions make it: with the request of the process."""
    return GpuLock(tmp_path / "gpu.lock", tmp_path / "queue", poll=0.02)


def produced(project, *volumes) -> int:
    return cli.main(["produce", *volumes, "--project", str(project.root)])


def test_produce_keeps_awake_from_its_start_to_its_end(project, tmp_path, shared, monkeypatch):
    def chain(*_, **__):
        assert shared.states(1) == [KEEP]  # before any use of the GPU
        for _ in range(2):  # the takes, then the retakes
            with gpu_job(tmp_path) as lock:
                assert lock.held
        time.sleep(0.05)
        assert shared.states(1) == [KEEP]  # the GPU is free, the chain goes on

    monkeypatch.setattr(produce, "produce", chain)
    assert produced(project, "vol01") == 0
    assert shared.states(2) == [KEEP, LET_GO]
    assert len({thread for _, thread in shared.calls}) == 1


def test_a_queue_of_volumes_is_kept_awake_as_a_whole(project, shared, monkeypatch):
    from fullcast import produce_queue

    def queue(*_):
        assert shared.states(1) == [KEEP]
        return 0

    monkeypatch.setattr(produce_queue, "run", queue)
    assert produced(project, "vol01", "vol02") == 0
    assert shared.states(2) == [KEEP, LET_GO]


@pytest.mark.parametrize("error", [ValueError, KeyboardInterrupt, produce.ProduceError])
def test_given_back_when_produce_is_cut(project, shared, monkeypatch, error):
    def chain(*_, **__):
        assert shared.states(1) == [KEEP]
        raise error("cut")

    monkeypatch.setattr(produce, "produce", chain)
    try:
        assert produced(project, "vol01") != 0
    except (ValueError, KeyboardInterrupt) as raised:
        assert type(raised) is error
    assert shared.states(2) == [KEEP, LET_GO]


def test_given_back_only_after_the_last_holder_whatever_the_order(tmp_path, shared):
    lock = gpu_job(tmp_path)
    with KeepAwake():
        assert lock.acquire()
    time.sleep(0.05)
    assert shared.states(1) == [KEEP]  # the lock still holds it
    lock.release()
    assert shared.states(2) == [KEEP, LET_GO]


# -- the real call ---------------------------------------------------------------------------


def test_the_real_call_passes_the_state_to_windows(monkeypatch):
    class Function:
        def __call__(self, state):
            asked.append(state)

    class Library:
        def __init__(self, name):
            assert name == "kernel32"
            self.SetThreadExecutionState = Function()

    asked = []
    monkeypatch.setattr(ctypes, "WinDLL", Library, raising=False)  # before the guard is off
    monkeypatch.delenv(awake.TEST_VARIABLE)
    awake.system_call(KEEP)
    assert asked == [KEEP]


CHILD = """
import ctypes
def reached(name): raise SystemExit("the machine would have been touched")
ctypes.WinDLL = reached
from fullcast import awake
awake.system_call(awake.KEEP)
print("safe")
"""


def test_no_test_reaches_the_machine_even_from_a_child_process():
    assert awake.TEST_VARIABLE in awake.os.environ
    done = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True)
    assert (done.stdout.strip(), done.returncode) == ("safe", 0), done.stderr
