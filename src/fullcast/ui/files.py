"""The files the page may play: listed by the server under opaque ids, read in parts.

The page never sends a path. A handler registers a file it chose (``FileRegistry.register``)
and gives the page the id, inside a URL (``App.media_url``); ``GET /media/<id>`` serves only
ids of this registry, which lives as long as the server. Ids are random
(``secrets.token_urlsafe``), never derived from the path, the name or the file's times.

Only sound files are listed (``AUDIO_TYPES``), and only inside the registry's roots (the
work's folder; the voice bank's for its entries), after symbolic links are resolved.

**An id names a file as it was listed**: its size and modification time are kept with it. A
file rewritten since (a chapter assembled again, an extract rewritten) gets a new id when it is
listed again, and its old id is no longer served (``lookup`` gives None): a player never gets
new bytes under an address it holds for the old ones. The server checks the file it opens
against the id once more (``read_window``, ``Entry.matches``).

**Reading holds a file for an instant.** On Windows a file open for reading cannot be
replaced (``os.replace`` fails, even when opened with ``FILE_SHARE_DELETE``): a chapter
streamed to a browser that reads slowly would make lot 1's assembly of that chapter fail. A
part asked by ``Range`` is therefore read whole, at most ``MAX_PART`` bytes, and the file
closed before a byte is sent (``read_window``); the browser asks for the next part itself, as
HTTP lets a server answer with less than the range asked. A request for the whole file (no
``Range``, or one the server does not take) gets it in pieces of at most ``MAX_PART`` bytes,
each read through its own short open that checks the file is still the one listed
(``iter_pieces``): if it changed after the headers went, the server ends the connection
before the promised length, which a client sees as a cut answer, never as a mix of two files.
A HEAD reads no byte, but opens the file for a moment to check it. Short as they are, these
opens can still meet a replace: the assembly retries it (``spoilers.replace_file``).
"""

from __future__ import annotations

import os
import re
import secrets
import struct
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fullcast import filememo

AUDIO_TYPES = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",  # a reference recording may be one (``fullcast cast add`` reads it)
}
ID_RE = re.compile(r"[A-Za-z0-9_-]{22,64}")
MAX_ENTRIES = 20_000  # the oldest ids are forgotten past this many
CHUNK = 64 * 1024
MAX_PART = 4 << 20  # bytes of one answer to a Range request (about 20 s of a chapter)


class RangeNotSatisfiable(Exception):
    """A ``Range`` header that asks for no byte of the file."""


@dataclass(frozen=True)
class Entry:
    path: Path
    content_type: str
    size: int = -1
    mtime_ns: int = -1

    def matches(self, stat: os.stat_result) -> bool:
        """Whether ``stat`` is of the file as it was listed."""
        return (stat.st_size, stat.st_mtime_ns) == (self.size, self.mtime_ns)


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


@dataclass(frozen=True)
class ByteRange:
    """Bytes ``start`` to ``end`` included."""

    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1


def wav_seconds(path: Path) -> float | None:
    """The length of a WAV file, of any sample format, by its header; None for another file
    or a header that does not say it. Kept while the file does not change (``filememo``)."""

    def read() -> float | None:
        rate = 0
        try:
            with path.open("rb") as handle:
                head = handle.read(12)
                if head[:4] != b"RIFF" or head[8:] != b"WAVE":
                    return None
                while len(chunk := handle.read(8)) == 8:
                    name, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
                    if name == b"data":
                        return round(size / rate, 3) if rate else None
                    if name == b"fmt ":
                        rate = struct.unpack("<8xI", handle.read(12))[0]  # bytes per second
                        size -= 12
                    handle.seek(size + (size & 1), os.SEEK_CUR)
        except (OSError, struct.error):
            pass
        return None

    return filememo.read("wav_seconds", path, read)


class FileRegistry:
    """Opaque id -> file, for one run of the server. Thread-safe."""

    def __init__(self, roots: Iterable[Path]) -> None:
        self._roots = [Path(root).resolve() for root in roots]
        self._by_id: OrderedDict[str, Entry] = OrderedDict()
        self._by_path: dict[Path, str] = {}
        self._lock = threading.Lock()

    def register(
        self, path: str | os.PathLike[str], *, blind: bool = False, root: Path | None = None
    ) -> str:
        """The id of ``path``: the same id each time for the same file, unless ``blind``.
        ``root``: the one folder it may be in, instead of the registry's (the voice bank).

        ``blind=True`` gives a new id never given for that file elsewhere, so that a blind
        listening cannot be matched with the same take shown under its name in another tab.
        Raises ``ValueError`` for a file that is not a sound, missing, or outside the roots.
        """
        resolved = Path(path).resolve()
        content_type = AUDIO_TYPES.get(resolved.suffix.lower())
        if content_type is None:
            raise ValueError("only sound files can be served")
        roots = self._roots if root is None else [root.resolve()]
        if not any(resolved.is_relative_to(one) for one in roots):
            raise ValueError("the file is outside the work's folder")
        stat = _stat(resolved) if resolved.is_file() else None
        if stat is None:
            raise ValueError("no such file")
        with self._lock:
            known = self._by_path.get(resolved) if not blind else None
            if known is not None and self._by_id[known].matches(stat):
                self._by_id.move_to_end(known)
                return known
            file_id = secrets.token_urlsafe(24)  # new, or the file changed: a new address
            self._by_id[file_id] = Entry(resolved, content_type, stat.st_size, stat.st_mtime_ns)
            if not blind:
                self._by_path[resolved] = file_id
            while len(self._by_id) > MAX_ENTRIES:
                old_id, old = self._by_id.popitem(last=False)
                if self._by_path.get(old.path) == old_id:
                    del self._by_path[old.path]
            return file_id

    def still_listed(self, file_id: str) -> bool:
        """Whether an id given earlier is still known, its turn to be forgotten put off."""
        with self._lock:
            if file_id not in self._by_id:
                return False
            self._by_id.move_to_end(file_id)
            return True

    def lookup(self, file_id: str) -> Entry | None:
        """The entry of a registered id whose file is still as it was listed; None for
        anything else (malformed, unknown, or a file changed or gone since)."""
        if not isinstance(file_id, str) or not ID_RE.fullmatch(file_id):
            return None
        with self._lock:
            entry = self._by_id.get(file_id)
        if entry is None:
            return None
        stat = _stat(entry.path)
        return entry if stat is not None and entry.matches(stat) else None


def parse_range_shape(header: str | None) -> bool:
    """Whether ``header`` asks for one range ``parse_range`` understands (whatever the size)."""
    try:
        return parse_range(header, 1 << 62) is not None
    except RangeNotSatisfiable:
        return True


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
    """``length`` bytes of ``path`` from ``start``, in chunks: a long WAV is never read whole.
    The file stays open while the chunks are taken (``read_window`` does not hold it)."""
    with Path(path).open("rb") as handle:
        yield from read_handle(handle, start, length, chunk)


def read_handle(handle: BinaryIO, start: int, length: int, chunk: int = CHUNK) -> Iterator[bytes]:
    """``length`` bytes of an open file from ``start``, in chunks."""
    handle.seek(start)
    left = length
    while left > 0:
        data = handle.read(min(chunk, left))
        if not data:
            return
        left -= len(data)
        yield data


class FileChanged(FileNotFoundError):
    """The file of an id changed while it was being sent (``iter_pieces``)."""


def _open_checked(entry: Entry) -> tuple[BinaryIO, os.stat_result]:
    """``entry``'s file, open, when it is still the file of that id (``FileNotFoundError``
    when it was replaced since it was listed)."""
    handle = Path(entry.path).open("rb")
    try:
        stat = os.fstat(handle.fileno())
        if not entry.matches(stat):
            raise FileNotFoundError(entry.path)
    except BaseException:
        handle.close()
        raise
    return handle, stat


def _read_at(handle: BinaryIO, start: int, length: int) -> bytes:
    handle.seek(start)
    return handle.read(length)


def _window(size: int, header: str | None) -> tuple[int, int]:
    """The bounds to send of a file of ``size`` bytes: the range asked, else the whole, cut
    to ``MAX_PART`` bytes (``(0, -1)`` for an empty file)."""
    part = parse_range(header, size)
    if part is None:
        part = ByteRange(0, size - 1) if size else None
    if part is None:
        return 0, -1
    return part.start, min(part.end, part.start + MAX_PART - 1)


def read_window(entry: Entry, header: str | None, read: bool = True) -> tuple[int, int, int, bytes]:
    """The part of ``entry``'s file a ``Range`` header asks for, read whole and the file
    closed (module docstring): ``(start, end, size, data)``, at most ``MAX_PART`` bytes from
    ``start``. ``read=False`` (a HEAD) reads nothing: the bounds come from the size alone and
    ``data`` is empty. Raises ``FileNotFoundError`` when the file changed since ``entry`` was
    listed (it is not the file of that address any more), ``RangeNotSatisfiable``,
    ``OSError``."""
    handle, stat = _open_checked(entry)
    with handle:
        size = stat.st_size
        start, end = _window(size, header)
        if end < start:
            return 0, -1, size, b""
        if not read:
            return start, end, size, b""
        data = _read_at(handle, start, end - start + 1)
    return start, start + len(data) - 1, size, data


def iter_pieces(entry: Entry) -> Iterator[bytes]:
    """The whole of ``entry``'s file, in pieces of at most ``MAX_PART`` bytes, each read
    through its own short open, the file closed before the piece is given (module docstring):
    a slow client never holds the file, and the file is never whole in memory. Each open checks
    the file is still the one listed; ``FileChanged`` when it was replaced after the first
    piece (the answer's length was promised: the caller ends the connection), and
    ``FileNotFoundError`` before it."""
    start, first = 0, True
    while start < entry.size:
        try:
            handle, _ = _open_checked(entry)
        except FileNotFoundError:
            if first:
                raise
            raise FileChanged(entry.path) from None
        with handle:
            data = _read_at(handle, start, min(MAX_PART, entry.size - start))
        if not data:
            raise FileChanged(entry.path)
        first = False
        start += len(data)
        yield data
