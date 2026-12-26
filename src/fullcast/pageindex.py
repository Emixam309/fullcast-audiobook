"""What the page's server knew when it stopped, found again at the next launch.

``build/cache/page_index.sqlite`` holds two tables:

- ``kept``: what the page made of the files of the work (``filememo.recall`` and
  ``remember``), one value per kind and name, given back only for the stamp it was kept under;
- ``takes``: one row per take record: its size and time, what the page shows of it and its
  voice's distances. Compared with one listing of the folder, it says which records are new.

**The files stay the only source.** The index is a cache: deleted, broken, or made by another
version of the tool, it is dropped and filled again without a word, and on any error of SQLite
the page computes as if there were none. Only the page's server opens it, never a command nor
the worker. Two servers on one work may share it: each writes whole rows that say what they
are valid for.

What is written waits in memory for a thread of the index, which writes it in batches while no
request is being answered.

Nothing here knows the reading boundary: the index holds what the files hold, volumes not read
included. What may be shown is judged at each answer; nothing of it is printed nor logged.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import importlib
import io
import pathlib
import pickle
import sqlite3
import sys
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.filememo import MISSING
from fullcast.spoilers import Label

INDEX_FILE = Path("build") / "cache" / "page_index.sqlite"
FORMAT = 1
BATCH_EVERY = 1.0  # seconds a value waits for others before they are written together
GIVE_WAY = 0.01  # seconds between two looks while a request is being answered
LOCKED = 2.0  # seconds a batch waits for another server's

TABLES = (
    "CREATE TABLE kept (kind TEXT, name TEXT, stamp BLOB, value BLOB, PRIMARY KEY (kind, name))",
    "CREATE TABLE takes (key TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, record TEXT, "
    "distance REAL, seconds REAL, centre TEXT) WITHOUT ROWID",
)

# size and time of a take's record; what the page shows of it (JSON; None: unreadable); its
# voice's distance, the seconds measured and the print of the centre (None: not measured)
TakeRow = tuple[int, int, str | None, float | None, float | None, str | None]


def digest(stamp: Any) -> bytes:
    """A stamp as the index keeps it."""
    return hashlib.blake2b(repr(stamp).encode("utf-8", "replace"), digest_size=16).digest()


def version(root: Path) -> int:
    """The format number of the file: another one for another format, another Python, any change
    of the tool's own code (the same files would give something else) or another folder (paths
    are kept whole)."""
    package = Path(__file__).resolve().parent
    found = hashlib.blake2b(repr((FORMAT, sys.version, str(root))).encode("utf-8", "replace"))
    for path in sorted(package.rglob("*")):
        if path.suffix in (".py", ".tsv") and "worker" not in path.relative_to(package).parts:
            found.update(path.name.encode() + path.read_bytes())
    return zlib.crc32(found.digest()) & 0x7FFFFFFF or 1


class _Reader(pickle.Unpickler):
    """Builds plain values, paths and this package's dataclasses: a file put there by someone
    else runs nothing."""

    def find_class(self, module: str, name: str) -> Any:
        if module.split(".")[0] == "pathlib" and name in ("Path", "WindowsPath", "PosixPath"):
            return getattr(pathlib, name)
        if module.split(".")[0] == "fullcast":
            found = getattr(importlib.import_module(module), name, None)
            if found is Label or (isinstance(found, type) and dataclasses.is_dataclass(found)):
                return found
        raise pickle.UnpicklingError(name)


class Index:
    """The index of the work in ``root``, open; every method may be called from any thread and
    none raises for the index's sake. ``busy``: whether a request is being answered."""

    def __init__(self, root: Path, busy: Callable[[], bool] = lambda: False) -> None:
        self.path = Path(root) / INDEX_FILE
        self._version = version(Path(root))
        self._busy = busy
        self._lock = threading.Lock()  # of the reading connection and what waits
        self._read: sqlite3.Connection | None = None
        self._kept: dict[tuple[str, str], tuple[bytes, Any]] = {}  # to write
        self._takes: dict[str, TakeRow | None] = {}  # to write; None: to delete
        self._writing: tuple[dict, dict] = ({}, {})  # the batch being written
        self._flushing = threading.Lock()
        self._wake, self._closing = threading.Event(), threading.Event()
        with self._lock:
            self._open()
        self._thread = threading.Thread(target=self._write_batches, daemon=True)
        self._thread.start()

    # -- the file --------------------------------------------------------------------------

    def _open(self) -> None:
        """Open the file, dropping one that is not ours; no index when that fails."""
        for _ in range(2):
            try:
                self._read = self._connect()
                return
            except sqlite3.OperationalError:  # locked, no room, no right: not a broken file
                return
            except (sqlite3.Error, OSError):
                if not self._delete():
                    return

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # its transactions are begun and ended here, not by the module
        found = sqlite3.connect(self.path, timeout=LOCKED, isolation_level=None,
                                check_same_thread=False)  # fmt: skip
        try:
            found.execute("PRAGMA journal_mode = WAL")  # a batch never holds a reader
            found.execute("PRAGMA synchronous = NORMAL")
            found.execute("BEGIN IMMEDIATE")
            [made] = found.execute("PRAGMA user_version").fetchone()
            if made != self._version:
                if made or found.execute("SELECT 1 FROM sqlite_master").fetchone():
                    raise sqlite3.DatabaseError("another format")
                for table in TABLES:
                    found.execute(table)
                found.execute(f"PRAGMA user_version = {self._version}")
            found.execute("COMMIT")
        except BaseException:
            found.close()
            raise
        return found

    def _delete(self) -> bool:
        """Whether the file is gone (on Windows it stays while another server has it open)."""
        try:
            for end in ("", "-wal", "-shm"):
                self.path.with_name(self.path.name + end).unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def _failed(self, error: sqlite3.Error) -> None:
        """Start a broken file again (the lock is held); any other error passes."""
        if isinstance(error, sqlite3.OperationalError):
            return
        if self._read is not None:
            self._read.close()
            self._read = None
        if self._delete():  # its first page may be sound: opening it again would not tell
            self._open()

    def _rows(self, query: str, values: tuple = ()) -> list[tuple]:
        """The lock is held."""
        if self._read is None:
            return []
        try:
            return self._read.execute(query, values).fetchall()
        except sqlite3.Error as error:
            self._failed(error)
            return []

    # -- what the page kept ----------------------------------------------------------------

    def get(self, kind: str, name: str, stamp: Any) -> Any:
        """The value kept under this very stamp, else ``MISSING``."""
        seen, key = digest(stamp), (kind, name)
        with self._lock:
            waiting = self._kept.get(key) or self._writing[0].get(key)
            if waiting is not None:
                return waiting[1] if waiting[0] == seen else MISSING
            rows = self._rows(
                "SELECT value FROM kept WHERE kind = ? AND name = ? AND stamp = ?",
                (kind, name, seen),
            )
        if not rows:
            return MISSING
        try:
            return _Reader(io.BytesIO(rows[0][0])).load()
        except Exception:  # noqa: BLE001 - whatever is wrong with it, it is made again
            return MISSING

    def put(self, kind: str, name: str, stamp: Any, value: Any) -> None:
        """Keep ``value``, which nobody changes any more."""
        seen = digest(stamp)
        with self._lock:
            self._kept[(kind, name)] = (seen, value)
        self._wake.set()

    # -- the take records ------------------------------------------------------------------

    def take(self, key: str) -> TakeRow | None:
        with self._lock:
            for waiting in (self._takes, self._writing[1]):
                if key in waiting:
                    return waiting[key]
            rows = self._rows("SELECT * FROM takes WHERE key = ?", (key,))
        return rows[0][1:] if rows else None

    def takes(self) -> dict[str, TakeRow]:
        """Every row, by take key."""
        with self._lock:
            found = {row[0]: row[1:] for row in self._rows("SELECT * FROM takes")}
            for waiting in (self._writing[1], self._takes):
                found.update(waiting)
        return {key: row for key, row in found.items() if row is not None}

    def put_takes(self, rows: dict[str, TakeRow | None]) -> None:
        """Keep these rows; None deletes one (its take is gone)."""
        if rows:
            with self._lock:
                self._takes.update(rows)
            self._wake.set()

    # -- writing ---------------------------------------------------------------------------

    def _write_batches(self) -> None:
        while not self._closing.is_set():
            self._wake.wait()
            self._closing.wait(BATCH_EVERY)
            while self._busy() and not self._closing.is_set():
                time.sleep(GIVE_WAY)
            self._wake.clear()
            self.flush()

    def flush(self) -> None:
        """Write what waits now. A batch that cannot be written is only made again later."""
        with self._flushing:
            with self._lock:
                self._writing = batch = (self._kept, self._takes)
                self._kept, self._takes = {}, {}
            try:
                if any(batch) and self._read is not None:
                    self._write(*batch)
            except sqlite3.Error as error:
                with self._lock:
                    self._failed(error)
            finally:
                with self._lock:
                    self._writing = ({}, {})

    def _write(self, kept: dict, takes: dict) -> None:
        values = []
        for (kind, name), (seen, value) in kept.items():
            with contextlib.suppress(Exception):  # a value that cannot be written is left out
                values.append((kind, name, seen, pickle.dumps(value, protocol=5)))
        gone = [(key,) for key, row in takes.items() if row is None]
        rows = [(key, *row) for key, row in takes.items() if row is not None]
        # a connection of its own: the reading one never waits for a batch
        with contextlib.closing(sqlite3.connect(self.path, timeout=LOCKED,
                                                isolation_level=None)) as out:  # fmt: skip
            out.execute("PRAGMA synchronous = NORMAL")
            out.execute("BEGIN IMMEDIATE")
            if out.execute("PRAGMA user_version").fetchone()[0] != self._version:
                return  # another version of the tool began it again meanwhile
            out.executemany("INSERT OR REPLACE INTO kept VALUES (?, ?, ?, ?)", values)
            out.executemany("DELETE FROM takes WHERE key = ?", gone)
            out.executemany("INSERT OR REPLACE INTO takes VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
            out.execute("COMMIT")

    def close(self) -> None:
        """Write what waits and close the file."""
        self._closing.set()
        self._wake.set()
        self._thread.join(timeout=10)
        self.flush()
        with self._lock:
            if self._read is not None:
                self._read.close()
                self._read = None
