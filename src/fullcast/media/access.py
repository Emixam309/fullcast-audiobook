"""How the engine container reads a source: through a mount of its folder, or through a copy
of each media item in the work (skills/reference/media.md, "A folder the container cannot read").

Docker does not mount a network drive: the worker then does not start, or starts on an empty
folder. A UNC path or a network drive letter is copied without a trial; any other folder is
tried once, by reading the tracks of its first file through the mount; when that fails, the
same file is copied and read again. The decision is kept in
``build/media/sources/<source>/access.json``, which holds no path and no file name: only the
mode, the reason, the rate of the trial's copy and a print of the folder's path.

A copy is named ``source<ext>`` (the extension of the file, never its name) in the media item's
folder under ``build/media/``; it lives there only while its tracks are read.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING

from fullcast.casting import prepare
from fullcast.media import files, guard, paths, tracks
from fullcast.media.config import MediaConfig, MediaItemRef, Source
from fullcast.session import WorkerError, WorkerStartError
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

ACCESS_FORMAT = 1
ACCESS_NAME = "access.json"
MODES = ("mount", "copy")
REASONS = ("forced", "network_path", "mount_failed", "probe_ok")
PART_NAME = "source.part"
DRIVE_REMOTE = 4  # GetDriveTypeW: a network drive
_COPY_STEM = "source"
# the extensions a copy keeps (case ignored): containers only, never a word of a file's name
CONTAINERS = frozenset(
    ("mkv", "mp4", "m4v", "avi", "mov", "webm", "ts", "m2ts", "mka", "flac", "wav", "ogg", "opus",
     "mp3", "m4a", "m4b", "aac")
)  # fmt: skip
_FOLDER_DIGITS = 16


@dataclass(frozen=True)
class Access:
    """``mode``: ``mount`` or ``copy``; ``reason``: ``forced``, ``network_path``,
    ``mount_failed`` or ``probe_ok``; ``copy_bytes_per_second``: the rate of the trial's copy;
    ``folder``: the first 16 hex digits of the sha256 of the source's folder path."""

    mode: str
    reason: str
    copy_bytes_per_second: float | None = None
    folder: str = ""


def folder_print(folder: PurePath) -> str:
    """The first 16 hex digits of the sha256 of ``str(folder)``, the folder as loaded from
    ``media/media.toml``, not normalised: whoever compares hashes that same value."""
    return hashlib.sha256(str(folder).encode("utf-8")).hexdigest()[:_FOLDER_DIGITS]


def _windows_drive_type(root: str) -> int:
    import ctypes

    return int(ctypes.windll.kernel32.GetDriveTypeW(root))  # type: ignore[attr-defined]


def is_network_path(path: PurePath, *, drive_type: Callable[[str], int] | None = None) -> bool:
    """Whether ``path`` is a UNC path or on a network drive letter. Only Windows has either:
    elsewhere always False, unless ``drive_type`` (``GetDriveTypeW``) is given."""
    if drive_type is None:
        if os.name != "nt":
            return False
        drive_type = _windows_drive_type
    drive = PureWindowsPath(str(path)).drive
    if drive.startswith("\\\\"):
        return True
    if len(drive) == 2 and drive[1] == ":":
        return drive_type(drive + "\\") == DRIVE_REMOTE
    return False


# -- access.json -------------------------------------------------------------------------------


def _access_path(project: Project, source: str) -> Path:
    return paths.source_dir(project, source) / ACCESS_NAME


def read_access(project: Project, source: str) -> Access | None:
    """The access kept for the source; None when missing or not understood."""
    try:
        data = json.loads(_access_path(project, source).read_text(encoding="utf-8"))
        rate = data["copy_bytes_per_second"]
        found = Access(
            mode=data["mode"],
            reason=data["reason"],
            copy_bytes_per_second=None if rate is None else float(rate),
            folder=str(data["folder"]),
        )
        if data["format"] != ACCESS_FORMAT or found.mode not in MODES:
            return None
        return found if found.reason in REASONS else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def write_access(project: Project, source: str, access: Access) -> None:
    body = {
        "format": ACCESS_FORMAT,
        "mode": access.mode,
        "reason": access.reason,
        "copy_bytes_per_second": access.copy_bytes_per_second,
        "folder": access.folder,
    }
    atomic_write_text(_access_path(project, source), json.dumps(body, indent=2) + "\n")


# -- the copy ----------------------------------------------------------------------------------


def _copies(folder: Path) -> list[Path]:
    """The copy files of a media item's folder: ``source``, ``source<ext>``, ``source.part``."""
    if not folder.is_dir():
        return []
    return [
        path
        for path in folder.iterdir()
        if path.is_file() and (path.name == _COPY_STEM or path.name.startswith(_COPY_STEM + "."))
    ]


def _locate(project: Project, config: MediaConfig, ref: MediaItemRef) -> Path:
    path = files.locate(project, config, ref)
    if path is None:
        raise guard.media_item_error(
            project,
            config,
            ref,
            "missing_file",
            "the media item's file is not in its source's folder",
        )
    return path


def copy_in(
    project: Project,
    config: MediaConfig,
    ref: MediaItemRef,
    *,
    progress: Callable[[int, int], None] | None = None,
    chunk: int = 8 * 2**20,
) -> Path:
    """Copy the media item's file by blocks to ``source.part`` in its folder, check its size and
    fingerprint, and rename it ``source<ext>``: the extension of the file only, never its
    name, and only a known container's (``CONTAINERS``). A system error is the media item's
    ``copy_failed``. The ``source.part`` is removed on any exception; only a killed process
    leaves one (``clean_leftovers``)."""
    original = _locate(project, config, ref)
    folder = paths.media_item_dir(project, ref)
    part = folder / PART_NAME
    extension = original.suffix[1:].lower()
    target = folder / (f"{_COPY_STEM}.{extension}" if extension in CONTAINERS else _COPY_STEM)
    wanted = config.media_item(ref).fingerprint
    with guard.guarded(project, config, ref, "copy_failed"):
        folder.mkdir(parents=True, exist_ok=True)
        total = original.stat().st_size
        done = 0
        try:
            with original.open("rb") as reading, part.open("wb") as writing:
                while block := reading.read(chunk):
                    writing.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done, total)
            same = part.stat().st_size == total and files.fingerprint(part) == wanted
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        if done != total or not same:
            part.unlink(missing_ok=True)
            raise ValueError(
                f"the copy of {original} differs from the file the source declared: "
                f"{done} bytes read, {total} expected"
            )
        os.replace(part, target)
    return target


def drop_copy(project: Project, ref: MediaItemRef) -> None:
    """Remove the copy of the media item (``source*`` in its folder), whole or cut."""
    for path in _copies(paths.media_item_dir(project, ref)):
        path.unlink(missing_ok=True)


def clean_leftovers(project: Project, source: str) -> int:
    """Remove the copies a cut run left in the media items of ``source``; how many were removed.
    Only one copy exists at a time: at a launch, any copy is a leftover."""
    root = paths.source_dir(project, source)
    removed = 0
    if not root.is_dir():
        return removed
    for folder in root.iterdir():
        for path in _copies(folder) if folder.is_dir() else []:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def _timed_copy(
    project: Project, config: MediaConfig, ref: MediaItemRef
) -> tuple[Path, float | None]:
    """The copy of the media item and its rate in bytes per second (None when too fast to
    measure)."""
    started = time.perf_counter()
    copy = copy_in(project, config, ref)
    elapsed = time.perf_counter() - started
    return copy, (copy.stat().st_size / elapsed if elapsed > 0 else None)


# -- detection ---------------------------------------------------------------------------------


def _said(cause: WorkerError | str | None) -> str:
    if isinstance(cause, WorkerError):
        details = cause.details
        text = json.dumps(details, ensure_ascii=False) if isinstance(details, dict) else details
        return f"{cause}: {text}" if text else str(cause)
    return cause or ""


def detect(
    project: Project,
    config: MediaConfig,
    source: Source,
    first: MediaItemRef,
    *,
    session: prepare.SessionFactory | None = None,
) -> Access:
    """How the container reads ``source``: its ``access`` when forced; ``copy`` without a
    trial for a network path; else the tracks of ``first`` read through the mount.

    The mount is proven when the worker reads the file or reaches it (an unreadable file is
    then an ordinary failure, read again by the caller). It fails at once when the worker
    starts and does not find the file. A start error is no proof: the worker must first
    start without the mount (else the batch error, nothing copied), then the mount is tried
    a second time. Only then is the file copied and read again: readable, ``copy``; else the
    media item's ``unreadable`` error, the worker's words in its ``errors.log``. A reading made
    is kept (``tracks.write_probe``); the copy is removed in every case."""
    folder = folder_print(source.folder)
    if source.access in MODES:
        return Access(source.access, "forced", None, folder)
    if is_network_path(source.folder):
        return Access("copy", "network_path", None, folder)
    factory = session or prepare.default_session()
    path = _locate(project, config, first)
    failures: list[WorkerError | str] = []
    for attempt in (1, 2):
        outcome = _through_mount(project, config, source, first, path, factory)
        if isinstance(outcome, Access):
            return outcome
        failures.append(outcome)
        if not isinstance(outcome, WorkerStartError):
            break  # the worker started and does not see the file: decisive at once
        if attempt == 1:
            _starts_without_mount(project, config, first, outcome, factory)
    guard.log_error(project, first, "mount_failed", "\n".join(_said(f) for f in failures))
    try:
        copy, rate = _timed_copy(project, config, first)
        try:
            with factory(project, prepare.NO_VOLUME, outside=[]) as worker:
                results = list(worker.media_probe([copy]))
        except WorkerError as exc:
            raise guard.batch_error(project, config, [first], exc) from None
        result = results[0]
        if not result.ok:
            raise guard.media_item_error(
                project,
                config,
                first,
                "unreadable",
                f"through the mount: {_said(failures[-1])}\n"
                f"through a copy: {result.error_code}: {result.error or ''}",
            )
        tracks.write_probe(project, first, result.data)
        return Access("copy", "mount_failed", rate, folder)
    finally:
        drop_copy(project, first)


def _through_mount(
    project: Project,
    config: MediaConfig,
    source: Source,
    first: MediaItemRef,
    path: Path,
    factory: prepare.SessionFactory,
) -> Access | WorkerStartError | str:
    """One trial of the mount: the access when it works (the file read, or reached and found
    unreadable: the file is then the problem, its failure read again by the caller); the
    start error, or the worker's words when it does not see the file."""
    folder = folder_print(source.folder)
    try:
        with factory(project, prepare.NO_VOLUME, outside=[source.folder]) as worker:
            results = list(worker.media_probe([path]))
    except WorkerStartError as exc:
        return exc
    except WorkerError as exc:
        raise guard.batch_error(project, config, [first], exc) from None
    result = results[0]
    if result.ok:
        tracks.write_probe(project, first, result.data)
    elif result.error_code == "missing_file":
        return result.error or "missing_file"
    return Access("mount", "probe_ok", None, folder)


def _starts_without_mount(
    project: Project,
    config: MediaConfig,
    first: MediaItemRef,
    mount_error: WorkerStartError,
    factory: prepare.SessionFactory,
) -> None:
    """Whether the worker starts at all, nothing mounted and nothing copied: it is asked for
    the tracks of a file of the work that does not exist. When it does not start either, the
    mount was not the cause: the batch error, with the mount's own start error."""
    probe = paths.media_item_dir(project, first) / "start.check"
    try:
        with factory(project, prepare.NO_VOLUME, outside=[]) as worker:
            list(worker.media_probe([probe]))
    except WorkerError:
        raise guard.batch_error(project, config, [first], mount_error) from None


# -- reading -----------------------------------------------------------------------------------


def reader(
    project: Project, config: MediaConfig, ref: MediaItemRef, access: Access
) -> tuple[Path, list[Path]]:
    """The path to give the worker for the media item, and the ``outside`` paths of its session:
    the file and its source's folder through a mount; the copy in the work, nothing outside,
    with a copy."""
    if access.mode == "mount":
        return _locate(project, config, ref), [config.source(ref.source).folder]
    made = [p for p in _copies(paths.media_item_dir(project, ref)) if p.name != PART_NAME]
    if not made:
        raise guard.media_item_error(
            project, config, ref, "missing_copy", "the media item has no copy in the work"
        )
    return made[0], []


def copy_cost(source_files: list[Path], access: Access) -> tuple[int, float | None]:
    """The room a copy takes (the largest file, in bytes), and the seconds it takes per
    media item on average at the rate the trial measured (None without a rate)."""
    sizes = [path.stat().st_size for path in source_files]
    largest = max(sizes, default=0)
    rate = access.copy_bytes_per_second
    if not sizes or not rate:
        return largest, None
    return largest, sum(sizes) / len(sizes) / rate
