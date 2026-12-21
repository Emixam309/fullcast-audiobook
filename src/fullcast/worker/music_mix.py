"""The mix of a chapter: its music tracks placed under the voice, at their levels.

Pure: arrays in, arrays out. The levels follow the tool this one replaces, as the owner
validated them by ear. The voice is never levelled, limited nor touched: it is copied as it is
into both channels. The music of the whole chapter (every chain in its place, before any gain)
is levelled slowly towards its median (``music_loudness.levelling``, bounded by
``levelling_db``), then given one constant gain that puts it ``under_voice_lu`` under the
voice: both measured the same way, on their mono reduction (the mean of the channels), the
music on its audible samples only. The music is lifted by ``pause_lift_db`` in the silences of
the voice of at least ``pause_min_s`` (found on the voice's own level, 50 ms frames), in the
lead-in and in the tail, ``LIFT_MARGIN_S`` inside them, the target smoothed over one second and
added in dB. There is no automatic lowering of the music under the voice (no ducking), but for
the peak guard below and the end of a lift's ramp, which runs about 0.25 s into the voice.
Then each cue's gain (``gain_db``, plus ``song_gain_db`` for a sung cue; ramps of ``CUE_RAMP``
between two cues). Where voice and music together pass ``PEAK`` on a frame, only the music is
lowered there, so that the mix stays within ``PEAK``, or within the voice where the voice alone
is over it (left as it is, and said).

What is promised: the same inputs give the same bytes on one machine (tested). From one
machine to another numpy's FFTs, sums and logarithms may differ in their last bit; the
constant gain is rounded to ``_DB_DIGITS`` decimals of a dB, which does not hide such a
difference at the edge of a rounding: a fingerprint of a rendering, or a cache keyed on its
content, must not count on identical bytes across machines.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from fullcast.music.placing import RATE, Placement
from fullcast.worker.music_geometry import RenderInputError, to_pcm16
from fullcast.worker.music_loudness import (
    integrated_loudness,
    level_profile,
    levelling,
    moving_mean,
)

PEAK = 0.8  # the peak of the takes (fullcast.assembly.loudness.TAKE_LIMITER)
FRAME = RATE // 2  # 0.5 s: the frames of the levelling and of the peak
CUE_RAMP = RATE // 2  # 0.5 s from one cue's gain to the next one's
AUDIBLE = 1e-4  # a music sample is audible when a channel passes this
LIFT_FRAME_S = 0.05  # the voice's level is read on frames this long
LIFT_RANGE_DB = 40.0  # the voice speaks on frames within this of its loudest frame
LIFT_MARGIN_S = 0.3  # the lift's target stays this far inside a silence
LIFT_RAMP_S = 1.0  # the target is smoothed over this long
_DB_DIGITS = 3
_CHUNK = FRAME * 64  # samples levelled, rounded or checked at a time


@dataclass(frozen=True)
class CueGain:
    """A cue's part of its chain's track, ``[start, end)``, and its gain. ``ramp``: the samples
    over which the gain comes from the previous cue's, centred on ``start`` (a crossing's
    fade; 0 changes it at ``start`` itself); ``None`` for ``CUE_RAMP``."""

    start: int
    end: int
    gain_db: float
    sung: bool
    ramp: int | None = None


@dataclass(frozen=True)
class ChainAudio:
    """A chain's music track (``music_geometry.music_track``) and its cues."""

    track: np.ndarray
    cues: tuple[CueGain, ...]


@dataclass(frozen=True)
class MixOut:
    samples: np.ndarray  # 16-bit integers, (n, 2)
    music_gain_db: tuple[float, ...]  # the constant gain, one per chain (the same for all)
    lowered_frames: int  # frames where the music gave way to the peak
    voice_over_peak: bool
    # per chain (mix_chapter): the whole gain in dB on its last sample (levelling, constant
    # gain, lift, cue gain and peak rule)
    end_gains_db: tuple[float, ...] = ()


def _ramps(origin: int, length: int, points: Sequence[tuple[float, float]],
           empty: float = 1.0) -> np.ndarray:  # fmt: skip
    """Straight lines between ``points`` (``(sample, value)``, ``sample`` increasing) over
    samples ``[origin, origin + length)``, as ``np.interp`` draws them: flat before the first
    point and after the last; ``empty`` when there is no point."""
    out = np.full(length, empty, dtype=np.float64)
    if not points:
        return out
    xs = [x for x, _ in points]
    low = max(0, bisect.bisect_right(xs, origin) - 1)
    high = min(len(points), bisect.bisect_left(xs, origin + length) + 1)
    near = points[low:high]
    first_x, first_y = near[0]
    out[: max(0, min(math.ceil(first_x) - origin, length))] = first_y
    for (xa, ya), (xb, yb) in zip(near, near[1:], strict=False):
        start, stop = max(math.ceil(xa) - origin, 0), min(math.ceil(xb) - origin, length)
        if stop <= start:
            continue
        if ya == yb:
            out[start:stop] = ya
        else:
            where = (np.arange(start, stop, dtype=np.float64) + (origin - xa)) / (xb - xa)
            out[start:stop] = ya + (yb - ya) * where
    last_x, last_y = near[-1]
    out[max(0, min(math.ceil(last_x) - origin, length)) :] = last_y
    return out


def _increasing(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """``points`` without those that do not move forward."""
    kept: list[tuple[float, float]] = []
    for x, y in points:
        if not kept or x > kept[-1][0]:
            kept.append((x, y))
    return kept


def _level_points(bus: np.ndarray, bounds: tuple[float, float]) -> list[tuple[float, float]]:
    """The levelling of the music, in dB, at the centre of each frame."""
    correction = levelling(level_profile(bus, RATE, FRAME / RATE), bounds)
    return [(index * FRAME + FRAME / 2, float(db)) for index, db in enumerate(correction)]


def _lift_points(voice: np.ndarray, offset: int, length: int, pause_min_s: float,
                 lift_db: float) -> list[tuple[float, float]]:  # fmt: skip
    """The lift of the music, in dB, at the centre of each 50 ms frame of the mix: the voice's
    silences of at least ``pause_min_s``, ``LIFT_MARGIN_S`` inside them, and the lead-in and
    the tail whatever their length (margin on the voice's side only), smoothed over
    ``LIFT_RAMP_S``."""
    hop = int(RATE * LIFT_FRAME_S)
    frames = length // hop
    if not frames:
        return []
    first = offset // hop  # the voice's first frame; the frames are the mix's
    aligned = np.concatenate([np.zeros(offset - first * hop), voice.astype(np.float64)])
    count = -(-len(aligned) // hop)
    aligned = np.concatenate([aligned, np.zeros(count * hop - len(aligned))])
    energy = np.zeros(frames, dtype=np.float64)
    means = np.mean((aligned**2).reshape(count, hop), axis=1)[: max(0, frames - first)]
    energy[first : first + len(means)] = means
    level = 20.0 * np.log10(np.sqrt(energy) + 1e-9)
    # a voice without a sound speaks nowhere (its loudest frame is silence too)
    speaking = level > level.max() - LIFT_RANGE_DB if energy.any() else np.zeros(frames, bool)
    margin = int(LIFT_MARGIN_S / LIFT_FRAME_S)
    target = np.zeros(frames, dtype=np.float64)
    lead_in, tail = offset > 0, offset + len(voice) < length
    index = 0
    while index < frames:
        if speaking[index]:
            index += 1
            continue
        end = index
        while end < frames and not speaking[end]:
            end += 1
        if index == 0 and lead_in and end == frames:
            target[:] = lift_db
        elif index == 0 and lead_in:
            target[: max(0, end - margin)] = lift_db
        elif end == frames and tail:
            target[index + margin :] = lift_db
        elif (end - index) * LIFT_FRAME_S >= pause_min_s:
            target[index + margin : max(index + margin, end - margin)] = lift_db
        index = end
    smooth = moving_mean(target, max(1, int(LIFT_RAMP_S / LIFT_FRAME_S)), edge=True)
    return [(f * hop + hop / 2, float(db)) for f, db in enumerate(smooth)]


def _cue_points(cues: Sequence[CueGain], song_db: float) -> list[tuple[float, float]]:
    """Each cue's gain over its part of the track, as factors; ``CUE_RAMP`` (or the cue's own
    ``ramp``) centred on a change between two cues."""
    ordered = sorted(cues, key=lambda c: c.start)
    values = [10.0 ** ((c.gain_db + (song_db if c.sung else 0.0)) / 20.0) for c in ordered]
    halves = [0]  # half the ramp at the start of each cue
    steps = [False]  # a change at the start of the cue itself, without a ramp
    for index in range(1, len(ordered)):
        before, after = ordered[index - 1], ordered[index]
        changes = values[index - 1] != values[index]
        ramp = CUE_RAMP if after.ramp is None else after.ramp
        halves.append(min(ramp // 2, (before.end - before.start) // 2,
                          (after.end - after.start) // 2) if changes else 0)  # fmt: skip
        steps.append(changes and after.ramp is not None and halves[-1] == 0)
    halves.append(0)
    steps.append(False)
    points: list[tuple[float, float]] = []
    for index, cue in enumerate(ordered):
        points.append((cue.start + halves[index], values[index]))
        points.append((cue.end - halves[index + 1] - steps[index + 1], values[index]))
    return _increasing(points)


def _peak_points(bus: np.ndarray, voice: np.ndarray, offset: int) -> tuple[list, int]:
    """Per frame, the factor that keeps voice + music within ``PEAK`` (within the voice
    where the voice alone is over it); as ramps between frame centres that never pass a
    frame's factor."""
    length = len(bus)
    frames = -(-length // FRAME)
    allowed = np.ones(frames, dtype=np.float64)
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        music = bus[start:stop].astype(np.float64)
        speech = np.zeros(stop - start, dtype=np.float64)
        low, high = max(start, offset), min(stop, offset + len(voice))
        if high > low:
            speech[low - start : high - start] = voice[low - offset : high - offset]
        speech = speech[:, None]
        bound = np.maximum(PEAK, np.abs(speech))
        with np.errstate(divide="ignore", invalid="ignore"):
            limit = np.where(music > 0, (bound - speech) / music, (-bound - speech) / music)
        limit = np.where(music != 0, limit, np.inf).min(axis=1)
        pad = (-len(limit)) % FRAME
        limit = np.concatenate([limit, np.full(pad, np.inf)]).reshape(-1, FRAME).min(axis=1)
        first = start // FRAME
        allowed[first : first + len(limit)] = np.clip(limit, 0.0, 1.0)
    lowered = int(np.count_nonzero(allowed < 1.0))
    if not lowered:
        return [], 0
    padded = np.concatenate([[1.0], allowed, [1.0]])
    held = np.minimum(np.minimum(padded[:-2], padded[1:-1]), padded[2:])
    points = [(index * FRAME + FRAME / 2, float(value)) for index, value in enumerate(held)]
    return points, lowered


def mix_chapter(voice: np.ndarray, chains: Sequence[ChainAudio], placement: Placement,
                levels: Mapping[str, Any]) -> MixOut:  # fmt: skip
    """The mix of a chapter, ``placement.length`` samples of 16-bit stereo. ``voice``: mono,
    float, 48 kHz, starting at ``placement.voice_offset``; ``chains`` in the order of
    ``placement.chains``. The silences that lift the music are found on the voice's own level,
    as in the tool validated (the pauses of the timeline serve the placing only).
    ``RenderInputError`` for inputs that do not fit together."""
    voice = np.asarray(voice, dtype=np.float32)
    offset, length = placement.voice_offset, placement.length
    if voice.ndim != 1:
        raise RenderInputError("voice_shape", f"the voice is mono; got {voice.shape}")
    if offset + len(voice) > length:
        raise RenderInputError("voice_too_long", "the voice does not fit in the placement")
    if len(chains) != len(placement.chains):
        said = f"{len(chains)} chains for {len(placement.chains)} placed"
        raise RenderInputError("chain_count", said)
    bus = np.zeros((length, 2), dtype=np.float32)
    for chain, placed in zip(chains, placement.chains, strict=True):
        track = np.asarray(chain.track, dtype=np.float32)
        if track.ndim != 2 or track.shape[1] != 2 or len(track) != placed.end - placed.start:
            raise RenderInputError("chain_length",
                                   f"a chain of {track.shape} placed on "
                                   f"{placed.end - placed.start} samples")  # fmt: skip
        bus[placed.start : placed.end] += track
    bounds = (float(levels["levelling_db"][0]), float(levels["levelling_db"][1]))
    level_points = _level_points(bus, bounds)
    audible = []
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        factor = 10.0 ** (_ramps(start, stop - start, level_points, 0.0) / 20.0)
        part = (bus[start:stop] * factor[:, None]).astype(np.float32)
        bus[start:stop] = part
        audible.append(part[np.abs(part).max(axis=1) > AUDIBLE].astype(np.float64).mean(axis=1))
    voice_db = integrated_loudness(voice, RATE)
    music_db = integrated_loudness(np.concatenate(audible), RATE) if audible else -math.inf
    gain = 0.0
    if math.isfinite(voice_db) and math.isfinite(music_db):
        gain = round(voice_db - float(levels["under_voice_lu"]) - music_db, _DB_DIGITS)
    lift_points = _lift_points(voice, offset, length, float(levels["pause_min_s"]),
                               float(levels["pause_lift_db"]))  # fmt: skip
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        db = gain + _ramps(start, stop - start, lift_points, 0.0)
        part = bus[start:stop] * (10.0 ** (db / 20.0))[:, None]
        bus[start:stop] = part.astype(np.float32)
    song_db = float(levels["song_gain_db"])
    for chain, placed in zip(chains, placement.chains, strict=True):
        cue_points = _cue_points(chain.cues, song_db)
        if cue_points and any(value != 1.0 for _, value in cue_points):
            factor = _ramps(0, placed.end - placed.start, cue_points)
            part = bus[placed.start : placed.end] * factor[:, None]
            bus[placed.start : placed.end] = part.astype(np.float32)
    peak_points, lowered = _peak_points(bus, voice, offset)
    out = np.empty((length, 2), dtype=np.int16)
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        part = bus[start:stop]
        if peak_points:
            part = (part * _ramps(start, stop - start, peak_points)[:, None]).astype(np.float32)
        low, high = max(start, offset), min(stop, offset + len(voice))
        if high > low:  # the bus is not read again: the voice may be added in place
            part[low - start : high - start] += voice[low - offset : high - offset, None]
        out[start:stop] = to_pcm16(part)
    over = bool(np.any(np.abs(voice) > PEAK))
    ends = []
    for chain, placed in zip(chains, placement.chains, strict=True):
        at = placed.end - 1
        db = gain + _ramps(at, 1, level_points, 0.0)[0] + _ramps(at, 1, lift_points, 0.0)[0]
        factor = _ramps(at - placed.start, 1, _cue_points(chain.cues, song_db))[0]
        if peak_points:
            factor *= _ramps(at, 1, peak_points)[0]
        ends.append(float(db + 20.0 * math.log10(max(factor, 1e-12))))
    return MixOut(out, tuple(gain for _ in chains), lowered, over, tuple(ends))


# -- an opening or an ending ----------------------------------------------------------------

DUCK_BEFORE = RATE * 3 // 10  # 0.3 s: the music is lowered this long before a line
DUCK_AFTER = RATE // 5  # 0.2 s: and this long after it
DUCK_RAMP = RATE // 2  # 0.5 s: the lowering's ramps (a moving mean of it, in dB)


def _duck_points(spans: Sequence[tuple[int, int]], duck_db: float,
                 length: int) -> list[tuple[float, float]]:  # fmt: skip
    """The lowering, in dB: ``duck_db`` on the union of ``spans`` (bounded by the track),
    averaged over ``DUCK_RAMP``: exact at each edge plus or minus half the ramp, straight
    between them."""
    merged: list[list[int]] = []
    for low, high in sorted((max(0, a), min(length, b)) for a, b in spans):
        if high <= low:
            continue
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    if not merged:
        return []
    half = DUCK_RAMP / 2
    xs = sorted({x for low, high in merged for e in (low, high) for x in (e - half, e + half)})

    def mean_at(x: float) -> float:
        covered = sum(max(0.0, min(high, x + half) - max(low, x - half)) for low, high in merged)
        return duck_db * covered / DUCK_RAMP

    return [(x, mean_at(x)) for x in xs]


def mix_bookend(lines: Sequence[np.ndarray], starts: Sequence[int], track: np.ndarray,
                levels: Mapping[str, Any], voice_lufs: float, *, rise: int = 0,
                start_gain_db: float | None = None) -> MixOut:  # fmt: skip
    """The mix of an opening or an ending, as long as ``track`` (stereo float, played whole,
    without a cut or a fade): the music at ``voice_lufs + bookend_level_lu`` (measured on
    both channels), lowered by ``bookend_duck_db`` from ``DUCK_BEFORE`` before each line to
    ``DUCK_AFTER`` after it, ramps of ``DUCK_RAMP``; each line (mono float) copied at gain 1
    into both channels at its start; the peak rule of ``mix_chapter``. ``start_gain_db``: the
    music's gain at its first sample, reached the level over ``rise`` samples (an ending that
    goes on from the last chapter); without it, the level from the first sample."""
    track = np.asarray(track, dtype=np.float32)
    if track.ndim != 2 or track.shape[1] != 2:
        raise RenderInputError("track_shape", f"the track is stereo; got {track.shape}")
    if len(lines) != len(starts):
        raise RenderInputError("line_count", f"{len(lines)} lines for {len(starts)} starts")
    length = len(track)
    voice = np.zeros(length, dtype=np.float32)
    spans = []
    for line, at in zip(lines, starts, strict=True):
        line = np.asarray(line, dtype=np.float32)
        if line.ndim != 1 or at < 0 or at + len(line) > length:
            raise RenderInputError("line_overflow", "a line does not fit in the track")
        voice[at : at + len(line)] += line
        spans.append((at - DUCK_BEFORE, at + len(line) + DUCK_AFTER))
    music_db = integrated_loudness(track, RATE)
    target = voice_lufs + float(levels["bookend_level_lu"])
    gain = round(target - music_db, _DB_DIGITS) if math.isfinite(music_db) else 0.0
    duck = _duck_points(spans, float(levels["bookend_duck_db"]), length)
    base = [] if start_gain_db is None else [(0.0, float(start_gain_db)), (float(rise), gain)]
    bus = np.empty((length, 2), dtype=np.float32)
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        db = _ramps(start, stop - start, base, gain) + _ramps(start, stop - start, duck, 0.0)
        bus[start:stop] = (track[start:stop] * (10.0 ** (db / 20.0))[:, None]).astype(np.float32)
    peak_points, lowered = _peak_points(bus, voice, 0)
    out = np.empty((length, 2), dtype=np.int16)
    for start in range(0, length, _CHUNK):
        stop = min(start + _CHUNK, length)
        part = bus[start:stop]
        if peak_points:
            part = (part * _ramps(start, stop - start, peak_points)[:, None]).astype(np.float32)
        part = part + voice[start:stop, None]
        out[start:stop] = to_pcm16(part)
    return MixOut(out, (gain,), lowered, bool(np.any(np.abs(voice) > PEAK)))
