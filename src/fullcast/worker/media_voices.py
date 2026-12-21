"""The media op ``media_voices``: the clips of one row of the speakers table measured against
the centre of its voice, without the GPU (numpy on files ``media_clips`` already wrote).

Mode ``row``: the centre of the row in two passes (``media_math.two_pass_centre``), each clip's
distance to it, its worst window, and its register relative to the row (the mean of its
reduced deviations of level, pitch and brightness; ``level`` by thirds: the ordinary tone of a
speaker who always shouts is ``mid``). Two files, each through a ``.part`` renamed:

- ``output`` (``row.tsv``): ``clip``, ``distance``, ``worst_window``, ``intensity``, ``level``,
  ``flags`` (comma-separated: ``other_voice`` when the worst window is over the request's
  ``other_voice``, ``far_from_centre`` when the whole clip is over ``far_from_centre``);
- ``centre`` (``centre.json``):
  ``{"format": 1, "centre": [...], "episodes": {"<source>:<code>": [...]}, "clips": n, "kept": m}``.

Flags only: no clip is dropped. The result carries numbers and the output's path. A missing
prints file fails its item alone; mode ``groups`` is not served yet (``bad_request``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.protocol import VoicesDone

CENTRE_FORMAT = 1
COLUMNS = ("clip", "distance", "worst_window", "intensity", "level", "flags")

Loader = Callable[[Path], Any]


def _numpy_load(path: Path) -> dict:
    import numpy as np

    with np.load(path) as prints:
        return {key: prints[key] for key in prints.files}


def _inside(ctx: Any, path: Path) -> bool:
    return path.resolve().is_relative_to(Path(ctx.worker.root).resolve())


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class _Missing(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _prints(ctx: Any, item: Any, load: Loader) -> tuple[list[Any], list[Any]]:
    """The whole-clip print and the window prints of each clip of ``item``."""
    import numpy as np

    files: dict[str, dict] = {}
    whole, windows = [], []
    for clip in item.clips:
        if clip.embeddings not in files:
            path = ctx.resolve(clip.embeddings)
            if not path.is_file():
                raise _Missing("missing_file", f"{clip.embeddings} does not exist")
            files[clip.embeddings] = load(path)
        prints = files[clip.embeddings]
        if clip.id not in prints:
            raise _Missing("failed", f"no voice print for clip {clip.id}")
        whole.append(np.asarray(prints[clip.id], dtype=np.float64))
        windows.append(np.asarray(prints.get(f"{clip.id}#w", np.zeros((0, 0))), dtype=np.float64))
    return whole, windows


def _row(ctx: Any, params: Any, item: Any, load: Loader) -> VoicesDone:
    import numpy as np

    from fullcast.worker import media_math

    whole, windows = _prints(ctx, item, load)
    vectors = np.stack(whole)
    centre, kept = media_math.two_pass_centre(vectors, params.centre_drop)
    distances = media_math.cosine_distances(vectors, centre)
    worst = media_math.worst_windows(windows, centre, vectors)
    intensity = media_math.relative_intensity(
        np.array([c.db for c in item.clips]),
        np.array([c.f0 for c in item.clips]),
        np.array([c.centroid for c in item.clips]),
    )
    levels = media_math.thirds(intensity)
    lines = ["\t".join(COLUMNS)]
    for rank, clip in enumerate(item.clips):
        flags = []
        if worst[rank] > params.other_voice:
            flags.append("other_voice")
        if distances[rank] > params.far_from_centre:
            flags.append("far_from_centre")
        value = float(intensity[rank])
        shown = f"{value:.2f}" if np.isfinite(value) else ""
        lines.append(f"{clip.id}\t{distances[rank]:.3f}\t{worst[rank]:.3f}\t{shown}\t"
                     f"{levels[rank]}\t{','.join(flags)}")  # fmt: skip
    episodes = media_math.centres_by(vectors, [c.episode for c in item.clips])
    record = {
        "format": CENTRE_FORMAT,
        "centre": [round(float(v), 6) for v in centre],
        "episodes": {k: [round(float(v), 6) for v in c] for k, c in episodes.items()},
        "clips": len(item.clips),
        "kept": int(kept.sum()),
    }
    _write_text(ctx.resolve(item.output), "\n".join(lines) + "\n")
    _write_text(ctx.resolve(item.centre), json.dumps(record) + "\n")
    return VoicesDone(item.output, len(item.clips))


def media_voices(ctx: Any, params: Any, *, load: Loader | None = None) -> None:
    """Each item in its mode; one ``VoicesDone`` per item written."""
    load = load or _numpy_load
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total, "working")
        if item.mode != "row":
            ctx.item_error(item.id, "bad_request", f"mode {item.mode!r} is not served")
            continue
        if not item.clips or not item.centre:
            ctx.item_error(item.id, "bad_request", "a row needs clips and a centre file")
            continue
        if not (_inside(ctx, ctx.resolve(item.output)) and _inside(ctx, ctx.resolve(item.centre))):
            ctx.item_error(item.id, "bad_request", "files to be written outside the project")
            continue
        try:
            result = _row(ctx, params, item, load)
        except _Missing as exc:
            ctx.item_error(item.id, exc.code, str(exc))
            continue
        except OSError as exc:
            ctx.item_error(item.id, "failed", f"cannot write {item.output}: {exc}")
            continue
        ctx.result(item.id, result)
    ctx.progress(total, total)
