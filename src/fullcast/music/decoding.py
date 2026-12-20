"""Decoding on first need: a track is decoded the first time something uses it.

The canonical decoding of a track (FLAC, 48 kHz, stereo, 16-bit integers) lives at
``build/music/decoded/<track>.flac``; the catalogue keeps its ``decoded`` entry (format, length,
``pcm_sha256``). Every instant of the music is counted in its samples. It is made from the
track's ``files[0]``, by the worker (``music_decode``), never at ``music add``: only the tracks
that serve are decoded. A decoding is kept while it serves: made again by another ffmpeg, it
might differ.

``files[0]`` never changes in silence: its content is checked against its ``sha256`` before it
is decoded (during the copy for a passing copy, ``staging``), and a file whose content changed
is refused for its track.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.labels import detail_open
from fullcast.music.library import (
    Decoded,
    Library,
    Track,
    load_library,
    replace_track,
    update_library,
)
from fullcast.music.sessions import SessionFactory
from fullcast.music.settings import load_settings
from fullcast.music.staging import copied_sha256, each_batch, mode_of, sha256_of
from fullcast.project import Project


def _with_decodings(library: Library, decodings: dict[str, Decoded]) -> Library:
    for track_id, decoded in decodings.items():
        library = replace_track(library, replace(library.get(track_id), decoded=decoded))
    return library


def ensure_decoded(
    project: Project,
    open_session: SessionFactory,
    tracks: Iterable[str],
    *,
    out: Callable[[str], None],
) -> dict[str, Decoded]:
    """The decodings of ``tracks``, decoding first each one whose file
    ``build/music/decoded/<track>.flac`` is missing or whose ``decoded`` is not in the
    catalogue, by ``staging.each_batch`` (one session per batch, from ``open_session``). The
    catalogue is written once after each batch, never while a file is decoded. A track that
    cannot be decoded is said through ``out`` by its id and its code (its error text only when
    its titles may show) and left out of the result. Nothing to decode: no session opens.

    The contract: a track asked for and absent from the result is a failure already said
    through ``out`` (a copy that cannot be made, a file that cannot be read or whose content
    changed, a decoding that failed), never "nothing to do". A decoding made again because it
    was gone from the disk, whose samples differ from the catalogue's, is said as such. A
    project without ``music/`` is refused (``paths.require_music``)."""
    from fullcast.session import ItemResult
    from fullcast.worker.protocol import MusicDecodeItem

    paths.require_music(project)
    wanted = list(dict.fromkeys(tracks))
    library = load_library(project)
    found: dict[str, Decoded] = {}
    todo: dict[Path, list[Track]] = {}  # files[0] -> the tracks decoded from it
    for track_id in wanted:
        track = library.get(track_id)
        if track.decoded is not None and paths.decoded_path(project, track_id).is_file():
            found[track_id] = track.decoded
        else:
            todo.setdefault(Path(track.files[0].path), []).append(track)
    if not todo:
        return found
    settings = load_settings(project)
    failed: dict[str, ItemResult] = {}
    decoded_now: set[str] = set()

    def work(session: Any, chosen: dict[Path, Path]) -> dict[Path, Any]:
        answers: dict[Path, Any] = {}
        items, origin_of = [], {}
        for origin, read in chosen.items():
            sha = copied_sha256(project, read)
            if sha is None:
                try:
                    sha = sha256_of(origin)
                except OSError:
                    answers[origin] = ItemResult(str(origin), origin, error_code="missing_file",
                                                 error=f"{origin} cannot be read")  # fmt: skip
                    for track in todo[origin]:
                        failed[track.id] = answers[origin]
                    continue
            for track in todo[origin]:
                if track.files[0].sha256 != sha:
                    failed[track.id] = ItemResult(
                        track.id, origin, error_code="stale_input",
                        error=f"{origin} no longer holds the content taken in",
                    )  # fmt: skip
                    continue
                output = paths.decoded_path(project, track.id)
                items.append(MusicDecodeItem(track.id, str(read), str(output)))
                origin_of[track.id] = origin
        done: dict[str, Decoded] = {}
        for result in session.music_decode(items) if items else ():
            origin = origin_of[result.item]
            if result.ok:
                data = result.data
                done[result.item] = Decoded(
                    data.rate, data.channels, data.bits, data.samples, data.pcm_sha256
                )
                failed.pop(result.item, None)
                answers.setdefault(origin, result)
            else:
                failed[result.item] = result
                if result.error_code == "missing_file":  # taken again by its copy (staging)
                    answers[origin] = result
                else:
                    answers.setdefault(origin, result)
        if done:
            update_library(project, lambda library: _with_decodings(library, done))
            found.update(done)
            decoded_now.update(done)
        return answers

    returned = each_batch(project, list(todo), mode_of(settings), open_session, work)
    for origin, waiting in todo.items():  # files work never saw: their copy could not be made
        for track in waiting:
            if track.id not in decoded_now and track.id not in failed:
                said = returned.get(origin)
                if said is None or said.ok:  # a success there is another track's, not this one's
                    said = ItemResult(
                        track.id, origin, error_code="failed", error=f"{origin} was not decoded"
                    )
                failed[track.id] = said
    before = {t.id: t.decoded for ts in todo.values() for t in ts}
    for track_id in wanted:
        if track_id in decoded_now:
            old = before.get(track_id)
            changed = old is not None and old.pcm_sha256 != found[track_id].pcm_sha256
            out(
                f"{track_id}: decoded again: samples changed" if changed else f"{track_id}: decoded"
            )
        elif track_id in failed:
            result = failed[track_id]
            line = f"{track_id}: not decoded ({result.error_code})"
            if detail_open(project, settings, track_id) and result.error:
                line += f": {result.error}"
            out(line)
    return {t: found[t] for t in wanted if t in found}
