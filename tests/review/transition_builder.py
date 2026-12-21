"""A made-up transition request (the kind ``fullcast music ask`` writes), with its listening
sound written under ``build/music/listen/``. Invented content only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from request_builder import write_flac

DEFECTS = ["rhythm breaks", "a note carries over", "wrong place", "too abrupt"]


def transition_spec(
    root: Path, *, volume: str | None = "vol01", sound: str = "x00041"
) -> dict[str, Any]:
    write_flac(root / "build" / "music" / "listen" / f"{sound}.flac")
    spec: dict[str, Any] = {
        "kind": "transition",
        "title": "Loops of t0012",
        "anonymous": True,
        "items": [
            {
                "id": "x00041",
                "question": "Keep this transition?",
                "transition": "x00041",
                "splices": [10.0],
                "variants": [{"label": "t0012", "audio": f"build/music/listen/{sound}.flac"}],
                "facts": [{"label": "Kind", "value": "loop, 8 bars"}],
                "defects": list(DEFECTS),
            }
        ],
    }
    if volume is not None:
        spec["volume"] = volume
    return spec
