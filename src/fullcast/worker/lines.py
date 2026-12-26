"""One line of a synthesis request: its tries, its best take so far, its seeds.

Standard library only; the samples of a take are whatever the engine gave (numpy arrays in
the image, anything in tests).

The rule, as it always was: a try's score is the similarity of the words heard to the text,
capped by every defect found (``quality.verdict``). Tries rank by score, a clean tag cut first
for a speech tag behind its carrier (``Line._rank``); the earliest of the best ranks is the
line's best. The line goes on to its next seed while its last try is refused and it has
tries left (``quality.verdict.max_attempts``: the fallback seeds too while the best score is
above 0 and at most 0.5); then its best is kept, accepted or not, unless no try of a speech
tag gave a clean cut (then the tag is spoken alone, from its first seed again).

A plain try already refused by its sound or voice may come judged without its words
(``Unheard``): its score is only known to lie between ``low`` and ``high``. It is transcribed
(``to_finish``, then ``finished``) only when the rule above needs its score: when it may be
the line's best and the line ends, when the fallback seeds depend on it, or when it may still
rank above another try that may be the best. A try that can no longer be the best is never
transcribed: the take kept, its score and its codes are those of the rule above.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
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

# (samples, rate, transcript, verdict, voice distances) of one judged take: what to keep and
# why; the distances (``quality.transcript.VoiceDistances``) None when not measured
JudgeResult = tuple[Any, int, Any, Verdict, Any]


@dataclass(frozen=True)
class Unheard:
    """A try refused by checks that need no transcript, not transcribed: once heard its score
    lies between ``low`` and ``high``; ``finish()`` transcribes it and gives its
    ``JudgeResult`` (the same as if judged at once). ``verdict`` is what the log says of it."""

    samples: Any
    rate: int
    verdict: Verdict
    low: float
    high: float
    finish: Callable[[], JudgeResult]


Judge = Callable[[Any, int, dict], "JudgeResult | Unheard"]


class OpFailed(Exception):
    """The whole request failed (sent as an ``error`` message)."""


@dataclass
class _Entry:
    """One try of the current phase, by rank: its lowest and highest possible rank, and what
    to keep if it is the best (None once it can no longer be)."""

    low: tuple[bool, float]
    high: tuple[bool, float]
    held: JudgeResult | Unheard | None


@dataclass
class Line:
    take: Take
    reference: Path
    lora: str | None
    references: tuple[str, ...]
    # the voice's own drift bound and the print of the centre it holds for (``protocol.Voice``)
    drift_max: float | None = None
    drift_centre: str = ""
    tries: list[Verdict] = field(default_factory=list)
    phase: list[Verdict] = field(default_factory=list)  # tries since the tag went alone
    best: JudgeResult | None = None  # the best try once known; dropped once stored
    alone: bool = False  # a speech tag spoken without its carrier
    to_finish: list[Unheard] = field(default_factory=list)  # to transcribe before deciding
    _entries: list[_Entry] = field(default_factory=list)  # the phase's tries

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
            "drift_max": self.drift_max,
            "drift_centre": self.drift_centre,
            "peaks": t.voice_peaks,
            "pace": pace,
            # a try refused on its sound may come back untranscribed (``Unheard``)
            "defer": True,
        }

    def _rank(self, verdict: Verdict) -> tuple[bool, float]:
        """A take that gave a clean tag ranks above any other (a piece of the line left in
        front of the tag, or a piece of the tag lost), then by score."""
        clean = not (self.take.carrier and not self.alone and not clean_tag(verdict))
        return clean, verdict.score

    def judged(self, result: JudgeResult | Unheard) -> bool | None:
        """Count one judged try. True: the line is done (``best`` is the take to keep);
        False: send its next try; None: transcribe ``to_finish`` first, then call
        ``finished``. The samples of a try that can no longer be the best are not kept. A tag
        spoken alone carries the note ``tag_alone`` (to listen to)."""
        if isinstance(result, Unheard):
            if self.take.carrier and not self.alone:
                raise ValueError("a speech tag behind its carrier is always transcribed")
            verdict = self._noted(result.verdict)
            result = Unheard(result.samples, result.rate, verdict, result.low, result.high,
                             result.finish)  # fmt: skip
            low, high = (True, result.low), (True, result.high)
        else:
            result = (*result[:3], self._noted(result[3]), result[4])
            verdict = result[3]
            low = high = self._rank(verdict)
        self.tries.append(verdict)
        self.phase.append(verdict)
        self._entries.append(_Entry(low, high, result))
        return self._decide()

    def finished(self, results: Sequence[JudgeResult], *, decide: bool = True) -> bool | None:
        """The results of ``to_finish``, in order, now transcribed; then as ``judged`` (or,
        ``decide`` False, nothing more: a failed try stops the line at its best)."""
        start = len(self.tries) - len(self.phase)
        for unheard, result in zip(self.to_finish, results, strict=True):
            result = (*result[:3], self._noted(result[3]), result[4])
            index = next(i for i, e in enumerate(self._entries) if e.held is unheard)
            entry = self._entries[index]
            entry.low = entry.high = self._rank(result[3])
            entry.held = result
            self.tries[start + index] = self.phase[index] = result[3]
        self.to_finish = []
        if not decide:
            self._prune()
            return None
        return self._decide()

    def kept(self) -> JudgeResult:
        """The best take, handed over to be stored: the line holds no audio after it."""
        assert self.best is not None
        best, self.best, self._entries, self.to_finish = self.best, None, [], []
        return best

    def best_needs(self) -> list[Unheard]:
        """The tries to transcribe before the best so far is known (none: it is ``best``)."""
        self._prune()
        return self._live_unheard()

    def _noted(self, verdict: Verdict) -> Verdict:
        return verdict.noted("tag_alone") if self.alone else verdict

    def _decide(self) -> bool | None:
        self._prune()
        t = self.take
        if not self.phase[-1].accepted:
            tried = len(self.phase)
            fewest = max_attempts(1.0, t.seeds, t.fallback_seeds)  # no fallback seeds
            most = max_attempts(0.5, t.seeds, t.fallback_seeds)  # with them
            if tried < fewest:
                return False
            if tried < most:  # the fallback seeds if 0 < best score <= 0.5
                if self.best is not None:
                    low = high = self.best[3].score
                else:  # untranscribed tries are plain: the best score is the highest
                    low = max(e.low[1] for e in self._entries)
                    high = max(e.high[1] for e in self._entries)
                if 0 < low and high <= 0.5:
                    return False
                # else no fallback, or the words of a try decide it: the best is needed below
        if self._live_unheard():  # the best must be known: it is stored
            return self._need()
        if t.carrier and not self.alone and carrier_unusable(self.phase):
            # never keep the least bad cut: a piece of the line in front, or of the tag lost
            self.alone, self.phase, self.best, self._entries = True, [], None, []
            return False
        return True

    def _prune(self) -> None:
        """Drop what a try that can no longer be the best holds; set ``best`` once only one
        try may be, and it is transcribed. A try is the best when it ranks above every
        earlier one and at least as high as every later one (the earliest of the best)."""
        entries = self._entries
        for i, entry in enumerate(entries):
            if entry.held is None:
                continue
            beaten = any(e.low >= entry.high for e in entries[:i]) or any(
                e.low > entry.high for e in entries[i + 1 :]
            )
            if beaten:
                entry.held = None
        live = [e.held for e in entries if e.held is not None]
        self.best = live[0] if len(live) == 1 and not isinstance(live[0], Unheard) else None

    def _live_unheard(self) -> list[Unheard]:
        return [e.held for e in self._entries if isinstance(e.held, Unheard)]

    def _need(self) -> None:
        self.to_finish = self._live_unheard()
