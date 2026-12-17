"""References as the engine hears them: mono, loudness evened out, silence after the end.

Runs in the worker (numpy, soundfile and pyloudnorm are imported inside the functions). The
constants are the ones the cache key is made from (``engine.settings``): one source.

- The model takes one channel: the channels are averaged.
- Two references recorded at different levels sound at different volumes in the book:
  each is brought to ``REFERENCE_LOUDNESS_LUFS`` (EBU R128), rare peaks rounded by a soft
  limiter above ``REFERENCE_LIMITER`` instead of lowering the whole reference.
- A reference that stops on a sound is continued by the model (each take then starts with a
  stray sound): ``REFERENCE_SILENCE_SECONDS`` of silence are added after its end.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fullcast.engine.settings import (
    REFERENCE_CHANNELS,
    REFERENCE_LIMITER,
    REFERENCE_LOUDNESS_LUFS,
    REFERENCE_SILENCE_SECONDS,
)

# Under 1.5 s the EBU R128 measure (blocks of 0.4 s) fails or errs: the clip is measured
# repeated end to end (left raw, short clips came out 4 to 20 dB off).
SHORT_SECONDS = 1.5


def even_loudness(samples: Any, rate: int, target: float = REFERENCE_LOUDNESS_LUFS,
                  limiter: float = REFERENCE_LIMITER) -> Any:  # fmt: skip
    """``samples`` at ``target`` LUFS, peaks above ``limiter`` softly rounded."""
    import warnings

    import numpy as np
    import pyloudnorm

    samples = np.asarray(samples, dtype=np.float32)
    if len(samples) < int(0.05 * rate):
        return samples
    short = len(samples) < int(SHORT_SECONDS * rate)
    measured = (
        np.tile(samples, int(np.ceil(SHORT_SECONDS * rate / len(samples)))) if short else samples
    )
    loudness = pyloudnorm.Meter(rate).integrated_loudness(measured)
    if not np.isfinite(loudness):
        return samples
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # "possible clipped samples": the limiter below
        out = pyloudnorm.normalize.loudness(samples, loudness, target)
    size = np.abs(out)
    high = size > limiter
    out[high] = np.sign(out[high]) * (
        limiter + (1 - limiter) * np.tanh((size[high] - limiter) / (1 - limiter))
    )
    return out.astype(np.float32)


def prepared_samples(samples: Any, rate: int) -> Any:
    """The reference as the engine hears it, from its samples (frames x channels or flat)."""
    import numpy as np

    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    assert REFERENCE_CHANNELS == 1  # the averaging above is the only preparation written
    level = even_loudness(samples, rate)
    silence = np.zeros(int(REFERENCE_SILENCE_SECONDS * rate), dtype=np.float32)
    return np.concatenate([level, silence])


def prepare_reference(source: Path, target: Path) -> Path:
    """Write ``source`` prepared to ``target`` (atomic); kept when already there."""
    if target.is_file():
        return target
    import soundfile

    from fullcast.engine.wav import wav_bytes

    samples, rate = soundfile.read(str(source), dtype="float32", always_2d=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    temporary.write_bytes(wav_bytes(prepared_samples(samples, rate), int(rate)))
    os.replace(temporary, target)
    return target
