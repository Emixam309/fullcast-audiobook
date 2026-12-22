"""The ``music_probe`` and ``music_decode`` ops: reading track files (no GPU).

``music_probe`` gives the length, format and tags of each file. ``music_decode`` writes its
canonical decoding (FLAC, 48 kHz, stereo, 16-bit integers) inside the project and gives the
SHA-256 of its samples. Each item is one file, read where the host says (in the project, or
mounted read-only from outside it). A missing file fails its own item (``missing_file``); a
file that cannot be read, or one without an audio stream, fails its own item too
(``failed``). The others go on.

``confined`` is how every ``music_*`` op that reads a job finds its paths: each one, read or
written, must lie under the project root.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.protocol import MusicDecoded, MusicProbed

RATE = 48000
CHANNELS = 2
BITS = 16


def _tags(*tables: Any) -> dict[str, str]:
    """Tags of the stream then of the container (the container's win), keys in lowercase."""
    found: dict[str, str] = {}
    for table in tables:
        if isinstance(table, dict):
            found.update({str(k).lower(): str(v) for k, v in table.items()})
    return found


def _probed(data: dict) -> MusicProbed:
    """The ``MusicProbed`` of what ffprobe said; ``ValueError`` without an audio stream or a
    length."""
    streams = [s for s in data.get("streams", ()) if s.get("codec_type") == "audio"]
    if not streams:
        raise ValueError("no audio stream")
    stream = streams[0]
    container = data.get("format", {})
    seconds = container.get("duration", stream.get("duration"))
    if seconds is None:
        raise ValueError("no length")
    tags = _tags(stream.get("tags"), container.get("tags"))
    return MusicProbed(
        seconds=float(seconds),
        codec=str(stream.get("codec_name", "")),
        rate=int(stream.get("sample_rate", 0)),
        channels=int(stream.get("channels", 0)),
        title=tags.get("title", ""),
        album=tags.get("album", ""),
    )


def music_probe(ctx: Any, params: Any, *, probe: Callable[[Path], dict] = music_io.ffprobe) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            result = _probed(probe(source))
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            ctx.item_error(
                item.id, "failed", f"cannot probe {item.source}: {type(exc).__name__}: {exc}"
            )
            continue
        ctx.result(item.id, result)
    ctx.progress(total, total)


class OutsideRoot(ValueError):
    """A path of a music job that is not under the project root (an item's ``bad_request``)."""


def write_atomic(path: Path, save: Callable[[Any], None]) -> None:
    """Write ``path`` by ``save`` (given the open binary file) through a partial file, so that
    it is never read half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    with partial.open("wb") as file:
        save(file)
    os.replace(partial, path)


def confined(ctx: Any, path: str) -> Path:
    """``path`` (POSIX, relative to the project root) in the worker's file system, resolved.
    ``OutsideRoot`` unless it lies under the root: refused are an empty path, the root itself,
    any ``..``, an absolute path of either system (drive, UNC, leading slash), a backslash, a
    NUL, and a symbolic link that leads out of the root. Its text is never in the error."""
    if not isinstance(path, str) or not path or "\\" in path or "\0" in path:
        raise OutsideRoot("path_outside")
    posix, windows = PurePosixPath(path), PureWindowsPath(path)
    if posix.is_absolute() or windows.drive or windows.root or ".." in posix.parts:
        raise OutsideRoot("path_outside")
    root = Path(ctx.worker.root).resolve()
    found = root.joinpath(*posix.parts).resolve()
    if found == root or not found.is_relative_to(root):
        raise OutsideRoot("path_outside")
    return found


def pcm_sha256(samples: np.ndarray) -> str:
    """SHA-256 of ``samples`` (16-bit integers) taken interleaved and little-endian, whatever
    the array's byte order or layout: the identity of a decoding, never its file's bytes."""
    data = np.asarray(samples)
    if data.dtype.kind != "i" or data.dtype.itemsize != 2:
        raise ValueError(f"expected 16-bit integers, not {data.dtype}")
    return hashlib.sha256(np.ascontiguousarray(data, dtype="<i2").tobytes()).hexdigest()


def _decoded_once(
    source: Path, output: Path, decode: Callable[[Path, Path], None], read: Callable
) -> tuple[int, str]:
    """Decode ``source`` beside ``output`` then rename it to ``output``; the samples per
    channel and their digest. Nothing is left at ``output`` nor beside it when this fails."""
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.name}.part")
    try:
        decode(source, partial)
        samples = read(partial)
        if samples.ndim != 2 or samples.shape[1] != CHANNELS:
            raise ValueError(f"expected {CHANNELS} channels, read the shape {samples.shape}")
        digest = pcm_sha256(samples)
        os.replace(partial, output)
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
    return int(samples.shape[0]), digest


def music_decode(
    ctx: Any,
    params: Any,
    *,
    decode: Callable[[Path, Path], None] = music_io.decode,
    read: Callable[[Path], np.ndarray] = music_io.read_pcm16,
) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            samples, digest = _decoded_once(source, ctx.resolve(item.output), decode, read)
        except Exception as exc:  # noqa: BLE001 - one file that cannot be decoded
            ctx.item_error(
                item.id, "failed", f"cannot decode {item.source}: {type(exc).__name__}: {exc}"
            )
            continue
        ctx.result(item.id, MusicDecoded(item.output, RATE, CHANNELS, BITS, samples, digest))
    ctx.progress(total, total)
