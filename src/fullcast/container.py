"""Starting the GPU worker, in the engine container or as a plain process, and talking to it.

The container
-------------
``docker run --rm -i --init`` with a name unique to this process, so that the host can
always remove exactly the container it started (``docker rm -f <name>``) and never another
one. Mounted:

- the project folder at ``/work`` (read-write: takes and caches are written there);
- the model cache at ``/models``: the Docker volume ``fullcast-models`` by default, or the
  host folder ``[gpu] model_cache``. The Triton kernel cache lives there too;
- the installed ``fullcast`` package, read-only, at ``/opt/fullcast-host/fullcast``, so the
  worker code always matches the host version without rebuilding the image (the image's
  own ``/opt/fullcast`` is left alone);
- files or folders outside the project that a request needs (a voice, a LoRA folder),
  each bind-mounted itself (never its parent), read-only, at ``/mnt/external/<n>/<name>``.
  The session refuses a missing path first: Docker Desktop creates a missing source.

On Linux the worker runs as the calling user (``--user``) with ``HOME=/tmp``, so the files it
writes in the project are not owned by root. A new ``fullcast-models`` volume is owned by
root, so there a ``model_cache`` folder is needed (not tested on real hardware).

Without Docker
--------------
On Windows the worker can also run as a plain process, with an engine installed on the machine:
``fullcast.native``, which also chooses between the two (``default_launcher``).

The process
-----------
``WorkerProcess`` starts the command in its own process group (Ctrl+C reaches the host
only; the host decides how the worker stops), reads one message per line from its stdout on
a thread, copies its stderr to a log file on another (the only writer of that file, so host
notes and worker output never overwrite each other), and sends a heartbeat every few
seconds from a third. When the host process dies, the worker's stdin closes and the
heartbeat stops: the worker exits on its own, and ``--rm`` removes the container.
"""

from __future__ import annotations

import json
import os
import queue
import secrets
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import fullcast
from fullcast.project import DEFAULT_MODEL_VOLUME, Project
from fullcast.worker.protocol import (
    PROTOCOL_VERSION,
    WORKER_TYPES,
    ProtocolError,
    decode,
    encode,
)

WORK_DIR = "/work"
MODELS_DIR = "/models"
PACKAGE_PARENT = "/opt/fullcast-host"
EXTERNAL_DIR = "/mnt/external"
CONTAINER_PREFIX = "fullcast-worker-"

EXITED = object()  # returned by WorkerProcess.get once the worker's stdout has closed


def _other_version_ready(line: bytes) -> dict | None:
    """A ``ready`` from a worker speaking another protocol version, so it is reported at once.

    The version on the wire decides: a worker that writes another ``v`` cannot be talked to,
    whatever its ``protocol`` field claims.
    """
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("type") != "ready":
        return None
    version = record.get("v")
    if version == PROTOCOL_VERSION:
        return None  # a readable version: decode() said why the line is wrong
    shown = version if isinstance(version, int) and not isinstance(version, bool) else -1
    return {"v": PROTOCOL_VERSION, "type": "ready", "protocol": shown}


class Launcher(Protocol):
    """How to start one worker. It may also carry ``start_failure``, what the session says when
    the command itself cannot be started, and ``note``, a line said once by each session."""

    def argv(self, *, external: Sequence[Path], heartbeat_timeout: float) -> list[str]:
        """The command for a new worker; ``external`` lists outside paths to make visible."""
        ...

    def external_path(self, index: int, folder: Path) -> str:
        """Where outside path number ``index`` appears to the worker."""
        ...

    def cleanup(self) -> None:
        """Remove what the last ``argv`` started, if it still exists. Never anything else."""
        ...


def _csv_field(field: str) -> str:
    """One field of a ``--mount`` value, which Docker reads as a CSV record: a field holding a
    comma or a quote is quoted, its quotes doubled."""
    if any(char in field for char in ',"\r\n'):
        return '"' + field.replace('"', '""') + '"'
    return field


def worker_args(root: str, heartbeat_timeout: float) -> list[str]:
    return ["--root", root, "--heartbeat-timeout", f"{heartbeat_timeout:g}"]


class ContainerLauncher:
    """Runs the worker in the engine image with Docker."""

    start_failure = "could not start the worker; is Docker installed and running?"

    def __init__(
        self,
        project: Project,
        *,
        docker: str = "docker",
        package_dir: Path | None = None,
        platform: str = sys.platform,
        user: tuple[int, int] | None = None,
    ) -> None:
        self.project = project
        self.docker = docker
        self.package_dir = package_dir or Path(fullcast.__file__).resolve().parent
        self.platform = platform
        if user is None and platform != "win32" and hasattr(os, "getuid"):
            user = (os.getuid(), os.getgid())
        self.user = user
        self.name: str | None = None
        self.note: str | None = None

    def argv(self, *, external: Sequence[Path], heartbeat_timeout: float) -> list[str]:
        self.name = f"{CONTAINER_PREFIX}{os.getpid()}-{secrets.token_hex(4)}"
        gpu = self.project.gpu
        cache = str(gpu.model_cache) if gpu.model_cache else DEFAULT_MODEL_VOLUME
        args = [
            self.docker, "run", "--rm", "-i", "--init",
            "--name", self.name,
            "--label", "fullcast.worker=1",
            "--gpus", "all",
            "-v", f"{self.project.root}:{WORK_DIR}",
            "-v", f"{cache}:{MODELS_DIR}",
            "-v", f"{self.package_dir}:{PACKAGE_PARENT}/fullcast:ro",
        ]  # fmt: skip
        for index, path in enumerate(external):
            target = self.external_path(index, path)
            fields = ("type=bind", f"source={path}", f"target={target}", "readonly")
            args += ["--mount", ",".join(_csv_field(field) for field in fields)]
        args += [
            "-e", f"PYTHONPATH={PACKAGE_PARENT}",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONUNBUFFERED=1",
            "-e", f"TRITON_CACHE_DIR={MODELS_DIR}/triton",
            "-w", WORK_DIR,
        ]  # fmt: skip
        if self.user is not None:
            args += ["--user", f"{self.user[0]}:{self.user[1]}", "-e", "HOME=/tmp"]
        args += [gpu.image, "python", "-m", "fullcast.worker.main"]
        return args + worker_args(WORK_DIR, heartbeat_timeout)

    def external_path(self, index: int, path: Path) -> str:
        return f"{EXTERNAL_DIR}/{index}/{path.name}"

    def cleanup(self) -> None:
        if not self.name:
            return
        try:
            subprocess.run(
                [self.docker, "rm", "-f", self.name], capture_output=True, timeout=60, check=False
            )
        except (OSError, subprocess.SubprocessError):
            pass


class ProcessLauncher:
    """Runs a worker loop as a plain process on this machine (tests; ``fullcast.native`` starts
    the Windows engine).

    ``command`` starts a program that speaks the protocol, such as
    ``[sys.executable, "-m", "fullcast.worker.main"]``; ``--root`` and the heartbeat timeout
    are appended.
    """

    def __init__(self, command: Sequence[str], root: Path) -> None:
        self.command = list(command)
        self.root = root

    def argv(self, *, external: Sequence[Path], heartbeat_timeout: float) -> list[str]:
        return self.command + worker_args(str(self.root), heartbeat_timeout)

    def external_path(self, index: int, path: Path) -> str:
        return path.as_posix()

    def cleanup(self) -> None:
        pass


KILL_WAIT = 5.0  # seconds kill() waits for the process to be gone


class _WindowsJob:
    """A Windows job object holding a started process and every process it starts.

    The process is assigned right after it is created, before its own runtime is loaded,
    so its children (started later) are in the job too.
    """

    def __init__(self, handle: int) -> None:
        self._handle = handle

    @classmethod
    def holding(cls, proc: subprocess.Popen[bytes]) -> _WindowsJob | None:
        """The job now holding ``proc``; None when it cannot be made (the process is then
        killed alone, as before jobs): a failure here must never lose the started worker."""
        try:
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.restype = wintypes.HANDLE
            kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
            kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            handle = kernel.CreateJobObjectW(None, None)
        except Exception:  # noqa: BLE001 - ctypes raises many kinds
            return None
        if not handle:
            return None
        job = cls(handle)
        try:
            assigned = kernel.AssignProcessToJobObject(handle, int(proc._handle))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            assigned = False
        if not assigned:
            job.close()
            return None
        return job

    def terminate(self) -> None:
        if not self._handle:
            return
        try:
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
            kernel.TerminateJobObject(self._handle, 1)
        except Exception:  # noqa: BLE001 - the process itself is still killed
            pass

    def close(self) -> None:
        handle, self._handle = self._handle, 0
        if not handle:
            return
        try:
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass


class WorkerProcess:
    """One running worker: messages in and out, stderr to ``log_path``."""

    def __init__(self, argv: Sequence[str], log_path: Path, heartbeat_interval: float) -> None:
        self.argv = list(argv)
        self.log_path = log_path
        self.heartbeat_interval = heartbeat_interval
        self.ignored_lines = 0
        self._messages: queue.Queue[Any] = queue.Queue()
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None
        self._job: _WindowsJob | None = None
        self._threads: list[threading.Thread] = []
        self._log_lock = threading.Lock()

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        self._proc = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **options,
        )
        if sys.platform == "win32":
            self._job = _WindowsJob.holding(self._proc)
        for target, name in (
            (self._read, "worker-stdout"),
            (self._copy_stderr, "worker-stderr"),
            (self._beat, "worker-heartbeat"),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    @property
    def returncode(self) -> int | None:
        return None if self._proc is None else self._proc.poll()

    def note(self, text: str) -> None:
        """Add a line from the host to the worker log."""
        self._log_write(f"[host] {text}\n".encode())

    def _log_write(self, data: bytes) -> None:
        with self._log_lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "ab") as log:
                    log.write(data)
            except OSError:
                pass

    def send(self, kind: str, **fields: Any) -> bool:
        """Send one message. False if the worker no longer reads its input."""
        proc = self._proc
        if proc is None or proc.stdin is None:
            return False
        data = encode(kind, **fields)
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (OSError, ValueError):
                return False
        return True

    def get(self, timeout: float) -> Any:
        """The next message, ``None`` after ``timeout`` seconds, or ``EXITED``."""
        try:
            message = self._messages.get(timeout=timeout)
        except queue.Empty:
            return None
        if message is EXITED:
            self._messages.put(EXITED)  # stays visible to later calls
        return message

    def wait(self, timeout: float) -> int | None:
        if self._proc is None:
            return None
        try:
            return self._proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    def close(self, grace: float) -> None:
        """Close the worker's input, give it ``grace`` seconds to exit, then kill it."""
        self._stop.set()
        proc = self._proc
        if proc is None:
            return
        with self._write_lock:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
        if self.wait(grace) is None:
            self.kill()
        elif self._job is not None:
            # exited cleanly: its children go with the job, and the handle is not leaked
            self._job.terminate()
            self._job.close()
            self._job = None

    def kill(self) -> None:
        self._stop.set()
        proc = self._proc
        # the whole tree: a venv launcher's child interpreter outlives its parent, even once
        # the launcher itself has exited. On Windows through the job the process was put in
        # when started, never by parent ids, which Windows reuses (taskkill /T could kill an
        # unrelated process)
        if self._job is not None:
            self._job.terminate()
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(KILL_WAIT)
            except subprocess.TimeoutExpired:
                pass
        if self._job is not None:
            self._job.close()
            self._job = None

    # -- threads ---------------------------------------------------------------------------

    def _read(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            for line in self._proc.stdout:
                if not line.strip():
                    continue
                try:
                    message = decode(line, allowed=WORKER_TYPES)
                except ProtocolError as exc:
                    message = _other_version_ready(line)
                    if message is None:
                        self.ignored_lines += 1
                        self.note(f"ignored a line of worker output ({exc}, {len(line)} bytes)")
                        continue
                self._messages.put(message)
        except Exception as exc:  # noqa: BLE001 - the session must still see the end
            self.note(f"stopped reading the worker output ({type(exc).__name__})")
        finally:
            self._messages.put(EXITED)

    def _copy_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while chunk := self._proc.stderr.read1(65536):
            self._log_write(chunk)

    def _beat(self) -> None:
        while not self._stop.wait(self.heartbeat_interval):
            if not self.send("heartbeat"):
                return
