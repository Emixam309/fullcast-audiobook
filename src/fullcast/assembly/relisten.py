"""What to listen to again after an assembly: short extracts, never the whole chapter.

Three kinds of places, each from the end of the take before it to the start of the take after
it (both junctions, whatever the pauses), with ``MARGIN_SECONDS`` more on both sides:

- ``tag``: a speech tag cut from its carrier (a cut too early or too late is heard there);
- ``below_threshold``: a take kept under the threshold (its best try was still refused);
- ``changed``: a take that is not the one offered at the same place when extracts were last
  written for the chapter (a retake, a new line, a take made again under the same key: its
  audio's mark differs), whose pause before it changed, or that follows a removed take.

What was last offered is kept in ``listened.json`` and replaced only once the extracts of a
change are written: an assembly without extracts (``--no-relisten``) loses nothing, its
changes are offered at the next one, and it removes the previous extracts, which would no
longer match the chapter.

A first assembly, or one where more than ``CHANGED_LIMIT`` takes changed, has no junction
worth cutting out: the chapter is new and is to be listened to whole (``whole_chapter``).
Tags and takes under the threshold are still offered.

Extracts are short: neighbouring places are merged only up to ``MAX_EXTRACT_SECONDS``, a run
of them gives several extracts. Each is copied block by block, never read whole. One file per
extract (``001-tag.wav``, ``002-below_threshold+changed.wav``...), never one long file with
beeps or announcements between them. Names hold a number and the kinds only, so they say
nothing of the story past ``read_up_to``. ``relisten.json`` gives each extract's segment ids
and place in the chapter, and ``whole_chapter``.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.engine import wav
from fullcast.engine.take import Plan
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.assembly.chapter import TakeState, Timeline

RELISTEN_DIR = Path("build") / "relisten"
INDEX_FILE = "relisten.json"
BASELINE_FILE = "listened.json"
# Heard alone, a take hides what is wrong at its edges (a breath cut, a tag starting too
# early, a pause too short): each extract keeps this much of the chapter on both sides.
MARGIN_SECONDS = 1.0
# Merged without a bound, the places of a chapter where every take changed made one extract
# of the whole chapter (about 1 GB, held twice). Merging stops at this length; one take
# whose pauses make it longer is cut down to the take and its margins.
MAX_EXTRACT_SECONDS = 30.0
# More changed takes than this: the chapter is new, listened to whole, no junction extracts.
CHANGED_LIMIT = 20
KINDS = ("tag", "below_threshold", "changed")

Place = tuple[tuple[str, ...], int]


@dataclass(frozen=True)
class Extract:
    start_sample: int
    end_sample: int
    kinds: tuple[str, ...]
    segment_ids: tuple[str, ...]


@dataclass(frozen=True)
class Relisten:
    """What one assembly offers to hear again."""

    paths: tuple[Path, ...]
    extracts: tuple[Extract, ...]
    whole: bool

    def kinds(self) -> Counter[str]:
        """Extracts per kind (an extract of two kinds counts in both)."""
        return Counter(k for extract in self.extracts for k in extract.kinds)


def folder_for(root: Path, plan: Plan) -> Path:
    return Path(root) / RELISTEN_DIR / plan.volume / plan.chapter


def _places(timeline: Timeline) -> list[tuple[Place, tuple[str, str, int]]]:
    """Each take's place (its segments, and which of the takes reading them it is) with its
    key, its audio mark and its pause, in chapter order."""
    seen: dict[tuple[str, ...], int] = {}
    out = []
    for entry in timeline.takes:
        number = seen.get(entry.segment_ids, 0)
        seen[entry.segment_ids] = number + 1
        out.append(((entry.segment_ids, number), (entry.key, entry.mark, entry.pause_samples)))
    return out


def read_baseline(folder: Path) -> list[tuple[Place, tuple[str, str, int]]] | None:
    """The places offered when extracts were last written; None when never."""
    try:
        data = json.loads((folder / BASELINE_FILE).read_text(encoding="utf-8"))
        return [((tuple(ids), int(n)), (str(k), str(m), int(p))) for ids, n, k, m, p in data]
    except (OSError, ValueError, TypeError):
        return None


def changed_takes(timeline: Timeline, baseline: list[tuple[Place, Any]]) -> set[int]:
    """Indexes of the takes changed since ``baseline``: another key, mark or pause, a new
    place, or the place after a removed take (the last take when nothing follows it)."""
    current = _places(timeline)
    before = dict(baseline)
    index_of = {place: i for i, (place, _) in enumerate(current)}
    changed = {i for i, (place, state) in enumerate(current) if before.get(place) != state}
    for j, (place, _) in enumerate(baseline):
        if place in index_of:
            continue
        following = next((index_of[p] for p, _ in baseline[j + 1 :] if p in index_of), None)
        changed.add(len(current) - 1 if following is None else following)
    return changed


def extracts_for(
    plan: Plan, timeline: Timeline, baseline: list[tuple[Place, Any]] | None, below: set[str]
) -> tuple[list[Extract], bool]:
    """The extracts of ``timeline`` to listen to (module docstring), in chapter order, and
    whether the chapter is to be listened to whole."""
    whole = baseline is None
    changed = set() if baseline is None else changed_takes(timeline, baseline)
    if len(changed) > CHANGED_LIMIT:
        whole, changed = True, set()
    margin = round(MARGIN_SECONDS * timeline.rate)
    cap = round(MAX_EXTRACT_SECONDS * timeline.rate)
    takes = timeline.takes
    found: list[Extract] = []
    for index, (take, entry) in enumerate(zip(plan, takes, strict=True)):
        kinds = []
        if take.carrier:
            kinds.append("tag")
        if take.key in below:
            kinds.append("below_threshold")
        if index in changed:
            kinds.append("changed")
        if not kinds:
            continue
        following = takes[index + 1].start_sample if index + 1 < len(takes) else entry.end_sample
        start = max(0, entry.start_sample - entry.pause_samples - margin)
        end = min(timeline.samples, following + margin)
        if end - start > cap:  # long pauses around it: the take and its margins only
            start = max(0, entry.start_sample - margin)
            end = min(timeline.samples, entry.end_sample + margin)
        found.append(Extract(start, end, tuple(kinds), entry.segment_ids))
    merged: list[Extract] = []
    for extract in found:
        last = merged[-1] if merged else None
        if last is not None and extract.start_sample <= last.end_sample:
            end = max(last.end_sample, extract.end_sample)
            if end - last.start_sample <= cap:
                kinds = tuple(k for k in KINDS if k in last.kinds or k in extract.kinds)
                ids = last.segment_ids + tuple(
                    i for i in extract.segment_ids if i not in last.segment_ids
                )
                merged[-1] = Extract(last.start_sample, end, kinds, ids)
                continue
        merged.append(extract)
    return merged, whole


def clear_extracts(folder: Path) -> None:
    """Remove the extracts and their list (``listened.json`` stays)."""
    if folder.is_dir():
        for old in folder.glob("*.wav"):
            old.unlink()
        (folder / INDEX_FILE).unlink(missing_ok=True)


def write_extracts(
    plan: Plan,
    timeline: Timeline,
    audio: Path,
    states: dict[str, TakeState],
    folder: Path,
) -> Relisten:
    """Write the extracts of the chapter ``audio`` into ``folder`` (emptied first), then
    record what they offer (``listened.json``)."""
    below = {key for key, state in states.items() if not state.verdict.accepted}
    extracts, whole = extracts_for(plan, timeline, read_baseline(folder), below)
    clear_extracts(folder)
    written = []
    index = []
    for number, extract in enumerate(extracts, start=1):
        path = folder / f"{number:03d}-{'+'.join(extract.kinds)}.wav"
        with wav.WavWriter(path, timeline.rate) as out:
            for block in wav.iter_range(
                audio, extract.start_sample, extract.end_sample, block=wav.BLOCK
            ):
                out.write(block)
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
    body = {"whole_chapter": whole, "extracts": index}
    atomic_write_text(folder / INDEX_FILE, json.dumps(body, indent=1) + "\n")
    baseline = [[list(ids), n, *state] for (ids, n), state in _places(timeline)]
    atomic_write_text(folder / BASELINE_FILE, json.dumps(baseline) + "\n")
    return Relisten(tuple(written), tuple(extracts), whole)
