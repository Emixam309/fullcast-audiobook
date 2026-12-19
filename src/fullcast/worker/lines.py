"""One line of a synthesis request: its tries, its best take so far, its seeds.

Standard library only; the samples of a take are whatever the engine gave (numpy arrays in
the image, anything in tests).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.quality.verdict import (
    Verdict,
    carrier_unusable,
    clean_tag,
    max_attempts,
    seed_for,
)
from fullcast.worker.protocol import Take

# (samples, rate, transcript, verdict) of one judged take: what to keep and why
JudgeResult = tuple[Any, int, Any, Verdict]
Judge = Callable[[Any, int, dict], JudgeResult]


class OpFailed(Exception):
    """The whole request failed (sent as an ``error`` message)."""


@dataclass
class Line:
    take: Take
    reference: Path
    lora: str | None
    references: tuple[str, ...]
    tries: list[Verdict] = field(default_factory=list)
    phase: list[Verdict] = field(default_factory=list)  # tries since the tag went alone
    best: JudgeResult | None = None  # dropped once stored
    alone: bool = False  # a speech tag spoken without its carrier

    def seed(self) -> int:
        t = self.take
        return seed_for(len(self.phase), t.retake, t.seeds, t.fallback_seeds)

    @property
    def text(self) -> str:
        return self.take.tag_text if self.alone else self.take.text

    @property
    def said(self) -> str:
        """The words of the kept audio, for the voice's pace."""
        t = self.take
        return t.tag_text if t.carrier else (t.original or t.text)

    def info(self, language: str, pace: float | None) -> dict:
        t = self.take
        return {
            "text": self.text,
            "original": t.tag_text if self.alone else (t.original or t.text),
            "carrier": "" if self.alone else t.carrier,
            "tag_text": "" if self.alone else t.tag_text,
            "is_shout": t.is_shout,
            "language": language,
            "voice": t.voice,
            "reference": str(self.reference),
            "references": list(self.references),
            "peaks": t.voice_peaks,
            "pace": pace,
        }

    def _rank(self, verdict: Verdict) -> tuple[bool, float]:
        """A take that gave a clean tag ranks above any other (a piece of the line left in
        front of the tag, or a piece of the tag lost), then by score."""
        clean = not (self.take.carrier and not self.alone and not clean_tag(verdict))
        return clean, verdict.score

    def judged(self, result: JudgeResult) -> bool:
        """Count one judged try; True when the line is done. The samples of a beaten try
        are not kept. A tag spoken alone carries the note ``tag_alone`` (to listen to)."""
        if self.alone:
            result = (*result[:3], result[3].noted("tag_alone"))
        verdict = result[3]
        self.tries.append(verdict)
        self.phase.append(verdict)
        if self.best is None or self._rank(verdict) > self._rank(self.best[3]):
            self.best = result
        t = self.take
        if not verdict.accepted and len(self.phase) < max_attempts(
            self.best[3].score, t.seeds, t.fallback_seeds
        ):
            return False
        if t.carrier and not self.alone and carrier_unusable(self.phase):
            # never keep the least bad cut: a piece of the line in front, or of the tag lost
            self.alone, self.phase, self.best = True, [], None
            return False
        return True
