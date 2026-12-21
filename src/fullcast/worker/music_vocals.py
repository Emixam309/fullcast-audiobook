"""The ``music_vocals`` op: how much of a track is sung, from its voice separated (no GPU).

``separate`` has written the track's voice (``voice``); ``mix`` is the track itself. Both are
read at ``LEVEL_RATE`` and their RMS levels taken second by second, in dB: ``dv`` for the
voice, ``dm`` for the track. A second is sung when the voice is close to the track
(``dv > dm - VOICE_UNDER_MIX_DB``) and not lost in the track's quiet
(``dv > max(dm) - VOICE_FLOOR_DB``). The op gives the share of sung seconds and the runs of
seconds that are not sung; the host decides what counts as a sung track.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.protocol import MusicSpan, MusicVocals

LEVEL_RATE = 44100  # the rate both sounds are read at
VOICE_UNDER_MIX_DB = 8.0  # a sung second: the voice within this of the track
VOICE_FLOOR_DB = 30.0  # ... and within this of the track's loudest second


def levels_db(samples: np.ndarray, block: int) -> np.ndarray:
    """RMS level in dB of each whole block of ``samples``."""
    n = len(samples) // block
    blocks = samples[: n * block].astype(np.float64).reshape(n, block)
    return 20 * np.log10(np.sqrt(np.mean(blocks**2, axis=1)) + 1e-9)


def sung_seconds(voice: np.ndarray, mix: np.ndarray, rate: int) -> np.ndarray:
    """Whether each second is sung (module docstring)."""
    n = min(len(voice), len(mix))
    dv, dm = levels_db(voice[:n], rate), levels_db(mix[:n], rate)
    if len(dm) == 0:
        return np.zeros(0, dtype=bool)
    return (dv > dm - VOICE_UNDER_MIX_DB) & (dv > dm.max() - VOICE_FLOOR_DB)


def runs_without(sung: np.ndarray) -> list[tuple[float, float]]:
    """The runs of seconds that are not sung, as (from, to) in seconds."""
    runs, start = [], None
    for second, flag in enumerate(sung):
        if not flag and start is None:
            start = second
        elif flag and start is not None:
            runs.append((float(start), float(second)))
            start = None
    if start is not None:
        runs.append((float(start), float(len(sung))))
    return runs


def music_vocals(
    ctx: Any, params: Any, *, read: Callable[..., np.ndarray] = music_io.read_mono
) -> None:
    """For each item, the share of its track that is sung and the runs that are not."""
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        mix, voice = ctx.resolve(item.mix), ctx.resolve(item.voice)
        if not (Path(mix).is_file() and Path(voice).is_file()):
            ctx.item_error(item.id, "missing_file", f"{item.mix} or {item.voice} does not exist")
            continue
        try:
            sung = sung_seconds(read(voice, LEVEL_RATE), read(mix, LEVEL_RATE), LEVEL_RATE)
        except Exception as exc:  # noqa: BLE001 - one sound that cannot be read
            ctx.item_error(item.id, "failed", f"cannot read {item.id}: {type(exc).__name__}")
            continue
        share = float(np.mean(sung)) if len(sung) else 0.0
        free = tuple(MusicSpan(a, b) for a, b in runs_without(sung))
        ctx.result(item.id, MusicVocals(float(len(sung)), round(share, 3), free))
    ctx.progress(total, total)
