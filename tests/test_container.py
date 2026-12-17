"""The docker command line (built without Docker) and container removal."""

import subprocess
from pathlib import Path

import pytest

from fullcast import container
from fullcast.container import ContainerLauncher
from fullcast.project import Project


def args_after(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_windows_command(project):
    launcher = ContainerLauncher(project, platform="win32", package_dir=Path("C:/pkg/fullcast"))
    argv = launcher.argv(external=[], heartbeat_timeout=60)
    assert argv[:5] == ["docker", "run", "--rm", "-i", "--init"]
    assert launcher.name.startswith("fullcast-worker-")
    assert args_after(argv, "--name") == [launcher.name]
    assert args_after(argv, "--gpus") == ["all"]
    volumes = args_after(argv, "-v")
    assert volumes == [
        f"{project.root}:/work",
        "fullcast-models:/models",
        f"{Path('C:/pkg/fullcast')}:/opt/fullcast-host/fullcast:ro",
    ]
    env = args_after(argv, "-e")
    assert "PYTHONPATH=/opt/fullcast-host" in env
    assert "TRITON_CACHE_DIR=/models/triton" in env
    assert "--user" not in argv
    image = argv.index("fullcast-engine:dev")
    assert argv[image + 1 :] == [
        "python", "-m", "fullcast.worker.main", "--root", "/work", "--heartbeat-timeout", "60",
    ]  # fmt: skip


def test_linux_command_runs_as_the_user_with_a_writable_home(project):
    launcher = ContainerLauncher(project, platform="linux", user=(1000, 1001))
    argv = launcher.argv(external=[], heartbeat_timeout=30)
    assert args_after(argv, "--user") == ["1000:1001"]
    assert "HOME=/tmp" in args_after(argv, "-e")


def test_model_cache_folder_image_and_outside_folders(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "project.toml").write_text(
        '[project]\ntitle = "T"\nlanguage = "en"\n'
        '[gpu]\nmodel_cache = "../models"\nimage = "engine:7"\n',
        encoding="utf-8",
    )
    project = Project.load(root)
    launcher = ContainerLauncher(project, platform="win32")
    outside = [tmp_path / "loras", tmp_path / "voices"]
    argv = launcher.argv(external=outside, heartbeat_timeout=60)
    volumes = args_after(argv, "-v")
    assert f"{tmp_path.resolve() / 'models'}:/models" in volumes
    mounts = args_after(argv, "--mount")
    assert f"type=bind,source={outside[0]},target=/mnt/external/0/loras,readonly" in mounts
    assert f"type=bind,source={outside[1]},target=/mnt/external/1/voices,readonly" in mounts
    assert "engine:7" in argv


def test_every_start_has_a_new_name_and_cleanup_removes_only_it(project, monkeypatch):
    calls = []
    monkeypatch.setattr(container.subprocess, "run", lambda argv, **kw: calls.append(argv) or None)
    launcher = ContainerLauncher(project, platform="win32")
    launcher.cleanup()  # nothing started: nothing removed
    assert calls == []
    launcher.argv(external=[], heartbeat_timeout=60)
    first = launcher.name
    launcher.argv(external=[], heartbeat_timeout=60)
    assert launcher.name != first
    launcher.cleanup()
    assert calls == [["docker", "rm", "-f", launcher.name]]


def test_cleanup_survives_a_missing_docker(project):
    launcher = ContainerLauncher(project, platform="win32", docker="no-such-docker-binary")
    launcher.argv(external=[], heartbeat_timeout=60)
    launcher.cleanup()


def test_start_without_docker_is_a_clear_error(project, tmp_path):
    from fullcast.gpu import GpuLock
    from fullcast.session import Timings, WorkerSession, WorkerStartError

    launcher = ContainerLauncher(project, platform="win32", docker="no-such-docker-binary")
    lock = GpuLock(tmp_path / "l", tmp_path / "q", poll=0.02)
    with WorkerSession(project, "vol01", launcher=launcher, lock=lock, timings=Timings()) as s:
        with pytest.raises(WorkerStartError) as caught:
            s.probe(use_gpu=False)
    assert "Docker" in str(caught.value)


def test_worker_process_kills_on_close(tmp_path):
    import sys

    proc = container.WorkerProcess(
        [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path / "log.txt", 0.1
    )
    proc.start()
    proc.close(grace=0.2)
    assert proc.returncode is not None
    assert proc.get(0.5) is container.EXITED
    assert subprocess is not None


def test_notes_before_start_are_kept(tmp_path):
    proc = container.WorkerProcess(["unused"], tmp_path / "new" / "log.txt", 1.0)
    proc.note("starting")
    assert (tmp_path / "new" / "log.txt").read_text(encoding="utf-8") == "[host] starting\n"


def test_host_notes_and_worker_stderr_never_overwrite_each_other(tmp_path):
    import sys
    import time

    code = (
        "import sys, time\n"
        "sys.stderr.write('a' * 100); sys.stderr.flush(); time.sleep(0.5)\n"
        "sys.stderr.write('b' * 100); sys.stderr.flush()\n"
    )
    log = tmp_path / "log.txt"
    proc = container.WorkerProcess([sys.executable, "-c", code], log, 1.0)
    proc.start()
    time.sleep(0.25)
    proc.note("between")
    proc.wait(10)
    proc.close(grace=1)
    text = log.read_text(encoding="utf-8")
    assert "[host] between" in text
    assert "a" * 100 in text and "b" * 100 in text


def test_outside_paths_are_bind_mounted_themselves_read_only(project, tmp_path):
    launcher = ContainerLauncher(project, platform="win32")
    ref, lora = tmp_path / "ref.wav", tmp_path / "loras" / "voice-a"
    argv = launcher.argv(external=[ref, lora], heartbeat_timeout=60)
    assert args_after(argv, "--mount") == [
        f"type=bind,source={ref},target=/mnt/external/0/ref.wav,readonly",
        f"type=bind,source={lora},target=/mnt/external/1/voice-a,readonly",
    ]
    assert launcher.external_path(0, ref) == "/mnt/external/0/ref.wav"


def test_the_reader_always_reports_the_end(tmp_path, monkeypatch):
    import sys

    def broken(line, allowed):
        raise RuntimeError("decoder bug")

    monkeypatch.setattr(container, "decode", broken)
    proc = container.WorkerProcess([sys.executable, "-c", "print('{}')"], tmp_path / "log.txt", 1.0)
    proc.start()
    assert proc.get(10) is container.EXITED
    proc.close(grace=1)


def test_a_comma_or_a_quote_in_an_outside_path_keeps_the_mount_whole(project, tmp_path):
    import csv

    launcher = ContainerLauncher(project, platform="win32")
    odd = tmp_path / 'takes, "best" ones' / "a,b.wav"
    argv = launcher.argv(external=[odd], heartbeat_timeout=60)
    (mount,) = args_after(argv, "--mount")
    fields = next(csv.reader([mount]))  # Docker reads --mount as one CSV record
    assert fields == [
        "type=bind",
        f"source={odd}",
        "target=/mnt/external/0/a,b.wav",
        "readonly",
    ]


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows process trees")
def test_killing_a_worker_kills_its_children_too(tmp_path):
    import sys
    import time

    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    pid_file = tmp_path / "pid.txt"
    proc = container.WorkerProcess([sys.executable, "-c", code], tmp_path / "log.txt", 30.0)
    proc._read = lambda: pid_file.write_bytes(proc._proc.stdout.readline())  # first line only
    proc.start()
    deadline = time.monotonic() + 10
    while not pid_file.exists() or not pid_file.read_bytes().strip():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    child = int(pid_file.read_text())
    proc.kill()
    import ctypes

    kernel = ctypes.windll.kernel32
    end = time.monotonic() + 10
    while time.monotonic() < end:
        handle = kernel.OpenProcess(0x1000, False, child)
        code_ = ctypes.c_ulong()
        if not handle or (
            kernel.GetExitCodeProcess(handle, ctypes.byref(code_)) and code_.value != 259
        ):
            break
        kernel.CloseHandle(handle)
        time.sleep(0.1)
    else:
        raise AssertionError("the child survived")


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows job objects")
def test_a_worker_tree_is_killed_by_its_job_never_by_parent_ids(tmp_path, monkeypatch):
    # taskkill /T follows parent ids, which Windows reuses: an unrelated process could die
    import time

    def no_taskkill(*args, **kwargs):
        raise AssertionError("taskkill must not be used")

    monkeypatch.setattr(container.subprocess, "run", no_taskkill)
    began = time.monotonic()
    test_killing_a_worker_kills_its_children_too(tmp_path)
    assert time.monotonic() - began < 15


def _child_dies(pid: int, seconds: float = 10) -> bool:
    import ctypes
    import time

    kernel = ctypes.windll.kernel32
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        handle = kernel.OpenProcess(0x1000, False, pid)
        code = ctypes.c_ulong()
        if not handle or (
            kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259
        ):
            return True
        kernel.CloseHandle(handle)
        time.sleep(0.1)
    return False


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows job objects")
def test_a_child_left_by_a_launcher_that_already_exited_is_killed(tmp_path):
    # kill() only reached the job while the launcher itself was alive: a venv launcher that
    # exited first left its interpreter running
    import sys
    import time

    pid_file = tmp_path / "pid.txt"
    code = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
    )
    proc = container.WorkerProcess([sys.executable, "-c", code], tmp_path / "log.txt", 30.0)
    proc.start()
    deadline = time.monotonic() + 15
    while proc.returncode is None or not pid_file.exists() or not pid_file.read_text():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    proc.kill()
    assert _child_dies(int(pid_file.read_text()))


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows job objects")
def test_a_clean_stop_closes_the_job_handle(tmp_path):
    import sys

    proc = container.WorkerProcess([sys.executable, "-c", "pass"], tmp_path / "log.txt", 30.0)
    proc.start()
    assert proc._job is not None
    proc.close(grace=10)
    assert proc.returncode == 0
    assert proc._job is None


def test_a_job_that_cannot_be_made_never_loses_the_worker(tmp_path, monkeypatch):
    # holding() let ctypes errors escape from start(): the worker was started but unknown
    import ctypes
    import sys

    def broken(*args, **kwargs):
        raise OSError("no kernel32 here")

    monkeypatch.setattr(ctypes, "WinDLL", broken, raising=False)
    proc = container.WorkerProcess(
        [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path / "log.txt", 30.0
    )
    assert container._WindowsJob.holding(subprocess.Popen([sys.executable, "-c", "pass"])) is None
    proc.start()
    proc.kill()
    assert proc.returncode is not None
