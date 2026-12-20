"""Passing copies: tracks the container cannot mount are read from a copy in the project.

The worker reads a file outside the project through a mount (``outside=``). Docker cannot mount
a network drive, and that is where an owner's tracks often are. So a file may first be copied to
``build/music/sources/<sha256>.<ext>`` (its SHA-256 counted during the copy: one reading), the
worker reads the copy, and the copy is removed once the batch is done, however it ends.

``copy = "auto"`` (``music/music.toml``) decides before a session opens: a UNC path or a drive
of the network type is copied. This is the main guard, since one mount that fails stops the
whole container. Second guard: a batch whose session cannot start while outside files were
mounted is taken again once, its outside files by copy; an item the worker reports
``missing_file`` while the host can read the file is taken again once, by its copy, in a new
session. ``always`` and ``never`` force the choice. Files go by batches of at most ``limit_bytes``.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sys
from collections.abc import Callable, Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from fullcast.music import paths
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project

if TYPE_CHECKING:
    from fullcast.music.settings import Settings
    from fullcast.session import ItemResult

_CHUNK = 1 << 20
_DRIVE_REMOTE = 4  # GetDriveTypeW: a network drive


def sha256_of(path: Path) -> str:
    """SHA-256 of the bytes of ``path``."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def copied_sha256(project: Project, read: Path) -> str | None:
    """The SHA-256 of the file a passing copy was made of, read from the copy's name (counted
    while copying); None for a file read where it is."""
    if read.parent == paths.sources_dir(project):
        return read.stem
    return None


def mode_of(settings: Settings) -> Callable[[Path], str]:
    """The ``copy`` of the ``[[tracks]]`` entry holding a file (the nearest), else ``auto``."""
    roots = [(Path(os.path.abspath(t.path)), t.copy) for t in settings.tracks]

    def mode(path: Path) -> str:
        holding = [(len(r.parts), c) for r, c in roots if path == r or path.is_relative_to(r)]
        return max(holding)[1] if holding else "auto"

    return mode


def _is_network_drive(path: Path) -> bool:
    """Whether ``path`` lies on a drive of the network type (Windows; never elsewhere)."""
    if sys.platform != "win32":
        return False
    drive = PureWindowsPath(path).drive
    if not drive or drive.startswith("\\\\"):
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == _DRIVE_REMOTE


def _is_unc(path: Path) -> bool:
    text = str(path)
    return text.startswith(("\\\\", "//")) or PureWindowsPath(text).drive.startswith("\\\\")


def needs_copy(
    path: Path, mode: str, *, is_network: Callable[[Path], bool] = _is_network_drive
) -> bool:
    """Whether ``path`` is read from a passing copy: ``always`` yes, ``never`` no, ``auto``
    for a UNC path or a drive of the network type."""
    if mode == "always":
        return True
    if mode == "never":
        return False
    return _is_unc(path) or is_network(path)


def _copy(project: Project, source: Path) -> Path:
    """Copy ``source`` to ``build/music/sources/<sha256>.<ext>``, the hash counted on the way."""
    folder = paths.sources_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".{secrets.token_hex(8)}.part"
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as reader, open(partial, "wb") as writer:
            while chunk := reader.read(_CHUNK):
                digest.update(chunk)
                writer.write(chunk)
        target = folder / f"{digest.hexdigest()}{source.suffix.lower()}"
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def _readable(path: Path) -> bool:
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


def _batches(files: Sequence[Path], limit_bytes: int) -> list[list[tuple[Path, int]]]:
    batches: list[list[tuple[Path, int]]] = []
    total = 0
    for file in files:
        try:
            size = file.stat().st_size
        except OSError:
            size = 0  # its own item fails when it is read
        if not batches or (batches[-1] and total + size > limit_bytes):
            batches.append([])
            total = 0
        batches[-1].append((file, size))
        total += size
    return batches


def each_batch(
    project: Project,
    files: Sequence[Path],
    mode_of: Callable[[Path], str],
    open_session: SessionFactory,
    work: Callable[[Any, dict[Path, Path]], dict[Path, ItemResult]],
    *,
    volume: str = NO_VOLUME,
    limit_bytes: int = 1 << 30,
) -> dict[Path, ItemResult]:
    """Run ``work(session, {original file: file to read})`` on ``files``, by batches of at
    most ``limit_bytes``, one session per batch (``open_session(project, volume,
    outside=...)``), copying what must be copied first (see the module docstring). Returns
    the results of ``work`` by original file."""
    results: dict[Path, ItemResult] = {}
    for batch in _batches(files, limit_bytes):
        results.update(
            _one_batch(project, [f for f, _ in batch], mode_of, open_session, work, volume)
        )
    return results


def _one_batch(
    project: Project,
    files: list[Path],
    mode_of: Callable[[Path], str],
    open_session: SessionFactory,
    work: Callable[[Any, dict[Path, Path]], dict[Path, ItemResult]],
    volume: str,
) -> dict[Path, ItemResult]:
    from fullcast.session import ItemResult, WorkerStartError

    copies: dict[Path, Path] = {}
    unread: dict[Path, ItemResult] = {}  # files the host could not copy

    def copy_all(chosen: list[Path]) -> None:
        for file in chosen:
            if file in copies or file in unread:
                continue
            try:
                copies[file] = _copy(project, file)
            except OSError:
                unread[file] = ItemResult(str(file), file, error_code="missing_file",
                                          error=f"{file} cannot be read")  # fmt: skip

    def run(chosen: list[Path]) -> dict[Path, ItemResult]:
        read = {f: copies.get(f, f) for f in chosen if f not in unread}
        if not read:
            return {}
        outside = [f for f in read if f not in copies]
        with open_session(project, volume, outside=outside) as session:
            return work(session, read)

    try:
        copy_all([f for f in files if needs_copy(f, mode_of(f))])
        mounted = [f for f in files if f not in copies and not f.is_relative_to(project.root)]
        try:
            results = run(files)
        except WorkerStartError:
            if not mounted:
                raise
            copy_all(mounted)  # the mounts may have stopped the container: by copy, once
            results = run(files)
        lost = [f for f, r in results.items() if r.error_code == "missing_file"]
        again = [f for f in lost if f not in copies and _readable(f)]
        if again:
            copy_all(again)
            results.update(run([f for f in again if f in copies]))
        return {**results, **unread}
    finally:
        for copy in set(copies.values()):
            copy.unlink(missing_ok=True)
