"""Form of a track, in numpy (worker side): real silences, sections and their kinds, the points
where the music itself moves on (articulations), real repeats of bars, and the key moment.

A port of the analysis the owner validated by ear on hundreds of tracks: its steps and
thresholds are kept as they were. Times come in as samples of the canonical decoding and go out
as samples. The beats are an input (a model, a hand-made grid, or a fallback without downbeats:
``Beats.mode``); nothing here reads a file or loads a model.

- ``silences``: frames of 20 ms whose level is under the 95th percentile minus 38 dB for at
  least 0.25 s. A dip is not a silence.
- ``sections``: levels every 0.5 s (median over 1.5 s) and brightness (spectral centroid, median
  over 2.5 s); stops (18 dB under the 3 s around, 0.3 to 3 s long) and a final cut (20 dB down
  in 2 s from near the top, never back); boundaries where the 4 s before and after differ by
  4 dB or by 25 % of brightness; kinds from the level against the track's top, the robust slope
  in dB per 10 s and the change of brightness; short ragged sections merged; a sustained
  acceleration of the beat is a rise; the weaker tail after the last loud part is the end.
  Interior boundaries are moved to the nearest downbeat when there is one.
- ``articulations``: section starts; Foote novelty peaks on the bar self-similarity matrix
  (chroma, mel bands and level per bar, checkerboard kernels of 2 and 4 bars); phrase starts
  every 4 bars from a section start, marked confirmed when a novelty peak falls there;
  entries: the attack after a silence, and a hit (8 dB up in a second to a loud level).
- ``repeats``: pairs of downbeats whose two bars before or after have the same sound (log-mel
  gap under 3.5 dB within +-70 ms), confirmed by a waveform correlation of 0.45 over 2 s that
  also gives the exact sample of the return.
- ``key_moment``: the first hit after a rise, a stop or a calm part, or the end of the rise it
  launches; else the end of a rise; never simply the loudest point; none on a uniform track.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from fullcast.worker.music_loudness import level_profile

MODES = ("full", "manual", "degraded")
SECTION_KINDS = ("settle", "ambient", "rise", "loud", "fall", "stop", "silence", "end")
ARTICULATION_KINDS = ("section", "phrase", "novelty", "entry")

# -- silences
SILENCE_FRAME_S = 0.02
SILENCE_PERCENTILE = 95.0
SILENCE_BELOW_DB = 38.0
SILENCE_MIN_S = 0.25
INTERIOR_MARGIN_S = 0.5  # a silence this close to either end is not an entry point

# -- level and brightness frames
STEP_S = 0.5
LEVEL_FLOOR_DB = -120.0  # 20 log10(1e-6)
LEVEL_MEDIAN_FRAMES = 3
CENTROID_MEDIAN_FRAMES = 5
CENTROID_MAX_HZ = 5512.5  # the band the centroid was measured on (a decoding at 11025 Hz)
CENTROID_FLOOR = 1e-6
ACTIVE_RANGE_DB = 40.0  # frames this far under the top are before or after the music
TOP_PERCENTILE = 98.0

# -- stops and the final cut
NEIGHBOURS_S = 3.0
STOP_BELOW_DB = 18.0
STOP_MIN_S, STOP_MAX_S = 0.3, 3.0
STOP_RECOVERY_DB = 10.0
CUT_FROM_TOP_DB = 8.0
CUT_FRAMES = 4
CUT_DROP_DB = 20.0
CUT_NEVER_BACK_DB = 12.0
DIP_BELOW_DB = 8.0  # frames this far under their neighbours are left out of means and slopes

# -- boundaries
SETTLE_WINDOW_S = 10.0
SETTLE_BELOW_DB = 4.0
BOUNDARY_WINDOW_S = 4.0
BOUNDARY_LEVEL_DB = 4.0
BOUNDARY_BRIGHTNESS = 0.25  # in log of the centroid

# -- kinds
SLOPE_PAIR_STRIDE = 3
SLOPE_MIN_FRAMES = 6
EDGE_FRAMES = 2  # 1 s left out at each edge of a long enough section
QUIET_BELOW_DB = 30.0
RISE_SLOPE = 0.5
RISE_GAIN_DB = 2.0
RISE_BRIGHTNESS = 0.15
RISE_BRIGHTNESS_GAIN_DB = -1.0
FALL_SLOPE = -0.5
FALL_GAIN_DB = -2.0
FALL_GAIN_LONG_DB = -4.0
FALL_LONG_S = 20.0
LOUD_WITHIN_DB = 6.0
SHORT_SECTION_S = 6.0
SHORT_SAME_LEVEL_DB = 6.0
BRIGHTER = 0.3  # log of the centroid against the stable section before
BRIGHTER_LEVEL_DB = 6.0

# -- acceleration (local tempo from the beats)
TEMPO_WINDOW_S = 4.0
PLATEAU_MIN_S = 15.0
PLATEAU_TOLERANCE = 0.03
PLATEAU_MEDIAN_S = 4.0
ACCEL_BEFORE_S = 30.0
ACCEL_BEFORE_MIN_S = 8.0
ACCEL_PERCENTILE = 90.0
ACCEL_RATIO = (1.10, 1.25)  # beyond, the estimator switches pulse
ACCEL_SPLIT_MIN_S = 2.0

# -- end
END_WEAKER_DB = 3.0
LONG_LOUD_S = 20.0
TAIL_MAX_S = 20.0

# -- hits
HIT_BEFORE_S = 2.0
HIT_AFTER_S = 1.0
HIT_RISE_DB = 8.0
HIT_GAP_S = 4.0

# -- key moment and uniform
KEY_RISE_WITHIN_DB = 4.0
KEY_OPENING_S = 3.0  # a hit this close to the start of the music counts only when no other does
KEY_BEFORE_S = (1.5, 0.6)  # the section before a hit ends this far before or after it
KEY_RISE_FROM_S = 0.6  # the section a hit launches starts no earlier than this before it
KEY_AFTER_RISE_S = 0.1
KEY_STOP_WITHIN_S = 2.0
KEY_AFTER_KINDS = ("rise", "stop", "ambient", "settle", "silence")
UNIFORM_BELOW_DB = 5.0

# -- spectrum (the measures were made at 22050 Hz, 2048-point frames, 256 apart)
SPECTRUM_RATE = 22050
SPECTRUM_FFT = 2048
SPECTRUM_HOP = 256
SPECTRUM_CHUNK = 512  # frames transformed at a time
MEL_BANDS_REPEATS = 96
MEL_BANDS_NOVELTY = 40
TOP_DB = 80.0
CHROMA_MIN_HZ = 32.70  # C1, seven octaves up
CHROMA_MAX_HZ = 4186.0
RMS_FLOOR = 1e-5

# -- articulations
NOVELTY_KERNELS = (2, 4)  # bars
NOVELTY_PERCENTILE = 75.0
LEVEL_FEATURE_WEIGHT = 0.5
SECTION_TO_DOWNBEAT_S = 0.6
PHRASE_BARS = 4

# -- repeats
REPEAT_BARS = 2
REPEAT_GAP_DB = 3.5
REPEAT_SHIFT_FRAMES = 6  # +-70 ms
REPEAT_MIN_DOWNBEATS = 4
REFINE_WINDOW_S = 2.0
REFINE_MARGIN_S = 0.15
REFINE_MIN_CORRELATION = 0.45

_KIND_RANK = {"section": 0, "phrase": 1, "novelty": 2, "entry": 3}


@dataclass(frozen=True)
class Beats:
    """Beats and downbeats in samples of the decoding; ``downbeats`` is empty in ``degraded``."""

    beats: tuple[int, ...]
    downbeats: tuple[int, ...]
    bpm: float
    mode: str


# -- shared measures --------------------------------------------------------------------------


def _mono(samples: np.ndarray) -> np.ndarray:
    data = np.asarray(samples)
    scale = 32768.0 if np.issubdtype(data.dtype, np.integer) else 1.0
    mono = data.mean(axis=1, dtype=np.float64) if data.ndim == 2 else data.astype(np.float64)
    return mono / scale


def _median_filter(values: np.ndarray, size: int) -> np.ndarray:
    """Running median, ends mirrored as ``scipy.ndimage.median_filter`` does by default."""
    if len(values) == 0:
        return values.copy()
    padded = np.pad(values, size // 2, mode="symmetric")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, size), axis=1)


def _mel_filters(freqs: np.ndarray, bands: int, fmax: float) -> np.ndarray:
    """Slaney mel filters (area-normalised triangles), as librosa builds them."""

    def to_mel(hz):
        hz = np.asarray(hz, dtype=np.float64)
        linear = hz / (200.0 / 3)
        logs = 15.0 + np.log(np.maximum(hz, 1e-10) / 1000.0) / (np.log(6.4) / 27.0)
        return np.where(hz >= 1000.0, logs, linear)

    def to_hz(mel):
        linear = mel * (200.0 / 3)
        logs = 1000.0 * np.exp((np.log(6.4) / 27.0) * (mel - 15.0))
        return np.where(mel >= 15.0, logs, linear)

    edges = to_hz(np.linspace(to_mel(0.0), to_mel(fmax), bands + 2))
    weights = np.zeros((bands, len(freqs)))
    for band in range(bands):
        low, mid, high = edges[band : band + 3]
        up = (freqs - low) / max(mid - low, 1e-10)
        down = (high - freqs) / max(high - mid, 1e-10)
        weights[band] = np.maximum(0.0, np.minimum(up, down)) * (2.0 / (high - low))
    return weights


def _power_db(power: np.ndarray) -> np.ndarray:
    db = 10.0 * np.log10(np.maximum(power, 1e-10))
    return np.maximum(db, db.max() - TOP_DB) if db.size else db


@dataclass
class _Spectrum:
    hop: int  # samples between two frames (frame j is centred on j * hop)
    mel_repeats: np.ndarray  # dB, bands x frames
    mel_novelty: np.ndarray  # dB, bands x frames
    chroma: np.ndarray  # 12 x frames, each frame scaled to its maximum
    rms: np.ndarray  # root mean square of each frame (before the window)
    centroid: np.ndarray  # Hz, frames


def _spectrum(mono: np.ndarray, rate: int) -> _Spectrum:
    """One short-time transform for every spectral measure (Hann window, centred frames)."""
    size = max(16, round(SPECTRUM_FFT * rate / SPECTRUM_RATE))
    hop = max(1, round(SPECTRUM_HOP * rate / SPECTRUM_RATE))
    padded = np.pad(mono, size // 2)
    count = 1 + max(0, len(padded) - size) // hop if len(padded) >= size else 0
    top = SPECTRUM_RATE / 2.0
    freqs = np.fft.rfftfreq(size, 1.0 / rate)
    used = int(np.searchsorted(freqs, top, side="right"))  # nothing above is measured
    freqs = freqs[:used]
    window = np.hanning(size + 1)[:-1]
    mel_r = _mel_filters(freqs, MEL_BANDS_REPEATS, top).astype(np.float32)
    mel_n = _mel_filters(freqs, MEL_BANDS_NOVELTY, top).astype(np.float32)
    in_chroma = (freqs >= CHROMA_MIN_HZ) & (freqs <= CHROMA_MAX_HZ)
    classes = np.zeros((12, len(freqs)), dtype=np.float32)
    pitch = np.round(12.0 * np.log2(freqs[in_chroma] / 440.0)).astype(int) + 9
    classes[pitch % 12, np.flatnonzero(in_chroma)] = 1.0
    in_centroid = freqs <= CENTROID_MAX_HZ
    out_r = np.zeros((MEL_BANDS_REPEATS, count))
    out_n = np.zeros((MEL_BANDS_NOVELTY, count))
    chroma = np.zeros((12, count))
    rms = np.zeros(count)
    centroid = np.zeros(count)
    for first in range(0, count, SPECTRUM_CHUNK):
        last = min(first + SPECTRUM_CHUNK, count)
        starts = np.arange(first, last) * hop
        frames = padded[starts[:, None] + np.arange(size)]
        rms[first:last] = np.sqrt(np.mean(frames**2, axis=1))
        magnitude = np.abs(np.fft.rfft(frames * window, axis=1)[:, :used]).astype(np.float32)
        power = magnitude**2
        out_r[:, first:last] = mel_r @ power.T
        out_n[:, first:last] = mel_n @ power.T
        chroma[:, first:last] = classes @ magnitude.T
        band = magnitude[:, in_centroid]
        total = band.sum(axis=1)
        centroid[first:last] = np.where(
            total > 0, (band * freqs[in_centroid]).sum(axis=1) / np.maximum(total, 1e-30), 0.0
        )
    chroma /= np.maximum(chroma.max(axis=0, keepdims=True), 1e-10)
    return _Spectrum(hop, _power_db(out_r), _power_db(out_n), chroma, rms, centroid)


def _bars(downbeats: tuple[int, ...]) -> np.ndarray:
    return np.asarray(sorted(set(downbeats)), dtype=np.int64)


# -- silences ---------------------------------------------------------------------------------


def silences(samples: np.ndarray, rate: int) -> list[tuple[int, int]]:
    """Real silences ``(start, end)``: 20 ms frames under the 95th percentile minus 38 dB for at
    least 0.25 s."""
    return _silences(_mono(samples), rate)


def _silences(mono: np.ndarray, rate: int) -> list[tuple[int, int]]:
    frame = max(1, int(SILENCE_FRAME_S * rate))
    levels = level_profile(mono, rate, SILENCE_FRAME_S)
    if not len(levels):
        return []
    low = levels < np.percentile(levels, SILENCE_PERCENTILE) - SILENCE_BELOW_DB
    found, k = [], 0
    while k < len(low):
        if not low[k]:
            k += 1
            continue
        j = k
        while j < len(low) and low[j]:
            j += 1
        if (j - k) * frame >= SILENCE_MIN_S * rate:
            found.append((k * frame, j * frame))
        k = j
    return found


# -- sections ---------------------------------------------------------------------------------


@dataclass
class _Levels:
    frame: int  # samples per step
    db: np.ndarray  # level per step, median-smoothed
    centroid: np.ndarray  # brightness per step, median-smoothed
    first: int  # first and last frames of the music
    last: int
    top: float  # the track's loud level


def _levels(mono: np.ndarray, rate: int, spectrum: _Spectrum) -> _Levels:
    frame = int(STEP_S * rate)
    raw = np.maximum(level_profile(mono, rate, STEP_S), LEVEL_FLOOR_DB)
    db = _median_filter(raw, LEVEL_MEDIAN_FRAMES)
    times = np.arange(len(db)) * frame
    spectral_times = np.arange(len(spectrum.centroid)) * spectrum.hop
    centroid = (
        np.interp(times, spectral_times, spectrum.centroid) if len(spectral_times) else 0 * db
    )
    centroid = _median_filter(centroid, CENTROID_MEDIAN_FRAMES) + CENTROID_FLOOR
    if not len(db):
        return _Levels(frame, db, centroid, 0, -1, 0.0)
    active = np.flatnonzero(db > db.max() - ACTIVE_RANGE_DB)
    first, last = (int(active[0]), int(active[-1])) if len(active) else (0, len(db) - 1)
    top = float(np.percentile(db[first : last + 1], TOP_PERCENTILE))
    return _Levels(frame, db, centroid, first, last, top)


def _local_tempo(beats: tuple[int, ...], count: int, frame: int, rate: int) -> np.ndarray | None:
    """Beats per minute around each step, from the median interval of the beats within +-4 s."""
    points = np.asarray(sorted(set(beats)), dtype=np.float64)
    if len(points) < 3:
        return None
    gaps = np.diff(points)
    middles = (points[:-1] + points[1:]) / 2.0
    half = TEMPO_WINDOW_S * rate
    tempo = np.empty(count)
    for k in range(count):
        at = k * frame
        near = gaps[np.abs(middles - at) <= half]
        if not len(near):
            near = gaps[[int(np.argmin(np.abs(middles - at)))]]
        tempo[k] = 60.0 * rate / float(np.median(near))
    return tempo


def _hits(lv: _Levels) -> list[int]:
    """Frames of a sudden attack: 8 dB over the 2 s before, within a second, to a loud level."""
    db, found = lv.db, []
    before, after = int(HIT_BEFORE_S / STEP_S), int(HIT_AFTER_S / STEP_S)
    for i in range(lv.first, lv.last - 2):
        prior = db[max(lv.first, i - before) : i].mean() if i > lv.first else db[lv.first] - 40
        level = db[i : i + after].mean()
        if (
            level >= lv.top - LOUD_WITHIN_DB
            and level - prior >= HIT_RISE_DB
            and (not found or i - found[-1] > int(HIT_GAP_S / STEP_S))
        ):
            found.append(i)
    return found


def _raw_sections(lv: _Levels, tempo: np.ndarray | None) -> list[dict]:
    """The sections in steps (``a``, ``b``), with their kind and measures."""
    db, cen, first, last, top = lv.db, lv.centroid, lv.first, lv.last, lv.top
    count = len(db)
    w3 = int(NEIGHBOURS_S / STEP_S)

    stops = []
    i = first + w3
    while i < last - w3:
        around = np.median(np.r_[db[max(first, i - w3) : i], db[i + 1 : i + 1 + w3]])
        if db[i] < around - STOP_BELOW_DB:
            j = i
            while j < last and db[j] < around - STOP_BELOW_DB:
                j += 1
            if (
                STOP_MIN_S <= (j - i) * STEP_S <= STOP_MAX_S
                and db[j : j + w3].mean() > around - STOP_RECOVERY_DB
            ):
                stops.append((i, j))
            i = j + 1
        else:
            i += 1
    cut = None
    for i in range(first + CUT_FRAMES, last + 1):
        before = db[max(first, i - CUT_FRAMES) : i].max()
        if (
            before >= top - CUT_FROM_TOP_DB
            and db[i : i + CUT_FRAMES].max() < before - CUT_DROP_DB
            and db[i:].max() < before - CUT_NEVER_BACK_DB
        ):
            cut = i
            break

    dips = np.zeros(count, bool)
    for i in range(first, last + 1):
        dips[i] = (
            db[i] < np.median(db[max(first, i - w3) : min(last + 1, i + w3 + 1)]) - DIP_BELOW_DB
        )
    for a, b in stops:
        dips[a:b] = True

    def mean(values, a, b):
        keep = ~dips[a:b]
        return float(values[a:b][keep].mean()) if keep.any() else float(values[a:b].mean())

    settle = first
    w10 = int(SETTLE_WINDOW_S / STEP_S)
    while (
        settle < last - w10 and db[settle] < np.median(db[settle : settle + w10]) - SETTLE_BELOW_DB
    ):
        settle += 1

    w4 = int(BOUNDARY_WINDOW_S / STEP_S)
    bounds = {first, last + 1}
    if settle > first:
        bounds.add(settle)
    for a, b in stops:
        bounds |= {a, b}
    if cut:
        bounds.add(cut)
    scores = []
    for i in range(settle + w4, (cut or last) - w4):
        d_db = abs(mean(db, i, i + w4) - mean(db, i - w4, i))
        d_cen = abs(np.log(mean(cen, i, i + w4) / mean(cen, i - w4, i)))
        scores.append((max(d_db / BOUNDARY_LEVEL_DB, d_cen / BOUNDARY_BRIGHTNESS), i))
    for score, i in sorted(scores, reverse=True):
        if score < 1:
            break
        if all(abs(i - b) >= w4 for b in bounds):
            bounds.add(i)
    bounds = sorted(bounds)

    sections = []
    for a, b in zip(bounds[:-1], bounds[1:], strict=False):
        if b - a < 1:
            continue
        level = mean(db, a, b)
        c0, c1 = (a + EDGE_FRAMES, b - EDGE_FRAMES) if b - a >= 3 * EDGE_FRAMES else (a, b)
        idx = np.arange(c0, c1)[~dips[c0:c1]]
        if len(idx) >= SLOPE_MIN_FRAMES:
            slopes = [
                (db[j] - db[i]) / ((j - i) * STEP_S)
                for n, i in enumerate(idx)
                for j in idx[n + 1 :: SLOPE_PAIR_STRIDE]
            ]
            slope = float(np.median(slopes)) * 10
            third = len(idx) // 3
            gain = float(db[idx[-third:]].mean() - db[idx[:third]].mean())
            bright = float(np.log(cen[idx[-third:]].mean() / cen[idx[:third]].mean()))
        else:
            slope, gain, bright = 0.0, 0.0, 0.0
        if cut and a >= cut:
            kind = "end"
        elif any(a == x and b == y for x, y in stops) or level < top - QUIET_BELOW_DB:
            kind = "stop" if a > first else "silence"
        elif a == first and settle > first and b <= settle + 1:
            kind = "settle"
        elif (slope >= RISE_SLOPE and gain >= RISE_GAIN_DB) or (
            bright >= RISE_BRIGHTNESS and gain >= RISE_BRIGHTNESS_GAIN_DB
        ):
            kind = "rise"
        elif slope <= FALL_SLOPE and gain <= (
            FALL_GAIN_LONG_DB if (b - a) * STEP_S >= FALL_LONG_S else FALL_GAIN_DB
        ):
            kind = "fall"
        elif level >= top - LOUD_WITHIN_DB:
            kind = "loud"
        else:
            kind = "ambient"
        sections.append(
            {"a": a, "b": b, "kind": kind, "level": round(level - top, 1),
             "slope": round(slope, 1), "bright": round(bright, 2), "cen": mean(cen, a, b)}
        )  # fmt: skip

    merged: list[dict] = []
    for x in sections:
        p = merged[-1] if merged else None
        stable = p is not None and p["kind"] not in ("stop", "end", "settle", "silence")
        brighter = (
            stable
            and np.log(x["cen"] / p["cen"]) >= BRIGHTER
            and x["level"] >= p["level"] - BRIGHTER_LEVEL_DB
        )
        if x["kind"] in ("ambient", "loud", "fall") and brighter:
            x["kind"] = "rise"
        if (
            stable
            and x["kind"] in ("fall", "ambient", "loud")
            and (x["b"] - x["a"]) * STEP_S < SHORT_SECTION_S
            and abs(x["level"] - p["level"]) <= SHORT_SAME_LEVEL_DB
            and not brighter
        ):
            p["b"] = x["b"]
            continue
        if p and p["kind"] == x["kind"] and x["kind"] != "stop":
            p["b"] = x["b"]
            continue
        merged.append(x)

    if tempo is not None:
        w15, w30 = int(PLATEAU_MIN_S / STEP_S), int(ACCEL_BEFORE_S / STEP_S)
        w_med = int(PLATEAU_MEDIAN_S / STEP_S)
        accelerations, i = [], settle
        while i < last - w15:
            j = i
            while (
                j < last
                and abs(np.median(tempo[j : j + w_med]) / tempo[i] - 1) <= PLATEAU_TOLERANCE
            ):
                j += 1
            before = tempo[max(settle, i - w30) : i]
            ratio = tempo[i] / np.percentile(before, ACCEL_PERCENTILE) if len(before) else 0
            if (
                j - i >= w15
                and len(before) >= int(ACCEL_BEFORE_MIN_S / STEP_S)
                and ACCEL_RATIO[0] <= ratio <= ACCEL_RATIO[1]
            ):
                accelerations.append((i, j))
                i = j
            else:
                i += 1
        split = int(ACCEL_SPLIT_MIN_S / STEP_S)
        for a, b in accelerations:
            n = next((n for n, x in enumerate(merged) if x["a"] <= a < x["b"]), None)
            if n is None:
                continue
            x = merged[n]
            parts = []
            if a - x["a"] >= split:
                parts.append({**x, "b": a})
            parts.append({**x, "a": a, "b": min(b, x["b"]), "kind": "rise"})
            if x["b"] - b >= split:
                parts.append({**x, "a": b})
            merged[n : n + 1] = parts
        joined: list[dict] = []
        for x in merged:
            if joined and joined[-1]["kind"] == x["kind"] == "rise":
                joined[-1]["b"] = x["b"]
            else:
                joined.append(x)
        merged = joined

    living = [x for x in merged if x["kind"] not in ("stop", "end", "silence")]
    if (
        len(living) >= 2
        and living[-1]["level"] < living[-2]["level"] - END_WEAKER_DB
        and living[-1]["kind"] != "loud"
    ):
        living[-1]["kind"] = "end"
    long_loud = [
        n
        for n, x in enumerate(merged)
        if x["kind"] == "loud" and (x["b"] - x["a"]) * STEP_S >= LONG_LOUD_S
    ]
    if long_loud:
        tail = [
            x for x in merged[long_loud[-1] + 1 :] if x["kind"] not in ("stop", "end", "silence")
        ]
        if tail and (tail[-1]["b"] - tail[0]["a"]) * STEP_S < TAIL_MAX_S:
            for x in tail:
                x["kind"] = "end"
    return merged


def _snap(sections: list[dict], frame: int, downbeats: np.ndarray) -> list[dict]:
    """Sections in samples; each interior boundary moved to the nearest downbeat (within half a
    bar), except at the edges of a stop or a silence, which are measured where they are."""
    out = [
        {"start": x["a"] * frame, "end": x["b"] * frame, "kind": x["kind"], "level_db": x["level"],
         "slope_db_10s": x["slope"], "brightness": x["bright"]}
        for x in sections
    ]  # fmt: skip
    if len(downbeats) < 2:
        return out
    half = float(np.median(np.diff(downbeats))) / 2.0
    for left, right in zip(out[:-1], out[1:], strict=False):
        if {left["kind"], right["kind"]} & {"stop", "silence"}:
            continue
        at = left["end"]
        nearest = int(downbeats[int(np.argmin(np.abs(downbeats - at)))])
        if abs(nearest - at) <= half:
            left["end"] = right["start"] = nearest
    kept = [x for x in out if x["end"] > x["start"]]
    for left, right in zip(kept[:-1], kept[1:], strict=False):
        right["start"] = left["end"]
    return kept


def _sections(lv: _Levels, beats: Beats, rate: int) -> list[dict]:
    if lv.last < lv.first:
        return []
    tempo = _local_tempo(beats.beats, len(lv.db), lv.frame, rate)
    return _snap(_raw_sections(lv, tempo), lv.frame, _bars(beats.downbeats))


def sections(samples: np.ndarray, rate: int, beats: Beats) -> list[dict]:
    """Sections ``{start, end, kind, level_db, slope_db_10s, brightness}`` in samples; levels
    relative to the track's loud level (its 98th percentile)."""
    mono = _mono(samples)
    return _sections(_levels(mono, rate, _spectrum(mono, rate)), beats, rate)


# -- key moment and uniform -------------------------------------------------------------------


def uniform(sections: list[dict]) -> bool:
    """True when the levels of the sections (stops, silences and the end left out) stay within
    5 dB: no strong moment to place."""
    levels = [x["level_db"] for x in sections if x["kind"] not in ("stop", "silence", "end")]
    return not levels or max(levels) - min(levels) < UNIFORM_BELOW_DB


def key_moment(
    sections: list[dict], hits: list[int] | None = None, rate: int | None = None
) -> dict | None:
    """``{at, reason}``; None on a uniform track.

    With ``hits`` (samples of sudden attacks, ``rate`` required): the first hit that follows a
    rise, a stop, a calm part or the settling (a hit at the very start only when no other
    qualifies); if it launches a rise, the end of that rise, else the hit itself. Without a
    qualifying hit, or without ``hits``: the end of a rise (without ``hits``, preferably the
    last rise that leads to the top), else the start of the loudest section."""
    if not sections or uniform(sections):
        return None
    if hits is not None:
        if rate is None:
            raise ValueError("key_moment needs the rate with hits")
        moment = _key_from_hits(sections, hits, rate)
        if moment is not None:
            return moment
    rises = [n for n, x in enumerate(sections) if x["kind"] == "rise"]
    high = []
    if hits is None:
        high = [
            n
            for n in rises
            if n + 1 < len(sections) and sections[n + 1]["level_db"] >= -KEY_RISE_WITHIN_DB
        ]
    if high or rises:
        n = (high or rises)[-1]
        reason = "end of the rise to the top" if high else "end of the last rise"
        after = sections[n + 1] if n + 1 < len(sections) else None
        if hits is None and after and after["kind"] in ("stop", "end"):
            reason += f", then {after['kind']}"
        return {"at": sections[n]["end"], "reason": reason}
    loudest = max(
        (x for x in sections if x["kind"] not in ("stop", "silence")),
        key=lambda x: x["level_db"],
        default=None,
    )
    if loudest is None:
        return None
    return {"at": loudest["start"], "reason": f"start of the loudest section ({loudest['kind']})"}


def _key_from_hits(sections: list[dict], hits: list[int], rate: int) -> dict | None:
    opening = sections[0]["start"] + KEY_OPENING_S * rate
    early = [c for c in hits if c <= opening]
    for c in [c for c in hits if c not in early] + early:
        before = [
            x
            for x in sections
            if c - KEY_BEFORE_S[0] * rate <= x["end"] <= c + KEY_BEFORE_S[1] * rate
        ]
        at_opening = c <= opening
        if not (at_opening or (before and before[-1]["kind"] in KEY_AFTER_KINDS)):
            continue
        following = [x for x in sections if x["start"] >= c - KEY_RISE_FROM_S * rate]
        if following and following[0]["kind"] == "rise":
            rise = following[0]
            reason = "hit that launches a rise: end of the rise"
            after = [x for x in sections if x["start"] >= rise["end"] - KEY_AFTER_RISE_S * rate]
            if (
                after
                and after[0]["kind"] in ("stop", "end")
                and after[0]["start"] - rise["end"] <= KEY_STOP_WITHIN_S * rate
            ):
                reason += f", then {after[0]['kind']}"
            return {"at": int(rise["end"]), "reason": reason}
        reason = "attack at the start" if at_opening else f"hit after {before[-1]['kind']}"
        return {"at": int(c), "reason": reason}
    return None


# -- articulations ----------------------------------------------------------------------------


def _bar_features(spectrum: _Spectrum, grid: np.ndarray) -> np.ndarray:
    """One column per bar ``[grid[k], grid[k + 1])``: chroma, mel bands and level, each centred
    over the bars and scaled per bar, then the whole column scaled to unit length."""
    frames = grid // spectrum.hop
    total = spectrum.chroma.shape[1]

    def per_bar(values):
        cols = []
        for a, b in zip(frames[:-1], frames[1:], strict=False):
            a, b = min(int(a), total - 1), min(max(int(b), int(a) + 1), total)
            cols.append(values[:, a:b].mean(axis=1) if b > a else values[:, a])
        return np.stack(cols, axis=1)

    def centred(x):
        x = x - x.mean(axis=1, keepdims=True)
        return x / (np.linalg.norm(x, axis=0, keepdims=True) + 1e-9)

    level = 20.0 * np.log10(np.maximum(per_bar(spectrum.rms[None, :]), RMS_FLOOR))
    level = np.maximum(level, level.max() - TOP_DB)
    features = np.vstack(
        [
            centred(per_bar(spectrum.chroma)),
            centred(per_bar(spectrum.mel_novelty)),
            LEVEL_FEATURE_WEIGHT * centred(level),
        ]
    )
    return features / (np.linalg.norm(features, axis=0, keepdims=True) + 1e-9)


def _novelty(features: np.ndarray, width: int) -> np.ndarray:
    """Foote novelty at the boundary before each bar: a checkerboard kernel of ``width`` bars on
    each side over the self-similarity matrix."""
    count = features.shape[1]
    similarity = features.T @ features
    kernel = np.ones((2 * width, 2 * width))
    kernel[:width, width:] = kernel[width:, :width] = -1
    novelty = np.zeros(count + 1)
    for b in range(width, count - width + 1):
        block = similarity[b - width : b + width, b - width : b + width]
        novelty[b] = float((block * kernel).mean())
    return novelty


def _articulations(
    lv: _Levels,
    spectrum: _Spectrum,
    beats: Beats,
    found: list[dict],
    blanks,
    length: int,
    rate: int,
) -> list[dict]:
    points: dict[int, dict] = {}

    def add(at: int, kind: str, confirmed: bool = False, value: float = 0.0) -> None:
        if at not in points or _KIND_RANK[kind] < _KIND_RANK[points[at]["kind"]]:
            points[at] = {"at": at, "kind": kind, "confirmed": confirmed, "novelty": value}

    starts = [x["start"] for x in found if x["kind"] != "silence"]
    grid = _bars(beats.downbeats)
    if len(grid) >= 2:
        count = len(grid)
        sec_bars = set()
        for at in starts:
            k = int(np.argmin(np.abs(grid - at)))
            if abs(int(grid[k]) - at) < SECTION_TO_DOWNBEAT_S * rate:
                sec_bars.add(k)
        peaks: set[int] = set()
        novelty = np.zeros(count + 1)
        if count >= 3:
            features = _bar_features(spectrum, grid)
            bars = features.shape[1]
            novelty = sum(_novelty(features, w) for w in NOVELTY_KERNELS) / len(NOVELTY_KERNELS)
            positive = novelty[novelty > 0]
            threshold = np.percentile(positive, NOVELTY_PERCENTILE) if len(positive) else 1
            peaks = {
                b
                for b in range(1, bars)
                if novelty[b] >= threshold
                and novelty[b] >= novelty[b - 1]
                and novelty[b] >= novelty[min(b + 1, bars)]
            }
        phrases: set[int] = set()
        ordered = sorted(sec_bars)
        for n, k0 in enumerate(ordered):
            stop = ordered[n + 1] if n + 1 < len(ordered) else count
            phrases.update(range(k0, stop, PHRASE_BARS))
        for k in range(count):
            value = round(float(novelty[k]), 3) if k < len(novelty) else 0.0
            if k in sec_bars:
                add(int(grid[k]), "section", k in peaks, value)
            elif k in phrases:
                add(int(grid[k]), "phrase", k in peaks, value)
            elif k in peaks:
                add(int(grid[k]), "novelty", True, value)
    else:
        for at in starts:
            add(int(at), "section")
    for start, end in blanks:
        if start > INTERIOR_MARGIN_S * rate and end < length - INTERIOR_MARGIN_S * rate:
            add(int(end), "entry")
    for frame in _hits(lv):
        add(frame * lv.frame, "entry")
    return [points[at] for at in sorted(points)]


def articulations(samples: np.ndarray, rate: int, beats: Beats, sections: list[dict]) -> list[dict]:
    """Points ``{at, kind, confirmed, novelty}`` where the music moves on: section starts (on
    their downbeat), phrase starts (every 4 bars from a section start), novelty peaks off that
    grid, and entries (the attack after a silence, a hit). ``novelty`` is the Foote novelty at
    the downbeat (mean of the 2- and 4-bar kernels; 0 off the grid); ``confirmed`` says a
    novelty peak falls there. Without downbeats: section starts and entries only."""
    mono = _mono(samples)
    spectrum = _spectrum(mono, rate)
    lv = _levels(mono, rate, spectrum)
    blanks = _silences(mono, rate)
    return _articulations(lv, spectrum, beats, sections, blanks, len(mono), rate)


# -- repeats ----------------------------------------------------------------------------------


def _gap(mel: np.ndarray, a: int, b: int, width: int) -> float:
    """Mean gap in dB between the frames ``[a, a + width)`` and ``[b, b + width)``."""
    if min(a, b) < 0 or max(a, b) + width > mel.shape[1]:
        return 99.0
    return float(np.mean(np.abs(mel[:, a : a + width] - mel[:, b : b + width])))


def _refine(mono: np.ndarray, a: int, b: int, rate: int) -> tuple[int, float]:
    """The exact sample of the return near ``b``: the waveform correlation of the 2 s after
    ``a`` against the 2 s after ``b`` (+-150 ms). A real repeat gives a clear peak."""
    window, margin = int(REFINE_WINDOW_S * rate), int(REFINE_MARGIN_S * rate)
    x = mono[a : a + window]
    z = mono[max(0, b - margin) : b + window + margin]
    if len(x) < window or len(z) < len(x) or b - margin < 0:
        return b, 0.0
    size = 1 << (len(z) + len(x) - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(z, size) * np.conj(np.fft.rfft(x, size)), size)
    corr = corr[: len(z) - len(x) + 1]
    energy = np.concatenate([[0.0], np.cumsum(z**2)])
    norms = np.sqrt(np.maximum(energy[len(x) :] - energy[: len(z) - len(x) + 1], 1e-12))
    corr = corr / (norms * np.linalg.norm(x) + 1e-9)
    j = int(np.argmax(corr))
    return b - margin + j, float(corr[j])


def _repeats(mono: np.ndarray, spectrum: _Spectrum, beats: Beats, rate: int) -> list[dict]:
    grid = _bars(beats.downbeats)
    if len(grid) < REPEAT_MIN_DOWNBEATS:
        return []
    hop, mel = spectrum.hop, spectrum.mel_repeats
    bar = float(np.median(np.diff(grid)))
    found = []
    for p in range(len(grid)):
        local = float(np.median(np.diff(grid[max(0, p - 2) : p + 3])))
        width = int(REPEAT_BARS * local / hop)
        ka = int(grid[p] // hop)
        for q in range(p + 2, len(grid)):
            best = None
            for shift in range(-REPEAT_SHIFT_FRAMES, REPEAT_SHIFT_FRAMES + 1):
                kb = int(grid[q] // hop) + shift
                gap = min(_gap(mel, ka - width, kb - width, width), _gap(mel, ka, kb, width))
                if best is None or gap < best[0]:
                    best = (gap, shift)
            if best[0] < REPEAT_GAP_DB:
                b, score = _refine(mono, int(grid[p]), int(grid[q]) + best[1] * hop, rate)
                if score >= REFINE_MIN_CORRELATION:
                    found.append(
                        {"a": int(grid[p]), "b": b, "bars": round((grid[q] - grid[p]) / bar),
                         "score": round(score, 2), "gap_db": round(best[0], 2)}
                    )  # fmt: skip
    return sorted(found, key=lambda r: r["gap_db"] - 2 * r["score"])


def repeats(samples: np.ndarray, rate: int, beats: Beats) -> list[dict]:
    """Pairs ``{a, b, bars, score, gap_db}`` of downbeats whose two bars before or after have
    the same sound: going from ``b`` back to ``a`` (or forward) is not heard. ``b`` is the exact
    sample of the return, ``score`` the waveform correlation there, ``gap_db`` the mean log-mel
    gap of the bars. Best first: ``gap_db - 2 * score`` ascending. Empty without downbeats."""
    if len(_bars(beats.downbeats)) < REPEAT_MIN_DOWNBEATS:
        return []
    mono = _mono(samples)
    return _repeats(mono, _spectrum(mono, rate), beats, rate)


# -- the whole form ---------------------------------------------------------------------------


def analyze(samples: np.ndarray, rate: int, beats: Beats) -> dict:
    """The form of a track (spec 4.4), every instant in samples."""
    mono = _mono(samples)
    spectrum = _spectrum(mono, rate)
    lv = _levels(mono, rate, spectrum)
    found = _sections(lv, beats, rate)
    blanks = _silences(mono, rate)
    return {
        "bpm": float(beats.bpm),
        "beats": [int(x) for x in beats.beats],
        "downbeats": [int(x) for x in beats.downbeats],
        "sections": found,
        "silences": [[a, b] for a, b in blanks],
        "articulations": _articulations(lv, spectrum, beats, found, blanks, len(mono), rate),
        "repeats": _repeats(mono, spectrum, beats, rate),
        "key_moment": key_moment(found, [h * lv.frame for h in _hits(lv)], rate),
        "uniform": uniform(found),
    }
