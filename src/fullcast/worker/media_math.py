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


def join_with_gaps(pieces: list[np.ndarray], gaps: list[float], rate: int) -> np.ndarray:
    """Pieces put end to end, ``gaps[i]`` seconds of digital silence after piece ``i`` (the
    old tool's ``int(gap * rate)`` frames; the gap after the last piece is not added). No fade:
    each piece is joined as it is.

    Raises ``ValueError`` for no pieces, one gap per piece missing, a negative gap, or pieces
    of unlike channels."""
    if not pieces or len(pieces) != len(gaps):
        raise ValueError("one gap per piece, at least one piece")
    if any(g < 0 for g in gaps):
        raise ValueError("a gap cannot be negative")
    arrays = [np.asarray(p) for p in pieces]
    if any(a.ndim not in (1, 2) or a.shape[1:] != arrays[0].shape[1:] for a in arrays):
        raise ValueError("every piece must have the same channels")
    dtype = np.result_type(*arrays, np.float32)
    joined: list[np.ndarray] = []
    for rank, (piece, gap) in enumerate(zip(arrays, gaps, strict=True)):
        joined.append(piece.astype(dtype, copy=False))
        if rank < len(arrays) - 1:
            joined.append(np.zeros((int(gap * rate), *piece.shape[1:]), dtype=dtype))
    return np.concatenate(joined)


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


# -- clips: measures of one clip (as the earlier per-line register measured them) --

# Spectral frames of ``acoustics``: 1024 samples with a hop of 256 at 16 kHz, scaled to the rate.
SPECTRUM_FRAME = 1024 / 16000
SPECTRUM_HOP = 256 / 16000
# A frame is active above this share of the loudest frame's RMS.
ACTIVE_SHARE = 0.1
# A sample at or over this magnitude counts as clipped.
CLIP_LEVEL = 0.98
# Seconds of each edge ``edge_level`` measures.
EDGE_SECONDS = 0.02


def sliding_windows(seconds: float, window: float, hop: float) -> list[tuple[float, float]]:
    """The windows of ``window`` seconds every ``hop`` seconds that fit in ``seconds``; none
    when the clip is shorter than one window."""
    if seconds < window or window <= 0 or hop <= 0:
        return []
    count = int((seconds - window) / hop + 1e-9) + 1
    return [(k * hop, k * hop + window) for k in range(count)]


def _frames(mono: np.ndarray, rate: int) -> np.ndarray:
    size = max(2, int(round(SPECTRUM_FRAME * rate)))
    hop = max(1, int(round(SPECTRUM_HOP * rate)))
    if len(mono) < size:
        mono = np.concatenate([mono, np.zeros(size - len(mono))])
    count = 1 + (len(mono) - size) // hop
    index = np.arange(size)[None, :] + hop * np.arange(count)[:, None]
    return mono[index]


def acoustics(samples: np.ndarray, rate: int) -> dict[str, float]:
    """``db``: the RMS level of the active frames (over a tenth of the loudest frame's RMS);
    ``centroid`` (Hz) and ``flatness``: medians over the active frames; ``clipping``: the share
    of samples at or over ``CLIP_LEVEL``."""
    mono = np.asarray(samples, dtype=np.float64)
    if mono.ndim == 2:
        mono = mono.mean(axis=1)
    if mono.size == 0:
        return {"db": LEVEL_FLOOR_DB, "centroid": 0.0, "flatness": 0.0, "clipping": 0.0}
    frames = _frames(mono, rate)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    active = rms > ACTIVE_SHARE * rms.max() if rms.max() > 0 else np.zeros(len(rms), bool)
    level, centroid, flatness = LEVEL_FLOOR_DB, 0.0, 0.0
    if active.any():
        level = 20.0 * np.log10(np.sqrt(np.mean(rms[active] ** 2)) + 1e-9)
        spectrum = np.abs(np.fft.rfft(frames[active] * np.hanning(frames.shape[1]), axis=1))
        bins = np.fft.rfftfreq(frames.shape[1], 1.0 / rate)
        total = spectrum.sum(axis=1)
        weighted = (spectrum * bins).sum(axis=1) / np.maximum(total, 1e-12)
        centroids = np.where(total > 0, weighted, 0.0)
        power = np.maximum(spectrum**2, 1e-10)
        flat = np.exp(np.mean(np.log(power), axis=1)) / np.mean(power, axis=1)
        centroid, flatness = float(np.median(centroids)), float(np.median(flat))
    clipping = float(np.mean(np.abs(mono) >= CLIP_LEVEL))
    return {"db": max(float(level), LEVEL_FLOOR_DB), "centroid": centroid, "flatness": flatness,
            "clipping": clipping}  # fmt: skip


def floor_level(samples: np.ndarray, rate: int, speech: list[tuple[float, float]]) -> float:
    """The RMS level in dB of what lies outside the ``speech`` spans (seconds);
    ``LEVEL_FLOOR_DB`` when nothing does."""
    values = np.asarray(samples, dtype=np.float64)
    keep = np.ones(len(values), dtype=bool)
    for start, end in speech:
        keep[max(0, int(round(start * rate))) : max(0, int(round(end * rate)))] = False
    return db(values[keep])


def edge_level(samples: np.ndarray, rate: int) -> float:
    """The louder of the two edges, each ``EDGE_SECONDS`` long, in dB."""
    values = np.asarray(samples, dtype=np.float64)
    size = max(1, int(round(EDGE_SECONDS * rate)))
    return max(db(values[:size]), db(values[-size:]))


# -- voices: a row's centre, each clip's distance to it, its register relative to the row --


def unit_rows(vectors: np.ndarray) -> np.ndarray:
    """Each row scaled to length one (a row of zeros stays zeros)."""
    values = np.asarray(vectors, dtype=np.float64)
    if values.ndim == 1:
        values = values[None, :]
    norms = np.linalg.norm(values, axis=1, keepdims=True)
    return values / np.where(norms > 0, norms, 1.0)


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


def cosine_distances(vectors: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """One minus the cosine similarity of each row to ``centre``."""
    return 1.0 - unit_rows(vectors) @ _unit(np.asarray(centre, dtype=np.float64))


def two_pass_centre(vectors: np.ndarray, drop: float) -> tuple[np.ndarray, np.ndarray]:
    """The centre of the rows (mean of the unit rows, scaled to length one) and the mask of the
    rows it is computed from: from four rows on, the share ``drop`` least similar to a first
    centre is left out of a second (a clip of another voice under the same name)."""
    units = unit_rows(vectors)
    centre = _unit(units.mean(axis=0))
    kept = np.ones(len(units), dtype=bool)
    if len(units) >= 4:
        similarity = units @ centre
        kept = similarity >= np.percentile(similarity, drop * 100.0)
        centre = _unit(units[kept].mean(axis=0))
    return centre, kept


def worst_windows(windows: list[np.ndarray], centre: np.ndarray, whole: np.ndarray) -> np.ndarray:
    """For each clip, the largest distance of its windows to ``centre``; a clip without
    windows (shorter than one) has the distance of the whole clip (row of ``whole``)."""
    whole_distances = cosine_distances(whole, centre) if len(whole) else np.zeros(0)
    worst = np.empty(len(windows))
    for rank, rows in enumerate(windows):
        rows = np.asarray(rows)
        worst[rank] = (
            float(cosine_distances(rows, centre).max()) if len(rows) else whole_distances[rank]
        )
    return worst


def _reduced(values: np.ndarray) -> np.ndarray:
    return (values - np.nanmean(values)) / (np.nanstd(values) + 1e-9)


def relative_intensity(db: np.ndarray, f0: np.ndarray, centroid: np.ndarray) -> np.ndarray:
    """The mean of each clip's reduced deviations (level, pitch, brightness) from the means
    of its row; a pitch of 0 (nothing voiced) does not count."""
    import warnings

    pitch = np.asarray(f0, dtype=np.float64).copy()
    pitch[pitch <= 0] = np.nan
    parts = [_reduced(np.asarray(db, dtype=np.float64)), _reduced(pitch),
             _reduced(np.asarray(centroid, dtype=np.float64))]  # fmt: skip
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a row with no pitch at all
        return np.nanmean(parts, axis=0)


def thirds(values: np.ndarray) -> list[str]:
    """``low``, ``mid`` or ``high``: under the 33rd percentile, over the 67th, or between;
    under three values, all ``mid``."""
    values = np.asarray(values, dtype=np.float64)
    if len(values) < 3:
        return ["mid"] * len(values)
    low, high = np.nanpercentile(values, [33, 67])
    return ["low" if v < low else ("high" if v > high else "mid") for v in values]


def centres_by(vectors: np.ndarray, labels: list[str]) -> dict[str, np.ndarray]:
    """The centre (mean of the unit rows, scaled to length one) of the rows of each label."""
    units = unit_rows(vectors)
    names = np.asarray(labels)
    return {name: _unit(units[names == name].mean(axis=0)) for name in dict.fromkeys(labels)}


# -- groups: voices without names, clustered by likeness --


def _pairwise(vectors: np.ndarray) -> np.ndarray:
    units = unit_rows(vectors)
    return 1.0 - units @ units.T


def agglomerate(vectors: np.ndarray, link: float) -> np.ndarray:
    """``average_linkage`` on the cosine distance of the rows of ``vectors``."""
    if len(vectors) == 0:
        return np.zeros(0, dtype=int)
    return average_linkage(_pairwise(vectors), link)


def average_linkage(distances: np.ndarray, link: float) -> np.ndarray:
    """Labels of an average-linkage hierarchical clustering of the rows of a square matrix of
    distances: the two closest groups merge while their mean distance is under ``link``. Labels
    are numbered from 0 in the order of each group's first row, so the partition, not the input
    order, decides them. One row: one label; no row: no label."""
    count = len(distances)
    if count == 0:
        return np.zeros(0, dtype=int)
    between = np.array(distances, dtype=np.float64)
    np.fill_diagonal(between, np.inf)
    members: list[list[int]] = [[k] for k in range(count)]
    alive = np.ones(count, dtype=bool)
    while alive.sum() > 1:
        masked = np.where(alive[:, None] & alive[None, :], between, np.inf)
        first, second = np.unravel_index(int(np.argmin(masked)), masked.shape)
        if not masked[first, second] < link:
            break
        a, b = min(first, second), max(first, second)
        na, nb = len(members[a]), len(members[b])
        merged = (na * between[a] + nb * between[b]) / (na + nb)  # Lance-Williams, average
        between[a], between[:, a] = merged, merged
        between[a, a] = np.inf
        between[b], between[:, b] = np.inf, np.inf
        members[a] += members[b]
        members[b] = []
        alive[b] = False
    labels = np.empty(count, dtype=int)
    groups = sorted((min(m), m) for m in members if m)
    for label, (_, rows) in enumerate(groups):
        labels[rows] = label
    return labels


def merge_across(centres: np.ndarray, link: float) -> np.ndarray:
    """The rule of ``agglomerate`` on the centres of the groups of each media item: groups with
    the same label are taken for one voice. ``link`` is one for centres, tighter than the one
    for clips: centres are closer than clips are."""
    return agglomerate(centres, link)


def nearest(
    centre: np.ndarray, known: dict[str, np.ndarray], count: int
) -> list[tuple[str, float]]:
    """The ``count`` known centres closest to ``centre`` (cosine distance), closest first; equal
    distances by name."""
    if not known:
        return []
    names = sorted(known)
    distances = cosine_distances(
        np.stack([np.asarray(known[n], np.float64) for n in names]), centre
    )
    ranked = sorted(zip(distances.tolist(), names, strict=True))
    return [(name, float(distance)) for distance, name in ranked[:count]]


def attach_loose(vectors: np.ndarray, centres: np.ndarray, link: float) -> np.ndarray:
    """For each row, the index of the closest centre, or -1 when even that one is over
    ``link`` (or there is no centre)."""
    vectors = np.asarray(vectors, dtype=np.float64)
    if len(vectors) == 0 or len(centres) == 0:
        return np.full(len(vectors), -1, dtype=int)
    distances = 1.0 - unit_rows(vectors) @ unit_rows(centres).T
    closest = np.argmin(distances, axis=1)
    over = distances[np.arange(len(vectors)), closest] > link
    return np.where(over, -1, closest).astype(int)
