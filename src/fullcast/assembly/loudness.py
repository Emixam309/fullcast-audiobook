"""Loudness of takes, measured and evened on the host with the standard library.

Every take of a chapter is brought to one perceived loudness before the takes are put end to
end, as the tool this one replaces did in its assembly (EBU R128 integrated loudness, measured
as ``pyloudnorm`` measures it, which ``engine.refs`` uses for references in the worker). The
chapter itself gets no gain here: the book's one gain belongs to the final encoding.

Where it runs: a take's gain is measured once, when the worker stores the take, and kept in
its record (``record_gain``, ``recorded_gain``): the assembly reads it there and does not
measure again. It is the same function on the same WAV bytes the assembly reads, standard
library only. A take stored before that has no gain in its record: the assembly measures it
on the host, once, and caches it (``assembly.chapter.GainCache``). A measure costs about 0.6 s
per minute of audio.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Sequence

from fullcast.engine.refs import SHORT_SECONDS

# Two references of different moods (a calm voice, a deep voice) sounded at different volumes
# in the book: every take is brought to this loudness. The tool replaced used the level of its
# references, with headroom against clipping.
TAKE_LOUDNESS_LUFS = -22.0
# Rare peaks above this level after the gain are rounded by a soft limiter; lowering the whole
# take for them brought the level differences back.
TAKE_LIMITER = 0.8
# Shorter takes are left as they are, as the tool replaced did: a few milliseconds (a click, a
# breath left by the cut) repeated to 1.5 s to be measured would be raised to the level of a
# spoken line.
MIN_SECONDS = 0.05
# Raise it whenever the measure changes with the same constants: cached gains
# (``assembly.chapter.GainCache``) are then measured again.
MEASURE_VERSION = 1

# ITU-R BS.1770 gating, as pyloudnorm applies it.
_BLOCK_SECONDS = 0.4
_STEP = 0.25  # 75 % overlap
_ABSOLUTE_GATE = -70.0
_RELATIVE_GATE = 10.0
_OFFSET = -0.691


def _biquad(kind: str, gain_db: float, q: float, frequency: float, rate: float) -> list[float]:
    """Coefficients ``b0 b1 b2 a1 a2`` (``a0`` = 1) of pyloudnorm's K-weighting stages."""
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


def _weighted_energy(samples: Sequence[float], rate: int) -> array:
    """Running sum of the squared K-weighted signal: entry ``i`` covers samples ``[0, i)``."""
    b0, b1, b2, a1, a2 = _biquad("high_shelf", 4.0, 1 / math.sqrt(2), 1500.0, rate)
    c0, c1, c2, d1, d2 = _biquad("high_pass", 0.0, 0.5, 38.0, rate)
    s1 = s2 = t1 = t2 = total = 0.0
    out = array("d", [0.0])
    append = out.append
    for x in samples:  # both stages in transposed direct form II, as scipy's lfilter
        y = b0 * x + s1
        s1 = b1 * x - a1 * y + s2
        s2 = b2 * x - a2 * y
        z = c0 * y + t1
        t1 = c1 * y - d1 * z + t2
        t2 = c2 * y - d2 * z
        total += z * z
        append(total)
    return out


def _level(energy: float) -> float:
    return _OFFSET + 10.0 * math.log10(energy) if energy > 0 else -math.inf


def integrated_loudness(samples: Sequence[float], rate: int) -> float:
    """Integrated loudness of mono ``samples`` in LUFS; ``-inf`` when nothing is above the
    gates or the audio is shorter than one 0.4 s block."""
    count = len(samples)
    if count < _BLOCK_SECONDS * rate:
        return -math.inf
    energy = _weighted_energy(samples, rate)
    seconds = count / rate
    blocks = int(round((seconds - _BLOCK_SECONDS) / (_BLOCK_SECONDS * _STEP))) + 1
    width = _BLOCK_SECONDS * rate
    means = []
    for j in range(blocks):
        low = min(int(_BLOCK_SECONDS * (j * _STEP) * rate), count)
        high = min(int(_BLOCK_SECONDS * (j * _STEP + 1) * rate), count)
        means.append((energy[high] - energy[low]) / width)
    levels = [_level(z) for z in means]
    loud = [z for z, level in zip(means, levels, strict=True) if level >= _ABSOLUTE_GATE]
    if not loud:
        return -math.inf
    relative = _level(sum(loud) / len(loud)) - _RELATIVE_GATE
    kept = [
        z
        for z, level in zip(means, levels, strict=True)
        if level > relative and level > _ABSOLUTE_GATE
    ]
    return _level(sum(kept) / len(kept)) if kept else -math.inf


def take_gain(samples: Sequence[float], rate: int) -> float | None:
    """The gain that brings a take to ``TAKE_LOUDNESS_LUFS``; None: leave it as it is."""
    count = len(samples)
    if count < int(MIN_SECONDS * rate):
        return None
    measured = samples
    if count < int(SHORT_SECONDS * rate):
        # under 1.5 s the 0.4 s blocks misjudge it: measured repeated end to end
        measured = array("f", samples) * math.ceil(SHORT_SECONDS * rate / count)
    level = integrated_loudness(measured, rate)
    if not math.isfinite(level):
        return None
    return 10.0 ** ((TAKE_LOUDNESS_LUFS - level) / 20.0)


def evening() -> list[float | int]:
    """What a gain is measured for: the level and the measure (a gain for others is not
    used)."""
    return [TAKE_LOUDNESS_LUFS, MEASURE_VERSION]


def record_gain(raw: bytes) -> dict:
    """The gain of a take as its record keeps it, measured on the take's WAV bytes exactly as
    the assembly reads them."""
    from fullcast.engine.wav import samples_from_bytes

    samples, rate = samples_from_bytes(raw)
    return {"evening": evening(), "value": take_gain(samples, rate)}


def recorded_gain(stored: object) -> tuple[bool, float | None]:
    """(found, gain) from a record's ``gain``: found only when measured for this level and
    measure; the gain may be None (a take left as it is)."""
    if not isinstance(stored, dict) or stored.get("evening") != evening():
        return False, None
    value = stored.get("value")
    if value is None:
        return True, None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return False, None
    return True, float(value)


def apply_gain(samples: Sequence[float], gain: float | None) -> array:
    """``samples`` times ``gain`` (float32), peaks above ``TAKE_LIMITER`` softly rounded."""
    if gain is None:
        return array("f", samples)
    out = array("f", [x * gain for x in samples])
    limit = TAKE_LIMITER
    if out and (max(out) > limit or min(out) < -limit):
        span = 1.0 - limit
        for index, x in enumerate(samples):
            value = x * gain
            if value > limit:
                out[index] = limit + span * math.tanh((value - limit) / span)
            elif value < -limit:
                out[index] = -(limit + span * math.tanh((-value - limit) / span))
    return out


def even_take(samples: Sequence[float], rate: int) -> array:
    """A take at ``TAKE_LOUDNESS_LUFS``, peaks softly limited (the tool replaced's
    ``egaliser``)."""
    return apply_gain(samples, take_gain(samples, rate))
