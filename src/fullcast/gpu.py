"""One GPU job at a time on the machine, and an optional pause while a game runs.

The lock
--------
Two parts, kept compatible with an older tool that may share the same files:

- **A byte lock.** One byte of ``lock_file`` is locked exclusively, at the position the file
  has when it is opened in ``"a+"`` mode (the file is never written, so that is byte 0). On
  Windows this is ``msvcrt.locking`` and conflicts with any other process locking that byte;
  on Linux it is ``fcntl.flock`` on the whole file (not tested on real hardware). The
  operating system drops the lock when the process ends, however it ends.
- **A queue of tickets.** Without a queue, a tool that chains its jobs takes the lock again
  before the jobs already waiting. Each waiting process puts a ticket named
  ``<time_ns>_<pid>`` in ``queue_dir`` and refreshes its modification time while it waits.
  A ticket is alive if it was refreshed less than 60 s ago; dead tickets are removed. Only
  the process with the oldest live ticket may take the byte lock; it removes its ticket
  once it holds the lock. The ticket is refreshed by a thread, so a slow caller never loses
  its turn. Only ticket files are ever created in ``queue_dir``: other tools parse every
  name in it.

Without settings, the lock and queue are per user (one GPU per machine), shared by every
project. ``[gpu] lock_file`` and ``queue_dir`` in ``project.toml`` point elsewhere, for
example at the files of another tool that must not run at the same time.

Games
-----
``find_games`` reports programs that look like games using the GPU: ``nvidia-smi`` compute
applications whose path is in a known game folder (minus known launchers and wallpaper
tools), plus running processes named in ``[gpu] games`` (some games hide from
``nvidia-smi``). Used only with ``[gpu] pause_for_games = true``.
"""

from __future__ import annotations

import locale
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Any

from fullcast.project import GpuSettings

_TICKET_RE = re.compile(r"(\d+)_(\d+)")

# Folders that hold games (lowercase substrings of the program path, "/" as separator).
GAME_FOLDERS = (
    "/steamapps/common/",
    "/epic games/",
    "/gog galaxy/games/",
    "/gog games/",
    "/riot games/",
    "/ubisoft game launcher/games/",
    "/ea games/",
    "/xboxgames/",
    "/battle.net/",
    "/games/",
)
# Programs inside those folders that use the GPU without being games (launchers, wallpapers).
NOT_GAMES = (
    "wallpaper_engine",
    "wallpaper64",
    "wallpaper32",
    "steamwebhelper",
    "battle.net.exe",
    "riotclientservices",
    "epicgameslauncher",
    "galaxyclient",
)


def default_lock_paths() -> tuple[Path, Path]:
    """Per-user lock file and queue folder, shared by every project of this user."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    folder = base / "fullcast"
    return folder / "gpu.lock", folder / "gpu-queue"


def lock_paths(settings: GpuSettings) -> tuple[Path, Path]:
    """The lock file and queue folder for these settings."""
    if settings.lock_file is None and settings.queue_dir is None:
        return default_lock_paths()
    lock = settings.lock_file or default_lock_paths()[0]
    queue = settings.queue_dir or lock.with_name(lock.name + ".queue")
    return lock, queue


def _try_lock(handle: IO[Any]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: IO[Any]) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # same byte: never moved
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class GpuLock:
    """Exclusive use of the GPU, in queue order. See the module docstring.

    ``acquire`` waits its turn; ``release`` (or the end of the process) lets the next one in.
    Not re-entrant across threads: one owner at a time.
    """

    def __init__(
        self,
        lock_file: Path,
        queue_dir: Path,
        *,
        poll: float = 10.0,
        ticket_ttl: float = 60.0,
        touch_interval: float = 10.0,
    ) -> None:
        self.lock_file = Path(lock_file)
        self.queue_dir = Path(queue_dir)
        self.poll = poll
        self.ticket_ttl = ticket_ttl
        self.touch_interval = touch_interval
        self._handle: IO[Any] | None = None

    @classmethod
    def for_settings(cls, settings: GpuSettings, **options: float) -> GpuLock:
        lock, queue = lock_paths(settings)
        return cls(lock, queue, **options)

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(
        self,
        should_abort: Callable[[], bool] | None = None,
        on_wait: Callable[[], None] | None = None,
    ) -> bool:
        """Wait for the turn and take the lock. Returns False if ``should_abort`` said so.

        ``on_wait`` is called once, the first time the lock is not free.
        """
        if self._handle is not None:
            return True
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle: IO[Any] | None = open(self.lock_file, "a+")  # noqa: SIM115 - held until release
        ticket = self.queue_dir / f"{time.time_ns()}_{os.getpid()}"
        stop = threading.Event()
        toucher: threading.Thread | None = None
        announced = False
        try:
            ticket.touch()
            toucher = threading.Thread(
                target=self._touch_loop, args=(ticket, stop), name="gpu-ticket", daemon=True
            )
            toucher.start()
            while True:
                ticket.touch()  # recreated if it was removed while this process was frozen
                if self._is_first(ticket) and _try_lock(handle):
                    self._handle, handle = handle, None
                    return True
                if not announced:
                    announced = True
                    if on_wait is not None:
                        on_wait()
                if self._wait(should_abort):
                    return False
        finally:
            stop.set()
            if toucher is not None:
                toucher.join()
            ticket.unlink(missing_ok=True)
            if handle is not None:
                handle.close()

    def release(self) -> None:
        """Let the next job in. Harmless when not held."""
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                _unlock(handle)  # explicit; closing would drop it too
            finally:
                handle.close()

    def __enter__(self) -> GpuLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

    # -- internals -------------------------------------------------------------------------

    def _wait(self, should_abort: Callable[[], bool] | None) -> bool:
        """Sleep one poll, in short slices so that an abort is seen quickly."""
        deadline = time.monotonic() + self.poll
        while True:
            if should_abort is not None and should_abort():
                return True
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(left, 0.25))

    def _touch_loop(self, ticket: Path, stop: threading.Event) -> None:
        while not stop.wait(self.touch_interval):
            try:
                os.utime(ticket)  # never recreates a ticket removed on acquisition
            except OSError:
                pass

    def _is_first(self, ticket: Path) -> bool:
        alive: list[tuple[int, str]] = []
        now = time.time()
        try:
            entries = list(os.scandir(self.queue_dir))
        except OSError:
            return False
        for entry in entries:
            match = _TICKET_RE.fullmatch(entry.name)
            if not match:
                continue  # not a ticket: never ours to judge or remove
            try:
                if now - entry.stat().st_mtime < self.ticket_ttl:
                    alive.append((int(match.group(1)), entry.name))
                else:
                    os.unlink(entry.path)
            except OSError:
                pass
        return not alive or min(alive)[1] == ticket.name


# -- games ---------------------------------------------------------------------------------

Runner = Callable[..., Any]


def _output(run: Runner, argv: list[str]) -> str:
    """A tool's output as text; never raises (names may be in any code page)."""
    try:
        result = run(argv, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    data = result.stdout or b""
    if isinstance(data, str):
        return data
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def _process_names(run: Runner) -> list[str]:
    if sys.platform == "win32":
        lines = _output(run, ["tasklist", "/fo", "csv", "/nh"]).splitlines()
        return [line.split('","')[0].strip('"') for line in lines if line.strip()]
    lines = _output(run, ["ps", "-eo", "comm="]).splitlines()
    return [line.strip() for line in lines if line.strip()]


def find_games(programs: Sequence[str] = (), *, run: Runner = subprocess.run) -> list[str]:
    """Programs that look like running games (paths from nvidia-smi, or names from ``programs``)."""
    found: set[str] = set()
    query = ["nvidia-smi", "--query-compute-apps=pid,process_name", "--format=csv,noheader"]
    for line in _output(run, query).splitlines():
        _, _, path = line.partition(",")
        path = path.strip()
        normal = path.lower().replace("\\", "/")
        if any(f in normal for f in GAME_FOLDERS) and not any(n in normal for n in NOT_GAMES):
            found.add(path)
    wanted = {name.lower() for name in programs}
    if wanted:
        found.update(name for name in _process_names(run) if name.lower() in wanted)
    return sorted(found)
