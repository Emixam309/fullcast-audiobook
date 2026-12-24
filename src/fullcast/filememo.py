"""What a long-lived process (the page's server) keeps of the files it reads.

A command reads each file once and ends: outside a ``keeping`` block, ``read`` only calls the
reader it is given. The page answers the same questions again and again: inside the block, what
a reader made of a file is kept for the life of the process and given back while the file's
size, times and id do not change. Values are shared between threads: a reader wired here
returns something nobody changes.

``keeping(once=True)`` (an answer that writes nothing) also looks at each file once only: the
whole answer speaks of one state of the file, and costs one ``stat`` per file. A request that
writes, then reads back, does without it.

Nothing here knows the reading boundary: what is kept is the content of a file, and what may be
shown of it is judged by the caller at each answer.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import Any

LIMIT = 20_000  # values kept at most (all forgotten past it)

_kept: dict[tuple[str, str], tuple[tuple[int, ...], Any]] = {}
_lock = threading.Lock()
# None: not keeping; else what this answer has read already (None: every read looks again)
_scope: ContextVar[tuple[dict[tuple[str, ...], Any] | None] | None] = ContextVar(
    "fullcast_filememo", default=None
)


@contextlib.contextmanager
def keeping(*, once: bool = False) -> Iterator[None]:
    """Keep what ``read`` reads in this block (this thread only)."""
    token = _scope.set(({} if once else None,))
    try:
        yield
    finally:
        _scope.reset(token)


def active() -> bool:
    """Whether this code runs in a ``keeping`` block."""
    return _scope.get() is not None


def stamp_of(path: Path) -> tuple[int, ...] | None:
    """Size, modification and change times, id: a file replaced by one of the same size and
    time is another file. None: no such file."""
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns, found.st_ctime_ns, found.st_ino


def stamp(path: Path) -> tuple[int, ...] | None:
    """``stamp_of``, looked at once per answer that writes nothing: never newer than what this
    answer read of the file, so nothing old is ever kept under a newer stamp."""
    return once(("stamp", str(path)), lambda: stamp_of(path))


def read(kind: str, path: Path, reader: Callable[[], Any]) -> Any:
    """``reader()``, which reads ``path`` and nothing else that may change; ``kind`` names the
    reader. What it raises is not kept."""
    scope = _scope.get()
    if scope is None:
        return reader()
    seen = scope[0]
    key = (kind, str(path))
    if seen is not None and key in seen:
        return seen[key]
    before = stamp(path)  # before the reading: a file changed meanwhile is read again
    with _lock:
        kept = _kept.get(key)
    if before is not None and kept is not None and kept[0] == before:
        value = kept[1]
    else:
        value = reader()
        if before is not None:
            with _lock:
                if len(_kept) >= LIMIT:
                    _kept.clear()
                _kept[key] = (before, value)
    if seen is not None:
        seen[key] = value
    return value


def once(key: tuple[str, ...], compute: Callable[[], Any]) -> Any:
    """``compute()``, a value made of several files, made once per answer that writes nothing
    (``keeping(once=True)``) and each time anywhere else. Nobody changes it."""
    scope = _scope.get()
    seen = scope[0] if scope is not None else None
    if seen is None:
        return compute()
    if key not in seen:
        seen[key] = compute()
    return seen[key]
