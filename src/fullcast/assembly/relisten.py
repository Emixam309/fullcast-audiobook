"""What to listen to again after an assembly: short extracts, never the whole chapter.

Three kinds of places, each from the end of the take before it to the start of the take after
it (both junctions, whatever the pauses), with ``MARGIN_SECONDS`` more on both sides:

- ``tag``: a speech tag cut from its carrier (a cut too early or too late is heard there);
- ``below_threshold``: a take kept under the threshold (its best try was still refused);
- ``changed``: a take that is not the one offered at the same place when extracts were last
  written for the chapter (a retake, a new line, a take made again under the same key: its
  audio's mark differs), whose pause before it changed, or that follows a removed take;
- ``suspect``: one of the volume's most suspect takes by sound, as ``fullcast audit`` lists
  them (``quality.suspicion``), offered when the audit writes the extracts again.

What was last offered is kept in ``listened.json`` and replaced only once the extracts of a
change are written: an assembly without extracts (``--no-relisten``) loses nothing, its
changes are offered at the next one, and it removes the previous extracts, which would no
longer match the chapter.

A first assembly, or one whose changed places would take ``WHOLE_SHARE`` of the chapter or
more to hear, has no junction worth cutting out: the chapter is new and is to be listened to
whole (``whole_chapter``). Tags and takes under the threshold are still offered.

Extracts are short: neighbouring places are merged only up to ``MAX_EXTRACT_SECONDS``, a run
of them gives several extracts. Each is copied block by block, never read whole. One file per
extract (``001-tag.wav``, ``002-below_threshold+changed.wav``...), never one long file with
beeps or announcements between them. Names hold a number and the kinds only, so they say
nothing of the story past ``read_up_to``. ``relisten.json`` gives each extract's segment ids
and place in the chapter, and ``whole_chapter``.
"""

from __future__ import annotations

import contextlib
import json
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.engine import wav
from fullcast.engine.take import Plan
from fullcast.spoilers import atomic_write_text, replace_file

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
# whose pauses make it longer is cut down to the take and its margins, and a take longer
# than this alone is the one extract over it. Sized on volume 7, chapter 7 (2,005 s): one
# take with its pauses and margins lasts 7.8 s at the median and 15.3 s at most, and the
# longest merged extract was 23.5 s. Not chosen by ear.
MAX_EXTRACT_SECONDS = 30.0
# When the extracts of the changed places would together last this share of the chapter or
# more, hearing them is no shorter than hearing the chapter: it is new, to be listened to
# whole, without them. On volume 7, chapter 7, the tags and takes under the threshold alone
# came to 421 s, 21 % of it; a retake pass of a few dozen lines, at about 8 s each, stays
# far under half. Not chosen by ear.
WHOLE_SHARE = 0.5
KINDS = ("tag", "below_threshold", "changed", "suspect")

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


def _spans(plan: Plan, timeline: Timeline, flagged: dict[int, list[str]]) -> list[Extract]:
    """One extract per flagged take, then neighbours merged up to the cap."""
    margin = round(MARGIN_SECONDS * timeline.rate)
    cap = round(MAX_EXTRACT_SECONDS * timeline.rate)
    takes = timeline.takes
    found: list[Extract] = []
    for index in sorted(flagged):
        entry = takes[index]
        following = takes[index + 1].start_sample if index + 1 < len(takes) else entry.end_sample
        start = max(0, entry.start_sample - entry.pause_samples - margin)
        end = min(timeline.samples, following + margin)
        if end - start > cap:  # long pauses around it: the take and its margins only
            start = max(0, entry.start_sample - margin)
            end = min(timeline.samples, entry.end_sample + margin)
        found.append(Extract(start, end, tuple(flagged[index]), entry.segment_ids))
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
    return merged


def extracts_for(
    plan: Plan,
    timeline: Timeline,
    baseline: list[tuple[Place, Any]] | None,
    below: set[str],
    suspect: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[Extract], bool]:
    """The extracts of ``timeline`` to listen to (module docstring), in chapter order, and
    whether the chapter is to be listened to whole."""
    changed = set() if baseline is None else changed_takes(timeline, baseline)
    whole = baseline is None
    if changed:
        heard = sum(e.end_sample - e.start_sample
                    for e in _spans(plan, timeline, {i: ["changed"] for i in changed}))  # fmt: skip
        if heard >= WHOLE_SHARE * timeline.samples:
            whole, changed = True, set()
    flagged: dict[int, list[str]] = {}
    for index, take in enumerate(plan):
        kinds = []
        if take.carrier:
            kinds.append("tag")
        if take.key in below:
            kinds.append("below_threshold")
        if index in changed:
            kinds.append("changed")
        if take.key in suspect:
            kinds.append("suspect")
        if kinds:
            flagged[index] = kinds
    return _spans(plan, timeline, flagged), whole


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
    suspect: frozenset[str] | set[str] = frozenset(),
) -> Relisten:
    """Write the extracts of the chapter ``audio`` into ``folder``, then record what they
    offer (``listened.json``); ``suspect``: keys of suspect takes. The previous extracts are
    removed first; the new ones are written in a folder of their own and moved in only once
    all are written, so a failure leaves no extract without its list, and ``listened.json``
    as it was."""
    below = {key for key, state in states.items() if not state.verdict.accepted}
    extracts, whole = extracts_for(plan, timeline, read_baseline(folder), below, suspect)
    result = _write(timeline, audio, extracts, whole, folder)
    baseline = [[list(ids), n, *state] for (ids, n), state in _places(timeline)]
    atomic_write_text(folder / BASELINE_FILE, json.dumps(baseline) + "\n")
    return result


def refresh_extracts(
    plan: Plan,
    timeline: Timeline,
    audio: Path,
    states: dict[str, TakeState],
    folder: Path,
    suspect: frozenset[str] | set[str] = frozenset(),
) -> Relisten:
    """The extracts of ``folder`` written again for the takes' verdicts as they stand now
    (``quality.forced.current_verdict``: a take accepted now leaves the list), without
    touching ``listened.json``: what was offered as ``changed``, and ``whole_chapter``, stay
    as the last list said (a take is changed when it lies inside an extract of that kind)."""
    below = {key for key, state in states.items() if not state.verdict.accepted}
    whole = False
    changed: set[int] = set()
    try:
        index = json.loads((folder / INDEX_FILE).read_text(encoding="utf-8"))
        whole = bool(index.get("whole_chapter"))
        for extract in index.get("extracts", []):
            if "changed" not in extract.get("kinds", []):
                continue
            start = round(float(extract["start"]) * timeline.rate)
            end = round(float(extract["end"]) * timeline.rate)
            ids = set(extract.get("segment_ids", []))
            for i, entry in enumerate(timeline.takes):
                if set(entry.segment_ids) <= ids and start <= entry.start_sample < end:
                    changed.add(i)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    flagged: dict[int, list[str]] = {}
    for i, take in enumerate(plan):
        kinds = [k for k, on in (("tag", bool(take.carrier)), ("below_threshold",
                 take.key in below), ("changed", i in changed),
                 ("suspect", take.key in suspect)) if on]  # fmt: skip
        if kinds:
            flagged[i] = kinds
    return _write(timeline, audio, _spans(plan, timeline, flagged), whole, folder)


def _write(
    timeline: Timeline, audio: Path, extracts: list[Extract], whole: bool, folder: Path
) -> Relisten:
    """The extracts and their list (``relisten.json``), the old ones removed first."""
    clear_extracts(folder)
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder.with_name(folder.name + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    try:
        names = []
        index = []
        for number, extract in enumerate(extracts, start=1):
            name = f"{number:03d}-{'+'.join(extract.kinds)}.wav"
            with wav.WavWriter(staging / name, timeline.rate) as out:
                for block in wav.iter_range(
                    audio, extract.start_sample, extract.end_sample, block=wav.BLOCK
                ):
                    out.write(block)
            names.append(name)
            index.append(
                {
                    "file": name,
                    "kinds": list(extract.kinds),
                    "segment_ids": list(extract.segment_ids),
                    "start": round(extract.start_sample / timeline.rate, 3),
                    "end": round(extract.end_sample / timeline.rate, 3),
                }
            )
        for name in names:  # the page may be playing one: tried again while Windows refuses
            replace_file(staging / name, folder / name)
    except BaseException:
        with contextlib.suppress(OSError):  # the first error is the one to tell
            clear_extracts(folder)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    body = {"whole_chapter": whole, "extracts": index}
    atomic_write_text(folder / INDEX_FILE, json.dumps(body, indent=1) + "\n")
    return Relisten(tuple(folder / n for n in names), tuple(extracts), whole)
