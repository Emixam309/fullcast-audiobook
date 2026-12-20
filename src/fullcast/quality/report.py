"""Takes in the event log, and their summary for ``fullcast status``.

Standard library only. Each refused take adds one ``take_refused`` event per reason (its code
and measured value); each line adds one ``take_kept`` event (tries, score of the kept take,
and ``not_transcribed``: how many of its tries were refused on their sound or voice and never
transcribed, whose word codes are therefore not among the refusals). Only codes and numbers
are written: safe for any volume.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol

from fullcast.quality.verdict import Verdict
from fullcast.spoilers import Label, is_label


class Events(Protocol):
    def emit(self, kind: str, /, volume: str | None = None, **data: Any) -> None: ...


def record_take(events: Events, volume: str, attempts: Sequence[Verdict], kept: Verdict) -> None:
    """Log the verdicts of every try of one line, and the take kept."""
    for verdict in attempts:
        for reason in verdict.refusals:
            events.emit(
                "take_refused", volume=volume, reason=Label(reason.code), value=reason.value
            )
    unheard = sum(not_transcribed(v) for v in attempts)
    events.emit(
        "take_kept",
        volume=volume,
        attempts=len(attempts),
        score=round(kept.score, 4),
        accepted=kept.accepted,
        **({"not_transcribed": unheard} if unheard else {}),
    )


def not_transcribed(verdict: Verdict) -> bool:
    """A try refused on its sound or voice and never transcribed: its word codes are not
    known (``quality.judge``)."""
    return "not_transcribed" in verdict.codes


def summarize_takes(events: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Lines kept, mean tries per line, lines kept below the threshold, refusals by reason."""
    tries, below, reasons, unheard = [], 0, Counter(), 0
    for event in events:
        kind = event.get("kind")
        if kind == "take_kept":
            attempts = event.get("attempts")
            if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts > 0:
                tries.append(attempts)
                below += event.get("accepted") is False
                count = event.get("not_transcribed")
                if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                    unheard += count
        elif kind == "take_refused" and is_label(event.get("reason")):
            reasons[event["reason"]] += 1
    if not tries and not reasons:
        return None
    summary = {
        "lines": len(tries),
        "mean_attempts": round(sum(tries) / len(tries), 2) if tries else None,
        "below_threshold": below,
        "refusals": dict(sorted(reasons.items(), key=lambda item: (-item[1], item[0]))),
    }
    if unheard:
        summary["not_transcribed"] = unheard
    return summary


def format_takes(summary: Mapping[str, Any]) -> str:
    line = f"Takes: {summary['lines']} lines"
    if summary["mean_attempts"] is not None:
        line += f", {summary['mean_attempts']} tries per line on average"
    line += f", {summary['below_threshold']} kept below the threshold"
    if summary["refusals"]:
        line += "; refusals: " + ", ".join(f"{k} {v}" for k, v in summary["refusals"].items())
    if summary.get("not_transcribed"):
        line += (f"; {summary['not_transcribed']} refused tries never transcribed (refused on "
                 "their sound or voice, their word codes not counted)")  # fmt: skip
    return line + " (all runs, including auditions)"
