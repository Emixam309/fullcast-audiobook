"""``music/library.json``: the tracks of a work, known by their content.

Each track has an id (``t0012``) given at import, in order, never reused nor renumbered
(``next`` keeps the following number). ``files[0]`` is the file decoded; it never changes
content in silence: other content at its path is a new track, and the old one is reported
missing. A file with the same SHA-256 as a known file joins its ``files``; a moved file is found
by its content and keeps its id. ``title``, ``album``, ``seconds``, ``codec`` (``music_probe``),
``decoded`` and ``same_as`` are left out of the file until they are known.

Every write goes through ``update_library``, under ``music/.lock``.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from fullcast import filememo
from fullcast.music import paths
from fullcast.music.lock import music_lock
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
AUDIO_SUFFIXES = (".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aiff", ".wma")
_ID_RE = re.compile(r"t\d+")
_SHA_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class TrackFile:
    path: str  # absolute, with forward slashes
    sha256: str
    size: int


@dataclass(frozen=True)
class Decoded:
    """The canonical decoding: FLAC, 48 kHz, stereo, 16-bit integers; ``pcm_sha256`` is the
    SHA-256 of its interleaved little-endian samples, never of the file's bytes."""

    rate: int
    channels: int
    bits: int
    samples: int
    pcm_sha256: str


@dataclass(frozen=True)
class Track:
    id: str
    name: str  # the file name at import
    folder: str  # the name of its folder at import
    files: tuple[TrackFile, ...]
    title: str | None = None
    album: str | None = None
    seconds: float | None = None
    codec: str | None = None
    decoded: Decoded | None = None
    same_as: str | None = None


@dataclass(frozen=True)
class Library:
    tracks: tuple[Track, ...]
    next: int

    def get(self, track_id: str) -> Track:
        for track in self.tracks:
            if track.id == track_id:
                return track
        shown = track_id if _ID_RE.fullmatch(track_id) else "of that id"
        raise MusicError(f"no track {shown} in the catalogue (music/library.json)")

    def by_sha256(self, sha256: str) -> Track | None:
        for track in self.tracks:
            if any(f.sha256 == sha256 for f in track.files):
                return track
        return None


def _track_id(number: int) -> str:
    return f"t{number:04d}"


# -- adding files --------------------------------------------------------------------------


@dataclass(frozen=True)
class Added:
    """What ``add_file`` did with a file: ``known`` (nothing), ``joined`` (another file of a
    known track), ``moved`` (a known file at a new path), ``new`` (a new track). ``displaced``:
    a track whose file at that path held other content (that track is now missing a file)."""

    kind: str
    track: str
    displaced: str | None = None


def add_files(
    library: Library, found: Sequence[TrackFile], *, exists: Callable[[str], bool]
) -> tuple[Library, list[Added]]:
    """``library`` with each of ``found`` (an absolute path, its SHA-256 and size) taken in,
    in order, and what was done with each. ``exists`` says whether a known path is still
    there: a known file whose path is gone and whose content turns up elsewhere has moved.
    The paths and contents are indexed once per call."""
    tracks = {t.id: t for t in library.tracks}
    at_path: dict[str, list[tuple[str, str]]] = {}  # path -> (track id, sha256) of its files
    owner_of: dict[str, str] = {}  # sha256 -> track id
    for track in library.tracks:
        for file in track.files:
            at_path.setdefault(file.path, []).append((track.id, file.sha256))
            owner_of.setdefault(file.sha256, track.id)
    number = library.next
    outcomes = []
    for entry in found:
        here = at_path.setdefault(entry.path, [])
        same = next((tid for tid, sha in here if sha == entry.sha256), None)
        if same is not None:
            outcomes.append(Added("known", same))
            continue
        displaced = here[0][0] if here else None
        owner = owner_of.get(entry.sha256)
        if owner is None:
            owner = _track_id(number)
            number += 1
            path = PurePosixPath(entry.path)
            tracks[owner] = Track(owner, path.name, path.parent.name, (entry,))
            owner_of[entry.sha256] = owner
            kind = "new"
        else:
            known = tracks[owner]
            gone = next((i for i, f in enumerate(known.files)
                         if f.sha256 == entry.sha256 and not exists(f.path)), None)  # fmt: skip
            if gone is None:
                files, kind = (*known.files, entry), "joined"
            else:
                old = known.files[gone]
                at_path[old.path].remove((owner, old.sha256))
                files = (*known.files[:gone], replace(old, path=entry.path),
                         *known.files[gone + 1 :])  # fmt: skip
                kind = "moved"
            tracks[owner] = replace(known, files=files)
        here.append((owner, entry.sha256))
        outcomes.append(Added(kind, owner, displaced))
    return Library(tuple(tracks.values()), number), outcomes


def add_file(
    library: Library, found: TrackFile, *, exists: Callable[[str], bool]
) -> tuple[Library, Added]:
    """``add_files`` for one file."""
    library, (outcome,) = add_files(library, [found], exists=exists)
    return library, outcome


def replace_track(library: Library, track: Track) -> Library:
    """``library`` with the track of the same id replaced by ``track``."""
    library.get(track.id)
    tracks = tuple(track if t.id == track.id else t for t in library.tracks)
    return replace(library, tracks=tracks)


def group(
    library: Library, track_id: str, sheets: Mapping[str, Any] | None = None
) -> frozenset[str]:
    """``track_id`` and every track linked to it by ``same_as``, either way, step by step.
    With the sheets (``sheets.load_sheets``), the links the owner declared in a sheet's
    ``same_as`` count too, and a link a sheet refuses (``distinct_from``, either side) does
    not."""
    library.get(track_id)
    sheets = sheets or {}
    known = {t.id for t in library.tracks}
    pairs = [(t.id, t.same_as) for t in library.tracks if t.same_as is not None]
    pairs += [(stem, other) for stem, sheet in sheets.items() if stem in known
              for other in sheet.same_as if other in known and other != stem]  # fmt: skip
    links: dict[str, set[str]] = {}
    for one, other in pairs:
        refused = (one in getattr(sheets.get(other), "distinct_from", ())
                   or other in getattr(sheets.get(one), "distinct_from", ()))  # fmt: skip
        if not refused:
            links.setdefault(one, set()).add(other)
            links.setdefault(other, set()).add(one)
    found, todo = {track_id}, [track_id]
    while todo:
        for other in links.get(todo.pop(), ()):
            if other not in found:
                found.add(other)
                todo.append(other)
    return frozenset(found)


# -- reading and writing -------------------------------------------------------------------

_TOP_KEYS = ("format", "next", "tracks")
_TRACK_KEYS = ("id", "name", "folder", "files", "title", "album", "seconds", "codec", "decoded",
               "same_as")  # fmt: skip
_FILE_KEYS = ("path", "sha256", "size")
_DECODED_KEYS = ("rate", "channels", "bits", "samples", "pcm_sha256")


def _unknown(table: dict, allowed: tuple[str, ...], where: str) -> list[str]:
    return [f"{where} {key}: unknown key; allowed: {', '.join(allowed)}"
            for key in table if key not in allowed]  # fmt: skip


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _files(value: object, where: str, problems: list[str]) -> tuple[TrackFile, ...]:
    if not isinstance(value, list) or not value:
        problems.append(f"{where} files: expected a non-empty list")
        return ()
    found = []
    for number, table in enumerate(value):
        at = f"{where} files[{number}]"
        if not isinstance(table, dict):
            problems.append(f"{at}: expected a table")
            continue
        problems.extend(_unknown(table, _FILE_KEYS, at))
        bad = len(problems)
        if not _text(table.get("path")):
            problems.append(f"{at} path: expected a path")
        if not (isinstance(table.get("sha256"), str) and _SHA_RE.fullmatch(table["sha256"])):
            problems.append(f"{at} sha256: expected 64 lowercase hexadecimal digits")
        if not _count(table.get("size")):
            problems.append(f"{at} size: expected an integer >= 0")
        if len(problems) == bad:
            found.append(TrackFile(table["path"], table["sha256"], table["size"]))
    return tuple(found)


def _decoded(value: object, where: str, problems: list[str]) -> Decoded | None:
    if not isinstance(value, dict):
        problems.append(f"{where} decoded: expected a table")
        return None
    problems.extend(_unknown(value, _DECODED_KEYS, f"{where} decoded"))
    bad = len(problems)
    for key in ("rate", "channels", "bits", "samples"):
        if not _count(value.get(key)):
            problems.append(f"{where} decoded {key}: expected an integer >= 0")
    sha = value.get("pcm_sha256")
    if not (isinstance(sha, str) and _SHA_RE.fullmatch(sha)):
        problems.append(f"{where} decoded pcm_sha256: expected 64 lowercase hexadecimal digits")
    if len(problems) > bad:
        return None
    return Decoded(**{key: value[key] for key in _DECODED_KEYS})


def _track(table: dict, number: int, problems: list[str]) -> Track | None:
    where = f"tracks[{number}]"
    problems.extend(_unknown(table, _TRACK_KEYS, where))
    bad = len(problems)
    if not (isinstance(table.get("id"), str) and _ID_RE.fullmatch(table["id"])):
        shown = json.dumps(table.get("id"), ensure_ascii=False)[:40]
        problems.append(f"{where} id: expected a track id such as t0012, not {shown}")
    else:
        where = f"tracks[{number}] ({table['id']})"
    if not _text(table.get("name")):
        problems.append(f"{where} name: expected a non-empty string")
    if not isinstance(table.get("folder"), str):
        problems.append(f"{where} folder: expected a string")
    for key in ("title", "album", "codec"):
        if key in table and not isinstance(table[key], str):
            problems.append(f"{where} {key}: expected a string")
    seconds = table.get("seconds")
    if "seconds" in table and not (
        isinstance(seconds, int | float) and not isinstance(seconds, bool)
        and math.isfinite(seconds) and seconds >= 0
    ):  # fmt: skip
        problems.append(f"{where} seconds: expected a number >= 0")
    if "same_as" in table and not (
        isinstance(table["same_as"], str) and _ID_RE.fullmatch(table["same_as"])
    ):
        problems.append(f"{where} same_as: expected a track id such as t0012")
    files = _files(table.get("files"), where, problems)
    decoded = _decoded(table["decoded"], where, problems) if "decoded" in table else None
    if len(problems) > bad:
        return None
    return Track(
        id=table["id"], name=table["name"], folder=table["folder"], files=files,
        title=table.get("title"), album=table.get("album"),
        seconds=None if seconds is None else float(seconds), codec=table.get("codec"),
        decoded=decoded, same_as=table.get("same_as"),
    )  # fmt: skip


def _links(tracks: list[Track], next_number: int, problems: list[str]) -> None:
    """Ids unique and below ``next``, ``same_as`` naming another known track, each SHA-256
    in one track only."""
    ids = {t.id for t in tracks}
    seen: set[str] = set()
    owner: dict[str, str] = {}
    for track in tracks:
        if track.id in seen:
            problems.append(f"{track.id}: id given twice")
        seen.add(track.id)
        if int(track.id[1:]) >= next_number:
            problems.append(f"{track.id}: id not below next ({next_number})")
        if track.same_as is not None and (track.same_as not in ids or track.same_as == track.id):
            problems.append(f"{track.id} same_as: {track.same_as} is not another known track")
        for file in track.files:
            first = owner.setdefault(file.sha256, track.id)
            if first != track.id:
                problems.append(f"{track.id}: a file has the content of a file of {first}")


def _parse(data: object, problems: list[str]) -> Library:
    if not isinstance(data, dict):
        problems.append("expected a JSON object")
        return Library((), 1)
    problems.extend(_unknown(data, _TOP_KEYS, "top level"))
    if type(data.get("format")) is not int or data["format"] != FORMAT:
        problems.append(f"format: expected {FORMAT}")
    next_number = data.get("next")
    if not _count(next_number) or next_number < 1:
        problems.append("next: expected an integer >= 1")
        next_number = 1
    tables = data.get("tracks")
    if not isinstance(tables, list):
        problems.append("tracks: expected a list")
        tables = []
    tracks = []
    for number, table in enumerate(tables):
        if not isinstance(table, dict):
            problems.append(f"tracks[{number}]: expected a table")
            continue
        track = _track(table, number, problems)
        if track is not None:
            tracks.append(track)
    _links(tracks, next_number, problems)
    return Library(tuple(tracks), next_number)


def load_library(project: Project) -> Library:
    """``music/library.json`` read and checked (an empty library while there is none);
    ``MusicError`` names every fault of the file. A project without ``music/`` is refused
    (``paths.require_music``)."""
    path = paths.library_path(project)
    return filememo.read("music library", path, lambda: _library_at(project, path))


def _library_at(project: Project, path: Path) -> Library:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        try:
            paths.require_music(project)  # a bare project: the one message, never an empty one
        except MusicError as refused:
            raise refused from None
        return Library((), 1)
    except UnicodeDecodeError:
        raise MusicError("{path}: not UTF-8 text", project=project, path=path) from None
    try:
        data = json.loads(text)
    except ValueError as error:
        raise MusicError(
            "{path}: not valid JSON", [str(error)], project=project, path=path
        ) from None
    problems: list[str] = []
    library = _parse(data, problems)
    if problems:
        raise MusicError(
            "{path}: {count} problem(s)", problems, project=project, path=path,
            count=len(problems),
        )  # fmt: skip
    return library


def _track_data(track: Track) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": track.id,
        "name": track.name,
        "folder": track.folder,
        "files": [{"path": f.path, "sha256": f.sha256, "size": f.size} for f in track.files],
    }
    for key in ("title", "album", "seconds", "codec"):
        if getattr(track, key) is not None:
            data[key] = getattr(track, key)
    if track.decoded is not None:
        data["decoded"] = {key: getattr(track.decoded, key) for key in _DECODED_KEYS}
    if track.same_as is not None:
        data["same_as"] = track.same_as
    return data


def _text_of(library: Library) -> str:
    data = {"format": FORMAT, "next": library.next,
            "tracks": [_track_data(t) for t in library.tracks]}  # fmt: skip
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def update_library(project: Project, change: Callable[[Library], Library]) -> Library:
    """Take ``music/.lock`` (once), read the library again, apply ``change`` and write the
    result (only when it differs). Returns the library as written. ``change`` is pure: it
    takes no lock and starts no worker op. A project without ``music/`` is refused, and
    nothing is made."""
    with music_lock(project):  # refuses a project without music/, making nothing
        library = load_library(project)
        changed = change(library)
        if changed != library:
            text = _text_of(changed)
            problems: list[str] = []
            _parse(json.loads(text), problems)
            if problems:  # a change that would make a file no reader takes: refused
                raise MusicError(
                    "the change of the catalogue is refused: {count} problem(s)", problems,
                    project=project, count=len(problems),
                )  # fmt: skip
            atomic_write_text(paths.library_path(project), text)
        return changed
