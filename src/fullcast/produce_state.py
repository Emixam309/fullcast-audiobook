"""What ``fullcast produce`` keeps between runs, and how it fingerprints files.

``build/produce/<vol>.json`` (``State``): each step's fingerprint and time, each chapter's
own fingerprints (assembled, extracts written) and the segment ids of its takes kept below
the threshold, the lines the retake pass asked, the audit file. Hashes, numbers, step names,
paths and segment ids only: nothing of the book.

``build/produce/<vol>.lock`` (``VolumeLock``): one ``produce`` of a volume at a time; a
lock left by a run that was killed is recognised and cleared.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.spoilers import FullcastError, atomic_write_text

STATE_DIR = Path("build") / "produce"
STATE_FORMAT = 2


class ProduceError(FullcastError):
    """A step that cannot go on (numbers and paths only; details hidden past the boundary)."""


class State:
    """``build/produce/<vol>.json`` (module docstring)."""

    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.steps: dict[str, dict[str, Any]] = data.get("steps", {})
        self.chapters: dict[str, dict[str, Any]] = data.get("chapters", {})
        self.auto_retaken: list[str] = list(data.get("auto_retaken", []))
        # the lines whose take the owner asked for (--retake), with the retake number asked:
        # never retaken automatically while that number is the line's (a new field)
        owner = data.get("owner_retaken", {})
        self.owner_retaken: dict[str, int] = {
            k: v for k, v in (owner.items() if isinstance(owner, dict) else ())
            if isinstance(k, str) and type(v) is int
        }  # fmt: skip
        self.audit_file: str | None = data.get("audit_file")
        # the counts of the audit file as the last whole-volume audit left it (warnings,
        # lines still to retake, speech tags spoken alone), for the report of a later run
        self.audit_counts: dict[str, int] | None = data.get("audit_counts")

    @classmethod
    def load(cls, root: Path, volume: str) -> State:
        path = Path(root) / STATE_DIR / f"{volume}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(data, dict)
                or data.get("format") != STATE_FORMAT
                or any(
                    not isinstance(data.get(k, {}), dict)
                    or not all(isinstance(v, dict) for v in data[k].values())
                    for k in ("steps", "chapters")
                    if k in data
                )
                or not isinstance(data.get("auto_retaken", []), list)
                or not all(isinstance(x, str) for x in data.get("auto_retaken", []))
            ):
                data = {}
        except (OSError, ValueError):
            data = {}
        return cls(path, data)

    def save(self) -> None:
        body = {
            "format": STATE_FORMAT,
            "steps": self.steps,
            "chapters": self.chapters,
            "auto_retaken": self.auto_retaken,
            "owner_retaken": self.owner_retaken,
            "audit_file": self.audit_file,
            "audit_counts": self.audit_counts,
        }
        atomic_write_text(self.path, json.dumps(body, indent=1, sort_keys=True) + "\n")

    def fingerprint(self, step: str) -> str | None:
        return self.steps.get(step, {}).get("fingerprint")

    def forget(self, step: str) -> None:
        self.steps.pop(step, None)

    def record(
        self, step: str, fingerprint: str | None, seconds: float | None, waited: float = 0.0
    ) -> None:
        """``seconds``: the step's working time; ``waited``: its wait for the GPU lock, a
        pause or a game, kept apart. None keeps the times recorded before."""
        if fingerprint is None:
            self.steps.pop(step, None)
            return
        entry: dict[str, Any] = {"fingerprint": fingerprint}
        if seconds is not None:
            entry["seconds"] = round(seconds, 1)
            entry["waited_seconds"] = round(waited, 1)
        else:
            for name in ("seconds", "waited_seconds"):
                if name in self.steps.get(step, {}):
                    entry[name] = self.steps[step][name]
        self.steps[step] = entry

    def chapter(self, chapter: str) -> dict[str, Any]:
        return self.chapters.setdefault(chapter, {})


class Print:
    """A digest of values, of files by content, and of files by size and modification time."""

    def __init__(self, root: Path, *values: Any) -> None:
        self.root = root
        self._hash = hashlib.sha256()
        self.add(*values)

    def add(self, *values: Any) -> None:
        for value in values:
            self._hash.update(json.dumps(value, sort_keys=True, default=str).encode("utf-8"))
            self._hash.update(b"\0")

    def _name(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def content(self, path: Path) -> None:
        try:
            self.add(self._name(path), hashlib.sha256(path.read_bytes()).hexdigest())
        except OSError:
            self.add(self._name(path), None)

    def stat(self, path: Path) -> None:
        try:
            found = path.stat()
            self.add(self._name(path), found.st_size, found.st_mtime_ns)
        except OSError:
            self.add(self._name(path), None)

    def tree(self, folder: Path, each: Callable[[Path], None]) -> None:
        files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        self.add(self._name(folder), len(files))
        for path in files:
            each(path)

    def digest(self) -> str:
        return self._hash.hexdigest()[:32]


LOCK_TRIES = 10  # a status probe holds the lock for an instant: try again before refusing
LOCK_WAIT = 0.1
LOCK_COMMAND = "fullcast produce"
# the byte locked on Windows, far past the record, so that the record stays readable while
# a run holds the lock (a locked byte cannot be read by another process there); ``flock``
# locks the whole file and reads stay free
LOCK_BYTE = 1 << 20


def _host() -> str:
    return socket.gethostname()


def _owner(text: str) -> dict[str, Any] | None:
    """The record of a lock file; None for an older bare pid or anything unreadable."""
    try:
        record = json.loads(text)
    except ValueError:
        return None
    if not isinstance(record, dict) or not isinstance(record.get("host"), str):
        return None
    return record


class VolumeLock:
    """``build/produce/<vol>.lock``: one ``produce`` of a volume at a time.

    Whether a run holds it is known from an operating-system lock on the file (one byte past
    the record, ``LOCK_BYTE``), taken as the GPU lock takes its own (``msvcrt.locking`` on
    Windows, ``flock`` elsewhere) and dropped by the system when the process ends, however it
    ends. A pid reused by
    another program therefore keeps nothing locked. The file also holds a record of its run
    (pid, machine, start time, command) for the messages, and to recognise a lock written on
    another machine, whose own lock may not reach this one through a shared folder.

    A lock whose system lock is free and whose record names this machine was left by a run
    that was killed: it is cleared and said. A lock held by a live run, one written on
    another machine, and one in the older format (a bare pid, no machine) are refused.
    """

    def __init__(self, root: Path, volume: str) -> None:
        self.path = Path(root) / STATE_DIR / f"{volume}.lock"

    def _refused(self, project: Any) -> ProduceError:
        return ProduceError(
            "{path}: another fullcast produce of this volume is running; if none is (a "
            "run killed outright), remove this file",
            project=project, path=self.path,
        )  # fmt: skip

    def _open(self, create: bool) -> Any:
        flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | (os.O_CREAT if create else 0)
        return os.fdopen(os.open(self.path, flags), "r+b", buffering=0)

    def _same_file(self, handle: Any) -> bool:
        """Whether ``self.path`` still names the open file (a run ending removes it)."""
        try:
            found, opened = self.path.stat(), os.fstat(handle.fileno())
        except OSError:
            return False
        return (found.st_dev, found.st_ino) == (opened.st_dev, opened.st_ino)

    def _take(self, project: Any, sleep: Callable[[float], None]) -> Any:
        for attempt in range(LOCK_TRIES):
            handle = self._open(create=True)
            if _lock(handle):
                if self._same_file(handle):
                    return handle
                _unlock(handle)
            handle.close()
            if attempt + 1 < LOCK_TRIES:
                sleep(LOCK_WAIT)
        raise self._refused(project)

    @contextlib.contextmanager
    def held(
        self, project: Any = None, out: Callable[[str], None] | None = None,
        *, sleep: Callable[[float], None] = time.sleep,
    ) -> Iterator[None]:  # fmt: skip
        """Hold the lock (class docstring); ``out`` gets the line saying a dead one was
        cleared."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self._take(project, sleep)
        try:
            handle.seek(0)
            left = handle.read().decode("utf-8", errors="replace").strip()
            if left:
                owner = _owner(left)
                if owner is None or owner["host"] != _host():
                    raise self._refused(project)
                if out is not None:
                    shown = spoilers.public_path(project, self.path) if project else self.path
                    pid, started = owner.get("pid"), owner.get("started")
                    out(f"note: {shown} was left by a run that was killed (pid {pid}, "
                        f"started {started}); cleared")  # fmt: skip
            record = {"pid": os.getpid(), "host": _host(), "command": LOCK_COMMAND,
                      "started": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
            handle.seek(0)
            handle.truncate(0)
            handle.write(json.dumps(record).encode("utf-8"))
        except BaseException:
            _unlock(handle)
            handle.close()
            raise
        try:
            yield
        finally:
            self._release(handle)

    def _release(self, handle: Any) -> None:
        removed = False
        try:
            handle.seek(0)
            handle.truncate(0)
            # removed while still held where the system allows it (not on Windows, where an
            # open file cannot be removed): a run waiting on this file then sees it is gone
            self.path.unlink()
            removed = True
        except OSError:
            pass
        finally:
            _unlock(handle)
            handle.close()
        if not removed:
            with contextlib.suppress(OSError):  # a run that opened it meanwhile keeps it
                self.path.unlink()

    def holder_alive(self) -> bool | None:
        """True: a run holds the lock; False: none does (no file, or one left by a killed
        run of this machine); None: cannot tell (another machine's, or the older format)."""
        try:
            handle = self._open(create=False)
        except FileNotFoundError:
            return False
        except OSError:
            return None
        with handle:
            if not _lock(handle):
                return True
            try:
                handle.seek(0)
                left = handle.read().decode("utf-8", errors="replace").strip()
            finally:
                _unlock(handle)
        if not left:
            return False
        owner = _owner(left)
        return False if owner is not None and owner["host"] == _host() else None


def _lock(handle: Any) -> bool:
    """The system lock (``gpu`` takes the GPU lock the same way)."""
    from fullcast.gpu import _try_lock

    handle.seek(LOCK_BYTE)  # msvcrt locks from the current position: always this byte
    return _try_lock(handle)


def _unlock(handle: Any) -> None:
    from fullcast.gpu import _unlock as unlock

    with contextlib.suppress(OSError, ValueError):
        handle.seek(LOCK_BYTE)
        unlock(handle)
