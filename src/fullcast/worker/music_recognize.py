"""The ``music_recognize`` op: which tracks play in a media item's sound, and when (no GPU).

The media item's sound (best without its voices) is fingerprinted like a track
(``music_fingerprint.fingerprint``), and every hash is looked up in the fingerprints of all
the tracks at once. Each hit gives a track and a frame offset (track frame minus media item
frame). The media item is then read in windows of ``WINDOW_S`` every ``STEP_S``: a window
votes for its most frequent (track, offset), the offset rounded to ``OFFSET_FRAMES`` frames
(about 0.1 s), and keeps it from ``VOTES_MIN`` votes. Consecutive windows of one track at
a consistent offset merge into one passage.

A passage's bounds are the first and the last media item frame whose hash hit its track at its
offset, inside its windows: a window is 8 s long, the music it found may start anywhere in it.

The tolerant pass (``tolerant=True``) looks for what the strict pass loses: a track low under
the dialogue, or covered by another. In each window it keeps every track with at least
``TOLERANT_VOTES_MIN`` votes, each at its best offset; a passage opens or goes on when the
same track comes back at the same offset in a following window, and only a passage that holds
at least ``TOLERANT_WINDOWS_MIN`` windows is kept (chance does not keep one offset from a
window to the next). Its bounds are refined as the strict pass's. Its passages are marked
``tolerant``: they are hints, to be confirmed by ear. The op leaves out those under
``TOLERANT_MIN_VOTES`` votes and counts them (``left_out_votes`` in the cues file); those on a
strict passage are left out by ``fullcast.music.recognize``, which holds the media item's.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.music_fingerprint import HOP, RATE, fingerprint
from fullcast.worker.protocol import MusicRecognized

WINDOW_S, STEP_S = 8.0, 4.0
VOTES_MIN = 15  # hits of one (track, offset) in a window to keep it
OFFSET_FRAMES = 4  # offsets are counted in bins of 4 frames (about 0.1 s)
SAME_OFFSET_S = 1.0  # two windows of one track within this offset are one passage
TOLERANT_VOTES_MIN = 6  # tolerant pass: hits of one (track, offset) in a window to keep it
TOLERANT_WINDOWS_MIN = 2  # tolerant pass: windows a passage must hold to be kept
# tolerant pass: votes a hint needs. Provisional, from one real media item where wrong hints had a
# median of 7 votes and right ones 14 or more.
TOLERANT_MIN_VOTES = 10
CUES_FORMAT = 1


def _hits(
    prints: np.ndarray, tracks: Mapping[str, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every hash of ``prints`` found in the tracks: (track index, offset in frames = track
    frame minus media item frame, media item frame)."""
    parts = [np.asarray(prints_of, dtype=np.int64).reshape(-1, 2) for prints_of in tracks.values()]
    base_hash = np.concatenate([p[:, 0] for p in parts])
    base_frame = np.concatenate([p[:, 1] for p in parts])
    base_track = np.concatenate([np.full(len(p), i, dtype=np.int64) for i, p in enumerate(parts)])
    order = np.argsort(base_hash, kind="stable")
    base_hash, base_frame, base_track = base_hash[order], base_frame[order], base_track[order]
    left = np.searchsorted(base_hash, prints[:, 0], "left")
    right = np.searchsorted(base_hash, prints[:, 0], "right")
    found = right - left
    if found.sum() == 0:
        empty = np.zeros(0, np.int64)
        return empty, empty, empty
    query = np.repeat(np.arange(len(prints)), found)
    within = np.arange(len(query)) - np.repeat(np.cumsum(found) - found, found)
    at = np.repeat(left, found) + within
    frames = prints[query, 1]
    return base_track[at], base_frame[at] - frames, frames


def recognize(
    media_item: np.ndarray,
    tracks: Mapping[str, np.ndarray],
    rate: int,
    *,
    tolerant: bool = False,
) -> list[dict]:
    """The passages of ``tracks`` (fingerprints by track id) heard in ``media_item`` (mono at
    ``rate``, meant to be 11,025 Hz): each ``{"start", "end", "track", "track_offset",
    "votes", "pass"}``, times in seconds (``start``/``end`` in the media_item, ``track_offset``
    where the track is at ``start``), in the media item's order. ``tolerant``: the tolerant pass
    (module docstring) instead of the strict one."""
    names = list(tracks)
    prints = fingerprint(media_item, rate)
    if len(prints) == 0 or not names:
        return []
    track, offset, frame = _hits(prints, tracks)
    if len(track) == 0:
        return []
    frame_s = HOP / rate
    key = track * 1_000_000 + (offset // OFFSET_FRAMES + 500_000)
    window, step = int(WINDOW_S / frame_s), int(STEP_S / frame_s)
    if tolerant:
        return _tolerant(names, key, frame, int(len(media_item) / HOP), window, step, frame_s)
    found = []
    for w0 in range(0, int(len(media_item) / HOP), step):
        inside = (frame >= w0) & (frame < w0 + window)
        if not inside.any():
            continue
        values, counts = np.unique(key[inside], return_counts=True)
        best = int(counts.argmax())
        if counts[best] < VOTES_MIN:
            continue
        hit = inside & (key == values[best])
        found.append(
            {
                "w0": w0 * frame_s,
                "track": int(values[best] // 1_000_000),
                "offset": (int(values[best] % 1_000_000) - 500_000) * OFFSET_FRAMES * frame_s,
                "votes": int(counts[best]),
                "first": int(frame[hit].min()),
                "last": int(frame[hit].max()),
            }
        )
    merged: list[dict] = []
    for f in found:
        last = merged[-1] if merged else None
        if (
            last is not None
            and last["track"] == f["track"]
            and abs(last["offset"] - f["offset"]) < SAME_OFFSET_S
            and f["w0"] - last["w_end"] <= STEP_S + 0.1
        ):
            last["w_end"] = f["w0"] + WINDOW_S
            last["votes"] = max(last["votes"], f["votes"])
            last["first"] = min(last["first"], f["first"])
            last["last"] = max(last["last"], f["last"])
        else:
            merged.append({**f, "w_end": f["w0"] + WINDOW_S})
    passages = []
    for m in merged:
        start = m["first"] * frame_s
        passages.append(
            {
                "start": round(start, 3),
                "end": round((m["last"] + 1) * frame_s, 3),
                "track": names[m["track"]],
                "track_offset": round(max(0.0, start + m["offset"]), 3),
                "votes": m["votes"],
                "pass": "strict",
            }
        )
    return passages


def _tolerant(
    names: list[str],
    key: np.ndarray,
    frame: np.ndarray,
    frames: int,
    window: int,
    step: int,
    frame_s: float,
) -> list[dict]:
    """The tolerant pass on the hits of the media item (``key``: track and binned offset)."""
    opened: dict[int, dict] = {}
    kept: list[dict] = []
    for w0 in range(0, frames, step):
        inside = (frame >= w0) & (frame < w0 + window)
        seen: dict[int, tuple[float, int, int]] = {}  # track -> (offset s, votes, key)
        if inside.any():
            values, counts = np.unique(key[inside], return_counts=True)
            for k in np.flatnonzero(counts >= TOLERANT_VOTES_MIN):
                piece = int(values[k] // 1_000_000)
                offset = (int(values[k] % 1_000_000) - 500_000) * OFFSET_FRAMES * frame_s
                if piece not in seen or counts[k] > seen[piece][1]:
                    seen[piece] = (offset, int(counts[k]), int(values[k]))
        t0 = w0 * frame_s
        for piece, (offset, votes, value) in seen.items():
            hit = inside & (key == value)
            first, last = int(frame[hit].min()), int(frame[hit].max())
            run = opened.get(piece)
            if (
                run is not None
                and abs(run["offset"] - offset) < SAME_OFFSET_S
                and t0 - run["w_end"] <= STEP_S + 0.1
            ):
                run["w_end"] = t0 + WINDOW_S
                run["votes"] = max(run["votes"], votes)
                run["windows"] += 1
                run["first"], run["last"] = min(run["first"], first), max(run["last"], last)
            else:
                if run is not None and run["windows"] >= TOLERANT_WINDOWS_MIN:
                    kept.append(run)
                opened[piece] = {"track": piece, "offset": offset, "votes": votes, "windows": 1,
                                 "w_end": t0 + WINDOW_S, "first": first, "last": last}  # fmt: skip
    kept += [r for r in opened.values() if r["windows"] >= TOLERANT_WINDOWS_MIN]
    passages = []
    for run in sorted(kept, key=lambda r: r["first"]):
        start = run["first"] * frame_s
        passages.append(
            {
                "start": round(start, 3),
                "end": round((run["last"] + 1) * frame_s, 3),
                "track": names[run["track"]],
                "track_offset": round(max(0.0, start + run["offset"]), 3),
                "votes": run["votes"],
                "pass": "tolerant",
            }
        )
    return passages


def _write_json(path: Path, data: dict) -> None:
    """Write ``data`` at ``path`` beside it then rename it: no half file is left."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    try:
        partial.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
        os.replace(partial, path)
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def music_recognize(
    ctx: Any, params: Any, *, read: Callable[[Path], np.ndarray] = music_io.read_mono
) -> None:
    """Recognize the ``known`` tracks in each item's sound and write its cues file at its
    ``output`` (``build/music/sources/<source>/<media_item>.cues.json``): numbers and track ids
    only. A known fingerprint whose file is gone is left out."""
    tracks: dict[str, np.ndarray] = {}
    for known in params.known:
        path = ctx.resolve(known.path)
        if path.is_file():
            tracks[known.id] = np.load(path)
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
            passages = recognize(read(source), tracks, RATE, tolerant=params.tolerant)
        except Exception as exc:  # noqa: BLE001 - one sound that cannot be read
            ctx.item_error(
                item.id, "failed", f"cannot recognize {item.source}: {type(exc).__name__}: {exc}"
            )
            continue
        left_out = {}
        if params.tolerant:
            strong = [p for p in passages if p["votes"] >= TOLERANT_MIN_VOTES]
            left_out = {"left_out_votes": len(passages) - len(strong)}
            passages = strong
        cues = [{**p, "confirmed": None} for p in passages]
        document = {
            "format": CUES_FORMAT,
            "source": Path(item.output).parent.name,
            "media_item": item.id,
            "cues": cues,
            **left_out,
        }
        _write_json(ctx.resolve(item.output), document)
        ctx.result(item.id, MusicRecognized(item.output, len(cues)))
    ctx.progress(total, total)
