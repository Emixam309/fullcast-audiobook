"""The media op ``media_recordings``: which parts of a source share a recording (the same
room, microphone and mastering), without the GPU. Every value is the request's.

Mode ``measure``, one media item: its voice track cut into ``parts`` equal parts (fewer when a
part would last less than ``min_part_seconds``, one at least). Per part, from the power spectrum
of its frames: the speech frames (over the 40th percentile of energy), their mean spectrum in
third-octave bands from 80 Hz (``BAND_COUNT`` bands, to about 13 kHz) in dB, centred on its
mean, a band over the track's Nyquist being null; and the noise floor (the 5th percentile of
energy, in dB under the median of the speech). A part with no sound has no measure. ``output``
(``spectrum.json``)::

    {"format": 1, "track": digest, "cut": [parts, min_part_seconds],
     "parts": [{"start": s, "end": s, "bands": [dB|null...]|null, "floor": dB|null}]}

Mode ``group``, one source: the parts of the measured media items gathered by average linkage on
the mean absolute difference per band (dB; bands null in one part are left out for all, and
each spectrum is centred again on those kept), the floor counting as one more band weighted
``floor_weight``, while under ``link_db``. The main recording is the group with the most
seconds; a part of another group joins it when its spectrum is within ``join_db`` of the main's
median spectrum and its floor within ``join_floor_db`` of its median floor. ``output``
(``recordings.json``)::

    {"format": 1, "inputs": digest, "media_items": {"<source>:<code>": track digest},
     "recordings": [{"id": "r1", "seconds": s, "floor": dB, "distance": dB}],
     "parts": [{"media_item": "<source>:<code>", "start": s, "end": s, "recording": "r1"|"",
                "distance": dB|null, "floor": dB|null}]}

``r1`` is the main recording, then by decreasing seconds; ``distance``: to the main's median
spectrum (a recording's: the mean of its parts').
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.media_voices import _inside, _Missing, _write_text
from fullcast.worker.protocol import RecordingsDone

SPECTRUM_FORMAT = 1
RECORDINGS_FORMAT = 1
# The shape of the measure, not thresholds.
FRAME = 2048
BAND_COUNT = 22
LOWEST_BAND_HZ = 80.0
SPEECH_PERCENTILE = 40
FLOOR_PERCENTILE = 5
_BLOCK = 1024  # frames transformed at once: a long chapter is not held as spectra

Loader = Callable[[Path], tuple[Any, int]]


def _soundfile_load(path: Path) -> tuple[Any, int]:
    import soundfile

    samples, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return samples.mean(axis=1), rate


def part_count(seconds: float, parts: int, min_part_seconds: float) -> int:
    """``parts``, or fewer when a part would last less than ``min_part_seconds``; one at
    least."""
    count = parts
    while count > 1 and seconds / count < min_part_seconds:
        count -= 1
    return max(count, 1)


def measure(samples: Any, rate: int) -> tuple[list[float | None], float] | None:
    """The speech spectrum (dB per band, centred) and the noise floor of a part; None for a
    part with no sound."""
    import numpy as np

    hop = FRAME // 2
    if len(samples) < FRAME:
        return None
    edges = LOWEST_BAND_HZ * 2 ** (np.arange(BAND_COUNT + 1) / 3)
    frequencies = np.fft.rfftfreq(FRAME, 1 / rate)
    masks = [
        (frequencies >= low) & (frequencies < high) if high <= rate / 2 else None
        for low, high in zip(edges[:-1], edges[1:], strict=True)
    ]
    masks = [m if m is not None and m.any() else None for m in masks]
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::hop]
    window = np.hanning(FRAME)
    energy, bands = [], []
    for first in range(0, len(frames), _BLOCK):
        power = np.abs(np.fft.rfft(frames[first : first + _BLOCK] * window, axis=1)) ** 2
        energy.append(power.sum(axis=1))
        bands.append(np.stack([power[:, m].mean(axis=1) for m in masks if m is not None], axis=1))
    energy, bands = np.concatenate(energy), np.concatenate(bands)
    speech = energy > np.percentile(energy, SPEECH_PERCENTILE)
    if not speech.any():
        return None
    decibels = 10 * np.log10(bands[speech].mean(axis=0) + 1e-12)
    values = iter((decibels - decibels.mean()).tolist())
    floor = 10 * np.log10(np.percentile(energy, FLOOR_PERCENTILE) + 1e-12)
    floor -= 10 * np.log10(np.median(energy[speech]) + 1e-12)
    return [None if m is None else round(next(values), 3) for m in masks], round(float(floor), 3)


def group_parts(
    parts: list[dict], *, link_db: float, floor_weight: float, join_db: float, join_floor_db: float
) -> list[dict]:
    """``recording`` and ``distance`` set on each of ``parts`` (``start``, ``end``, ``bands``,
    ``floor``); the recordings found, the main one first."""
    import numpy as np

    from fullcast.worker import media_math

    for part in parts:
        part.update(recording="", distance=None)
    found = [p for p in parts if p["bands"] is not None]
    if not found:
        return []
    kept = [n for n in range(len(found[0]["bands"]))
            if all(n < len(p["bands"]) and p["bands"][n] is not None for p in found)]  # fmt: skip
    spectra = np.array([[p["bands"][n] for n in kept] for p in found], dtype=np.float64)
    spectra -= spectra.mean(axis=1, keepdims=True)
    floors = np.array([p["floor"] for p in found], dtype=np.float64)
    features = np.hstack([spectra, floors[:, None] * floor_weight])
    between = np.stack([np.abs(features - row).mean(axis=1) for row in features])
    labels = media_math.average_linkage(between, link_db)
    seconds = np.array([p["end"] - p["start"] for p in found])
    main = max(range(labels.max() + 1), key=lambda g: seconds[labels == g].sum())
    spectrum = np.median(spectra[labels == main], axis=0)
    floor = float(np.median(floors[labels == main]))
    distances = np.abs(spectra - spectrum).mean(axis=1)
    near = (distances <= join_db) & (np.abs(floors - floor) <= join_floor_db)
    labels[near] = main
    groups = sorted(
        (np.flatnonzero(labels == g) for g in np.unique(labels)),
        key=lambda rows: (labels[rows[0]] != main, -seconds[rows].sum(), rows[0]),
    )
    recordings = []
    for number, rows in enumerate(groups, start=1):
        name = f"r{number}"
        for row in rows:
            found[row].update(recording=name, distance=round(float(distances[row]), 3))
        recordings.append({
            "id": name,
            "seconds": round(float(seconds[rows].sum()), 3),
            "floor": round(float(np.median(floors[rows])), 3),
            "distance": round(float(distances[rows].mean()), 3),
        })  # fmt: skip
    return recordings


def _existing(ctx: Any, value: str) -> Path:
    path = ctx.resolve(value)
    if not path.is_file():
        raise _Missing("missing_file", f"{value} does not exist")
    return path


def _measure(ctx: Any, params: Any, item: Any, load: Loader) -> RecordingsDone:
    samples, rate = load(_existing(ctx, item.audio))
    seconds = len(samples) / rate
    count = part_count(seconds, params.parts, params.min_part_seconds)
    bounds = [round(n * len(samples) / count) for n in range(count + 1)]
    parts = []
    for a, b in zip(bounds[:-1], bounds[1:], strict=True):
        found = measure(samples[a:b], rate)
        bands, floor = found if found else (None, None)
        parts.append({"start": round(a / rate, 3), "end": round(b / rate, 3),
                      "bands": bands, "floor": floor})  # fmt: skip
    record = {"format": SPECTRUM_FORMAT, "track": item.digest,
              "cut": [params.parts, params.min_part_seconds], "parts": parts}  # fmt: skip
    _write_text(ctx.resolve(item.output), json.dumps(record) + "\n")
    return RecordingsDone(item.output, len(parts))


def _group(ctx: Any, params: Any, item: Any, load: Loader) -> RecordingsDone:
    parts, tracks = [], {}
    for media_item in item.media_items:
        path = _existing(ctx, media_item.spectrum)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            tracks[media_item.media_item] = str(record["track"])
            parts += [
                {"media_item": media_item.media_item, "start": float(p["start"]),
                 "end": float(p["end"]), "bands": p["bands"], "floor": p["floor"]}
                for p in record["parts"]
            ]  # fmt: skip
        except (ValueError, KeyError, TypeError) as exc:
            raise _Missing("failed", f"cannot read {media_item.spectrum}: {exc}") from exc
    recordings = group_parts(
        parts, link_db=params.link_db, floor_weight=params.floor_weight,
        join_db=params.join_db, join_floor_db=params.join_floor_db,
    )  # fmt: skip
    for part in parts:
        del part["bands"]
    record = {"format": RECORDINGS_FORMAT, "inputs": item.digest, "media_items": tracks,
              "recordings": recordings, "parts": parts}  # fmt: skip
    _write_text(ctx.resolve(item.output), json.dumps(record) + "\n")
    return RecordingsDone(item.output, len(parts), len(recordings))


def _refusal(ctx: Any, item: Any) -> str:
    """Why ``item`` cannot be served, or an empty string."""
    if item.mode == "measure":
        if not item.audio:
            return "a measure needs a voice track"
    elif item.mode == "group":
        if not item.media_items:
            return "a group needs measured media items"
    else:
        return f"mode {item.mode!r} is not served"
    paths = [item.output, *([item.audio] if item.audio else []),
             *(e.spectrum for e in item.media_items)]  # fmt: skip
    if not all(_inside(ctx, ctx.resolve(path)) for path in paths):
        return "files outside the project"
    return ""


def media_recordings(ctx: Any, params: Any, *, load: Loader | None = None) -> None:
    """Each item in its mode; one ``RecordingsDone`` per item written."""
    load = load or _soundfile_load
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total, "working")
        refusal = _refusal(ctx, item)
        if refusal:
            ctx.item_error(item.id, "bad_request", refusal)
            continue
        try:
            result = (_measure if item.mode == "measure" else _group)(ctx, params, item, load)
        except _Missing as exc:
            ctx.item_error(item.id, exc.code, str(exc))
            continue
        except (OSError, RuntimeError) as exc:  # soundfile raises RuntimeError
            ctx.item_error(item.id, "failed", f"cannot measure {item.id}: {exc}")
            continue
        ctx.result(item.id, result)
    ctx.progress(total, total)
