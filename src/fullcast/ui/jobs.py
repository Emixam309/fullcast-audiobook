"""Commands the page starts: ``fullcast <command> ...``, detached from the server.

**A closed list.** Only a command registered with ``allow(name, check)`` may start, and its
``check(project, args)`` refuses (``ValueError``) any argument it does not expect: no value
sent by the page reaches a command line unchecked. The arguments are a list, never a shell
string, and ``--project <the work's folder>`` is always added (every command takes it).

**The same command the owner would type.** ``launcher()`` is this interpreter running the
package (``python -m fullcast``): it works the same from an installed wheel and from
``uv run``, and needs no ``fullcast`` script on the ``PATH``. It runs unbuffered (``-u``):
what it prints and its errors reach the log in the order they were said.

**Detached.** The command must survive the server's end (Ctrl+C, the console closed, a
crash): on Windows it gets a console of its own that has no window
(``CREATE_NO_WINDOW``) in a new process group (``CREATE_NEW_PROCESS_GROUP``), so the
server's Ctrl+C and console never reach it, and the programs it starts in turn (Docker,
ffmpeg) inherit that hidden console instead of each opening a window, which they would
under ``DETACHED_PROCESS``. On POSIX it gets a session of its own
(``start_new_session``). Its input is empty, its output and errors go to
``build/jobs/<job id>.log``, whose first line is the command.

**Its state.** ``job(id)`` gives the command, its pid, whether it still runs and its exit
code, and its log, for as long as this server runs (a job started by an earlier server is
not known; its log stays).
"""

from __future__ import annotations

import re
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullcast.project import Project

JOBS_DIR = Path("build") / "jobs"
JOB_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")
_COMMAND = re.compile(r"[a-z][a-z0-9-]{0,31}")

Check = Callable[[Project, list[str]], None]


class JobRefused(ValueError):
    """A command that is not on the list, or an argument its check refused."""


_allowed: dict[str, Check] = {}
_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def allow(name: str, check: Check) -> None:
    """Let the page start ``fullcast <name> ...``; ``check(project, args)`` raises
    ``ValueError`` for any argument it does not expect (``args``: those after the name)."""
    if not _COMMAND.fullmatch(name):
        raise ValueError("a command name is a lowercase word")
    _allowed[name] = check


def forget(name: str) -> None:
    _allowed.pop(name, None)


def launcher() -> list[str]:
    """The program and arguments that run ``fullcast``: this interpreter, the package, its
    output unbuffered (``-u``) so that the log keeps the order things were said in, and
    without the work folder (its current folder) on ``sys.path`` (``-P``), so that a ``json.py``
    or a ``fullcast`` folder left in the work is never imported in place of the real one."""
    return [sys.executable, "-u", "-P", "-m", "fullcast"]


@dataclass
class Job:
    id: str
    root: Path
    args: tuple[str, ...]
    key: str | None
    log: Path
    pid: int
    started: str
    _process: subprocess.Popen[bytes] = field(repr=False)

    @property
    def command(self) -> str:
        return self.args[0]

    def running(self) -> bool:
        return self._process.poll() is None

    def code(self) -> int | None:
        """The exit code; None while it runs."""
        return self._process.poll()

    def view(self) -> dict[str, Any]:
        """Its state, in words and numbers only (the log's path is not in it)."""
        return {"id": self.id, "command": self.command, "running": self.running(),
                "code": self.code()}  # fmt: skip


def _new_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def _options() -> dict[str, Any]:
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        return {"creationflags": flags}
    return {"start_new_session": True}


def start(project: Project, args: Sequence[str], *, key: str | None = None) -> str:
    """Start ``fullcast <args> --project <root>`` detached; returns the job's id.

    ``key`` names what the job works on (``produce:vol03``): ``running(project, key)`` then
    finds it while it runs. Raises ``JobRefused`` for a command not allowed or an argument
    its check refuses, ``TypeError`` when ``args`` is not a list of strings."""
    if isinstance(args, str | bytes) or not all(isinstance(a, str) for a in args):
        raise TypeError("the arguments are a list of strings, never a shell string")
    args = list(args)
    if not args or args[0] not in _allowed:
        raise JobRefused("this command cannot be started from the page")
    try:
        _allowed[args[0]](project, args[1:])
    except ValueError as error:
        raise JobRefused(str(error)) from None
    root = Path(project.root)
    argv = [*args, "--project", str(root)]
    job_id = _new_id()
    log = root / JOBS_DIR / f"{job_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as handle:
        handle.write(("$ fullcast " + subprocess.list2cmdline(argv) + "\n").encode("utf-8"))
        handle.flush()
        try:
            process = subprocess.Popen(  # noqa: S603 - a list, from a closed set of commands
                [*launcher(), *argv],
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                close_fds=True,
                cwd=str(root),
                **_options(),
            )
        except OSError as error:  # said where the page points: the log, then the caller
            handle.write(f"could not be started: {type(error).__name__}: {error}\n".encode())
            raise
    job = Job(job_id, root, tuple(args), key, log, process.pid,
              datetime.now(UTC).isoformat(timespec="seconds"), process)  # fmt: skip
    with _lock:
        _jobs[job_id] = job
    return job_id


def job(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id) if isinstance(job_id, str) else None


def running(project: Project, key: str) -> Job | None:
    """The job of this work started under ``key`` that still runs, if any."""
    root = Path(project.root)
    with _lock:
        found = [j for j in _jobs.values() if j.root == root and j.key == key]
    return next((j for j in reversed(found) if j.running()), None)


def latest(project: Project, key: str) -> Job | None:
    """The last job of this work started under ``key``, running or ended."""
    root = Path(project.root)
    with _lock:
        found = [j for j in _jobs.values() if j.root == root and j.key == key]
    return found[-1] if found else None


def running_jobs(project: Project) -> list[Job]:
    """The jobs of this work that still run, oldest first."""
    root = Path(project.root)
    with _lock:
        found = [j for j in _jobs.values() if j.root == root]
    return [j for j in found if j.running()]
