"""The sound the owner listens to before keeping a transition, and the check of a sound remade.

A listening sound is the music track of the splice, made by ``music_geometry.music_track``
(the very function that renders the chapters), without any gain or normalization, rounded to
16-bit integers. Its forms:

- ``splice``: ``before_s`` before a loop, a jump or a crossing, ``after_s`` after it;
- ``entry``: ``ENTRY_SILENCE_S`` of silence, then ``after_s`` from the entry (faded in);
- ``stop``: ``before_s`` up to the stop (faded out), then ``STOP_SILENCE_S`` of silence;
- ``loop3``: from ``before_s`` before the start of a loop, the loop taken three times, then
  ``after_s`` past its end.

A window that would leave the track is cut at its edge; the places returned say where each
splice really is in the sound.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from fullcast.music.placing import RATE, Leg, Splice
from fullcast.worker.music_geometry import music_track, placed_splices, to_pcm16

FORMS = ("splice", "entry", "stop", "loop3")
ENTRY_SILENCE_S = 1.0  # the silence heard before an entry
STOP_SILENCE_S = 2.0  # the silence heard after a stop
LOOP3_TIMES = 3  # how many times ``loop3`` takes its loop
TOLERANCE_DB = 60.0  # a remade sound passes when its residual is this far under the signal
_FORM_KINDS = {"splice": ("loop", "jump", "cross"), "entry": ("entry",), "stop": ("stop",),
               "loop3": ("loop",)}  # fmt: skip


def _samples(seconds: float) -> int:
    return round(seconds * RATE)


def _cut(track: str, kind: str, sample: int) -> Splice:
    """A clean cut that only bounds the window of a listening sound."""
    if kind == "entry":
        return Splice("", "entry", track, None, 0, sample, 0, "linear")
    return Splice("", "stop", track, None, sample, 0, 0, "linear")


def _leg(track: str, length: int, enter: Splice, path: tuple[Splice, ...], end: Splice) -> Leg:
    how = "cross" if end.kind == "cross" else "stop"
    return Leg("listen", track, length, enter, path, how, end, 0)


def _legs(lengths: Mapping[str, int], splice: Splice, form: str, before: int,
          after: int) -> list[Leg]:  # fmt: skip
    track, length = splice.track, lengths[splice.track]
    if form == "entry":
        end = min(length, splice.to_sample + after)
        return [_leg(track, length, splice, (), _cut(track, "stop", end))]
    if form == "stop":
        start = max(0, splice.from_sample - before)
        return [_leg(track, length, _cut(track, "entry", start), (), splice)]
    if form == "loop3":
        start = max(0, splice.to_sample - before)
        end = min(length, splice.from_sample + after)
        path = (splice,) * LOOP3_TIMES
        return [_leg(track, length, _cut(track, "entry", start), path, _cut(track, "stop", end))]
    start = max(0, splice.from_sample - before)
    if splice.kind != "cross":
        end = min(length, splice.to_sample + after)
        return [_leg(track, length, _cut(track, "entry", start), (splice,),
                     _cut(track, "stop", end))]  # fmt: skip
    other = str(splice.to_track)
    end = min(lengths[other], splice.to_sample + after)
    return [_leg(track, length, _cut(track, "entry", start), (), splice),
            _leg(other, lengths[other], splice, (), _cut(other, "stop", end))]  # fmt: skip


def listen_sound(
    decoded: Mapping[str, np.ndarray], splice: Splice, form: str, before_s: float, after_s: float
) -> tuple[np.ndarray, tuple[int, ...]]:
    """The listening sound of ``splice`` in ``form`` (16-bit integers, ``(n, 2)``) and the
    place of each of its splices in it, in samples. ``ValueError`` for a form that does not
    suit the splice's kind, and what ``music_track`` refuses."""
    if form not in FORMS:
        raise ValueError(f"unknown listening form {form!r}")
    if splice.kind not in _FORM_KINDS[form]:
        raise ValueError(f"{splice.id}: a {splice.kind} is not heard as {form!r}")
    lengths = {track: len(values) for track, values in decoded.items()}
    legs = _legs(lengths, splice, form, _samples(before_s), _samples(after_s))
    music = to_pcm16(music_track(decoded, legs))
    places = [at for each, at in placed_splices(legs) if each is splice]
    if form == "entry":
        lead = _samples(ENTRY_SILENCE_S)
        music = np.concatenate([np.zeros((lead, 2), dtype=np.int16), music])
        places = [at + lead for at in places]
    elif form == "stop":
        music = np.concatenate([music, np.zeros((_samples(STOP_SILENCE_S), 2), dtype=np.int16)])
    return music, tuple(places)


@dataclass(frozen=True)
class Verdict:
    """``how``: ``same``, ``rounding``, ``tolerance`` or ``failed``; the largest difference in
    16-bit units; the residual under the signal in dB, when it was measured."""

    how: str
    max_diff: int
    residual_db: float | None


def compare(listened: np.ndarray, remade: np.ndarray, *, decode_changed: bool) -> Verdict:
    """A sound remade against the sound listened to (16-bit integers): the same samples are
    ``same``; at most one unit apart, ``rounding``; only when the decoding changed, a residual
    at least ``TOLERANCE_DB`` under the signal over the whole window, ``tolerance``; otherwise
    (and for sounds of different lengths) ``failed``."""
    heard = np.asarray(listened, dtype=np.int64)
    again = np.asarray(remade, dtype=np.int64)
    if heard.shape != again.shape:
        common = min(len(heard), len(again))
        gap = int(np.max(np.abs(heard[:common] - again[:common]), initial=0))
        return Verdict("failed", gap, None)
    diff = heard - again
    gap = int(np.max(np.abs(diff), initial=0))
    if gap == 0:
        return Verdict("same", 0, None)
    if gap <= 1:
        return Verdict("rounding", gap, None)
    if not decode_changed:
        return Verdict("failed", gap, None)
    signal = float(np.sum(heard.astype(np.float64) ** 2))
    residual = float(np.sum(diff.astype(np.float64) ** 2))
    residual_db = 10.0 * np.log10(residual / signal) if signal > 0 else 0.0
    how = "tolerance" if residual_db <= -TOLERANCE_DB else "failed"
    return Verdict(how, gap, float(residual_db))


def compare_window(listened: np.ndarray, listened_at: int, track: np.ndarray, track_at: int, *,
                   before: int, after: int, decode_changed: bool) -> Verdict:  # fmt: skip
    """``compare`` on the window common to the sound listened to and a rendered track (16-bit
    integers, or a float music track, rounded here) around a splice, at ``listened_at`` in the
    one and ``track_at`` in the other: ``before`` samples before it and ``after`` after, bounded
    by the caller at the neighbouring splice and here at the edges of both. An empty window
    proves nothing: ``failed``."""
    rendered = np.asarray(track)
    if rendered.dtype.kind == "f":
        rendered = to_pcm16(rendered)
    ahead = min(before, listened_at, track_at)
    behind = min(after, len(listened) - listened_at, len(rendered) - track_at)
    if ahead + behind <= 0:
        return Verdict("failed", 0, None)
    return compare(listened[listened_at - ahead : listened_at + behind],
                   rendered[track_at - ahead : track_at + behind],
                   decode_changed=decode_changed)  # fmt: skip
