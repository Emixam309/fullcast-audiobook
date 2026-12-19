"""Builders for assembly and audit tests: stored takes (audio and record) without any engine."""

from __future__ import annotations

import math
from array import array
from pathlib import Path

from fullcast.engine import cache
from fullcast.engine.wav import wav_header
from fullcast.quality.transcript import Transcript, Word, write_take_record
from fullcast.quality.verdict import Verdict

RATE = 16000


def tone(seconds: float, amplitude: float = 0.1, frequency: float = 440.0, rate: int = RATE):
    step = 2 * math.pi * frequency / rate
    return array("f", (amplitude * math.sin(step * i) for i in range(int(seconds * rate))))


def store(
    root: Path,
    key: str,
    samples=None,
    *,
    rate: int = RATE,
    score: float = 1.0,
    words: list[tuple[str, float]] | None = None,
    text: str = "",
    verdict: Verdict | None = None,
) -> Path:
    """Store take ``key`` under ``root`` as generation does: audio, then its record.
    ``words``: (word, probability) heard, one per 0.3 s; ``verdict``: instead of ``score``."""
    samples = tone(1.0) if samples is None else samples
    path = cache.take_audio(root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav_header(len(samples), rate) + array("f", samples).tobytes())
    heard = tuple(Word(w, 0.3 * i, 0.3 * i + 0.25, p) for i, (w, p) in enumerate(words or []))
    transcript = Transcript(text or " ".join(w for w, _ in words or []), "en", heard)
    write_take_record(path, transcript, verdict or Verdict(score), 1)
    return path


def store_plan(root: Path, plan, seconds: float = 1.0, **fields) -> None:
    """Every take of ``plan`` stored, ``seconds`` long each."""
    for take in plan:
        store(root, take.key, tone(seconds), **fields)
