"""Several chapters assembled at once, one process each.

The assembly is pure Python (one core per chapter): measured at 0.91-0.95 s per minute of
audio, one chapter after the other. Here up to ``workers_for`` chapters run at once in child
processes; each writes its own chapter, timeline and extracts, exactly as one assembly alone
would (``assembly.chapter.assemble_chapter``: same takes, same gains, same bytes). The gains
of takes stored without one are measured where the chapter is assembled and merged into one
cache by this process, the only one that writes it.

Chapters are given back in plan order. A chapter that fails in its child is assembled again
here, so that its error is raised as the assembly alone raises it.
"""

from __future__ import annotations

import multiprocessing
import os
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from fullcast.assembly.chapter import GAINS_FILE, ChapterAudio, GainCache, assemble_chapter
from fullcast.quality.voice_history import history

# At most this many chapters at once: each holds one take in memory and one core.
WORKERS_MAX = 6


def workers_for(chapters: int, cpus: int | None = None) -> int:
    """Chapters assembled at once: one core is left to the rest of the machine."""
    cpus = cpus if cpus is not None else (os.cpu_count() or 1)
    return max(1, min(chapters, cpus - 1, WORKERS_MAX))


def _assemble_one(
    plan: Any, root: str, relisten: bool, project: Any = None
) -> tuple[ChapterAudio | None, dict]:
    """In a child process: the chapter (None if it failed) and the gains it measured.
    ``project``: given when extracts are written, whose takes under the threshold are those
    of the rule as it stands now (``quality.forced``)."""
    gains = GainCache(Path(root) / GAINS_FILE)
    try:
        audio = assemble_chapter(plan, Path(root), project=project, relisten=relisten,
                                 gains=gains)  # fmt: skip
    except BaseException:  # noqa: BLE001 - assembled again by the parent, which says why
        return None, gains.new
    return audio, gains.new


def assemble_chapters(
    plans: Iterable[Any],
    root: Path,
    *,
    project: Any = None,
    relisten: bool = True,
    workers: int | None = None,
    before: Callable[[], None] | None = None,
) -> Iterator[ChapterAudio]:
    """Assemble the chapters of ``plans`` (module docstring) and give each in plan order.

    ``before`` is called before each chapter starts (``produce``: a stop or a pause asked).
    ``workers``: chapters at once (default ``workers_for``); 1 assembles them here, one after
    the other."""
    plans = list(plans)
    root = Path(root)
    gains = GainCache(root / GAINS_FILE)
    count = workers if workers is not None else workers_for(len(plans))
    try:
        if count <= 1 or len(plans) <= 1:
            for plan in plans:
                if before is not None:
                    before()
                audio = assemble_chapter(plan, root, project=project, relisten=relisten,
                                         gains=gains)  # fmt: skip
                gains.save()
                yield audio
            return
        yield from _in_processes(plans, root, project, relisten, min(count, len(plans)),
                                 before, gains)  # fmt: skip
    finally:
        gains.save()


def _in_processes(plans: list[Any], root: Path, project: Any, relisten: bool, count: int,
                  before: Callable[[], None] | None, gains: GainCache,
                  ) -> Iterator[ChapterAudio]:  # fmt: skip
    judged_by = project if relisten else None
    if judged_by is not None:
        history(root)  # brought up to date once here, not by each child
    pool = ProcessPoolExecutor(count, mp_context=multiprocessing.get_context("spawn"))
    todo = deque(plans)
    running: deque = deque()
    try:
        while todo or running:
            while todo and len(running) < count:
                if before is not None:
                    before()
                plan = todo.popleft()
                running.append((plan, pool.submit(_assemble_one, plan, str(root), relisten,
                                                  judged_by)))  # fmt: skip
            plan, future = running.popleft()
            audio, measured = future.result()
            gains.merge(measured)
            if audio is None:  # its error, as the assembly alone gives it
                audio = assemble_chapter(plan, root, project=project, relisten=relisten,
                                         gains=gains)  # fmt: skip
            gains.save()
            yield audio
    finally:
        for _, future in running:
            future.cancel()
        pool.shutdown(wait=True, cancel_futures=True)
