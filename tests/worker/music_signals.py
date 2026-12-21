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


def level_noise(seconds: float, start_db: float, end_db: float | None = None, seed: int = 1,
                rate: int = RATE) -> np.ndarray:  # fmt: skip
    """Mono white noise whose root mean square goes from ``start_db`` to ``end_db`` (dB of full
    scale, linear in dB; constant when ``end_db`` is None)."""
    count = round(seconds * rate)
    values = np.random.default_rng(seed).standard_normal(count)
    values /= np.sqrt(np.mean(values**2))
    end = start_db if end_db is None else end_db
    return (values * 10 ** (np.linspace(start_db, end, count) / 20.0)).astype(np.float32)


def form_track(rate: int = RATE) -> tuple[np.ndarray, list[tuple[float, float, str]]]:
    """A track of known form, and its parts ``(start_s, end_s, kind)``: calm, a rise by steps
    and a slope, a loud part, a fall, a quiet end."""
    parts = [
        (20.0, -30.0, None, "ambient"),
        (30.0, -24.0, -12.0, "rise"),
        (16.0, -6.0, None, "loud"),
        (30.0, -12.0, -24.0, "fall"),
        (10.0, -32.0, None, "end"),
    ]
    pieces, spans, at = [], [], 0.0
    for seed, (seconds, start, end, kind) in enumerate(parts, start=1):
        pieces.append(level_noise(seconds, start, end, seed=seed, rate=rate))
        spans.append((at, at + seconds, kind))
        at += seconds
    return np.concatenate(pieces), spans


def bar_tones(freqs: list[float], bar_s: float, amplitude: float = 0.3,
              rate: int = RATE) -> np.ndarray:  # fmt: skip
    """One bar per frequency: a chord (the note, its fifth and octave) with a click on each of
    its four beats. A repeated frequency gives a bar identical to the sample."""
    count = round(bar_s * rate)
    t = np.arange(count) / rate
    bars = []
    for freq in freqs:
        bar = sum(np.sin(2 * np.pi * freq * ratio * t) for ratio in (1.0, 1.5, 2.0)) / 3.0
        bar = amplitude * bar
        for beat in range(4):
            start = round(beat * count / 4)
            bar[start : start + 96] += 0.5 * np.sin(2 * np.pi * 2000.0 * t[:96])
        bars.append(bar)
    return np.concatenate(bars).astype(np.float32)
