"""The ``music_fingerprint`` op: sound fingerprints of track files and their comparison (no GPU).

A fingerprint is the "landmarks" of a sound: the peaks of its log spectrogram (mono, 11,025 Hz,
frames of 1024 samples every 256), each linked to the next few peaks shortly after it. A link
is one hash, ``(f1 << 15) | (f2 << 6) | dt``, stored with the frame of its first peak. Two
recordings of the same music share many hashes at a constant frame offset; an excerpt shares
most of its own hashes with the whole track, at the offset where it starts in it.

Everything here is numpy only: the spectrogram and the peak filter reproduce
``scipy.signal.stft`` (Hann window, spectrum scaling, padded end) and
``scipy.ndimage.maximum_filter`` (reflected edges).
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_io
from fullcast.worker.protocol import MusicFingerprinted, MusicMatch

RATE = 11025
NFFT, HOP = 1024, 256  # a frame of 23 ms at 11,025 Hz
FAN, DT_MAX, DF_MAX = 5, 48, 80
PEAK_SIZE = (21, 13)  # bins, frames
PEAK_ABOVE_MEDIAN = 2.0
# Measured on a real library of about 300 tracks: unrelated recordings never share more than 0.3 %
# of their fingerprints, so a match is reported from 5 % (the same threshold as the library's
# proposals; ``music recognize`` does not use it).
MATCH_SHARE_MIN = 0.05  # a match is reported from this share of common hashes


def _spectrogram(mono: np.ndarray) -> np.ndarray:
    """Magnitudes of the short-time Fourier transform, bins in rows (513), frames in columns."""
    x = np.asarray(mono, dtype=np.float64)
    if len(x) < NFFT:
        return np.zeros((NFFT // 2 + 1, 0))
    extra = (-(len(x) - NFFT) % HOP) % NFFT
    x = np.concatenate([x, np.zeros(extra)])
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(NFFT) / NFFT)  # periodic Hann
    frames = np.lib.stride_tricks.sliding_window_view(x, NFFT)[::HOP] * window
    return np.abs(np.fft.rfft(frames, axis=1)).T / window.sum()


def _maximum_filter(values: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """The maximum over a ``size`` box centred on each cell, edges reflected."""
    out = values
    for axis, width in enumerate(size):
        before = width // 2
        pad = [(0, 0), (0, 0)]
        pad[axis] = (before, width - 1 - before)
        padded = np.pad(out, pad, mode="symmetric")
        out = np.lib.stride_tricks.sliding_window_view(padded, width, axis=axis).max(axis=-1)
    return out


def fingerprint(mono: np.ndarray, rate: int) -> np.ndarray:
    """The landmarks of ``mono`` (sampled at ``rate``, meant to be 11,025 Hz): an int64 array of
    shape (n, 2), each row a ``(hash, frame)``, in the order of their first peak in time."""
    spectrum = np.log(_spectrogram(mono)[: NFFT // 2] + 1e-6)
    if spectrum.shape[1] == 0:
        return np.zeros((0, 2), dtype=np.int64)
    peaks = (spectrum == _maximum_filter(spectrum, PEAK_SIZE)) & (
        spectrum > np.median(spectrum) + PEAK_ABOVE_MEDIAN
    )
    f, t = np.nonzero(peaks)
    order = np.argsort(t, kind="stable")
    f, t = f[order].astype(np.int64), t[order].astype(np.int64)
    # each peak is linked to the first FAN later peaks within DT_MAX frames and DF_MAX bins
    # (the original walks peak by peak; this walks every peak's k-th follower at once)
    count = np.zeros(len(t), dtype=np.int64)
    firsts, steps, hashes = [], [], []
    for k in range(1, len(t)):
        first = np.arange(len(t) - k)
        dt = t[first + k] - t[first]
        alive = (dt <= DT_MAX) & (count[first] < FAN)
        if not alive.any():
            break
        df = f[first + k] - f[first]
        keep = alive & (dt >= 1) & (np.abs(df) <= DF_MAX)
        chosen = first[keep]
        count[chosen] += 1
        firsts.append(chosen)
        steps.append(np.full(len(chosen), k))
        hashes.append((f[chosen] << 15) | (f[chosen + k] << 6) | dt[keep])
    if not firsts:
        return np.zeros((0, 2), dtype=np.int64)
    first, step, hashed = (np.concatenate(parts) for parts in (firsts, steps, hashes))
    order = np.lexsort((step, first))
    return np.stack([hashed[order], t[first[order]]], axis=1).astype(np.int64)


def match(a: np.ndarray, b: np.ndarray, rate: int) -> tuple[float, float]:
    """How much of ``a`` is found in ``b``: the share of common hashes at their most frequent
    frame offset (votes over the smaller fingerprint's size), and that offset in seconds (where
    ``a`` starts in ``b``). ``(0.0, 0.0)`` when nothing is shared."""
    if len(a) == 0 or len(b) == 0:
        return 0.0, 0.0
    order = np.argsort(b[:, 0], kind="stable")
    base_hash, base_frame = b[order, 0], b[order, 1]
    left = np.searchsorted(base_hash, a[:, 0], "left")
    right = np.searchsorted(base_hash, a[:, 0], "right")
    found = right - left
    if found.sum() == 0:
        return 0.0, 0.0
    query = np.repeat(np.arange(len(a)), found)
    starts = np.repeat(left, found)
    within = np.arange(len(query)) - np.repeat(np.cumsum(found) - found, found)
    offsets = base_frame[starts + within] - a[query, 1]
    votes = np.bincount(offsets - offsets.min())
    best = int(votes.argmax())
    share = float(votes[best]) / min(len(a), len(b))
    return share, (best + int(offsets.min())) * HOP / rate


def _save(path: Path, prints: np.ndarray) -> None:
    """Write ``prints`` to ``path`` (``.npy``) beside it then rename it: no half file is left."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    try:
        with open(partial, "wb") as handle:
            np.save(handle, prints)
        os.replace(partial, path)
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def music_fingerprint(
    ctx: Any, params: Any, *, read: Callable[[Path], np.ndarray] = music_io.read_mono
) -> None:
    """Fingerprint each item, write it at its ``output``, and compare it with every ``known``
    fingerprint and every earlier item of the request (matches from ``MATCH_SHARE_MIN``). A
    known fingerprint whose file is gone is left out of the comparison."""
    others: list[tuple[str, np.ndarray]] = []
    for known in params.known:
        path = ctx.resolve(known.path)
        if path.is_file():
            others.append((known.id, np.load(path)))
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
            prints = fingerprint(read(source), RATE)
            _save(ctx.resolve(item.output), prints)
        except Exception as exc:  # noqa: BLE001 - one file that cannot be read
            ctx.item_error(
                item.id, "failed", f"cannot fingerprint {item.source}: {type(exc).__name__}: {exc}"
            )
            continue
        matches = []
        for other, other_prints in others:
            share, offset_s = match(prints, other_prints, RATE)
            if share >= MATCH_SHARE_MIN:
                matches.append(MusicMatch(other, round(share, 4), round(offset_s, 3)))
        others.append((item.id, prints))
        ctx.result(item.id, MusicFingerprinted(item.output, len(prints), tuple(matches)))
    ctx.progress(total, total)
