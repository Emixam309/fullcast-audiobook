"""``fullcast audit <vol> --complete-records``: what the records of takes already made lack.

Takes made before the forced probabilities existed (``quality.forced``) are judged with the
audit's rule only. This step completes the record of each kept take whose words differ from
its text and that has none, from the kept audio (one worker request for the volume, under the
GPU lock like any worker job).

In the same session, a second request measures the voice of every kept take whose record has
no voice distances (``quality.transcript.VoiceDistances``), against the centre its voice has
now. Distances measured against an earlier set of references are left as they are: their print
says which. A take too short to measure, or whose voice has no reference present, is counted
and left out.

Then the extracts to relisten of each chapter already assembled are written again, so that a
take accepted now leaves them (``assembly.chapter.relisten_chapter`` with ``keep_listened``:
``listened.json`` is not touched).

Nothing is generated again: no audio is written, no cache key changes, and a record only gains
its ``forced`` and ``voice_distances`` fields, every other field written back as it was read,
as soon as its result comes: a run stopped halfway goes on from there. The new distances
change no verdict.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.casting import bank_refs
from fullcast.casting.cast import Cast
from fullcast.engine import cache, wav
from fullcast.quality.forced import at_stake, differs, token_probabilities
from fullcast.quality.suspicion import TOO_SHORT
from fullcast.quality.transcript import add_forced, add_voice_distances, read_take_record
from fullcast.quality.voice_centre import reference_files


@dataclass
class Completed:
    """Counts of one run: records completed with their forced probabilities, failed in the
    worker; the same for their voice distances (``voices_``), with the takes left out (too
    short, no reference present); and chapters whose extracts were written again."""

    asked: int = 0
    completed: int = 0
    failed: int = 0
    voices_asked: int = 0
    voices_completed: int = 0
    voices_failed: int = 0
    voices_short: int = 0
    voices_without_reference: int = 0
    chapters: int = 0


def _too_short(audio: Path) -> bool:
    try:
        rate, count = wav.info(audio)
    except (OSError, ValueError):
        return False  # the worker says why it cannot be read
    return count / rate < TOO_SHORT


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
    from fullcast.languages import project_language
    from fullcast.quality.audit import _readings
    from fullcast.worker.protocol import DistanceItem, ForceItem

    language = project_language(project)
    root = Path(project.root)
    plans = list(plans) if plans is not None else plan_volume(project, volume)
    items: list[ForceItem] = []
    records: dict[str, Any] = {}
    done = Completed()
    unmeasured: list[DistanceItem] = []
    voices: dict[str, list[Path]] = {}  # each voice's references present
    cast: Cast | None = None
    for plan in plans:
        for take in plan:
            if take.key in records:
                continue
            audio = cache.take_audio(root, take.key)
            record = read_take_record(audio)
            records[take.key] = record
            if record is None or record.verdict is None:
                continue
            if record.voice_distances is None:
                if take.voice not in voices:
                    cast = cast or Cast.load(project, volume)
                    voices[take.voice] = reference_files(cast, take.voice)
                if not voices[take.voice]:
                    done.voices_without_reference += 1
                elif _too_short(audio):
                    done.voices_short += 1
                else:
                    unmeasured.append(DistanceItem(take.key, str(audio), take.voice))
            if record.transcript.forced:
                continue
            readings = list(dict.fromkeys(r for r in _readings(take, language) if r and r.strip()))
            if readings and differs(readings, record.transcript, language):
                items.append(ForceItem(take.key, str(audio), tuple(readings)))
    done.asked, done.voices_asked = len(items), len(unmeasured)
    if items or unmeasured:
        # references read from the voice bank: a file outside the project, mounted from the start
        outside = bank_refs.outside(root, [f for files in voices.values() for f in files])
        with open_session(project, volume, outside=outside) as session:
            for result in session.force_words(items, language.code) if items else ():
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
            asked = {item.voice for item in unmeasured}
            used = {name: files for name, files in voices.items() if name in asked}
            for result in session.voice_distances(unmeasured, used) if unmeasured else ():
                if result.data is None:
                    done.voices_failed += 1
                elif result.data.distances is None:
                    done.voices_short += 1
                elif add_voice_distances(cache.take_audio(root, result.item),
                                         result.data.distances):  # fmt: skip
                    done.voices_completed += 1
    out(f"{volume}: {done.completed} record(s) completed of {done.asked} with a text "
        f"difference ({done.failed} failed)")  # fmt: skip
    out(f"{volume}: voice distances added to {done.voices_completed} record(s) of "
        f"{done.voices_asked} to measure ({done.voices_failed} failed; left out: "
        f"{done.voices_short} too short, {done.voices_without_reference} without a reference "
        "present)")  # fmt: skip
    for plan in plans:
        if not plan.takes or not chapter_path(root, plan.volume, plan.chapter).exists():
            continue
        if not (folder_for(root, plan) / INDEX_FILE).exists():
            continue
        relisten_chapter(plan, root, project=project, keep_listened=True)
        done.chapters += 1
    out(f"{volume}: extracts to relisten written again for {done.chapters} chapter(s)")
    return done
