"""Pure computations of the media ops, on numpy arrays only (run as they are by the tests).

Samples are float arrays, ``(frames,)`` for one channel or ``(frames, channels)``.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

# The level given to a frame of digital silence, in dB.
LEVEL_FLOOR_DB = -100.0


def crossfade_join(pieces: list[np.ndarray], starts: list[float], rate: int) -> np.ndarray:
    """Pieces of one recording put back on one clock: ``starts[i]`` is where piece ``i``
    begins, in seconds, and the result begins with the first piece. Where a piece overlaps
    what comes before it, the two are crossfaded linearly over the overlap; a gap between two
    pieces is silence. A single piece is given back as it is.

    Raises ``ValueError`` for no pieces, starts out of order, or pieces of unlike shapes."""
    if not pieces or len(pieces) != len(starts):
        raise ValueError("one start per piece, at least one piece")
    arrays = [np.asarray(p) for p in pieces]
    if any(a.ndim not in (1, 2) or a.shape[1:] != arrays[0].shape[1:] for a in arrays):
        raise ValueError("every piece must have the same channels")
    if any(b < a for a, b in zip(starts, starts[1:], strict=False)):
        raise ValueError("the pieces must be given in the order of their starts")
    if len(arrays) == 1:
        return arrays[0]
    offsets = [int(round((s - starts[0]) * rate)) for s in starts]
    length = max(o + len(a) for o, a in zip(offsets, arrays, strict=True))
    dtype = np.result_type(*arrays, np.float32)
    out = np.zeros((length, *arrays[0].shape[1:]), dtype=dtype)
    filled = 0  # the end of what is already in ``out``
    for offset, piece in zip(offsets, arrays, strict=True):
        end = offset + len(piece)
        overlap = max(0, min(filled, end) - offset)
        if overlap:
            ramp = (np.arange(overlap) + 1.0) / (overlap + 1.0)
            if piece.ndim == 2:
                ramp = ramp[:, None]
            span = slice(offset, offset + overlap)
            out[span] = out[span] * (1.0 - ramp) + piece[:overlap] * ramp
        out[offset + overlap : end] = piece[overlap:]
        filled = max(filled, end)
    return out


def frame_levels(samples: np.ndarray, rate: int, frame: float) -> np.ndarray:
    """The RMS level of each ``frame`` seconds in dB, channels averaged first; a last, shorter
    frame counts. Digital silence is ``LEVEL_FLOOR_DB``, and no level is below it."""
    mono = np.asarray(samples, dtype=np.float64)
    if mono.ndim == 2:
        mono = mono.mean(axis=1)
    hop = max(1, int(round(frame * rate)))
    count = -(-len(mono) // hop)
    if count == 0:
        return np.zeros(0)
    padded = np.zeros(count * hop)
    padded[: len(mono)] = mono**2
    sums = padded.reshape(count, hop).sum(axis=1)
    sizes = np.full(count, hop, dtype=np.float64)
    sizes[-1] = len(mono) - hop * (count - 1)
    power = sums / sizes
    with np.errstate(divide="ignore"):
        levels = 10.0 * np.log10(power)
    return np.maximum(levels, LEVEL_FLOOR_DB)


# One step of a 16-bit sample, the precision of a track the optional separator writes.
PCM16_STEP = 1.0 / 32768


def db(samples: np.ndarray) -> float:
    """The RMS level of all the samples (every channel) in dB; digital silence, and nothing
    at all, is ``LEVEL_FLOOR_DB``."""
    values = np.asarray(samples, dtype=np.float64)
    if values.size == 0:
        return LEVEL_FLOOR_DB
    power = float(np.mean(values**2))
    if power <= 0.0:
        return LEVEL_FLOOR_DB
    return max(10.0 * float(np.log10(power)), LEVEL_FLOOR_DB)


def at_limit(samples: np.ndarray, limit: float) -> bool:
    """Whether the peak reaches ``limit``, within two 16-bit steps (a track written in 16 bits
    and brought to full scale is recognised)."""
    values = np.asarray(samples)
    return bool(values.size) and float(np.max(np.abs(values))) >= limit - 2 * PCM16_STEP


def join_faults(
    lengths: Sequence[int], starts: Sequence[float], rate: int
) -> list[tuple[int, str]]:
    """The rank and fault of each slice ``crossfade_join`` cannot join cleanly, for slices of
    ``lengths`` frames beginning at ``starts`` seconds: ``empty`` (no frame), ``contained`` (it
    ends before or with what comes before it: the crossfade would cover it whole, then fall
    back on the older content), ``no_overlap`` (it begins where what comes before it ends, or
    after: no crossfade). An empty list: each slice overlaps what comes before it and goes
    beyond it."""
    if len(lengths) != len(starts):
        raise ValueError("one start per slice")
    faults: list[tuple[int, str]] = []
    filled: int | None = None  # the end of what is joined so far, in frames
    for rank, (length, start) in enumerate(zip(lengths, starts, strict=True)):
        if length <= 0:
            faults.append((rank, "empty"))
            continue
        offset = int(round((start - starts[0]) * rate))
        end = offset + int(length)
        if filled is not None:
            if end <= filled:
                faults.append((rank, "contained"))
            elif offset >= filled:
                faults.append((rank, "no_overlap"))
        filled = end if filled is None else max(filled, end)
    return faults
