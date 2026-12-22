"""The music track of a chain: what its legs play, before any gain (geometry ``GEOMETRY``).

One function makes it, for the listening sounds and for the rendering of the chapters alike.
Every instant is a sample of the canonical decoding (48 kHz, stereo, 16-bit integers). The
track is in float32, at the scale of the decoding's integers divided by 32768; outside a fade
it **is** the decoding. A fade's table is computed in float64 with ``math`` then converted to
float32: numpy's float32 functions may differ by one bit from one machine to another.

Geometry 1, with ``N`` the fade's samples (always even) and ``x = (k + 0.5) / N``:

- loop, jump, crossing: the ``N`` samples centred on the splice are
  ``a[from - N/2 + k] * out(k) + b[to - N/2 + k] * in(k)``; before them ``a`` up to
  ``from - N/2 - 1``, after them ``b`` from ``to + N/2``. ``N = 0``: ``a`` up to ``from - 1``,
  then ``b`` from ``to``. The length of a route does not depend on ``N``;
- entry: the leg starts at ``b[to]``, faded in over its first ``N`` samples;
- stop: the leg ends at ``a[from - 1]``, faded out over its last ``N`` samples;
- shapes: ``linear`` (``in = x``, ``out = 1 - x``), ``power`` (``in = sin(pi x / 2)``,
  ``out = cos(pi x / 2)``); and, to take up a splice heard elsewhere as it was heard, with
  ``r = k / (N - 1)`` (bounds included: the first sample is ``a`` alone, the last ``b`` alone;
  ``r = 0`` when ``N = 1``): ``ramp`` (``in = r``, ``out = 1 - r``) and ``sqrt``
  (``in = sqrt(r)``, ``out = sqrt(1 - r)``). These two take an odd ``N`` too: the fade covers
  ``a[from - N // 2 + k]`` and ``b[to - N // 2 + k]``, and ``b`` goes on at ``to - N // 2 + N``;
  their tables stay in float64, so their fades are mixed in float64 before the track's float32;
- a leg ending with ``fade`` fades out over its last ``fade_samples``, in its ``fade_shape``
  (``power`` unless the job names another; a plan's default is ``ramp``); with an ``until``, the
  leg ends before that sample of its track instead of at its end.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from fullcast.music.placing import GEOMETRY, Chain, Leg, Span, Splice, route

__all__ = ["GEOMETRY", "SHAPES", "RenderInputError", "music_track", "placed_splices",
           "splice_positions", "to_pcm16"]  # fmt: skip

SHAPES = ("linear", "power", "ramp", "sqrt")
ODD_SHAPES = ("ramp", "sqrt")  # the shapes whose fade may be an odd number of samples


class RenderInputError(ValueError):
    """Inputs the music maths refuse; ``code`` names the case in a few words."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_SCALE = np.float32(32768.0)


def _tables(count: int, shape: str) -> tuple[np.ndarray, np.ndarray]:
    """The fade-in and fade-out tables of ``count`` samples: float64 by ``math``, then float32
    (``ramp`` and ``sqrt`` stay in float64)."""
    if shape in ODD_SHAPES:
        rs = [k / (count - 1) if count > 1 else 0.0 for k in range(count)]
        if shape == "ramp":
            fade_in, fade_out = rs, [1.0 - r for r in rs]
        else:
            fade_in, fade_out = [math.sqrt(r) for r in rs], [math.sqrt(1.0 - r) for r in rs]
        return np.array(fade_in, dtype=np.float64), np.array(fade_out, dtype=np.float64)
    xs = [(k + 0.5) / count for k in range(count)]
    if shape == "linear":
        fade_in, fade_out = xs, [1.0 - x for x in xs]
    elif shape == "power":
        fade_in = [math.sin(math.pi * x / 2) for x in xs]
        fade_out = [math.cos(math.pi * x / 2) for x in xs]
    else:
        raise RenderInputError("fade_shape", f"unknown fade shape {shape!r}")
    return (np.array(fade_in, dtype=np.float64).astype(np.float32),
            np.array(fade_out, dtype=np.float64).astype(np.float32))  # fmt: skip


def _fade_count(splice: Splice) -> int:
    count = splice.fade_samples
    if splice.shape not in SHAPES:
        raise RenderInputError("fade_shape", f"{splice.id}: unknown fade shape {splice.shape!r}")
    if count < 0 or (count % 2 and splice.shape not in ODD_SHAPES):
        raise RenderInputError(
            "fade_odd", f"{splice.id}: a fade is an even number of samples, not {count}"
        )
    return count


def _layout(legs: Sequence[Leg]):
    """The spans the legs play, the offset of each in the track, the splice that joins each
    span to the next (``None`` at a leg's end) and each leg's ``[start, end)`` in the track."""
    try:
        spans = route(Chain(tuple(legs), 0, None, 0, False))
    except ValueError as refused:
        raise RenderInputError("route", str(refused)) from refused
    joins: list[Splice | None] = []
    bounds: list[tuple[int, int]] = []
    offsets, at, index = [], 0, 0
    for leg in legs:
        start = at
        between = [*leg.path, leg.end if leg.end_how == "cross" else None]
        for join in between:
            span = spans[index]
            offsets.append(at)
            joins.append(join)
            at += span.stop - span.start
            index += 1
        bounds.append((start, at))
    return spans, offsets, joins, bounds, at


def _places(legs: Sequence[Leg], bounds, offsets, joins) -> list[tuple[Splice, int]]:
    found: list[tuple[Splice, int]] = []
    span = 0
    for leg, (start, end) in zip(legs, bounds, strict=True):
        if leg.enter is not None and leg.enter.kind != "cross":
            found.append((leg.enter, start))
        for _ in range(len(leg.path) + 1):
            join = joins[span]
            if join is not None:
                found.append((join, offsets[span + 1]))
            span += 1
        if leg.end_how == "stop" and leg.end is not None:
            found.append((leg.end, end))
    return found


def splice_positions(legs: Sequence[Leg]) -> tuple[int, ...]:
    """The place of each splice in the track of ``legs``, in order: an entry where its leg
    starts, a loop, a jump or a crossing where the music after it starts (a crossing once), a
    stop where its leg ends."""
    return tuple(at for _, at in placed_splices(legs))


def placed_splices(legs: Sequence[Leg]) -> list[tuple[Splice, int]]:
    """``splice_positions`` with the splice found at each place."""
    _, offsets, joins, bounds, _ = _layout(legs)
    return _places(legs, bounds, offsets, joins)


def _decoding(decoded: Mapping[str, np.ndarray], leg: Leg) -> np.ndarray:
    pcm = np.asarray(decoded[leg.track])
    if pcm.ndim != 2 or pcm.shape[1] != 2:
        raise RenderInputError(
            "decoding_shape", f"{leg.track}: a decoding is stereo, (n, 2); got {pcm.shape}"
        )
    if len(pcm) != leg.length:
        raise RenderInputError(
            "decoding_length",
            f"{leg.track}: the decoding has {len(pcm)} samples, the leg {leg.length}",
        )
    return pcm


def _check_points(spans: Sequence[Span], lengths: Mapping[str, int]) -> None:
    for span in spans:
        if span.start < 0 or span.stop > lengths[span.track]:
            raise RenderInputError(
                "point_outside",
                f"{span.track}: samples {span.start} to {span.stop} are outside its decoding",
            )


def music_track(decoded: Mapping[str, np.ndarray], legs: Sequence[Leg]) -> np.ndarray:
    """The music track of a chain's ``legs``, without any gain: float32, ``(n, 2)``.
    ``decoded`` maps a track to its decoding (16-bit integers, ``(n, 2)``).
    ``RenderInputError`` (a ``ValueError``) for a decoding that is not stereo or not as long as
    its leg, a route that cannot be played, a point outside a decoding, an odd fade, a fade
    that leaves its track or overlaps another, or one longer than its leg."""
    if not legs:
        return np.zeros((0, 2), dtype=np.float32)
    scaled: dict[str, np.ndarray] = {}
    for leg in legs:
        pcm = _decoding(decoded, leg)
        if leg.track not in scaled:
            scaled[leg.track] = pcm.astype(np.float32) / _SCALE
    spans, offsets, joins, bounds, _ = _layout(legs)
    _check_points(spans, {track: len(values) for track, values in scaled.items()})
    parts = [scaled[span.track][span.start : span.stop] for span in spans]
    out = np.concatenate(parts) if len(parts) > 1 else parts[0].copy()
    reached = 0  # the end of the last fade written: fades never overlap
    for index, join in enumerate(joins):
        if join is None:
            continue
        count = _fade_count(join)
        if count == 0:
            continue
        # half before the splice, the rest after it (the same for an even fade)
        half, rest, at = count // 2, count - count // 2, offsets[index + 1]
        before, after = spans[index], spans[index + 1]
        a, b = scaled[before.track], scaled[after.track]
        if join.from_sample + rest > len(a) or join.to_sample - half < 0:
            raise RenderInputError("fade_outside", f"{join.id}: its fade leaves the track")
        if (at - half < max(reached, offsets[index])
                or at + rest > offsets[index + 1] + after.stop - after.start):  # fmt: skip
            raise RenderInputError("fade_overlap", f"{join.id}: its fade overlaps another part")
        fade_in, fade_out = _tables(count, join.shape)
        out[at - half : at + rest] = (
            a[join.from_sample - half : join.from_sample + rest] * fade_out[:, None]
            + b[join.to_sample - half : join.to_sample + rest] * fade_in[:, None]
        )
        reached = at + rest
    for leg, (start, end) in zip(legs, bounds, strict=True):
        if leg.enter is not None and leg.enter.kind != "cross":
            count = _fade_count(leg.enter)
            if count > end - start:
                raise RenderInputError("fade_too_long", f"{leg.enter.id}: longer than its leg")
            if count:
                out[start : start + count] *= _tables(count, leg.enter.shape)[0][:, None]
        if leg.end_how == "stop" and leg.end is not None:
            count = _fade_count(leg.end)
            if count > end - start:
                raise RenderInputError("fade_too_long", f"{leg.end.id}: longer than its leg")
            if count:
                out[end - count : end] *= _tables(count, leg.end.shape)[1][:, None]
        if leg.end_how == "fade" and leg.fade_samples > 0:
            if leg.fade_samples > end - start:
                raise RenderInputError(
                    "fade_too_long",
                    f"{leg.track}: a fade of {leg.fade_samples} samples is too long",
                )
            shape = leg.fade_shape
            out[end - leg.fade_samples : end] *= _tables(leg.fade_samples, shape)[1][:, None]
    return out


def to_pcm16(track: np.ndarray) -> np.ndarray:
    """``track`` as 16-bit integers: to the nearest, half to even, bounded."""
    scaled = np.rint(np.asarray(track, dtype=np.float64) * 32768.0)
    return np.clip(scaled, -32768, 32767).astype(np.int16)
