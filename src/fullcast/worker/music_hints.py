"""The ``music_hints`` op: what can be measured of a track without any model (no GPU).

For each item, from its canonical decoding (its samples must still have the item's
``pcm_sha256``, else ``stale_input``): the integrated loudness (ITU-R BS.1770) and the attacks
per second, how strong the track is; from the chroma of its first minute
(``music_fingerprint``), the tracks among the ``known`` ones and the other items whose
correlation is ``CHROMA_MIN`` or more, which may be the same melody. All raw measures: what the
owner already said of a pair is the host's to apply.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.music_files import RATE, OutsideRoot, confined, pcm_sha256
from fullcast.worker.music_fingerprint import CHROMA_MIN, correlation
from fullcast.worker.music_loudness import integrated_loudness
from fullcast.worker.protocol import MusicChromaMatch, MusicHinted


def _chroma(ctx: Any, path: str) -> np.ndarray | None:
    """The chroma at ``path``; None for "" or a file that is gone."""
    found = confined(ctx, path) if path else None
    return np.load(found) if found is not None and found.is_file() else None


def _close(own: np.ndarray, ident: str, tones: dict) -> tuple[MusicChromaMatch, ...]:
    found = ((correlation(own, tone), other) for other, tone in tones.items() if other != ident)
    return tuple(MusicChromaMatch(other, round(r, 4))
                 for r, other in sorted(found, key=lambda x: (-x[0], x[1]))
                 if r >= CHROMA_MIN)  # fmt: skip


def music_hints(
    ctx: Any,
    params: Any,
    *,
    read: Callable[[Path], np.ndarray] = music_io.read_pcm16,
    onsets: Callable[[Path], list[float]] = music_io.onset_times,
) -> None:
    given = [(k.id, k.path) for k in params.known] + [(i.id, i.chroma) for i in params.items]
    tones = {ident: tone for ident, path in given if (tone := _chroma(ctx, path)) is not None}
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source = confined(ctx, item.source)
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            samples = read(source)
            if pcm_sha256(samples) != item.pcm_sha256:
                ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                continue
            lufs = integrated_loudness(samples.astype(np.float32) / 32768.0, RATE)
            attacks = len(onsets(source)) / max(len(samples) / RATE, 1e-9)
        except Exception as exc:  # noqa: BLE001 - one track that cannot be measured
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}: {exc}")
            continue
        own = tones.get(item.id)
        twins = None if own is None else _close(own, item.id, tones)
        loudness = round(lufs, 2) if math.isfinite(lufs) else None  # JSON has no infinity
        ctx.result(item.id, MusicHinted(round(attacks, 2), loudness, twins))
    ctx.progress(total, total)
