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
  ``{"format": 1, "centre": [...], "media_items": {"<source>:<code>": [...]}, "clips": n,
  "kept": m}``.

Flags only: no clip is dropped. The result carries numbers and the output's path. A missing
prints file fails its item alone.

Mode ``groups`` (voices nobody is named for): the clips of each media item clustered by
likeness (``media_math.agglomerate`` under ``link``), the groups of all media items brought
together by their centres (``media_math.merge_across`` under ``centre_link``), the groups of
fewer than ``min_group_units`` clips dissolved, each ``loose`` clip and each clip of a
dissolved group attached to the closest group under ``loose_link`` or left out (no group
left: an empty list), and each group's ``NEAREST_KEPT`` closest centres of ``known``
(``{"<group id>": [centre...]}``; empty path: none). A group is a candidate the owner confirms:
nothing is named here. ``output`` (``groups.json``)::

    {"format": 1, "clusters": [{"centre": [...], "clips": [id...], "distances": [d...],
     "loose": [id...], "media_items": {"<source>:<code>": n}, "nearest": [[id, d]...]}]}

``distances``: of each of ``clips`` to the group's centre, in the same order. Groups by
decreasing size; clips in their order in the request.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.protocol import VoicesDone

CENTRE_FORMAT = 1
GROUPS_FORMAT = 1
# How many known centres each group lists: a part of the groups file's format (the host's
# doubt rule compares the first to the second), not a threshold.
NEAREST_KEPT = 2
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


def _prints(
    ctx: Any, clips: Any, load: Loader, files: dict[str, dict] | None = None
) -> tuple[list[Any], list[Any]]:
    """The whole-clip print and the window prints of each of ``clips``."""
    import numpy as np

    files = {} if files is None else files
    whole, windows = [], []
    for clip in clips:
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

    whole, windows = _prints(ctx, item.clips, load)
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
    media_items = media_math.centres_by(vectors, [c.media_item for c in item.clips])
    record = {
        "format": CENTRE_FORMAT,
        "centre": [round(float(v), 6) for v in centre],
        "media_items": {k: [round(float(v), 6) for v in c] for k, c in media_items.items()},
        "clips": len(item.clips),
        "kept": int(kept.sum()),
    }
    _write_text(ctx.resolve(item.output), "\n".join(lines) + "\n")
    _write_text(ctx.resolve(item.centre), json.dumps(record) + "\n")
    return VoicesDone(item.output, len(item.clips))


def _known(ctx: Any, item: Any) -> dict[str, Any]:
    import numpy as np

    if not item.known:
        return {}
    path = ctx.resolve(item.known)
    if not path.is_file():
        raise _Missing("missing_file", f"{item.known} does not exist")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): np.asarray(v, dtype=np.float64) for k, v in record.items()}
    except (ValueError, AttributeError, TypeError) as exc:
        raise _Missing("failed", f"cannot read {item.known}: {exc}") from exc


def _groups(ctx: Any, params: Any, item: Any, load: Loader) -> VoicesDone:
    import numpy as np

    from fullcast.worker import media_math

    known = _known(ctx, item)
    files: dict[str, dict] = {}
    vectors = np.stack(_prints(ctx, item.clips, load, files)[0])
    short = _prints(ctx, item.loose, load, files)[0]
    media_items = [clip.media_item for clip in item.clips]
    local = np.empty(len(item.clips), dtype=int)  # each clip's group among all media items' groups
    centres = []
    for media_item in dict.fromkeys(media_items):
        rows = np.flatnonzero(np.asarray(media_items) == media_item)
        labels = media_math.agglomerate(vectors[rows], item.link)
        found = media_math.centres_by(vectors[rows], labels.tolist())
        for label in sorted(found):
            local[rows[labels == label]] = len(centres)
            centres.append(found[label])
    across = media_math.merge_across(np.stack(centres), item.centre_link)[local]
    members = sorted((np.flatnonzero(across == g) for g in np.unique(across)),
                     key=lambda rows: (-len(rows), rows[0]))  # fmt: skip
    found = media_math.centres_by(vectors, across.tolist())
    # a group too small is dissolved: its clips are loose ones like the short ones
    dissolved = sorted(int(row) for rows in members if len(rows) < item.min_group_units
                       for row in rows)  # fmt: skip
    members = [rows for rows in members if len(rows) >= item.min_group_units]
    groups = [found[int(across[rows[0]])] for rows in members]
    loose_clips = [*item.loose, *(item.clips[row] for row in dissolved)]
    loose = [*short, *(vectors[row] for row in dissolved)]
    attached = (
        media_math.attach_loose(np.stack(loose), np.stack(groups), item.loose_link)
        if loose and groups
        else [-1] * len(loose)
    )
    clusters = []
    for rank, (rows, centre) in enumerate(zip(members, groups, strict=True)):
        distances = media_math.cosine_distances(vectors[rows], centre)
        counts: dict[str, int] = {}
        for row in rows:
            counts[media_items[row]] = counts.get(media_items[row], 0) + 1
        clusters.append({
            "centre": [round(float(v), 6) for v in centre],
            "clips": [item.clips[row].id for row in rows],
            "distances": [round(float(d), 6) for d in distances],
            "loose": [c.id for c, g in zip(loose_clips, attached, strict=True) if g == rank],
            "media_items": counts,
            "nearest": [[name, round(d, 6)]
                        for name, d in media_math.nearest(centre, known, NEAREST_KEPT)],
        })  # fmt: skip
    record = {"format": GROUPS_FORMAT, "clusters": clusters}
    _write_text(ctx.resolve(item.output), json.dumps(record) + "\n")
    return VoicesDone(item.output, len(item.clips), len(clusters))


def _refusal(ctx: Any, item: Any) -> str:
    """Why ``item`` cannot be served, or an empty string."""
    if item.mode == "row":
        if not item.clips or not item.centre:
            return "a row needs clips and a centre file"
        if not (_inside(ctx, ctx.resolve(item.output)) and _inside(ctx, ctx.resolve(item.centre))):
            return "files to be written outside the project"
        return ""
    if item.mode == "groups":
        if not item.clips:
            return "groups need clips"
        if not item.link > 0:
            return "groups need a link over 0"
        if not item.loose_link > 0:
            return "groups need a loose_link over 0"
        if item.min_group_units < 1:
            return "groups need min_group_units of 1 at least"
        if not item.centre_link > 0:
            return "groups need a centre_link over 0"
        if not _inside(ctx, ctx.resolve(item.output)):
            return "files to be written outside the project"
        return ""
    return f"mode {item.mode!r} is not served"


def media_voices(ctx: Any, params: Any, *, load: Loader | None = None) -> None:
    """Each item in its mode; one ``VoicesDone`` per item written."""
    load = load or _numpy_load
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total, "working")
        refusal = _refusal(ctx, item)
        if refusal:
            ctx.item_error(item.id, "bad_request", refusal)
            continue
        try:
            result = (_row if item.mode == "row" else _groups)(ctx, params, item, load)
        except _Missing as exc:
            ctx.item_error(item.id, exc.code, str(exc))
            continue
        except OSError as exc:
            ctx.item_error(item.id, "failed", f"cannot write {item.output}: {exc}")
            continue
        ctx.result(item.id, result)
    ctx.progress(total, total)
