"""Sung or not: a proposal for each track, from its voice separated (skills/reference/music.md).

The track's decoding is separated whole, in one item, by ``separate`` (on the GPU); its
voice goes under ``build/music/vocals/tmp/``. The worker's ``music_vocals`` then measures,
frame by frame (0.25 s), whether the voice stands close to the track; the share of such frames
(``voice_share``) makes the track proposed sung above ``SUNG_SHARE``, and the runs of
frames without it, of ``VOCAL_FREE_MIN_S`` or more, are its passages without singing
(``vocal_free``).

The voice of each track proposed sung is then transcribed, in the same session, to count the
words heard on it (``words``: how many Whisper is half sure of or more, and the language it
detected): a choir or an instrument that passes for a voice has next to none. The words
themselves are never written nor printed: only their number is asked for, and they may be those
of a song of the work. The separated sounds are removed at the end.

These are proposals: ``build/music/vocals/<track>.json``. Nothing is written in a sheet nor in
``bookends.toml``; the owner copies what they keep. What is printed holds ids and numbers only.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.music import paths
from fullcast.music.library import load_library
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

# Proposed sung above this share of sung frames. Set with the older rule (blocks of 1 s, voice
# within 8 dB of the track): provisional.
SUNG_SHARE = 0.05
VOCAL_FREE_MIN_S = 2.0  # a passage without singing shorter than this is not given
SEPARATOR = "htdemucs"
WORD_MIN_PROBABILITY = 0.5  # a word counted: Whisper gives it at least this
FORMAT = 1


def proposal_path(project: Project, track: str) -> Path:
    return project.root / paths.BUILD_DIR / "vocals" / f"{track}.json"


def _tmp_dir(project: Project) -> Path:
    return project.root / paths.BUILD_DIR / "vocals" / "tmp"


def load_proposal(project: Project, track: str) -> dict | None:
    path = proposal_path(project, track)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def propose(
    project: Project,
    open_session: SessionFactory,
    tracks: Sequence[str],
    *,
    out: Callable[[str], Any],
) -> dict[str, bool]:
    """Propose sung or not for ``tracks`` (module docstring); a track whose proposal is of its
    current decoding is left as it is (a sung one without ``words`` is measured again).
    Returns, by track measured, whether it is sung."""
    from fullcast.music.decoding import ensure_decoded
    from fullcast.worker.protocol import MusicVocalsItem, SeparateItem

    paths.require_music(project)
    library = load_library(project)
    wanted = [library.get(t).id for t in dict.fromkeys(tracks)]
    decoded = ensure_decoded(project, open_session, wanted, out=out)
    todo = []
    for track in wanted:
        if track not in decoded:
            continue
        known = load_proposal(project, track)
        if (
            known is None
            or known.get("pcm_sha256") != decoded[track].pcm_sha256
            or (known["sung"] and "words" not in known)
        ):
            todo.append(track)
    result: dict[str, bool] = {}
    proposals: dict[str, dict] = {}
    if not todo:
        return result
    tmp = _tmp_dir(project)
    tmp.mkdir(parents=True, exist_ok=True)

    def voice(track: str) -> Path:
        return tmp / f"{track}.voice.flac"

    try:
        separated = []
        with open_session(project, NO_VOLUME) as session:
            items = [SeparateItem(t, str(paths.decoded_path(project, t)), 0.0,
                                  decoded[t].samples / decoded[t].rate,
                                  str(voice(t)), str(tmp / f"{t}.rest.flac"))
                     for t in todo]  # fmt: skip
            for done in session.separate(items, separator=SEPARATOR):
                if done.ok:
                    separated.append(done.item)
                else:
                    out(f"{done.item}: not separated ({done.error_code})")
            measures = [
                MusicVocalsItem(t, str(paths.decoded_path(project, t)), str(voice(t)))
                for t in separated
            ]
            for done in session.music_vocals(measures):
                if not done.ok:
                    out(f"{done.item}: not measured ({done.error_code})")
                    continue
                sung = done.data.voice_share > SUNG_SHARE
                free = [[r.start, r.end] for r in done.data.vocal_free
                        if r.end - r.start >= VOCAL_FREE_MIN_S]  # fmt: skip
                proposal = {"format": FORMAT, "track": done.item,
                            "pcm_sha256": decoded[done.item].pcm_sha256, "sung": sung,
                            "voice_share": done.data.voice_share, "vocal_free": free}  # fmt: skip
                _write(project, proposal)  # before the words: a stop then loses only them
                proposals[done.item] = proposal
                result[done.item] = sung
                said = "sung" if sung else "not sung"
                out(f"{done.item}: {said} (voice {done.data.voice_share:.0%}), "
                    f"{len(free)} passage(s) without singing")  # fmt: skip
            _count_words(project, session, {voice(t): p for t, p in proposals.items()
                                            if p["sung"]}, out)  # fmt: skip
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return result


def _write(project: Project, proposal: dict) -> None:
    path = proposal_path(project, proposal["track"])
    atomic_write_text(path, json.dumps(proposal, indent=1) + "\n")


def _count_words(
    project: Project, session: Any, sung: dict[Path, dict], out: Callable[[str], Any]
) -> None:
    """Add ``words`` to the proposals of ``sung`` (by their separated voice); a transcript is
    counted then dropped."""
    if not sung:
        return
    for done in session.transcribe(list(sung)):
        proposal = sung[done.source]
        if not done.ok:
            out(f"{proposal['track']}: words not measured ({done.error_code})")
            continue
        count = sum(w.probability >= WORD_MIN_PROBABILITY for w in done.data.words)
        _write(project, {**proposal, "words": {"count": count, "language": done.data.language}})
