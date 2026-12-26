"""The ``music_excerpt`` op: a passage of a sound, as a FLAC file to hear (no GPU).

The passage ``start``-``end`` (seconds) of any sound ffmpeg reads (a media item's track, a
track's decoding), written at its own rate and channels, 16-bit, beside its output then
renamed: no half file is left.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from typing import Any

from fullcast.worker.music_io import DECODE_TIMEOUT_S
from fullcast.worker.protocol import MusicExcerpt


def excerpt(source: Any, output: Any, start: float, end: float) -> None:
    """Write ``source`` from ``start`` to ``end`` at ``output``; raises ``RuntimeError``."""
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f"{output.name}.part")
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t",
            f"{end - start:.3f}", "-i", str(source), "-map", "0:a:0", "-c:a", "flac",
            "-sample_fmt", "s16", "-f", "flac", str(partial)]  # fmt: skip
    try:
        done = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=DECODE_TIMEOUT_S, check=False)  # fmt: skip
        if done.returncode != 0:
            raise RuntimeError(f"ffmpeg ended with code {done.returncode}")
        os.replace(partial, output)
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def music_excerpt(ctx: Any, params: Any, *, cut: Any = excerpt) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            cut(source, ctx.resolve(item.output), item.start, item.end)
        except Exception as exc:  # noqa: BLE001 - one sound that cannot be read
            ctx.item_error(item.id, "failed", f"cannot cut {item.id}: {type(exc).__name__}")
            continue
        ctx.result(item.id, MusicExcerpt(item.output, round(item.end - item.start, 3)))
    ctx.progress(total, total)
