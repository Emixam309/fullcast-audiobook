"""The ``music_moods`` op: the mood of each window of each track, from the windows a scene of
the source was heard under (no GPU).

``known`` holds the windows' prints of every track (``music_instruments``), ``references`` the
windows whose mood is known and its weights, one per group of emotions. The prints are centred
on the mean of all the windows (without it everything sounds alike); then every window, a
reference one too, takes the mean of the moods of its ``NEAREST`` reference windows by the
cosine of their prints, weighted by that cosine (from 0).
"""

from __future__ import annotations

from typing import Any

import numpy as np

from fullcast.worker.music_files import OutsideRoot, confined
from fullcast.worker.protocol import MusicMooded

NEAREST = 15
BLOCK = 512  # windows judged at once: a large library stays small in memory
FLOOR = 1e-6  # windows that sound like no reference still weigh them alike


def music_moods(ctx: Any, params: Any) -> None:
    prints = {}
    for known in params.known:
        try:
            path = confined(ctx, known.path)
        except OutsideRoot:
            continue
        if path.is_file():
            prints[known.id] = np.load(path).astype(np.float32)
    first, at = {}, 0  # the row of each track's first window
    for track, rows in prints.items():
        first[track], at = at, at + len(rows)
    refs = [r for r in params.references if r.track in prints and r.window < len(prints[r.track])]
    if refs:
        every = np.concatenate(list(prints.values()))
        every -= every.mean(axis=0)
        every /= np.linalg.norm(every, axis=1, keepdims=True) + 1e-9
        known_rows = every[[first[r.track] + r.window for r in refs]]
        weights = np.asarray([r.weights for r in refs], dtype=np.float32)
        nearest = min(NEAREST, len(refs))
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        if item.id not in prints or not refs:
            ctx.item_error(item.id, "missing_file", f"{item.id}: no prints to learn from")
            continue
        own = every[first[item.id] : first[item.id] + len(prints[item.id])]
        found = []
        for k in range(0, len(own), BLOCK):
            alike = own[k : k + BLOCK] @ known_rows.T
            best = np.argpartition(-alike, nearest - 1, axis=1)[:, :nearest]
            share = np.maximum(np.take_along_axis(alike, best, 1), 0) + FLOOR
            mood = (weights[best] * share[..., None]).sum(1) / share.sum(1, keepdims=True)
            found += [tuple(round(float(x), 3) for x in row) for row in mood]
        ctx.result(item.id, MusicMooded(tuple(found)))
    ctx.progress(total, total)
