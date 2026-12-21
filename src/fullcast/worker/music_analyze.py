"""The ``music_analyze`` op: the form of a track (no GPU, no model).

Each item is a track's canonical decoding, inside the project; its samples must still have the
item's ``pcm_sha256`` (else ``stale_input``). The beats come, in this order, from the sheet's
hand-made ``grid`` (mode ``manual``), from the structure file of the structure model or else
the beats file of the beats model (``full``), or from librosa's onset tracker, without
downbeats (``degraded``). With a structure file, its segments are written in the analysis, each
bound between two segments put on the nearest downbeat of the analysis's own bars within
``analysis.SEGMENT_TO_DOWNBEAT_S``. The form itself is
``music_form.analyze``. The analysis is written at ``output``, under
``build/music/analysis/``: the host reads it and copies it to ``music/analysis/``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.music.analysis import (
    ANALYZER,
    grid_beats,
    read_beats_file,
    read_structure_file,
    snap_segments,
    to_samples,
)
from fullcast.worker import music_form, music_io
from fullcast.worker.music_beats import tempo
from fullcast.worker.music_files import RATE, OutsideRoot, confined, pcm_sha256
from fullcast.worker.protocol import MusicAnalyzed


def beats_for(
    item: Any,
    *,
    fallback: Callable[[Path], list[float]] = music_io.onset_beats,
    resolve: Callable[[str], Path] = Path,
) -> music_form.Beats:
    """The beats of ``item``: its grid, else its structure file when it holds beats and
    downbeats, else its beats file when it does, else the fallback on its decoding.
    ``resolve`` turns an item's path into a file of the worker."""
    if item.grid:
        beats, downbeats, bpm = grid_beats(item.grid, RATE)
        return music_form.Beats(tuple(beats), tuple(downbeats), bpm, "manual")
    structure = _structure(item, resolve)
    if structure is not None and structure.usable:
        return music_form.Beats(structure.beats, structure.downbeats, structure.bpm, "full")
    measured = _measured(item, resolve)
    if measured is not None and measured.usable:
        return music_form.Beats(tuple(to_samples(measured.beats, RATE)),
                                tuple(to_samples(measured.downbeats, RATE)), measured.bpm,
                                "full")  # fmt: skip
    found = fallback(resolve(item.source))
    return music_form.Beats(tuple(to_samples(found, RATE)), (), tempo(found), "degraded")


def _measured(item: Any, resolve: Callable[[str], Path]) -> Any:
    return read_beats_file(resolve(item.beats), item.pcm_sha256) if item.beats else None


def _structure(item: Any, resolve: Callable[[str], Path]) -> Any:
    if not getattr(item, "structure", ""):
        return None
    return read_structure_file(resolve(item.structure), item.pcm_sha256)


def degraded_reason(item: Any, resolve: Callable[[str], Path] = Path) -> str:
    """Why ``item`` is analysed without bars: a model ran and found no pulse (``no_beats``),
    or none was run (``no_model``)."""
    ran = _measured(item, resolve) is not None or _structure(item, resolve) is not None
    return "no_beats" if ran else "no_model"


def _write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    partial.write_text(json.dumps(document, indent=1), encoding="utf-8")
    os.replace(partial, path)


def music_analyze(
    ctx: Any,
    params: Any,
    *,
    read: Callable[[Path], np.ndarray] = music_io.read_pcm16,
    fallback: Callable[[Path], list[float]] = music_io.onset_beats,
) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source, output = confined(ctx, item.source), confined(ctx, item.output)
            for given in (item.beats, item.structure):
                if given:
                    confined(ctx, given)
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            samples = read(source)
            digest = pcm_sha256(samples)
            if digest != item.pcm_sha256:
                ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                continue
            beats = beats_for(item, fallback=fallback, resolve=lambda p: confined(ctx, p))
            form = music_form.analyze(samples, RATE, beats)
        except Exception as exc:  # noqa: BLE001 - one track that cannot be analysed
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}: {exc}")
            continue
        analyzer = {"name": ANALYZER[0], "version": ANALYZER[1], "mode": beats.mode}
        document = {"format": 1, "track": item.id, "pcm_sha256": digest, "analyzer": analyzer,
                    **form}  # fmt: skip
        if beats.mode == "degraded":
            document["degraded"] = degraded_reason(item, lambda p: confined(ctx, p))
        structure = _structure(item, lambda p: confined(ctx, p))
        if structure is not None:
            document["segments"] = snap_segments(structure.segments, beats.downbeats, RATE)
        _write_json(output, document)
        ctx.result(item.id, MusicAnalyzed(item.output, beats.mode, form["bpm"],
                                          len(form["sections"]), len(form["silences"]),
                                          len(form["repeats"]), form["uniform"]))  # fmt: skip
    ctx.progress(total, total)
