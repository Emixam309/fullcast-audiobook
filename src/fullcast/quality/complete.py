"""``fullcast audit <vol> --complete-records``: the forced probabilities of takes already made.

Takes made before the forced probabilities existed (``quality.forced``) are judged with the
audit's rule only. This step completes the record of each kept take whose words differ from
its text and that has none, from the kept audio (one worker request for the volume, under the
GPU lock like any worker job), then writes again the extracts to relisten of each chapter
already assembled, so that a take accepted now leaves them (``assembly.chapter
.relisten_chapter`` with ``keep_listened``: ``listened.json`` is not touched).

Nothing is generated again: no audio is written, no cache key changes, and the record only
gains its ``forced`` field, every other field written back as it was read.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.engine import cache
from fullcast.quality.forced import at_stake, differs, token_probabilities
from fullcast.quality.transcript import add_forced, read_take_record


@dataclass
class Completed:
    """Counts of one run: records completed, failed in the worker, and chapters whose
    extracts were written again."""

    asked: int = 0
    completed: int = 0
    failed: int = 0
    chapters: int = 0


def complete_records(
    project: Any,
    volume: str,
    open_session: Callable[..., Any],
    plans: Iterable[Any] | None = None,
    out: Callable[[str], None] = print,
) -> Completed:
    """Complete the records of ``volume`` (module docstring)."""
    from fullcast.assembly.chapter import chapter_path, relisten_chapter
    from fullcast.assembly.relisten import INDEX_FILE, folder_for
    from fullcast.engine.commands import plan_volume
    from fullcast.languages import get_language
    from fullcast.quality.audit import _readings
    from fullcast.worker.protocol import ForceItem

    language = get_language(project.language)
    root = Path(project.root)
    plans = list(plans) if plans is not None else plan_volume(project, volume)
    items: list[ForceItem] = []
    records: dict[str, Any] = {}
    for plan in plans:
        for take in plan:
            if take.key in records:
                continue
            audio = cache.take_audio(root, take.key)
            record = read_take_record(audio)
            records[take.key] = record
            if record is None or record.verdict is None or record.transcript.forced:
                continue
            readings = list(dict.fromkeys(r for r in _readings(take, language) if r and r.strip()))
            if readings and differs(readings, record.transcript, language):
                items.append(ForceItem(take.key, str(audio), tuple(readings)))
    done = Completed(asked=len(items))
    if items:
        with open_session(project, volume) as session:
            for result in session.force_words(items, language.code):
                record = records[result.item]
                if result.data is None or record is None:
                    done.failed += 1
                    continue
                forced = tuple(
                    at_stake(text.text, token_probabilities(
                        text.text, [(w.text, w.probability) for w in text.words], language),
                        record.transcript, language)
                    for text in result.data.readings
                )  # fmt: skip
                if add_forced(cache.take_audio(root, result.item), forced):
                    done.completed += 1
    out(f"{volume}: {done.completed} record(s) completed of {done.asked} with a text "
        f"difference ({done.failed} failed)")  # fmt: skip
    for plan in plans:
        if not plan.takes or not chapter_path(root, plan.volume, plan.chapter).exists():
            continue
        if not (folder_for(root, plan) / INDEX_FILE).exists():
            continue
        relisten_chapter(plan, root, project=project, keep_listened=True)
        done.chapters += 1
    out(f"{volume}: extracts to relisten written again for {done.chapters} chapter(s)")
    return done
