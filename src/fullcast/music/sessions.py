"""Worker sessions of the music commands.

A function that may read a file outside the project (a track: probe, decoding, fingerprint),
itself or through a function it calls, is given a session factory, never an open session: the
decision to copy a track is taken before a session opens, and taking an item again by its copy
needs another session (``staging.each_batch``).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

# The volume name of a session that has none. A session of it counts as a volume read: it
# protects nothing, so a music command never prints the error text of a worker result (it may
# hold the path of a track) unless the track's titles may show (``labels.detail_open``).
NO_VOLUME = "vol00"

# ``open_session(project, volume, outside=())``: a session as a context manager.
SessionFactory = Callable[..., AbstractContextManager[Any]]


def default_session() -> SessionFactory:
    """The real sessions (``fullcast.session.WorkerSession``); tests put a fake in its place."""
    from fullcast.session import WorkerSession

    return WorkerSession
