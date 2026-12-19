"""The files the page may play: listed by the server under opaque ids, read in parts.

The page never sends a path. A handler registers a file it chose (``FileRegistry.register``)
and gives the page the id, inside a URL (``App.media_url``); ``GET /media/<id>`` serves only
ids of this registry, which lives as long as the server. Ids are random
(``secrets.token_urlsafe``), never derived from the path, the name or the file's times.

Only sound files are listed (``AUDIO_TYPES``), and only inside the registry's roots (the
work's folder), after symbolic links are resolved.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

AUDIO_TYPES = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
}
ID_RE = re.compile(r"[A-Za-z0-9_-]{22,64}")
MAX_ENTRIES = 20_000  # the oldest ids are forgotten past this many
CHUNK = 64 * 1024


class RangeNotSatisfiable(Exception):
    """A ``Range`` header that asks for no byte of the file."""


@dataclass(frozen=True)
class Entry:
    path: Path
    content_type: str


@dataclass(frozen=True)
class ByteRange:
    """Bytes ``start`` to ``end`` included."""

    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1


class FileRegistry:
    """Opaque id -> file, for one run of the server. Thread-safe."""

    def __init__(self, roots: Iterable[Path]) -> None:
        self._roots = [Path(root).resolve() for root in roots]
        self._by_id: OrderedDict[str, Entry] = OrderedDict()
        self._by_path: dict[Path, str] = {}
        self._lock = threading.Lock()

    def register(self, path: str | os.PathLike[str], *, blind: bool = False) -> str:
        """The id of ``path``: the same id each time for the same file, unless ``blind``.

        ``blind=True`` gives a new id never given for that file elsewhere, so that a blind
        listening cannot be matched with the same take shown under its name in another tab.
        Raises ``ValueError`` for a file that is not a sound, missing, or outside the roots.
        """
        resolved = Path(path).resolve()
        content_type = AUDIO_TYPES.get(resolved.suffix.lower())
        if content_type is None:
            raise ValueError("only sound files can be served")
        if not any(resolved.is_relative_to(root) for root in self._roots):
            raise ValueError("the file is outside the work's folder")
        if not resolved.is_file():
            raise ValueError("no such file")
        with self._lock:
            if not blind and resolved in self._by_path:
                file_id = self._by_path[resolved]
                self._by_id.move_to_end(file_id)
                return file_id
            file_id = secrets.token_urlsafe(24)
            self._by_id[file_id] = Entry(resolved, content_type)
            if not blind:
                self._by_path[resolved] = file_id
            while len(self._by_id) > MAX_ENTRIES:
                old_id, old = self._by_id.popitem(last=False)
                if self._by_path.get(old.path) == old_id:
                    del self._by_path[old.path]
            return file_id

    def lookup(self, file_id: str) -> Entry | None:
        """The entry of a registered id; None for anything else (malformed or unknown)."""
        if not isinstance(file_id, str) or not ID_RE.fullmatch(file_id):
            return None
        with self._lock:
            return self._by_id.get(file_id)


def parse_range(header: str | None, size: int) -> ByteRange | None:
    """The one range a ``Range`` header asks for; None to send the whole file.

    ``bytes=a-b``, ``bytes=a-`` and ``bytes=-n`` are understood. A header that is not
    understood (another unit, several ranges, a number of more than 15 digits, garbage) is
    ignored, as HTTP allows: the
    whole file is sent. Raises ``RangeNotSatisfiable`` for a range past the end.
    """
    if not header:
        return None
    # at most 15 digits (a petabyte): a longer number is not a range of a sound, and is ignored
    match = re.fullmatch(r"\s*bytes\s*=\s*([0-9]{0,15})\s*-\s*([0-9]{0,15})\s*", header)
    if match is None:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:  # the last n bytes
        count = int(last)
        if count == 0 or size == 0:
            raise RangeNotSatisfiable
        return ByteRange(max(0, size - count), size - 1)
    start = int(first)
    end = int(last) if last else size - 1
    if last and end < start:
        return None
    if start >= size:
        raise RangeNotSatisfiable
    return ByteRange(start, min(end, size - 1))


def read_part(path: Path, start: int, length: int, chunk: int = CHUNK) -> Iterator[bytes]:
    """``length`` bytes of ``path`` from ``start``, in chunks: a long WAV is never read whole."""
    with path.open("rb") as handle:
        handle.seek(start)
        left = length
        while left > 0:
            data = handle.read(min(chunk, left))
            if not data:
                return
            left -= len(data)
            yield data
