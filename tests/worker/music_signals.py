"""Synthetic signals for the music maths tests: sines, noise at a known level, clicks on a
grid, silences. Float32, 48 kHz unless said; ``channels=0`` gives a mono (1-D) signal."""

from __future__ import annotations

import numpy as np

RATE = 48000


def _shape(mono: np.ndarray, channels: int) -> np.ndarray:
    if channels == 0:
        return mono.astype(np.float32)
    return np.repeat(mono[:, None], channels, axis=1).astype(np.float32)


def sine(freq: float, seconds: float, amplitude: float, channels: int = 0,
         rate: int = RATE) -> np.ndarray:  # fmt: skip
    """A sine of ``amplitude`` at ``freq`` Hz."""
    t = np.arange(round(seconds * rate), dtype=np.float64) / rate
    return _shape(amplitude * np.sin(2.0 * np.pi * freq * t), channels)


def noise(seconds: float, rms: float, seed: int = 1, channels: int = 0,
          rate: int = RATE) -> np.ndarray:  # fmt: skip
    """White noise whose root mean square is ``rms`` (each channel the same)."""
    values = np.random.default_rng(seed).standard_normal(round(seconds * rate))
    values *= rms / np.sqrt(np.mean(values**2))
    return _shape(values, channels)


def stereo_noise(seconds: float, rms: float, seed: int = 1, rate: int = RATE) -> np.ndarray:
    """White noise in two decorrelated channels, each of root mean square ``rms``."""
    values = np.random.default_rng(seed).standard_normal((round(seconds * rate), 2))
    values *= rms / np.sqrt(np.mean(values**2, axis=0))
    return values.astype(np.float32)


def clicks(seconds: float, every_s: float, amplitude: float, width: int = 48,
           channels: int = 0, rate: int = RATE) -> np.ndarray:  # fmt: skip
    """Short bursts of a 2 kHz sine, ``width`` samples long, every ``every_s`` seconds."""
    values = np.zeros(round(seconds * rate))
    burst = amplitude * np.sin(2.0 * np.pi * 2000.0 * np.arange(width) / rate)
    for start in range(0, len(values) - width, round(every_s * rate)):
        values[start : start + width] = burst
    return _shape(values, channels)


def silence(seconds: float, channels: int = 0, rate: int = RATE) -> np.ndarray:
    return _shape(np.zeros(round(seconds * rate)), channels)


def pcm(track: np.ndarray) -> np.ndarray:
    """A float stereo signal as a decoding: 16-bit integers."""
    return np.clip(np.rint(track.astype(np.float64) * 32768.0), -32768, 32767).astype(np.int16)
