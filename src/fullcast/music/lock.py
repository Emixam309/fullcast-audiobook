"""``music/.lock``: one writer of the shared music files at a time.

``music/library.json`` and ``music/transitions.json`` are written under this lock, whoever
writes them (a terminal command, a task started from the local page). It is an
operating-system lock on the file, taken as ``produce`` takes its own (``msvcrt.locking`` on
Windows, ``flock`` elsewhere), so the system drops it when the process ends, however it ends.
A second writer tries again for a few seconds, then is refused. The file stays, empty; git
leaves it out (``music/.gitignore``).

The lock is refused, and nothing is made, in a project without ``music/`` (``fullcast music
init`` makes it, without this lock). It is not reentrant: a thread that takes it again while
it holds it is refused at once, a fault of the program rather than a wait. Another thread of
the same process waits its turn as another process does.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.project import Project

_RETRY_S = 0.05

# The takes held in this process: (thread id, lock path). Guarded by ``_HELD_GUARD``.
_HELD: set[tuple[int, Path]] = set()
_HELD_GUARD = threading.Lock()


@contextlib.contextmanager
def music_lock(project: Project, *, wait_s: float = 5.0) -> Iterator[None]:
    """Hold ``music/.lock``; wait up to ``wait_s`` seconds for another holder, then refuse.

    Refused, nothing made, without ``music/`` (``paths.has_music``). Not reentrant: taken
    again by the thread that holds it, it fails at once. Take it once per write, at the
    highest level, never in a function called by one that holds it."""
    paths.require_music(project)
    path = paths.lock_path(project)
    key = (threading.get_ident(), Path(os.path.normcase(os.path.abspath(path))))
    with _HELD_GUARD:
        if key in _HELD:
            raise MusicError(
                "{path}: this command already holds the music lock; a write was started "
                "inside another (a fault of the program)",
                project=project, path=path,
            )  # fmt: skip
        _HELD.add(key)
    try:
        with _taken(project, path, wait_s):
            yield
    finally:
        with _HELD_GUARD:
            _HELD.discard(key)


@contextlib.contextmanager
def _taken(project: Project, path: Path, wait_s: float) -> Iterator[None]:
    """The operating-system lock on ``path``, waited for up to ``wait_s`` seconds."""
    from fullcast.gpu import _try_lock, _unlock

    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    handle = os.fdopen(os.open(path, flags), "r+b", buffering=0)
    try:
        deadline = time.monotonic() + wait_s
        while True:
            handle.seek(0)  # msvcrt locks from the current position: always the first byte
            if _try_lock(handle):
                break
            if time.monotonic() >= deadline:
                raise MusicError(
                    "{path}: another fullcast command is writing the music files; try again "
                    "once it is done",
                    project=project, path=path,
                )  # fmt: skip
            time.sleep(_RETRY_S)
        try:
            yield
        finally:
            handle.seek(0)
            _unlock(handle)
    finally:
        handle.close()
