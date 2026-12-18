"""What to listen to again after an assembly: short extracts, never the whole chapter.

Three kinds of places, each with ``MARGIN_SECONDS`` of the chapter around it:

- ``tag``: a speech tag cut from its carrier (a cut too early or too late is heard there);
- ``below_threshold``: a take kept under the threshold (its best try was still refused);
- ``changed``: a take that is not the one heard at the same place in the previous assembly
  of the chapter (a retake, a new line), or whose pause before it changed: its two junctions
  are in the extract. The first assembly of a chapter has no such places: all of it is new.

One file per extract (``001-tag.wav``, ``002-below_threshold+changed.wav``...), never one
long file with beeps or announcements between them; overlapping extracts are merged into one.
Names hold a number and the kinds only, so they say nothing of the story past ``read_up_to``.
``relisten.json`` next to them gives each extract's segment ids and place in the chapter.
The folder is emptied of the previous extracts first.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.engine import wav
from fullcast.engine.take import Plan
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.assembly.chapter import Timeline

RELISTEN_DIR = Path("build") / "relisten"
INDEX_FILE = "relisten.json"
# Heard alone, a take hides what is wrong at its edges (a breath cut, a tag starting too
# early, a pause too short): each extract keeps this much of the chapter on both sides.
MARGIN_SECONDS = 1.0
KINDS = ("tag", "below_threshold", "changed")


@dataclass(frozen=True)
class Extract:
    start_sample: int
    end_sample: int
    kinds: tuple[str, ...]
    segment_ids: tuple[str, ...]


def folder_for(root: Path, plan: Plan) -> Path:
    return Path(root) / RELISTEN_DIR / plan.volume / plan.chapter


def _places(timeline: Timeline) -> dict[tuple[tuple[str, ...], int], tuple[str, int]]:
    """Each take's place (its segments, and which of the takes reading them it is) with its
    key and its pause."""
    seen: dict[tuple[str, ...], int] = {}
    out = {}
    for entry in timeline.takes:
        number = seen.get(entry.segment_ids, 0)
        seen[entry.segment_ids] = number + 1
        out[(entry.segment_ids, number)] = (entry.key, entry.pause_samples)
    return out


def extracts_for(
    plan: Plan, timeline: Timeline, previous: Timeline | None, below: set[str]
) -> list[Extract]:
    """The extracts of ``timeline`` to listen to (module docstring), in chapter order."""
    before = _places(previous) if previous is not None else None
    after = list(_places(timeline))
    margin = round(MARGIN_SECONDS * timeline.rate)
    found: list[Extract] = []
    for take, entry, place in zip(plan, timeline.takes, after, strict=True):
        kinds = []
        if take.carrier:
            kinds.append("tag")
        if take.key in below:
            kinds.append("below_threshold")
        if before is not None and before.get(place) != (entry.key, entry.pause_samples):
            kinds.append("changed")
        if kinds:
            start = max(0, entry.start_sample - entry.pause_samples - margin)
            end = min(timeline.samples, entry.end_sample + margin)
            found.append(Extract(start, end, tuple(kinds), entry.segment_ids))
    merged: list[Extract] = []
    for extract in found:
        last = merged[-1] if merged else None
        if last is not None and extract.start_sample <= last.end_sample:
            kinds = tuple(k for k in KINDS if k in last.kinds or k in extract.kinds)
            ids = last.segment_ids + tuple(
                i for i in extract.segment_ids if i not in last.segment_ids
            )
            merged[-1] = Extract(last.start_sample, max(last.end_sample, extract.end_sample),
                                 kinds, ids)  # fmt: skip
        else:
            merged.append(extract)
    return merged


def write_extracts(
    plan: Plan,
    timeline: Timeline,
    audio: Path,
    previous: Timeline | None,
    below: set[str],
    folder: Path,
) -> tuple[Path, ...]:
    """Write the extracts of the chapter ``audio`` into ``folder`` (emptied first)."""
    if folder.is_dir():
        for old in folder.glob("*.wav"):
            old.unlink()
        (folder / INDEX_FILE).unlink(missing_ok=True)
    written = []
    index = []
    for number, extract in enumerate(extracts_for(plan, timeline, previous, below), start=1):
        path = folder / f"{number:03d}-{'+'.join(extract.kinds)}.wav"
        with wav.WavWriter(path, timeline.rate) as out:
            out.write(wav.read_range(audio, extract.start_sample, extract.end_sample))
        written.append(path)
        index.append(
            {
                "file": path.name,
                "kinds": list(extract.kinds),
                "segment_ids": list(extract.segment_ids),
                "start": round(extract.start_sample / timeline.rate, 3),
                "end": round(extract.end_sample / timeline.rate, 3),
            }
        )
    if index:
        atomic_write_text(folder / INDEX_FILE, json.dumps(index, indent=1) + "\n")
    return tuple(written)
