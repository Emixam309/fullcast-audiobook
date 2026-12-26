"""Bounded slices of a media item, and the two alerts of a prepared one (standard library only).

The worker never holds the GPU for a whole media item: its separation and its transcription go
slice by slice, one item each (spec, "Tranches bornées").

- ``fixed_slices``: for the separation, fixed bounds with an overlap. By construction no
  slice is empty, none is contained in the one before, and two neighbours always overlap by
  exactly the overlap: what this gives, ``media_assemble`` can always join.
- ``silence_slices``: for the transcription, bounds in the middle of silences of the voice
  track, always the same for the same levels; a slice without voice is not given.
- ``separation_suspect`` and ``speech_in_language``: the two alerts ``prepare`` raises.

No function here has a threshold of its own: each is given by the caller, from
``PrepareSettings``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fullcast.worker.protocol import Separated

# Decimal places kept for the bounds of a slice cut in silences (a millisecond).
_PLACES = 3


@dataclass(frozen=True)
class Slice:
    """One slice of a media item, in seconds; ``id`` its start in hundredths, on 7 digits."""

    id: str
    start: float
    end: float


def slice_id(start: float) -> str:
    return f"{round(start * 100):07d}"


def _slice(start: float, end: float) -> Slice:
    return Slice(slice_id(start), start, end)


def fixed_slices(seconds: float, size: float, overlap: float) -> list[Slice]:
    """Slices of ``size`` seconds covering ``seconds``, one starting every ``size - overlap``.
    The last ends at ``seconds``; a rest shorter than ``size / 4`` past the end of a slice is
    taken by that slice instead of making one more.

    Raises ``ValueError`` for settings under which the guarantees would not hold
    (``seconds <= 0``, ``overlap <= 0``, ``size <= 2 * overlap``)."""
    if seconds <= 0:
        raise ValueError(f"nothing to slice: {seconds} seconds")
    if overlap <= 0:
        raise ValueError(f"the slices must overlap: overlap {overlap} seconds")
    if size <= 2 * overlap:
        raise ValueError(f"a slice of {size} s must be longer than twice its overlap ({overlap} s)")
    step = size - overlap
    slices: list[Slice] = []
    index = 0
    while True:
        start = index * step
        end = start + size
        if end >= seconds or seconds - end < size / 4:
            slices.append(_slice(start, seconds))
            return slices
        slices.append(_slice(start, end))
        index += 1


def _cuts(levels: Sequence[float], frame: float, silence_db: float, min_silence: float) -> list:
    """The middle of each run of frames under ``silence_db`` lasting ``min_silence`` or more."""
    cuts, run = [], 0
    for index, level in enumerate([*levels, float("inf")]):
        if level < silence_db:
            run += 1
            continue
        if run and run * frame >= min_silence:
            cuts.append(round((index - run / 2) * frame, _PLACES))
        run = 0
    return cuts


def silence_slices(
    levels: Sequence[float],
    frame: float,
    size: float,
    *,
    silence_db: float,
    min_silence: float,
    voice_db: float,
) -> list[Slice]:
    """Slices of a track whose level is ``levels``, one per ``frame`` seconds: each bound in
    the middle of a silence (frames under ``silence_db`` for ``min_silence`` or more), the one
    nearest ``size`` seconds after the start without going past it; with no such silence, the
    slice is cut at ``size``. A slice where no frame is over ``voice_db`` is not given. The same
    levels always give the same slices."""
    if frame <= 0 or size <= 0:
        raise ValueError("the frame and the size must be positive")
    total = round(len(levels) * frame, _PLACES)
    cuts = _cuts(levels, frame, silence_db, min_silence)
    slices: list[Slice] = []
    start = 0.0
    while start < total:
        limit = start + size
        if limit >= total:
            end = total
        else:
            inside = [c for c in cuts if start < c <= limit]
            end = inside[-1] if inside else round(limit, _PLACES)
        first = math.floor(round(start / frame, 6))
        last = min(len(levels), math.ceil(round(end / frame, 6)))
        if any(level > voice_db for level in levels[first:last]):
            slices.append(_slice(start, end))
        start = end
    return slices


def separation_suspect(results: list[Separated], gap_db: float) -> bool:
    """Whether the rest is, on average, more than ``gap_db`` under the mix: the voice track is
    then nearly the mix itself (a separation that failed without an error)."""
    if not results:
        return False
    gaps = [r.mix_db - r.rest_db for r in results]
    return sum(gaps) / len(gaps) > gap_db


def speech_in_language(probabilities: list[float], floor: float) -> bool:
    """Whether the expected language is heard: the mean probability Whisper gave it on the
    first three slices with voice (the caller gives theirs, in order) reaches ``floor``. With
    no slice at all, no speech in the language was heard: False."""
    first = probabilities[:3]
    if not first:
        return False
    return sum(first) / len(first) >= floor
