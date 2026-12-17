"""Mono 32-bit float WAV files, written and read without soundfile.

Takes are stored as the engine gives them: float samples at the engine's rate, no loss.
numpy is imported inside the functions: the host imports this package without it.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

_FLOAT = 3  # WAVE_FORMAT_IEEE_FLOAT


def wav_bytes(samples: Any, rate: int) -> bytes:
    """A mono float32 WAV file (``fmt `` with cbSize, ``fact``, ``data``)."""
    import numpy as np

    data = np.ascontiguousarray(np.asarray(samples, dtype="<f4").reshape(-1)).tobytes()
    count = len(data) // 4
    fmt = struct.pack("<HHIIHHH", _FLOAT, 1, rate, rate * 4, 4, 32, 0)
    body = (
        b"WAVE"
        + b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"fact"
        + struct.pack("<II", 4, count)
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body


def read_wav(path: Path) -> tuple[Any, int]:
    """Samples (float32, mono) and rate of a file written by ``wav_bytes``."""
    import numpy as np

    raw = Path(path).read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError(f"{path}: not a WAV file")
    at, rate, kind, channels, samples = 12, 0, 0, 0, None
    while at + 8 <= len(raw):
        name, size = raw[at : at + 4], struct.unpack("<I", raw[at + 4 : at + 8])[0]
        chunk = raw[at + 8 : at + 8 + size]
        if name == b"fmt ":
            kind, channels, rate = struct.unpack("<HHI", chunk[:8])
        elif name == b"data":
            samples = chunk
        at += 8 + size + (size & 1)
    if kind != _FLOAT or channels != 1 or samples is None:
        raise ValueError(f"{path}: not a mono float WAV file")
    return np.frombuffer(samples, dtype="<f4").astype(np.float32), rate
