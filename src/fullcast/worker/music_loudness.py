"""Loudness and level of music and voice, in numpy (worker side).

``integrated_loudness`` is ITU-R BS.1770 with its gates, the measure of
``fullcast.assembly.loudness`` (the same K-weighting stages, the same 0.4 s windows with 75 %
overlap, cut the same way), written to be fast on a whole chapter: the K-weighting is applied
by its frequency response, block by block (overlap-save), never by a loop on the samples, and
no array is as long as the signal (each block is converted to floats on its own; only the
energies of the windows are kept). Channels add in power.

``level_profile`` and ``levelling`` give the slow correction of the music towards its median
level, bounded, that the mix applies before its constant gain: the steps and values of the tool
this one replaces, as the owner validated them by ear (edge effects included).
"""

from __future__ import annotations

import math

import numpy as np

BLOCK = 1 << 16  # samples of the signal filtered at a time
_WINDOW_SECONDS = 0.4
_STEP = 0.25  # 75 % overlap
_ABSOLUTE_GATE = -70.0
_RELATIVE_GATE = 10.0
_OFFSET = -0.691
_TAIL_SECONDS = 0.25  # the K-weighting's impulse response is kept this long (under 1e-15 after)

LEVEL_FLOOR = 1e-9  # added to a frame's root mean square before its decibels
SLOW_FRAMES = 12  # the slow profile: the mean of this many frames' levels, in dB
SOUND_RANGE_DB = 45.0  # frames of the slow profile this far under its highest are not sound
CORRECTION_FRAMES = 6  # the correction is smoothed over this many frames


def _biquad(kind: str, gain_db: float, q: float, frequency: float, rate: float) -> list[float]:
    """Coefficients ``b0 b1 b2 a1 a2`` (``a0`` = 1) of the K-weighting stages."""
    a = 10 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * (frequency / rate)
    alpha = math.sin(w0) / (2.0 * q)
    cos = math.cos(w0)
    if kind == "high_shelf":
        b = [
            a * ((a + 1) + (a - 1) * cos + 2 * math.sqrt(a) * alpha),
            -2 * a * ((a - 1) + (a + 1) * cos),
            a * ((a + 1) + (a - 1) * cos - 2 * math.sqrt(a) * alpha),
        ]
        den = [
            (a + 1) - (a - 1) * cos + 2 * math.sqrt(a) * alpha,
            2 * ((a - 1) - (a + 1) * cos),
            (a + 1) - (a - 1) * cos - 2 * math.sqrt(a) * alpha,
        ]
    else:  # high_pass
        b = [(1 + cos) / 2, -(1 + cos), (1 + cos) / 2]
        den = [1 + alpha, -2 * cos, 1 - alpha]
    return [b[0] / den[0], b[1] / den[0], b[2] / den[0], den[1] / den[0], den[2] / den[0]]


def _impulse_response(rate: int) -> np.ndarray:
    """The K-weighting's response to one impulse, both stages, over ``_TAIL_SECONDS`` (a
    loop on the response's own samples, not on the signal's)."""
    b0, b1, b2, a1, a2 = _biquad("high_shelf", 4.0, 1 / math.sqrt(2), 1500.0, rate)
    c0, c1, c2, d1, d2 = _biquad("high_pass", 0.0, 0.5, 38.0, rate)
    s1 = s2 = t1 = t2 = 0.0
    out = []
    for index in range(max(1, int(_TAIL_SECONDS * rate))):
        x = 1.0 if index == 0 else 0.0
        y = b0 * x + s1
        s1 = b1 * x - a1 * y + s2
        s2 = b2 * x - a2 * y
        z = c0 * y + t1
        t1 = c1 * y - d1 * z + t2
        t2 = c2 * y - d2 * z
        out.append(z)
    return np.array(out, dtype=np.float64)


def _windows(count: int, rate: int) -> tuple[list[int], list[int]]:
    """The 0.4 s windows, ``[low, high)``, cut as ``fullcast.assembly.loudness`` cuts them."""
    seconds = count / rate
    blocks = int(round((seconds - _WINDOW_SECONDS) / (_WINDOW_SECONDS * _STEP))) + 1
    lows = [min(int(_WINDOW_SECONDS * (j * _STEP) * rate), count) for j in range(blocks)]
    highs = [min(int(_WINDOW_SECONDS * (j * _STEP + 1) * rate), count) for j in range(blocks)]
    return lows, highs


def _level(energy: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore"):
        return np.where(energy > 0, _OFFSET + 10.0 * np.log10(np.maximum(energy, 1e-300)),
                        -np.inf)  # fmt: skip


def integrated_loudness(samples: np.ndarray, rate: int) -> float:
    """Integrated loudness of ``samples`` (mono ``(n,)`` or ``(n, channels)``) in LUFS;
    ``-inf`` when nothing is above the gates or the audio is shorter than one window."""
    data = np.asarray(samples)
    if data.ndim == 1:
        data = data[:, None]
    count = len(data)
    if count < _WINDOW_SECONDS * rate:
        return -math.inf
    lows, highs = _windows(count, rate)
    points = np.unique(np.array([0, count, *lows, *highs], dtype=np.int64))
    segments = np.zeros(len(points) - 1, dtype=np.float64)  # energy between two points
    response = _impulse_response(rate)
    tail = len(response) - 1
    block = max(1, int(BLOCK))
    size = 1 << (block + tail - 1).bit_length()
    spectrum = np.fft.rfft(response, size)[:, None]
    for start in range(0, count, block):
        stop = min(start + block, count)
        segment = np.zeros((size, data.shape[1]), dtype=np.float64)
        low = max(0, start - tail)
        segment[low - (start - tail) : low - (start - tail) + stop - low] = data[low:stop]
        weighted = np.fft.irfft(np.fft.rfft(segment, axis=0) * spectrum, size, axis=0)
        energy = np.sum(weighted[tail : tail + stop - start] ** 2, axis=1)
        inner = points[(points > start) & (points < stop)]
        first = int(np.searchsorted(points, start, side="right")) - 1
        sums = np.add.reduceat(energy, np.concatenate([[0], inner - start]))
        segments[first : first + len(sums)] += sums
    cumulative = np.concatenate([[0.0], np.cumsum(segments)])
    at_low = np.searchsorted(points, lows)
    at_high = np.searchsorted(points, highs)
    means = (cumulative[at_high] - cumulative[at_low]) / (_WINDOW_SECONDS * rate)
    levels = _level(means)
    loud = means[levels >= _ABSOLUTE_GATE]
    if not len(loud):
        return -math.inf
    relative = float(_level(np.array([loud.mean()]))[0]) - _RELATIVE_GATE
    kept = means[(levels > relative) & (levels > _ABSOLUTE_GATE)]
    return float(_level(np.array([kept.mean()]))[0]) if len(kept) else -math.inf


def moving_mean(values: np.ndarray, width: int, edge: bool) -> np.ndarray:
    """The mean of ``width`` values around each one, as ``np.convolve(..., "same")`` places
    it (``width // 2`` before, ``(width - 1) // 2`` after); beyond the ends, zeros, or with
    ``edge`` the end values. Sums of shifted copies: no loop on the values."""
    values = np.asarray(values, dtype=np.float64)
    count = len(values)
    if not count:
        return values.copy()
    before, after = width // 2, (width - 1) // 2
    if edge:
        padded = np.concatenate([np.full(before, values[0]), values, np.full(after, values[-1])])
    else:
        padded = np.concatenate([np.zeros(before), values, np.zeros(after)])
    total = np.zeros(count, dtype=np.float64)
    for shift in range(width):
        total += padded[shift : shift + count]
    return total / width


def level_profile(samples: np.ndarray, rate: int, frame_s: float = 0.5) -> np.ndarray:
    """The level of each whole frame of ``frame_s`` seconds of the mono reduction (the mean of
    the channels): ``20 log10(rms + LEVEL_FLOOR)``. A last, partial frame is left out."""
    data = np.asarray(samples)
    frame = max(1, int(frame_s * rate))
    frames = len(data) // frame
    power = np.empty(frames, dtype=np.float64)
    chunk = max(1, BLOCK // frame)
    for first in range(0, frames, chunk):
        last = min(first + chunk, frames)
        part = data[first * frame : last * frame].astype(np.float64)
        mono = part.mean(axis=1) if part.ndim == 2 else part
        power[first:last] = np.mean((mono**2).reshape(last - first, frame), axis=1)
    return 20.0 * np.log10(np.sqrt(power) + LEVEL_FLOOR)


def levelling(profile_db: np.ndarray, bounds_db: tuple[float, float]) -> np.ndarray:
    """The correction of each frame, in dB. The slow profile is the mean of ``SLOW_FRAMES``
    levels (zeros beyond the ends); frames whose slow level is within ``SOUND_RANGE_DB`` of its
    highest are sound; the correction is their median minus the slow level, bounded by
    ``bounds_db``, 0 on frames that are not sound, then smoothed over ``CORRECTION_FRAMES``
    (ends held)."""
    profile = np.asarray(profile_db, dtype=np.float64)
    if not len(profile):
        return profile.copy()
    low, high = bounds_db
    slow = moving_mean(profile, SLOW_FRAMES, edge=False)
    sound = slow > slow.max() - SOUND_RANGE_DB
    reference = float(np.median(slow[sound])) if sound.any() else 0.0
    correction = np.clip(reference - slow, low, high)
    correction[~sound] = 0.0
    return moving_mean(correction, CORRECTION_FRAMES, edge=True)
