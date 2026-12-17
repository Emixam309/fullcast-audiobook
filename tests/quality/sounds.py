"""Made-up sounds for the checks, and a numpy pitch tracker standing in for librosa's pyin."""

from __future__ import annotations

import numpy as np

from fullcast.quality.signal import Sound

RATE = 16000


def tone(seconds: float, hz: float = 200.0, level_db: float = -6.0, rate: int = RATE) -> np.ndarray:
    """A voiced vowel stand-in: a tone with a few harmonics."""
    t = np.arange(int(seconds * rate)) / rate
    wave = sum(np.sin(2 * np.pi * hz * k * t) / k for k in (1, 2, 3))
    wave = wave / np.max(np.abs(wave))
    return (wave * 10 ** (level_db / 20)).astype(np.float32)


def noise(seconds: float, level_db: float = -6.0, rate: int = RATE, seed: int = 1) -> np.ndarray:
    """A breath or burst stand-in: white noise."""
    x = np.random.default_rng(seed).standard_normal(int(seconds * rate))
    return (x / np.max(np.abs(x)) * 10 ** (level_db / 20)).astype(np.float32)


def silence(seconds: float, rate: int = RATE) -> np.ndarray:
    return np.zeros(int(seconds * rate), dtype=np.float32)


def fade_out(x: np.ndarray, seconds: float, rate: int = RATE, depth_db: float = 80) -> np.ndarray:
    """Fade the end of ``x`` down by ``depth_db`` over ``seconds``, exponentially."""
    y = x.copy()
    n = int(seconds * rate)
    y[-n:] *= (10 ** (-depth_db / 20 * np.linspace(0, 1, n))).astype(np.float32)
    return y


def sound(*parts: np.ndarray, rate: int = RATE) -> Sound:
    return Sound(np.concatenate(parts).astype(np.float32), rate)


class NumpyPitch:
    """Autocorrelation pitch at 16 kHz: voiced when a period stands out clearly."""

    def to_16k(self, samples: np.ndarray, rate: int) -> np.ndarray:
        if rate == 16000:
            return samples
        factor = rate // 16000
        n = len(samples) // factor
        return samples[: n * factor].reshape(n, factor).mean(axis=1)

    def pyin(self, samples, *, fmin, fmax, frame_length, hop_length=None, resolution=0.1,
             center=True):  # fmt: skip
        hop = hop_length or frame_length // 4
        x = np.pad(samples, frame_length // 2) if center else samples
        f0, flags = [], []
        low, high = int(16000 / fmax), int(16000 / fmin)
        for start in range(0, max(1, len(x) - frame_length + 1), hop):
            frame = x[start : start + frame_length].astype(np.float64)
            frame = frame - frame.mean()
            energy = float(np.dot(frame, frame))
            best, lag = 0.0, 0
            if energy > 1e-8:
                for tau in range(low, min(high, frame_length - 1)):
                    r = np.dot(frame[:-tau], frame[tau:]) / energy
                    if r > best:
                        best, lag = r, tau
            is_voiced = best > 0.6
            flags.append(is_voiced)
            f0.append(16000 / lag if is_voiced else np.nan)
        return np.array(f0), np.array(flags)
