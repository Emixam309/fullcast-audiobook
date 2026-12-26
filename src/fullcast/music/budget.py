"""The room the music takes on the disk, and what ``fullcast music clean`` may remove.

Kinds (skills/reference/music.md, "Room on the disk"):

- ``mixes``: ``build/chapters/<vol>/<CC>.mix.flac``, ``.mix.json`` and a ``.mix.flac.part``;
- ``decoded``: ``build/music/decoded/``;
- ``listened``: the sounds of the ``transition`` requests, ``review/requests/<id>/media/``;
- ``pending``: the listening sounds waiting for their request, ``build/music/listen/``;
- ``copies``: the passing copies left in ``build/music/sources/`` (its top level only: the
  cues of a media source, in its subfolders, are not copies);
- ``relisten``: the extracts to hear again, ``build/music/relisten/<vol>/``.

``mixes`` and ``relisten`` are counted for one volume when one is given; the others belong to
the whole work. Only what the tool can make again is ever removable: never a file of
``review/`` or ``music/``, never a voice chapter or its timeline, never the decoding of a
track that a plan or the register of transitions names.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.project import Project

MIX_BYTES_PER_HOUR = 450_000_000  # a stereo 16-bit FLAC mix: 0.45 GB per hour (estimate)
KINDS = ("mixes", "decoded", "listened", "pending", "copies", "relisten")
_TRACK_ID = re.compile(r"t\d+")
_MIX_SUFFIXES = (".mix.flac", ".mix.json", ".mix.flac.part")


def size_text(count: float) -> str:
    """A number of bytes as people read it (``1.4 GB``)."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6)):
        if count >= scale:
            return f"{count / scale:.1f} {unit}"
    return f"{count / 1e3:.1f} kB"


def estimate_mix_bytes(seconds: float) -> int:
    """The room a mix of ``seconds`` takes (``MIX_BYTES_PER_HOUR``)."""
    return round(seconds / 3600 * MIX_BYTES_PER_HOUR)


def free_bytes(project: Project) -> int:
    return shutil.disk_usage(project.root).free


def _files(folder: Path, recursive: bool = True) -> list[Path]:
    if not folder.is_dir():
        return []
    found = folder.rglob("*") if recursive else folder.iterdir()
    return sorted(p for p in found if p.is_file())


def _volumes(project: Project, volume: str | None) -> list[Path]:
    root = project.root / "build" / "chapters"
    if volume is not None:
        return [root / volume]
    return sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def _mixes(project: Project, volume: str | None) -> list[Path]:
    return [p for folder in _volumes(project, volume) for p in _files(folder, recursive=False)
            if p.name.endswith(_MIX_SUFFIXES)]  # fmt: skip


def _relisten(project: Project, volume: str | None) -> list[Path]:
    root = project.root / paths.BUILD_DIR / "relisten"
    return _files(root / volume if volume is not None else root)


def _requests(project: Project) -> list[tuple[Path, dict[str, Any]]]:
    """The requests of the review folder, each with its ``request.json`` read."""
    root = project.root / "review" / "requests"
    found = []
    for folder in sorted(root.iterdir()) if root.is_dir() else ():
        try:
            data = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            found.append((folder, data))
    return found


def _listened(project: Project) -> list[Path]:
    return [p for folder, data in _requests(project) if data.get("kind") == "transition"
            for p in _files(folder / "media")]  # fmt: skip


def _copied_sources(project: Project) -> set[str]:
    """The project paths of the sounds a request has copied: a variant's ``source`` whose
    copy, ``<request>/media/<file>``, is really there. A ``source`` alone proves no copy (a
    ``transition`` request keeps its items as they are, without copying)."""
    found: set[str] = set()
    for folder, data in _requests(project):
        for item in data.get("items") or ():
            for variant in item.get("variants") or () if isinstance(item, dict) else ():
                if not (
                    isinstance(variant, dict)
                    and isinstance(variant.get("source"), str)
                    and isinstance(variant.get("file"), str)
                    and variant["file"]
                ):
                    continue  # fmt: skip
                copy = folder / "media" / variant["file"]
                if copy.is_file() and copy.parent == folder / "media":
                    found.add(variant["source"])
    return found


def _track_ids(value: Any, found: set[str]) -> None:
    if isinstance(value, str):
        if _TRACK_ID.fullmatch(value):
            found.add(value)
    elif isinstance(value, dict):
        for item in value.values():
            _track_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            _track_ids(item, found)


def cited_tracks(project: Project) -> set[str]:
    """Every track id a plan (of any volume) names, and every track of an entry of the
    register, whatever its state: a decided one (``registry.decided_tracks``) and one still
    proposed, whose sound is made from that decoding. A file that cannot be read keeps every
    decoding: nothing is removable then."""
    from fullcast.music.paths import MusicError
    from fullcast.music.registry import decided_tracks, load_registry

    found: set[str] = set()
    files = _files(paths.music_dir(project) / "plans")
    for path in [p for p in files if p.suffix == ".json"]:
        try:
            _track_ids(json.loads(path.read_text(encoding="utf-8")), found)
        except (OSError, json.JSONDecodeError):
            found.add("*")
    try:
        registry = load_registry(project)
        found |= decided_tracks(registry)
        found |= {t for e in registry.entries for t in (e.track, e.to_track) if t is not None}
    except MusicError:
        found.add("*")
    return found


def _kinds(project: Project, volume: str | None) -> dict[str, list[Path]]:
    build = project.root / paths.BUILD_DIR
    return {
        "mixes": _mixes(project, volume),
        "decoded": _files(build / "decoded"),
        "listened": _listened(project),
        "pending": _files(build / "listen"),
        "copies": _files(build / "sources", recursive=False),
        "relisten": _relisten(project, volume),
    }


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def usage(project: Project, volume: str | None = None) -> dict[str, int]:
    """Bytes taken, by kind (module docstring)."""
    return {kind: sum(_size(p) for p in found) for kind, found in _kinds(project, volume).items()}


def removable(
    project: Project, volume: str | None, *, mixes: bool, decoded: bool, listen: bool
) -> list[tuple[Path, int]]:
    """What ``fullcast music clean`` would remove, with each file's size: ``mixes``, the mixes
    and the extracts of ``volume`` (of every volume without one); ``decoded``, the decodings of
    the tracks no plan nor the register names; ``listen``, the listening sounds a request has
    already copied and the passing copies left over."""
    kinds = _kinds(project, volume)
    chosen: list[Path] = []
    if mixes:
        chosen += kinds["mixes"] + kinds["relisten"]
    if decoded:
        cited = cited_tracks(project)
        if "*" not in cited:
            chosen += [p for p in kinds["decoded"] if p.name.split(".")[0] not in cited]
    if listen:
        copied = _copied_sources(project)
        chosen += [p for p in kinds["pending"] if paths.relative(project, p) in copied]
        chosen += kinds["copies"]
    return [(p, _size(p)) for p in chosen]
