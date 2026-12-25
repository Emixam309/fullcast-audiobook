"""Where the music of a mixed chapter falls, from what is kept of its mix: each cue's splices,
and what each extract to hear again (``build/music/relisten/<vol>/<CC>/``) is of.

A mix keeps, per cue, its first and last samples, where in the track it ends (``track_to``) and
the transitions it took (``path``), whose points never change once they are in the register:
the splices are counted back from the end of the cue. The extracts are written with the mix, in
one order (``fullcast.worker.music_render._windows``): the entry of each chain, its splices, its
end. Those of a folder are named only when their names are exactly the ones that order gives;
else they are listed by their names alone.

Nothing is computed from a sound. Only for a volume read: the caller guards the boundary.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fullcast.music.mixes import MixInfo
from fullcast.music.plans import Cue
from fullcast.music.registry import Transition

# seconds of an extract before and after its place: the worker's own (the host may not import
# it; a test keeps the two equal)
AROUND = {"entry": (5, 15), "splice": (5, 15), "end": (15, 5), "line": (5, 15)}
SPLICED = ("enter", "cross", "stop")  # a transition at the edge of a cue: a splice for the worker


@dataclass(frozen=True)
class Place:
    """``kind``: ``entry``, ``end``, ``splice`` (a loop, a jump), ``cross`` (into this cue),
    ``enter`` or ``stop`` (the cue starts or stops inside its track by a transition), ``line``
    (of an opening or an ending: ``at`` is not kept). ``cue``: its place among the mix's cues;
    ``at``: the sample of the mix."""

    kind: str
    cue: int
    at: int | None

    @property
    def written(self) -> str:
        """The word of its extract's name."""
        return "splice" if self.kind in SPLICED else self.kind


def splices(cue: Mapping[str, Any], entries: Mapping[str, Transition]) -> list[int] | None:
    """The samples of the mix where the music after each transition of the cue's path starts;
    None when a transition is no longer known."""
    at, reached, found = int(cue["end_sample"]), int(cue["track_to"]), []
    for ident in reversed(cue["path"]):
        entry = entries.get(ident)
        if entry is None or entry.from_ is None or entry.to is None:
            return None
        at -= reached - entry.to
        reached = entry.from_
        found.append(at)
    return found[::-1]


def places(info: MixInfo, entries: Mapping[str, Transition],
           planned: Mapping[str, Cue]) -> list[Place] | None:  # fmt: skip
    """The places of a chapter's mix in the order of its extracts; None when they cannot be told.
    ``planned``: the cues of the plan it was made from, by id (empty when it changed since)."""
    found: list[Place] = []
    cues = list(enumerate(info.cues))
    laid = [(i, c) for i, c in cues if c["kind"] == "cue"]
    for number, (index, cue) in enumerate(laid):
        plan = planned.get(cue["id"])
        first = number == 0 or laid[number - 1][1]["chain"] != cue["chain"]
        last = number + 1 == len(laid) or laid[number + 1][1]["chain"] != cue["chain"]
        start, end = int(cue["start_sample"]), int(cue["end_sample"])
        found.append(Place("entry" if first else "cross", index, start))
        if first and plan is not None and plan.enter != "start":
            found.append(Place("enter", index, start))
        inside = splices(cue, entries)
        if inside is None:
            return None
        found += [Place("splice", index, at) for at in inside]
        if plan is not None and plan.end.how == "stop":
            found.append(Place("stop", index, end))
        if last:
            found.append(Place("end", index, end))
    found += [Place("entry", i, int(c["start_sample"])) for i, c in cues
              if c["kind"] == "ending_start"]  # fmt: skip
    return found


def extracts(info: MixInfo, names: Collection[str],
             found: Sequence[Place] | None) -> dict[str, Place]:  # fmt: skip
    """What each extract of the folder is of, by its name; empty when the names are not those
    of this mix. ``found``: ``places``, unused for an opening or an ending."""
    if info.kind != "chapter":  # a line each: where it falls is not kept
        found = [Place("line", 0, None)] * len(names)
    expected = {f"{n:02d}-{p.written}.flac": p for n, p in enumerate(found or (), 1)}
    return expected if set(names) == set(expected) else {}


def window(info: MixInfo, place: Place) -> tuple[float, float] | None:
    """Where its place falls in an extract, and the extract's length, in seconds."""
    if place.at is None:
        return None
    before, after = (s * info.rate for s in AROUND[place.written])
    start, stop = max(0, place.at - before), min(info.samples, place.at + after)
    return round((place.at - start) / info.rate, 2), round((stop - start) / info.rate, 2)
