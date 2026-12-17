"""Silence before each take of a chapter (rules and lengths in ``settings.Pauses``)."""

from __future__ import annotations

from fullcast.annotation.model import Segment
from fullcast.engine.settings import Pauses


def pause_before(
    pauses: Pauses,
    segment: Segment,
    run_index: int,
    previous: tuple[int, int] | None,
) -> float:
    """Pause before a take of merged ``segment`` (number ``run_index`` in the chapter);
    ``previous`` is (run number, paragraph) of the take before, None for the first take.

    Another paragraph: ``scene`` when the take starts a scene, else ``paragraph``. Same
    paragraph: ``chunk`` between pieces of one merged take, else ``voice``. A ``pause=``
    flag lengthens the pause where its segment starts. The first take has none.
    """
    if previous is None:
        return 0.0
    previous_run, previous_para = previous
    starts = run_index != previous_run
    if segment.para != previous_para:
        pause = pauses.scene if segment.scene and starts else pauses.paragraph
    else:
        pause = pauses.voice if starts else pauses.chunk
    if starts and segment.pause_before:
        pause = max(pause, float(segment.pause_before))
    return pause
