"""The ``music_variants`` op: the same melody in two tracks, in another key, on other
instruments or at another moment (no model, no GPU). The fingerprints and the first-minute
twins miss those.

The melody of a track is its CENS chroma, 2 frames a second (harmony, blind to timbre), each
frame normalized, centred on the track's mean and normalized again: without the centring,
hundreds of tracks sharing their chords look alike. Chords met one instant at a time say
nothing either, so only passages that follow each other count: diagonals of ``DIAGONAL``
frames (8 s) or more whose cosines are over ``SIM``, sought for each of the 12
transpositions. The score of a pair is the smaller of the shares of the two tracks so covered,
in its best transposition; a pair is given from ``VARIANT_MIN``.

The melody is kept in the item's ``melody`` (``.npy``) with, beside it, ``.json`` naming the
decoding it was read from: a track is read once. An item is compared with the ``known``
melodies that are not asked and with the items before it, so each pair is compared once, and
its result is given at once: a stop loses nothing of what was computed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.music_files import OutsideRoot, confined, pcm_sha256, write_atomic
from fullcast.worker.protocol import MusicVariant, MusicVaried

FRAME_S = music_io.CENS_HOP / music_io.ONSET_RATE  # half a second
SIM = 0.7
DIAGONAL = 16  # frames
VARIANT_MIN = 0.3  # the old measure's: 0.46 on a true pair, 0.16 at most on unrelated ones


def melody(cens: np.ndarray) -> np.ndarray:
    """The melody of a track from its chroma (12 rows), as compared."""

    def unit(frames: np.ndarray) -> np.ndarray:
        return frames / (np.linalg.norm(frames, axis=0, keepdims=True) + 1e-9)

    frames = unit(np.asarray(cens, dtype=np.float32))
    return unit(frames - frames.mean(axis=1, keepdims=True)).astype(np.float32)


def _passages(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """Where a diagonal of ``DIAGONAL`` close frames starts, frames of ``a`` by frames of
    ``b``; None without one."""
    close = a.T @ b > SIM
    n, m = close.shape[0] - DIAGONAL + 1, close.shape[1] - DIAGONAL + 1
    starts = close[:n, :m].copy()
    for step in range(1, DIAGONAL):
        starts &= close[step : n + step, step : m + step]
        if not starts.any():
            return None
    return starts


def _longest(starts: np.ndarray) -> tuple[int, int]:
    """The frames of ``a`` and ``b`` where the longest common passage starts."""
    run, more = starts, 1
    while True:
        longer = run[:-1, :-1] & starts[more:, more:]
        if not longer.any():
            break
        run, more = longer, more + 1
    i, j = np.unravel_index(int(run.argmax()), run.shape)
    return int(i), int(j)


def compare(a: np.ndarray, b: np.ndarray) -> tuple[float, int, float, float] | None:
    """The same melody in ``a`` and ``b``: the score, how many semitones (-5 to 6) ``b`` is
    above ``a``, and where the longest common passage starts in each, in seconds; None under
    ``VARIANT_MIN``."""
    if min(a.shape[1], b.shape[1]) < DIAGONAL:
        return None
    best = None
    for up in range(12):
        starts = _passages(np.roll(a, up, axis=0), b)
        if starts is None:
            continue
        covered = []
        for frames, at in zip((a.shape[1], b.shape[1]), np.nonzero(starts), strict=True):
            mark = np.zeros(frames, dtype=bool)
            mark[np.unique(at)[:, None] + np.arange(DIAGONAL)] = True
            covered.append(float(mark.mean()))
        if best is None or min(covered) > best[0]:
            best = (min(covered), up, starts)
    if best is None or best[0] < VARIANT_MIN:
        return None
    score, up, starts = best
    i, j = _longest(starts)
    return score, up if up <= 6 else up - 12, i * FRAME_S, j * FRAME_S


def _kept(path: Path, pcm: str | None = None) -> np.ndarray | None:
    """The melody at ``path``; None without it, or (``pcm`` given) of another decoding."""
    tie = path.with_suffix(".json")
    if not path.is_file():
        return None
    if pcm is not None and (
        not tie.is_file() or json.loads(tie.read_text(encoding="utf-8"))["pcm_sha256"] != pcm
    ):
        return None
    return np.load(path)


def music_variants(
    ctx: Any,
    params: Any,
    *,
    read: Callable[[Path], np.ndarray] = music_io.read_pcm16,
    cens: Callable[[Path], np.ndarray] = music_io.chroma_cens,
) -> None:
    asked = {i.id for i in params.items}
    melodies = {
        k.id: found
        for k in params.known
        if k.id not in asked and (found := _kept(confined(ctx, k.path))) is not None
    }
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source, output = (confined(ctx, p) for p in (item.source, item.melody))
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            own = _kept(output, item.pcm_sha256)
            if own is None:
                if pcm_sha256(read(source)) != item.pcm_sha256:
                    ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                    continue
                own = melody(cens(source))
                write_atomic(output, lambda file, m=own: np.save(file, m))
                tie = json.dumps({"format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256})
                write_atomic(output.with_suffix(".json"),
                             lambda file, t=tie: file.write(t.encode("utf-8")))  # fmt: skip
            found = [(other, compare(own, theirs)) for other, theirs in sorted(melodies.items())]
        except Exception as exc:  # noqa: BLE001 - one track that cannot be measured
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}: {exc}")
            continue
        melodies[item.id] = own
        ctx.result(
            item.id,
            MusicVaried(
                tuple(
                    MusicVariant(other, round(f[0], 3), f[1], f[2], f[3]) for other, f in found if f
                )
            ),
        )
    ctx.progress(total, total)
