"""Takes in the event log, and their summary for ``fullcast status``.

Standard library only. Each refused take adds one ``take_refused`` event per reason (its code
and measured value); each line adds one ``take_kept`` event (tries, score of the kept take).
Only codes and numbers are written: safe for any volume.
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
    events.emit(
        "take_kept",
        volume=volume,
        attempts=len(attempts),
        score=round(kept.score, 4),
        accepted=kept.accepted,
    )


def summarize_takes(events: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Lines kept, mean tries per line, lines kept below the threshold, refusals by reason."""
    tries, below, reasons = [], 0, Counter()
    for event in events:
        kind = event.get("kind")
        if kind == "take_kept":
            attempts = event.get("attempts")
            if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts > 0:
                tries.append(attempts)
                below += event.get("accepted") is False
        elif kind == "take_refused" and is_label(event.get("reason")):
            reasons[event["reason"]] += 1
    if not tries and not reasons:
        return None
    return {
        "lines": len(tries),
        "mean_attempts": round(sum(tries) / len(tries), 2) if tries else None,
        "below_threshold": below,
        "refusals": dict(sorted(reasons.items(), key=lambda item: (-item[1], item[0]))),
    }


def format_takes(summary: Mapping[str, Any]) -> str:
    line = f"Takes: {summary['lines']} lines"
    if summary["mean_attempts"] is not None:
        line += f", {summary['mean_attempts']} tries per line on average"
    line += f", {summary['below_threshold']} kept below the threshold"
    if summary["refusals"]:
        line += "; refusals: " + ", ".join(f"{k} {v}" for k, v in summary["refusals"].items())
    return line
