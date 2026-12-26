"""The files of a source: fingerprints, media item codes and the private map code -> file.

The name of a media item's file often carries its title: it is never written in
``media/media.toml``. A media item is known there by its fingerprint (its size and a hash of the
first and the last MiB; not its date, which a copy changes); the map from each code to its
file is kept in ``build/private/media/sources/<source>/files.json`` and is made again by
reading the folder. The chapters of one file (an audiobook) share its fingerprint.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.config import MediaConfig, MediaItem, MediaItemRef, Source
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

FILES_FORMAT = 1
FILES_NAME = "files.json"
# the files of an audiobook (case ignored); a video source takes whatever its pattern keeps
AUDIO_EXTENSIONS = ("m4b", "m4a", "mp3", "aac", "flac", "wav", "ogg", "opus", "mka")
_MIB = 1024 * 1024  # how much of each end of a file the fingerprint reads
_SEASON_EPISODE = re.compile(r"(?<![a-z0-9])s(\d{1,3})[ ._-]?e(\d{1,4})(?![0-9])", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")
_CODE = re.compile(r"[a-z0-9]{1,12}")


def fingerprint(path: Path) -> str:
    """``"<size>:<first 32 hex digits of the sha256 of the first and the last MiB>"``."""
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        handle.seek(0)
        head = handle.read(_MIB)
        handle.seek(max(0, size - _MIB))
        tail = handle.read(_MIB)
    return f"{size}:{hashlib.sha256(head + tail).hexdigest()[:32]}"


def is_audio(path: Path) -> bool:
    return path.suffix[1:].lower() in AUDIO_EXTENSIONS


def scan(folder: Path, pattern: str | None, *, audio_only: bool = False) -> list[Path]:
    """The files of ``folder`` (not its sub-folders) that match ``pattern``, sorted by name;
    with ``audio_only``, only those of an audio extension."""
    found = [
        path
        for path in folder.iterdir()
        if path.is_file()
        and (pattern is None or fnmatch.fnmatch(path.name, pattern))
        and (not audio_only or is_audio(path))
    ]
    return sorted(found, key=lambda path: path.name)


def scan_source(source: Source) -> list[Path]:
    """The files of the source's folder that its media items may be."""
    return scan(source.folder, source.pattern, audio_only=source.kind == "audiobook")


def natural_order(name: str) -> list[object]:
    """A sort key that puts ``e9`` before ``e10``, case ignored."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name.lower())]


def _season_codes(names: list[str]) -> list[str] | None:
    codes = []
    for name in names:
        found = _SEASON_EPISODE.findall(name)
        if len(found) != 1:
            return None
        season, episode = found[0]
        codes.append(f"s{int(season):02d}e{int(episode):02d}")
    return codes


def _number_codes(names: list[str]) -> list[str] | None:
    numbers = [[int(n) for n in _NUMBER.findall(name)] for name in names]
    counts = {len(row) for row in numbers}
    if len(counts) != 1 or 0 in counts:
        return None
    width = counts.pop()
    if len(names) == 1:
        varying = [0] if width == 1 else []
    else:
        varying = [i for i in range(width) if len({row[i] for row in numbers}) > 1]
    if len(varying) != 1:
        return None
    return [f"e{row[varying[0]]:02d}" for row in numbers]


def media_item_codes(names: list[str]) -> list[str]:
    """A code for each file name, in the same order: the ``sNNeNN`` read in the name when
    every name has one and only one; else the one number that varies from name to name; else
    the order of the names (``e01``, ``e02``...)."""
    for codes in (_season_codes(names), _number_codes(names)):
        if (
            codes is not None
            and len(set(codes)) == len(codes)
            and all(_CODE.fullmatch(c) for c in codes)
        ):
            return codes
    ranks = {name: rank for rank, name in enumerate(sorted(names, key=natural_order), 1)}
    width = max(2, len(str(len(names))))
    return [f"e{ranks[name]:0{width}d}" for name in names]


# -- the private map code -> file -------------------------------------------------------------


@dataclass(frozen=True)
class FileEntry:
    name: str
    bytes: int
    fingerprint: str


FileMap = dict[str, FileEntry]


def files_path(project: Project, source: str) -> Path:
    return paths.private_source_dir(project, source) / FILES_NAME


def load_files(project: Project, source: str) -> FileMap:
    """The map of ``files.json``; empty when it is missing or unreadable (it is made again by
    reading the folder)."""
    try:
        data = json.loads(files_path(project, source).read_text(encoding="utf-8"))
        files = data["files"] if data.get("format") == FILES_FORMAT else {}
        return {
            code: FileEntry(str(item["name"]), int(item["bytes"]), str(item["fingerprint"]))
            for code, item in files.items()
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def save_files(project: Project, source: str, entries: FileMap) -> None:
    body = {
        "format": FILES_FORMAT,
        "files": {code: dataclasses.asdict(entries[code]) for code in sorted(entries)},
    }
    atomic_write_text(files_path(project, source), json.dumps(body, ensure_ascii=False, indent=2))


def _matches(path: Path, wanted: str) -> bool:
    """Whether the file at ``path`` has the fingerprint ``wanted`` (the size is compared first,
    without reading the file); a file that cannot be read matches nothing."""
    size = wanted.split(":", 1)[0]
    try:
        if str(path.stat().st_size) != size:
            return False
        return fingerprint(path) == wanted
    except OSError:
        return False


def locate(project: Project, config: MediaConfig, ref: MediaItemRef) -> Path | None:
    """The file of the media item: by ``files.json``, else by reading the folder again and
    comparing the fingerprints (the map is then written again); None when it is gone."""
    source = config.source(ref.source)
    wanted = config.media_item(ref).fingerprint
    entries = load_files(project, ref.source)
    entry = entries.get(ref.code)
    if entry is not None and _matches(source.folder / entry.name, wanted):
        return source.folder / entry.name
    try:
        candidates = scan_source(source)
    except OSError:
        return None
    for path in candidates:
        if _matches(path, wanted):
            entries[ref.code] = FileEntry(path.name, path.stat().st_size, wanted)
            save_files(project, ref.source, entries)
            return path
    return None


def refresh(
    project: Project, config: MediaConfig, source: str
) -> tuple[MediaConfig, list[str], list[str]]:
    """Read the folder of ``source`` again: return the config with a new media item (no volume)
    for each new file, the new codes, and the codes whose file has gone (their media items are
    kept). ``files.json`` is written again; the config is the caller's to save. An audiobook
    holds the files declared and never grows: no new media item, only the map.

    A fingerprint that cannot be computed raises the media item's error (``guard``)."""
    from fullcast.media import guard

    found = config.source(source)
    if found.kind == "audiobook":
        return config, [], _map_declared(project, found)
    files = scan(found.folder, found.pattern)
    named = media_item_codes([path.name for path in files])
    known = {media_item.fingerprint: media_item.code for media_item in found.media_items}
    entries: FileMap = {}
    new: list[str] = []
    for path, code in zip(files, named, strict=True):
        ref = MediaItemRef(source, code)
        # an error is told under the code the file's name gives (unattached when new)
        told = (
            config if code in known.values() else config.with_media_item(ref, MediaItem(code, ""))
        )
        with guard.guarded(project, told, ref, "fingerprint_failed"):
            print_ = fingerprint(path)
            size = path.stat().st_size
        if print_ in known:  # a known media item, or the same content twice: one media item
            entries.setdefault(known[print_], FileEntry(path.name, size, print_))
            continue
        if code in known.values():  # the name gives the code of another media item
            code = _free_code(set(known.values()))
            ref = MediaItemRef(source, code)
        config = config.with_media_item(ref, MediaItem(code, print_))
        entries[code] = FileEntry(path.name, size, print_)
        new.append(code)
        known[print_] = code
    gone = [e.code for e in found.media_items if e.code not in entries]
    save_files(project, source, entries)
    return config, new, gone


def _map_declared(project: Project, source: Source) -> list[str]:
    """Write ``files.json`` of an audiobook: each media item with the file of its fingerprint
    (several chapters, one file); the codes whose file has gone."""
    wanted = {media_item.fingerprint for media_item in source.media_items}
    present: dict[str, FileEntry] = {}
    for path in scan_source(source):
        try:
            print_, size = fingerprint(path), path.stat().st_size
        except OSError:
            continue  # the media items of a file that cannot be read are told missing
        if print_ in wanted:
            present.setdefault(print_, FileEntry(path.name, size, print_))
    entries = {
        e.code: present[e.fingerprint] for e in source.media_items if e.fingerprint in present
    }
    save_files(project, source.name, entries)
    return [e.code for e in source.media_items if e.code not in entries]


def _free_code(taken: set[str]) -> str:
    number = 1
    while f"e{number:02d}" in taken:
        number += 1
    return f"e{number:02d}"
