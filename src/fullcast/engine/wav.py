"""Mono 32-bit float WAV files, written and read without soundfile.

Takes are stored as the engine gives them: float samples at the engine's rate, no loss.
Chapters are written in the same format, streamed take by take (``WavWriter``). The worker
reads and writes numpy arrays (``wav_bytes``, ``read_wav``; numpy is imported inside them);
the host uses ``array`` (``read_samples``, ``read_range``, ``WavWriter``), standard library
only.
"""

from __future__ import annotations

import os
import struct
import sys
from array import array
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import Any, BinaryIO

_FLOAT = 3  # WAVE_FORMAT_IEEE_FLOAT
# RIFF sizes are 32-bit: the body (50 bytes of headers and the samples) must fit, about 6.2 h
# of float32 at 48 kHz. Longer is refused before anything is written.
MAX_SAMPLES = (0xFFFFFFFF - 50) // 4
# Samples read at a time when copying a stretch of a file (``iter_range``).
BLOCK = 1 << 16


def wav_header(count: int, rate: int) -> bytes:
    """The header of a mono float32 WAV file of ``count`` samples (``fmt `` with cbSize,
    ``fact``, ``data``); the samples follow it."""
    data = 4 * count
    fmt = struct.pack("<HHIIHHH", _FLOAT, 1, rate, rate * 4, 4, 32, 0)
    body_size = 4 + 8 + len(fmt) + 8 + 4 + 8 + data
    return (
        b"RIFF"
        + struct.pack("<I", body_size)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"fact"
        + struct.pack("<II", 4, count)
        + b"data"
        + struct.pack("<I", data)
    )


def wav_bytes(samples: Any, rate: int) -> bytes:
    """A mono float32 WAV file."""
    import numpy as np

    data = np.ascontiguousarray(np.asarray(samples, dtype="<f4").reshape(-1)).tobytes()
    return wav_header(len(data) // 4, rate) + data


def _layout(handle: BinaryIO, path: Any, total: int) -> tuple[int, int, int]:
    """Rate, offset of the samples and their count, of a mono float WAV file of ``total``
    bytes. Every fault is a ``ValueError`` naming the file: not a WAV file, a malformed
    ``fmt `` chunk, not mono float, or samples cut short (a truncated take was assembled
    silently short)."""
    head = handle.read(12)
    if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        raise ValueError(f"{path}: not a WAV file")
    rate = kind = channels = 0
    while True:
        chunk = handle.read(8)
        if len(chunk) < 8:
            raise ValueError(f"{path}: no data in the WAV file")
        name, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
        if name == b"fmt ":
            body = handle.read(size)
            if size < 16 or len(body) < 16:
                raise ValueError(f"{path}: malformed fmt chunk")
            kind, channels, rate = struct.unpack("<HHI", body[:8])
            if size & 1:
                handle.read(1)
        elif name == b"data":
            if kind != _FLOAT or channels != 1:
                raise ValueError(f"{path}: not a mono float WAV file")
            offset, count = handle.tell(), size // 4
            if offset + 4 * count > total:
                raise ValueError(
                    f"{path}: truncated: {count} samples announced, "
                    f"{max(0, total - offset) // 4} present"
                )
            return rate, offset, count
        else:
            handle.seek(size + (size & 1), os.SEEK_CUR)


def _open_layout(handle: BinaryIO, path: Path) -> tuple[int, int, int]:
    return _layout(handle, path, os.fstat(handle.fileno()).st_size)


def _floats(raw: bytes) -> array:
    samples = array("f")
    samples.frombytes(raw[: len(raw) // 4 * 4])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def info(path: Path) -> tuple[int, int]:
    """Rate and number of samples of a mono float WAV file."""
    with Path(path).open("rb") as handle:
        rate, _, count = _open_layout(handle, Path(path))
    return rate, count


def read_samples(path: Path) -> tuple[array, int]:
    """Samples (``array('f')``) and rate of a mono float WAV file."""
    with Path(path).open("rb") as handle:
        rate, _, count = _open_layout(handle, Path(path))
        return _floats(handle.read(4 * count)), rate


def samples_from_bytes(raw: bytes, path: Any = "<bytes>") -> tuple[array, int]:
    """Samples and rate of a mono float WAV file already read (``raw``)."""
    import io

    rate, offset, count = _layout(io.BytesIO(raw), path, len(raw))
    return _floats(raw[offset : offset + 4 * count]), rate


def read_range(path: Path, start: int, end: int) -> array:
    """Samples ``[start, end)`` of a mono float WAV file (clipped to the file)."""
    out = array("f")
    for block in iter_range(path, start, end, block=max(1, end - start)):
        out.extend(block)
    return out


def iter_range(path: Path, start: int, end: int, block: int = BLOCK) -> Iterator[array]:
    """Samples ``[start, end)`` of a mono float WAV file, ``block`` at a time (clipped to
    the file): a stretch is copied without holding it whole."""
    with Path(path).open("rb") as handle:
        _, offset, count = _open_layout(handle, Path(path))
        at, end = max(0, start), min(count, end)
        handle.seek(offset + 4 * at)
        while at < end:
            size = min(block, end - at)
            yield _floats(handle.read(4 * size))
            at += size


def read_wav(path: Path) -> tuple[Any, int]:
    """Samples (float32 numpy array, mono) and rate of a file written by ``wav_bytes``."""
    import numpy as np

    samples, rate = read_samples(path)
    return np.frombuffer(samples.tobytes(), dtype=np.float32).copy(), rate


class WavWriter:
    """Writes a mono float WAV file piece by piece, never holding it whole: samples go to
    ``<path>.part``, the header sizes are filled in at the end, then the file is renamed
    (``rename=False``: left complete as ``.part``, for the caller to rename). On any error,
    the end included, nothing is left behind. Longer than ``MAX_SAMPLES`` is refused, before
    anything is written when ``planned`` (the number of samples to come) says so; more
    samples than ``planned`` are refused too."""

    def __init__(
        self, path: Path, rate: int, *, planned: int | None = None, rename: bool = True
    ) -> None:
        if planned is not None and planned > MAX_SAMPLES:
            raise ValueError(f"{path}: too long for one WAV file ({planned} samples)")
        self.path = Path(path)
        self.rate = rate
        self.count = 0
        self.planned = planned
        self.rename = rename
        self.part = self.path.with_name(self.path.name + ".part")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle: BinaryIO = self.part.open("wb")
        self._handle.write(wav_header(0, rate))

    def _grow(self, count: int) -> None:
        if self.count + count > MAX_SAMPLES:
            raise ValueError(f"{self.path}: too long for one WAV file")
        if self.planned is not None and self.count + count > self.planned:
            raise ValueError(f"{self.path}: more samples than planned ({self.planned})")
        self.count += count

    def write(self, samples: Any) -> None:
        data = array("f", samples)
        self._grow(len(data))
        if sys.byteorder == "big":
            data.byteswap()
        self._handle.write(data.tobytes())

    def write_silence(self, count: int) -> None:
        self._grow(count)
        block = bytes(4 * min(count, 1 << 16))
        left = count
        while left > 0:
            size = min(left, len(block) // 4)
            self._handle.write(block[: 4 * size])
            left -= size

    def __enter__(self) -> WavWriter:
        return self

    def __exit__(
        self, kind: type | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        try:
            if kind is None:
                self._handle.seek(0)
                self._handle.write(wav_header(self.count, self.rate))
                self._handle.close()
                if self.rename:
                    os.replace(self.part, self.path)
                return
        except BaseException:
            self._handle.close()
            self.part.unlink(missing_ok=True)
            raise
        self._handle.close()
        self.part.unlink(missing_ok=True)
