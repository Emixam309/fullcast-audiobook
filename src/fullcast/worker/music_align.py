"""The ``music_align`` op: an edit a source seems to make with a track, measured on the media item
(no GPU).

The recognition finds each edit at the resolution of its windows: a jump of the offset of one
track (a loop when it goes back, a jump when it goes forward) or a track that starts elsewhere
than at its start (an entry). A port of the owner's scripts, settings kept as they were:

- both sounds become log-mel spectra at 16 kHz, frames of 20 ms, each frame centred and of
  unit norm; two frames are alike by their cosine;
- refine: on each side, the offset from the media item to the track that makes the media item most
  like the track, within 2 s of the recognised one, frame by frame;
- the instant of the change is the one that explains the media item best (before it, the track at
  the first offset; after it, at the second, or nothing for an entry);
- each point is moved to the nearest beat of the track when one is within 0.15 s;
- proof: after the change the media item sounds clearly more like the track at its arrival than
  like the track going on, and the other way round before (0.5 to 6 s on each side); for an
  entry, the track is there after and not before. Confirmed from ``MARGIN`` of proof and
  ``QUALITY_MIN`` of likeness.

A confirmation says the edit exists in the source; it does not say the splice sounds right
outside the media item: the candidate is proposed and heard as any other
(skills/reference/music.md).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import music_candidates, music_form, music_io
from fullcast.worker.music_files import RATE, OutsideRoot, confined, pcm_sha256
from fullcast.worker.protocol import MusicAligned

MEL_RATE = 16000
HOP = 320  # 20 ms
FFT = 1024
MEL_BANDS = 64
LOG_FLOOR = 1e-6
FRAMES_PER_S = MEL_RATE / HOP  # 50
CHUNK = 4096  # frames transformed at a time

SEARCH_S = 2.0  # an offset is refined within this of the recognised one
SIDE_FAR_S, SIDE_NEAR_S = 8.0, 1.0  # each side is measured from this far to this near the change
SWITCH_S = 6.0  # the instant of the change is looked for this far around it
ENTRY_BACKGROUND = 0.5  # before an entry: half the median likeness of the track
SNAP_S = 0.15  # a point moves to a beat this close
PROOF_NEAR_S, PROOF_FAR_S = 0.5, 6.0
MARGIN = 0.08
QUALITY_MIN = 0.5

SPLICES = ("loop", "jump")
KINDS = (*SPLICES, "entry")


def spectrum(mono: np.ndarray) -> np.ndarray:
    """Log-mel frames (frames x bands) of ``mono`` at ``MEL_RATE``: centred frames of ``FFT``
    (Hann), power, Slaney mel bands, log, each frame centred and of unit norm."""
    data = np.asarray(mono, dtype=np.float64)
    padded = np.pad(data, FFT // 2)
    count = 1 + (len(padded) - FFT) // HOP if len(padded) >= FFT else 0
    freqs = np.fft.rfftfreq(FFT, 1.0 / MEL_RATE)
    bank = music_form._mel_filters(freqs, MEL_BANDS, MEL_RATE / 2.0)
    window = np.hanning(FFT + 1)[:-1]
    out = np.zeros((count, MEL_BANDS))
    for first in range(0, count, CHUNK):
        last = min(first + CHUNK, count)
        frames = padded[(np.arange(first, last) * HOP)[:, None] + np.arange(FFT)]
        power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
        out[first:last] = np.log(power @ bank.T + LOG_FLOOR)
    out -= out.mean(axis=1, keepdims=True)
    return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-9)


def likeness(media_item: np.ndarray, track: np.ndarray, t0: float, t1: float,
             offset: float) -> np.ndarray:  # fmt: skip
    """Frame by frame, the cosine of the media item over ``[t0, t1]`` (s) with the track moved by
    ``offset`` (s); 0 where either is outside its sound."""
    i = np.arange(int(t0 * FRAMES_PER_S), int(t1 * FRAMES_PER_S))
    j = i + int(round(offset * FRAMES_PER_S))
    ok = (i >= 0) & (i < len(media_item)) & (j >= 0) & (j < len(track))
    found = np.zeros(len(i))
    found[ok] = np.sum(media_item[i[ok]] * track[j[ok]], axis=1)
    return found


def refine(media_item: np.ndarray, track: np.ndarray, t0: float, t1: float,
           offset: float) -> tuple[float, float]:  # fmt: skip
    """The offset within ``SEARCH_S`` of ``offset`` where the media item over ``[t0, t1]`` is most
    like the track, and that likeness."""
    tried = offset + np.arange(-SEARCH_S, SEARCH_S + 0.001, 1.0 / FRAMES_PER_S)
    scores = [likeness(media_item, track, t0, t1, o).mean() for o in tried]
    best = int(np.argmax(scores))
    return float(tried[best]), float(scores[best])


def switch(before: np.ndarray, after: np.ndarray) -> int:
    """The frame where passing from the model ``before`` to ``after`` is most like the
    media item."""
    head = np.concatenate([[0], np.cumsum(before)])
    tail = np.concatenate([[0], np.cumsum(after[::-1])])[::-1]
    return int(np.argmax(head + tail))


def snap(at: float, beats: np.ndarray) -> float:
    """``at`` moved to the nearest beat (s) within ``SNAP_S``; else as it is."""
    if len(beats):
        nearest = float(beats[int(np.argmin(np.abs(beats - at)))])
        if abs(nearest - at) < SNAP_S:
            return round(nearest, 2)
    return round(at, 2)


@dataclass(frozen=True)
class Measured:
    confirmed: bool
    score_a: float  # proof before the change
    score_b: float  # proof after it
    from_s: float | None
    to_s: float | None
    ambiguous: bool
    quality: float
    at_s: float


def _versus(media_item: np.ndarray, track: np.ndarray, t0: float, t1: float, here: float,
            other: float) -> float:  # fmt: skip
    """How much more the media item over ``[t0, t1]`` is like the track at offset ``here`` than
    at ``other``."""
    return float(likeness(media_item, track, t0, t1, here).mean()
                 - likeness(media_item, track, t0, t1, other).mean())  # fmt: skip


def align_edit(media_item: np.ndarray, track: np.ndarray, beats: np.ndarray, kind: str,
               at_s: float, until_s: float, from_s: float | None,
               to_s: float) -> Measured:  # fmt: skip
    """Measure an edit on the spectra of the media item and of the track (``spectrum``):
    ``at_s`` where the media item plays the arrival, ``until_s`` where it last played the
    departure (``at_s`` for an entry), ``from_s`` and ``to_s`` the points recognised in the
    track; ``beats`` the track's beats in seconds."""
    t = at_s
    if kind in SPLICES and from_s is not None:
        off_a, quality_a = refine(media_item, track, until_s - SIDE_FAR_S, until_s - SIDE_NEAR_S,
                                  from_s - until_s)  # fmt: skip
        off_b, quality_b = refine(media_item, track, t + SIDE_NEAR_S, t + SIDE_FAR_S, to_s - t)
        w0, w1 = min(until_s, t) - SWITCH_S, max(until_s, t) + SWITCH_S
        k = switch(likeness(media_item, track, w0, w1, off_a),
                   likeness(media_item, track, w0, w1, off_b))  # fmt: skip
        tau = round(w0 + k / FRAMES_PER_S, 2)
        depart, arrive = snap(tau + off_a, beats), snap(tau + off_b, beats)
        o_a, o_b = depart - tau, arrive - tau
        after = _versus(media_item, track, tau + PROOF_NEAR_S, tau + PROOF_FAR_S, o_b, o_a)
        before = _versus(media_item, track, tau - PROOF_FAR_S, tau - PROOF_NEAR_S, o_a, o_b)
        quality = min(quality_a, quality_b)
    else:
        off_b, quality = refine(media_item, track, t + SIDE_NEAR_S, t + SIDE_FAR_S, to_s - t)
        w0, w1 = t - SWITCH_S, t + SWITCH_S
        s = likeness(media_item, track, w0, w1, off_b)
        k = switch(np.full(len(s), np.median(s) * ENTRY_BACKGROUND), s)
        tau = round(w0 + k / FRAMES_PER_S, 2)
        depart, arrive = None, snap(tau + off_b, beats)
        o = arrive - tau
        after = float(likeness(media_item, track, tau + PROOF_NEAR_S, tau + PROOF_FAR_S, o).mean()
                      - likeness(media_item, track, tau - PROOF_FAR_S, tau - PROOF_NEAR_S,
                                 o).mean())  # fmt: skip
        before = after
    proof = min(after, before)
    aligned = quality >= QUALITY_MIN
    return Measured(confirmed=aligned and proof >= MARGIN, score_a=round(before, 3),
                    score_b=round(after, 3), from_s=depart, to_s=arrive,
                    ambiguous=aligned and proof < MARGIN, quality=round(quality, 3),
                    at_s=tau)  # fmt: skip


def music_align(
    ctx: Any,
    params: Any,
    *,
    read: Callable[..., np.ndarray] = music_io.read_mono,
    read_pcm: Callable[[Path], np.ndarray] = music_io.read_pcm16,
) -> None:
    """Measure each edit; a confirmed one gives its candidate when the common rules keep it
    (``music_candidates.admissible``: those of the form do not apply to an edit of a source).
    Each file is read once per request."""
    total = len(params.items)
    spectra: dict[str, np.ndarray] = {}
    decoded: dict[str, np.ndarray] = {}
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            spec = json.loads(item.spec)
            track = spec["track"]
            source = confined(ctx, track["decoded"])
            media_item = confined(ctx, spec["media_item"])
            kind = spec["kind"]
            if kind not in KINDS:
                raise ValueError(kind)
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        except (ValueError, KeyError, TypeError):
            ctx.item_error(item.id, "bad_request", f"{item.id}: the spec cannot be read")
            continue
        if not source.is_file() or not media_item.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.id}: a sound is missing")
            continue
        try:
            key = str(source)
            if key not in decoded:
                decoded[key] = read_pcm(source)
            samples = decoded[key]
            if pcm_sha256(samples) != track["pcm_sha256"]:
                ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                continue
            if key not in spectra:  # both sounds through the same resampler
                spectra[key] = spectrum(read(source, MEL_RATE))
            heard = str(media_item)
            if heard not in spectra:
                spectra[heard] = spectrum(read(media_item, MEL_RATE))
            analysis = track["analysis"]
            beats = np.asarray(analysis.get("beats", []), dtype=np.float64) / RATE
            measured = align_edit(spectra[heard], spectra[key], beats, kind,
                                  float(spec["at_s"]), float(spec.get("until_s", spec["at_s"])),
                                  None if spec.get("from") is None else float(spec["from"]),
                                  float(spec["to"]))  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - one edit that cannot be measured
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}")
            continue
        from_sample = None if measured.from_s is None else round(measured.from_s * RATE)
        to_sample = None if measured.to_s is None else round(measured.to_s * RATE)
        found = ()
        if measured.confirmed and to_sample is not None:
            candidate = music_candidates.from_source(kind, from_sample, to_sample, analysis,
                                                     samples)  # fmt: skip
            if (
                candidate is not None
                and music_candidates._fits(candidate, len(samples))
                and music_candidates.admissible(candidate, analysis, track)
            ):
                # whether its points fall on an articulation is a fact, shown when heard
                depart, arrive = music_candidates._musical(candidate)
                on = all(music_candidates._articulated(analysis, p, candidate.origin)
                         for p in (depart, arrive) if p is not None)  # fmt: skip
                grid = analysis["analyzer"]["mode"]
                found = (replace(candidate, grid=grid, on_articulation=on),)
        ctx.result(item.id, MusicAligned(
            measured.confirmed, measured.score_a, measured.score_b, from_sample, to_sample,
            measured.ambiguous, found, measured.quality, measured.at_s,
        ))  # fmt: skip
    ctx.progress(total, total)
