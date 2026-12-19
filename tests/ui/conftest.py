"""A page server on a free port of 127.0.0.1, started in a thread and stopped after the test."""

import pytest
from ui_client import TOKEN

from fullcast.ui.server import make_server


@pytest.fixture(autouse=True)
def _gpu_lock_of_the_test(monkeypatch, tmp_path):
    """The Guard tab looks at the GPU lock and its queue: the test's own, never the user's."""
    from fullcast import gpu

    folder = tmp_path / "gpu-state"
    monkeypatch.setattr(gpu, "default_lock_paths", lambda: (folder / "gpu.lock", folder / "q"))


@pytest.fixture(autouse=True)
def _no_reading_left_from_another_test():
    """The server keeps its last GPU reading for an interval: each test starts without one."""
    from fullcast.ui import guard_view

    guard_view.forget_reading()
    yield
    guard_view.forget_reading()


@pytest.fixture(autouse=True)
def _no_job_outlives_its_test():
    """Stand-ins started through ``jobs`` end with their test (a real one is never started)."""
    yield
    from fullcast.ui import jobs

    with jobs._lock:
        started = list(jobs._jobs.values())
    for job in started:
        if job.running():
            job._process.kill()
            job._process.wait(10)


@pytest.fixture
def server(project):
    """The page's server on the shared test project (``read_up_to = vol02``)."""
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield running
    finally:
        running.stop()
