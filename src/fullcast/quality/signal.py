"""Checks on the sound of a take, and the cut of its edges.

Runs in the engine container, right after synthesis. Audio is a mono numpy array; levels are
measured per frame, in dB below the take's own peak, so no check depends on the loudness.
Pitch and voicing come from a ``PitchTracker``: in the container, librosa's pyin with the exact
settings each check was tuned with (``LibrosaPitch``); tests give a numpy stand-in.

Each check returns the measured value of the defect it found, or None.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

FRAME = 0.02  # seconds per level frame


@dataclass(frozen=True)
class Sound:
    samples: np.ndarray  # mono, float32
    rate: int

    @property
    def seconds(self) -> float:
        return len(self.samples) / self.rate

    def part(self, start: float, end: float | None = None) -> Sound:
        """The sound between two times in seconds."""
        stop = None if end is None else int(end * self.rate)
        return Sound(self.samples[int(start * self.rate) : stop], self.rate)


class PitchTracker(Protocol):
    def to_16k(self, samples: np.ndarray, rate: int) -> np.ndarray:
        """The samples resampled to 16 kHz."""
        ...

    def pyin(
        self,
        samples: np.ndarray,
        *,
        fmin: float,
        fmax: float,
        frame_length: int,
        hop_length: int | None = None,
        resolution: float = 0.1,
        center: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Pitch per frame (NaN when unvoiced) and the voiced flag per frame, at 16 kHz."""
        ...


class LibrosaPitch:
    """pyin from librosa, as the checks were tuned with (container only)."""

    def to_16k(self, samples: np.ndarray, rate: int) -> np.ndarray:
        import librosa

        return librosa.resample(samples, orig_sr=rate, target_sr=16000)

    def pyin(self, samples, *, fmin, fmax, frame_length, hop_length=None, resolution=0.1,
             center=True):  # fmt: skip
        import librosa

        f0, voiced, _ = librosa.pyin(
            samples,
            fmin=fmin,
            fmax=fmax,
            sr=16000,
            frame_length=frame_length,
            hop_length=hop_length,
            resolution=resolution,
            center=center,
        )
        return f0, voiced


def frame_db(samples: np.ndarray, rate: int, frame: float = FRAME) -> np.ndarray:
    """Level of each frame in dB (RMS)."""
    hop = int(rate * frame)
    n = len(samples) // hop
    if n <= 0:
        return np.zeros(0)
    return 20 * np.log10(np.sqrt(np.mean(samples[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9)


# -- end, treble, onset ---------------------------------------------------------------------


def cut_end(sound: Sound, frame: float = FRAME, n: int = 3, gap_db: float = 30) -> float | None:
    """The model sometimes stops mid-syllable (its end decision comes too early): Whisper
    still recognises the word, but the sound ends loud instead of dying away. Returns the level
    of the end, in dB below the peak, when it is still within ``gap_db`` of it."""
    db = frame_db(sound.samples, sound.rate, frame)
    if len(db) <= n:
        return None
    top = db.max()
    # Digital silence added after speech cut short: judge the end of the speech, not the
    # zeros after it (a cut word at -23 dB then 100 ms of zeros went unnoticed). A normal end
    # dies away (-30 to -70 dB) in the last frame before the zeros; a cut stays loud, so only
    # the last frames before the zeros are judged, at 25 dB.
    k = len(db)
    while k > n and db[k - 1] < top - 70:
        k -= 1
    if k < len(db):
        # the cut often falls in the middle of a frame, diluted (-51 dB): the last two count
        # (a syllable cut at -21 dB, then -51 dB, then zeros, went unnoticed)
        level = float(db[max(0, k - 2) : k].max() - top)
        return level if level > -25 else None
    level = float(db[-n:].max() - top)
    return level if level > -gap_db else None


def goes_dull(sound: Sound, drop_db: float = 4.0) -> float | None:
    """The voice drifts towards a blur over a long take (the treble collapses at the end):
    the share of treble (3-8 kHz over 0.2-3 kHz) of the last third falls more than ``drop_db``
    below the first third's. Takes of 4 s or more (takes of 4.5 to 6 s lost up to 12 dB)."""
    samples, rate = sound.samples, sound.rate
    if len(samples) < 4 * rate:
        return None

    def treble(x: np.ndarray) -> float:
        power = np.abs(np.fft.rfft(x)) ** 2
        freq = np.fft.rfftfreq(len(x), 1 / rate)
        high = power[(freq >= 3000) & (freq < 8000)].sum()
        low = power[(freq >= 200) & (freq < 3000)].sum()
        return float(10 * np.log10(high / (low + 1e-12) + 1e-12))

    third = len(samples) // 3
    drop = treble(samples[:third]) - treble(samples[-third:])
    return drop if drop > drop_db else None


def noise_onset(
    sound: Sound, tracker: PitchTracker, frame: float = FRAME, gap_db: float = 35
) -> float | None:
    """A noise before the speech (a broadband breath of 0.3-0.6 s, then silence): the edge
    trim removes it only under 0.25 s. True when the take starts with a short block (0.25 to
    0.7 s), mostly unvoiced, then at least 0.4 s of silence before the speech. A real short
    word ("Yes.") is voiced and is not hit. Returns the block's length."""
    samples, rate = sound.samples, sound.rate
    hop = int(rate * frame)
    db = frame_db(samples, rate, frame)
    n = len(db)
    if n < 10:
        return None
    active = db > db.max() - gap_db
    i = int(np.argmax(active))
    if not active[i]:
        return None
    j = i
    while j < n and active[j]:
        j += 1
    # small breaths inside the block: gaps under 0.1 s are merged
    while j < n:
        k = j
        while k < n and not active[k]:
            k += 1
        if k < n and (k - j) * frame < 0.1:
            j = k
            while j < n and active[j]:
                j += 1
        else:
            break
    k = j
    while k < n and not active[k]:
        k += 1
    length = (j - i) * frame
    if not 0.25 <= length < 0.7 or (k - j) * frame < 0.4 or k >= n:  # < 0.25 s: trim's job
        return None
    y = tracker.to_16k(samples[i * hop : j * hop], rate)
    if len(y) < 1024:
        return length
    _, voiced = tracker.pyin(y, fmin=60, fmax=500, frame_length=1024)
    return length if float(np.mean(voiced)) < 0.3 else None


# -- pitch ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pitch:
    """Median pitch as the per-take check measures it (60-500 Hz, first 30 s), and median and
    90th percentile as the volume check measured it (60-700 Hz); 0 when unvoiced."""

    median: float
    wide_median: float
    wide_p90: float
    wide_frames: int


def pitch(sound: Sound, tracker: PitchTracker, wide: bool = True) -> Pitch:
    """``wide=False`` skips the 60-700 Hz pass (only the treble-break check reads it)."""
    rate = sound.rate
    y = tracker.to_16k(sound.samples[: rate * 30], rate)
    # 32 ms hops and a 0.2 semitone grid: 5.5 times faster, 1.1 % median gap with the default
    # settings, no effect on a 30 % threshold
    f0, _ = tracker.pyin(y, fmin=60, fmax=500, frame_length=1024, hop_length=512, resolution=0.2)
    median = float(np.nanmedian(f0)) if np.isfinite(f0).any() else 0.0
    if not wide:
        return Pitch(median, 0.0, 0.0, 0)
    whole = y if len(sound.samples) <= rate * 30 else tracker.to_16k(sound.samples, rate)
    f0, _ = tracker.pyin(whole, fmin=60, fmax=700, frame_length=1024, hop_length=512,
                         resolution=0.2)  # fmt: skip
    voiced = f0[np.isfinite(f0)]
    if len(voiced) == 0:
        return Pitch(median, 0.0, 0.0, 0)
    return Pitch(median, float(np.median(voiced)), float(np.percentile(voiced, 90)), len(voiced))


def reference_pitch(sound: Sound, tracker: PitchTracker) -> Pitch:
    """Pitch of a reference recording (first 30 s for both measures, as the old tools did)."""
    return pitch(sound.part(0, 30), tracker)


def pitch_high(take: Pitch, reference: Pitch, shout: bool) -> float | None:
    """A voice gone too high against its reference (+35 % heard as "too high"). Shouts and
    exclamations rise legitimately, but not past 1.7 times ("the voice breaks completely
    into the treble": 2.6 times on a shouted name). Returns the ratio."""
    if reference.median <= 0:
        return None
    ratio = take.median / reference.median
    return ratio if ratio > (1.7 if shout else 1.3) else None


def pitch_peak(take: Pitch, reference: Pitch, seconds: float) -> float | None:
    """The volume check that retook takes breaking into the treble, exclamations included:
    max(median / 1.3, p90 / 1.7) against the reference, above 1.5. Takes under 0.3 s or with
    fewer than 5 voiced frames are not judged. Returns that score."""
    if reference.wide_median <= 0 or take.wide_frames < 5 or seconds < 0.3:
        return None
    score = max(
        take.wide_median / reference.wide_median / 1.3,
        take.wide_p90 / reference.wide_median / 1.7,
    )
    return score if score > 1.5 else None


# -- hiss ----------------------------------------------------------------------------------

HISS_FLATNESS = 0.1  # spectral flatness of a breath or a hiss (the old glitch scan's bound)


def hiss_share(sound: Sound, tracker: PitchTracker) -> float:
    """Share of the loud frames (RMS above a tenth of the loudest) that are spectrally flat:
    breath, hiss or crackle instead of voice. The old glitch scan's "bruit" (STFT of 1024
    points, hop 256, at 16 kHz)."""
    y = np.asarray(tracker.to_16k(sound.samples, sound.rate), dtype=np.float64)
    n_fft, hop = 1024, 256
    y = np.pad(y, n_fft // 2, mode="reflect") if len(y) > n_fft // 2 else np.pad(y, n_fft // 2)
    count = 1 + (len(y) - n_fft) // hop
    if count <= 0:
        return 0.0
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop][:count]
    power = np.abs(np.fft.rfft(frames * np.hanning(n_fft), axis=1)) ** 2 + 1e-10
    rms = np.sqrt(power.mean(axis=1))
    flatness = np.exp(np.log(power).mean(axis=1)) / power.mean(axis=1)
    loud = rms > 0.1 * rms.max()
    return float(np.mean(flatness[loud] > HISS_FLATNESS)) if loud.any() else 0.0


# -- length ---------------------------------------------------------------------------------


def speech_seconds(
    sound: Sound, frame: float = FRAME, gap_db: float = 35, top: float | None = None
) -> float:
    """From the first to the last frame within ``gap_db`` of the peak (or of ``top``)."""
    db = frame_db(sound.samples, sound.rate, frame)
    if len(db) == 0:
        return 0.0
    active = np.flatnonzero(db > (db.max() if top is None else top) - gap_db)
    return float((active[-1] - active[0] + 1) * frame) if active.size else 0.0


def too_long(sound: Sound, letters: int, seconds_per_letter: float = 0.2) -> float | None:
    """A take that stammers or runs away (an interjection of 4.8 s, a growl with no voice
    left; Whisper scores every take of an interjection 0, so the first was kept whatever it
    was): speech longer than 1.2 s + ``seconds_per_letter`` per letter, about three times the
    normal rate. Returns the speech length."""
    seconds = speech_seconds(sound)
    return seconds if seconds > 1.2 + seconds_per_letter * letters else None


def longest_gap(sound: Sound, hop: int, gap_db: float = 35, min_gap: float = 0.12) -> float | None:
    """Start (s) of the longest silence between two stretches of speech, outside the last
    0.3 s: the comma between a line and its speech tag. None without a gap of ``min_gap``."""
    samples, rate = sound.samples, sound.rate
    n = len(samples) // hop
    if n < 10:
        return None
    db = 20 * np.log10(np.sqrt(np.mean(samples[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9)
    active = np.flatnonzero(db > db.max() - gap_db)
    if active.size < 2:
        return None
    last = n - int(0.3 * rate / hop)
    gaps = [
        (b - a, a) for a, b in zip(active[:-1], active[1:], strict=True) if b - a > 1 and b < last
    ]
    if not gaps:
        return None
    length, a = max(gaps)
    return (a + 1) * hop / rate if length * hop / rate >= min_gap else None


# -- edges ----------------------------------------------------------------------------------


def voiced(samples: np.ndarray, rate: int, tracker: PitchTracker, share: float = 0.3) -> bool:
    """Whether at least ``share`` of the block's frames are voiced (speech), not a breath or a
    click."""
    y = tracker.to_16k(samples, rate)
    y = np.pad(y, (0, max(0, 1024 - len(y))))
    _, flags = tracker.pyin(y, fmin=60, fmax=500, frame_length=1024, hop_length=128, center=True)
    return float(np.mean(flags)) >= share


def trim(
    sound: Sound,
    tracker: PitchTracker,
    margin: float = 0.04,
    frame: float = FRAME,
    min_speech: float = 0.1,
    gap_db: float = 35,
    fade: float = 0.01,
    *,
    after_cut: bool = False,
) -> Sound:
    """Cut before the start and after the end of the real speech, so that pauses are ours.

    Speech is at least ``min_speech`` s in a row within ``gap_db`` of the peak. Isolated noises
    before or after (a small breath the engine makes at the start, then silence) are left out.
    Short fades avoid clicks.

    ``after_cut``: a speech tag already cut out of its carrier, in the pause just before its
    attack (``tag_cut.cut_tag``). A short block in front of a pause is then dropped even when
    voiced (it is the end of the line's last syllable, not a word of the tag), and when none
    is, the start is kept where the cut put it: a soft first sound under the detection level
    was cut away from the margin.
    """
    wav, sr = sound.samples, sound.rate
    hop = int(sr * frame)
    n = len(wav) // hop
    if n == 0:
        return sound
    db = 20 * np.log10(np.sqrt(np.mean(wav[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9)
    active = db > db.max() - gap_db
    k = max(1, int(min_speech / frame))
    runs = np.convolve(active.astype(int), np.ones(k, dtype=int), mode="valid") == k
    idx = np.where(runs)[0]
    if len(idx) == 0:
        return sound
    # Start: a short noise (< 0.25 s) followed by real silence (> 0.4 s) is not speech (a "t"
    # heard before a quotation: 0.1 s, then 0.9 s of silence)...
    blocks, i = [], 0
    while i < n:
        if active[i]:
            j = i
            while j < n and active[j]:
                j += 1
            blocks.append((i, j))
            i = j
        else:
            i += 1
    # ...but a short spoken word ("No." then silence: the word disappeared) is voiced, unlike
    # a breath or a click: only blocks with little voicing are left out. In front of a cut
    # tag, a voiced block is the end of the line: left out too.
    b = 0
    while (
        b + 1 < len(blocks)
        and (blocks[b][1] - blocks[b][0]) * frame < 0.25
        and (blocks[b + 1][0] - blocks[b][1]) * frame > 0.4
        and (after_cut or not voiced(wav[blocks[b][0] * hop : blocks[b][1] * hop], sr, tracker))
    ):
        b += 1
    if blocks and len(idx[idx >= blocks[b][0]]):
        idx = idx[idx >= blocks[b][0]]
    # Back up from the detected start: a brief first vowel before a stop consonant (80 ms then
    # the silence of the stop) is shorter than the 0.1 s required and was cut. Frames within
    # 40 dB of the peak are taken back; a dip of at most 0.1 s is crossed only if a strong
    # syllable (within 25 dB) comes before it, never on the breath or noise floor of a take.
    d0 = idx[0]
    floor = max(0, d0 - int(0.8 / frame))
    top = db.max()
    while d0 > floor:
        if db[d0 - 1] > top - 40:
            d0 -= 1
            continue
        q = d0
        while q > floor and d0 - q < 5 and db[q - 1] <= top - 40:
            q -= 1
        if q > floor and db[q - 1] > top - 40 and db[max(0, q - 3) : q].max() > top - 25:
            d0 = q
        else:
            break
    m = int(sr * margin)
    start = max(0, d0 * hop - m)
    if after_cut and b == 0:
        start = 0  # nothing left out in front: the cut placed the start
    # End: follow the decay of the last syllable (often weak) down to -50 dB, at most 0.8 s,
    # instead of cutting at the detection level, which cut word ends. A dip under 0.15 s is
    # crossed (a final consonant came after a 40 ms dip).
    j = idx[-1] + k
    limit = min(n, j + int(0.8 / frame))
    max_dip = int(0.15 / frame)
    while j < limit:
        if db[j] > top - 50:
            j += 1
            continue
        q = j
        while q < limit and q - j <= max_dip and db[q] <= top - 50:
            q += 1
        if q < limit and q - j <= max_dip and db[q] > top - 45:
            j = q
        else:
            break
    end = min(len(wav), j * hop + m)
    out = wav[start:end].copy()
    f = min(int(sr * fade), len(out) // 2)
    out[:f] *= np.linspace(0, 1, f)
    fs = min(int(sr * 0.06), len(out) // 2)  # a longer fade out: a natural decay
    out[len(out) - fs :] *= np.linspace(1, 0, fs)
    return Sound(out, sr)
