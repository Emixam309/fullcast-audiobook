"""Placing: where each chain of a chapter's plan falls in the time of the chapter.

Shared by the check of the plans, on the host, and by the rendering, in the worker: the check
judges exactly what the rendering will do. Standard library only, integer arithmetic, every
instant in samples at 48 kHz (``RATE``). Voice time counts from the first sample of the
chapter's voice; mix time from the first sample of the mix, which starts ``voice_offset``
samples earlier when the music starts alone before the first sentence (a lead-in).

A chain is one cue, or several joined by crossings; each is placed whole:

- its wanted start is the instant of ``at``, minus the place of its anchor in the route (or
  minus its lead-in);
- the allowed starts are the pauses of the voice of at least ``MIN_PAUSE`` between two takes,
  and the opening of the chapter, a pause of ``intro_max`` before the first sentence; the
  start kept is the allowed start nearest the wanted one, never before the end of the
  previous chain (a wanted start before that end is an ``overlap``, measured from the wanted
  start); a wish before the opening is brought back to it (``intro_clamped``); a move past
  ``anchor_tolerance`` is said (``moved``). When no pause is left after the previous chain, the
  chain starts after the last sentence (never inside a take), and that move is always said;
- music beyond ``outro_max`` after the last sentence is said (``past_outro``), as are a gap
  under ``min_gap`` between two chains not relayed (``gap_short``) and the same track started
  again within ``relaunch_pause`` (``relaunch_soon``). ``take_edge``: the segment of ``at``
  does not open (or close) its take, whose edge was taken.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

RATE = 48000
MIN_PAUSE = 19200  # 0.4 s: the shortest pause of the voice where music may start
GEOMETRY = 1  # the version of the geometry of a splice (fullcast.worker.music_geometry)


@dataclass(frozen=True)
class Take:
    start: int
    end: int
    segments: tuple[str, ...]


@dataclass(frozen=True)
class Voice:
    samples: int
    takes: tuple[Take, ...]


def _at_rate(sample: int, rate: int) -> int:
    return sample * RATE // rate


def voice_of(timeline: Any) -> Voice:
    """The takes of an assembled chapter's timeline, at 48 kHz."""
    rate = timeline.rate
    takes = tuple(
        Take(_at_rate(t.start_sample, rate), _at_rate(t.end_sample, rate), tuple(t.segment_ids))
        for t in timeline.takes
    )
    return Voice(_at_rate(timeline.samples, rate), takes)


def voice_to_job(voice: Voice) -> list:
    """The takes as a job carries them: ``[start, end, [segments]]``."""
    return [[t.start, t.end, list(t.segments)] for t in voice.takes]


def voice_from_job(data: Mapping) -> Voice:
    """The voice of a job's ``voice`` table (its ``samples`` and ``takes``)."""
    takes = tuple(Take(int(s), int(e), tuple(str(i) for i in ids)) for s, e, ids in data["takes"])
    return Voice(int(data["samples"]), takes)


def estimated_voice(segments: Sequence[tuple[str, int]], chars_per_s: float) -> Voice:
    """A voice guessed before the chapter is assembled: one take per segment, as long as its
    text (``(id, characters)``) said at ``chars_per_s``, ``MIN_PAUSE`` between two."""
    takes, at = [], 0
    for index, (segment, characters) in enumerate(segments):
        if index:
            at += MIN_PAUSE
        length = round(characters / chars_per_s * RATE) if chars_per_s > 0 else 0
        takes.append(Take(at, at + length, (segment,)))
        at += length
    return Voice(at, tuple(takes))


def instant(voice: Voice, segment: str, edge: str) -> tuple[int, bool]:
    """The sample of ``segment``'s ``edge`` (``start`` or ``end``), and False when the segment
    does not open (or close) its take: the edge of the take is given. ``KeyError`` when no
    take holds the segment."""
    for take in voice.takes:
        if segment in take.segments:
            if edge == "start":
                return take.start, take.segments[0] == segment
            return take.end, take.segments[-1] == segment
    raise KeyError(segment)


@dataclass(frozen=True)
class Splice:
    id: str
    kind: str
    track: str
    to_track: str | None
    from_sample: int
    to_sample: int
    fade_samples: int
    shape: str


@dataclass(frozen=True)
class Leg:
    cue: str
    track: str
    length: int  # of the track's decoding
    enter: Splice | None
    path: tuple[Splice, ...]
    end_how: str
    end: Splice | None
    fade_samples: int
    fade_shape: str = "power"  # of the leg's own fade-out; a job names it (a plan: ``ramp``)


@dataclass(frozen=True)
class Chain:
    legs: tuple[Leg, ...]
    at: int  # voice time
    anchor: int | None  # the place of the anchor in the route
    lead_in: int
    relay: bool
    at_take_edge: bool = False  # ``at`` is the edge of a take its segment does not open


@dataclass(frozen=True)
class Span:
    """``[start, stop)`` of ``track``'s samples, played."""

    track: str
    start: int
    stop: int


END_HOWS = ("track_end", "fade", "stop", "cross")


def _leg_route(leg: Leg) -> tuple[Span, ...]:
    """A leg starts at its entry's ``to_sample`` (0 without one; a crossing's ``to_sample`` when
    it enters by the previous leg's crossing), plays up to each splice of its path's
    ``from_sample`` (excluded) and goes on at its ``to_sample`` (included), and ends before its
    stop's or crossing's ``from_sample``, or at the end of its track. A fade is centred on its
    splice: the length of a route does not depend on it."""
    if leg.end_how not in END_HOWS:
        raise ValueError(f"{leg.cue}: unknown end {leg.end_how!r}")
    at = leg.enter.to_sample if leg.enter is not None else 0
    spans = []
    for splice in leg.path:
        if splice.from_sample <= at:
            raise ValueError(
                f"{leg.cue}: {splice.id} leaves from sample {splice.from_sample}, "
                f"not after the position reached ({at})"
            )
        spans.append(Span(leg.track, at, splice.from_sample))
        at = splice.to_sample
    if leg.end_how in ("stop", "cross"):
        if leg.end is None:
            raise ValueError(f"{leg.cue}: an end {leg.end_how!r} needs its transition")
        stop = leg.end.from_sample
    else:
        stop = leg.length
    if stop <= at:
        raise ValueError(f"{leg.cue}: ends at sample {stop}, not after its position ({at})")
    spans.append(Span(leg.track, at, stop))
    return tuple(spans)


def route(chain: Chain) -> tuple[Span, ...]:
    """What the chain plays, in order. A leg ending by a ``cross`` hands over to the next leg,
    which enters by that same crossing; other legs simply follow each other. ``ValueError``
    for a route that cannot be played."""
    for before, after in zip(chain.legs, chain.legs[1:], strict=False):
        crossed = before.end_how == "cross" or (after.enter and after.enter.kind == "cross")
        if crossed and (before.end_how != "cross" or after.enter != before.end):
            raise ValueError(f"{after.cue}: does not enter by the crossing of {before.cue}")
    if chain.legs and chain.legs[-1].end_how == "cross":
        raise ValueError(f"{chain.legs[-1].cue}: a crossing to no leg")
    return tuple(span for leg in chain.legs for span in _leg_route(leg))


def route_length(chain: Chain) -> int:
    return sum(span.stop - span.start for span in route(chain))


def offset_of(chain: Chain, leg: int, track_sample: int, pass_: int = 1) -> int:
    """Where, in the chain's route, leg ``leg`` plays ``track_sample`` for the ``pass_``-th
    time. ``ValueError`` when the route does not pass there that often."""
    route(chain)  # the chain must be playable
    offset, seen = 0, 0
    for index, each in enumerate(chain.legs):
        for span in _leg_route(each):
            if index == leg and span.start <= track_sample < span.stop:
                seen += 1
                if seen == pass_:
                    return offset + track_sample - span.start
            offset += span.stop - span.start
    raise ValueError(f"leg {leg} passes {seen} time(s) by sample {track_sample}, not {pass_}")


@dataclass(frozen=True)
class Limits:
    anchor_tolerance: int
    min_gap: int
    relaunch_pause: int
    intro_max: int
    outro_max: int


def _samples(seconds: float) -> int:
    return round(seconds * RATE)


def limits(placing: Mapping) -> Limits:
    """The placing settings (seconds, as in ``music.toml``) in samples."""
    return Limits(
        anchor_tolerance=_samples(placing["anchor_tolerance_s"]),
        min_gap=_samples(placing["min_gap_s"]),
        relaunch_pause=_samples(placing["relaunch_pause_s"]),
        intro_max=_samples(placing["intro_max_s"]),
        outro_max=_samples(placing["outro_max_s"]),
    )


def splice_from_job(ident: str, data: Mapping) -> Splice:
    """The splice of a job's transition ``ident`` (``kind``, ``track``, ``to_track``, ``from``,
    ``to``, ``fade``); a point an entry or a stop does not have counts as 0."""
    fade = data["fade"]
    return Splice(ident, data["kind"], data["track"], data.get("to_track"),
                  int(data.get("from") or 0), int(data.get("to") or 0), int(fade["samples"]),
                  fade["shape"])  # fmt: skip


def chains(job: Mapping, voice: Voice) -> tuple[Chain, ...]:
    """The chains of a job (its ``chains``, ``tracks`` and ``transitions``) on ``voice``: the
    cues joined by a crossing are the legs of one chain, placed once. ``KeyError`` for a
    segment no take holds or a transition the job does not carry, ``ValueError`` for an anchor
    the route does not reach."""
    transitions = job.get("transitions") or {}

    def splice(ident: str | None) -> Splice | None:
        if ident is None or ident == "start":
            return None
        return splice_from_job(ident, transitions[ident])

    found = []
    for data in job["chains"]:
        legs = []
        for leg in data["legs"]:
            end, length = leg["end"], int(job["tracks"][leg["track"]]["samples"])
            fade_s = end.get("fade_s")
            legs.append(Leg(
                cue=leg["cue"], track=leg["track"], length=length, enter=splice(leg.get("enter")),
                path=tuple(splice(ident) for ident in leg.get("path") or ()),
                end_how=end["how"], end=splice(end.get("transition")),
                fade_samples=_samples(fade_s) if fade_s else 0,
                fade_shape=end.get("shape") or "power",
            ))  # fmt: skip
        at, exact = instant(voice, data["at"]["segment"], data["at"]["edge"])
        chain = Chain(tuple(legs), at, None, _samples(data.get("lead_in_s") or 0.0),
                      bool(data.get("relay")), not exact)  # fmt: skip
        anchor = data.get("anchor")
        if anchor is not None:
            place_in_route = offset_of(chain, 0, _samples(anchor["track_s"]), anchor["pass"])
            chain = Chain(chain.legs, chain.at, place_in_route, chain.lead_in, chain.relay,
                          chain.at_take_edge)  # fmt: skip
        found.append(chain)
    return tuple(found)


@dataclass(frozen=True)
class Placed:
    """A chain placed, in mix samples: where it starts and ends, where it wanted to start,
    and how far it was moved (``start - wanted``)."""

    start: int
    end: int
    wanted: int
    shift: int


@dataclass(frozen=True)
class Note:
    """Something said about chain ``chain`` (its index): ``code`` and a length in samples."""

    code: str
    chain: int
    samples: int


@dataclass(frozen=True)
class Placement:
    voice_offset: int
    length: int
    tail: int  # the music past the end of the voice
    chains: tuple[Placed, ...]
    notes: tuple[Note, ...]


def _allowed(voice: Voice, limits: Limits) -> list[tuple[int, int]]:
    """The intervals of voice time where a chain may start, in order."""
    first = voice.takes[0].start if voice.takes else 0
    found = [(first - limits.intro_max, first)]
    for before, after in zip(voice.takes, voice.takes[1:], strict=False):
        if after.start - before.end >= MIN_PAUSE:
            found.append((before.end, after.start))
    return found


def _nearest(allowed: list[tuple[int, int]], wanted: int, lowest: int | None) -> int | None:
    best: int | None = None
    for low, high in allowed:
        if lowest is not None:
            if high < lowest:
                continue
            low = max(low, lowest)
        point = min(max(wanted, low), high)
        if best is None or abs(point - wanted) < abs(best - wanted):
            best = point
    return best


def place(voice: Voice, chains: Sequence[Chain], limits: Limits) -> Placement:
    """Place ``chains`` in order on ``voice``. Same inputs, same placement."""
    allowed = _allowed(voice, limits)
    intro_low = allowed[0][0]
    last_sentence = voice.takes[-1].end if voice.takes else 0
    notes: list[Note] = []
    spans: list[tuple[int, int, int]] = []  # start, end, wanted (voice time)
    previous_end: int | None = None
    last_of_track: dict[str, int] = {}
    for index, chain in enumerate(chains):
        if chain.at_take_edge:
            notes.append(Note("take_edge", index, 0))
        wanted = chain.at - (chain.anchor if chain.anchor is not None else chain.lead_in)
        if previous_end is not None and wanted < previous_end:
            notes.append(Note("overlap", index, previous_end - wanted))
        start = _nearest(allowed, wanted, previous_end)
        stranded = start is None
        if start is None:  # no pause left after the previous chain: after the last sentence
            start = max(last_sentence, previous_end if previous_end is not None else wanted)
        if wanted < intro_low:
            notes.append(Note("intro_clamped", index, intro_low - wanted))
        elif stranded or abs(start - wanted) > limits.anchor_tolerance:
            notes.append(Note("moved", index, abs(start - wanted)))
        end = start + route_length(chain)
        if previous_end is not None and not chain.relay and start - previous_end < limits.min_gap:
            notes.append(Note("gap_short", index, start - previous_end))
        tracks = [leg.track for leg in chain.legs]
        earlier = [last_of_track[t] for t in tracks[:1] if t in last_of_track]
        if earlier and start - earlier[0] < limits.relaunch_pause:
            notes.append(Note("relaunch_soon", index, start - earlier[0]))
        if end > last_sentence + limits.outro_max:
            notes.append(Note("past_outro", index, end - last_sentence - limits.outro_max))
        spans.append((start, end, wanted))
        for track in tracks:
            last_of_track[track] = end
        previous_end = end if previous_end is None else max(previous_end, end)
    offset = max([0, *(-start for start, _, _ in spans)])
    length = max([offset + voice.samples, *(offset + end for _, end, _ in spans)])
    placed = tuple(Placed(s + offset, e + offset, w + offset, s - w) for s, e, w in spans)
    return Placement(offset, length, length - offset - voice.samples, placed, tuple(notes))


def coverage(voice: Voice, placement: Placement) -> float:
    """The share of the voice's length (from its first to its last sample) under music."""
    if voice.samples <= 0:
        return 0.0
    low, high = placement.voice_offset, placement.voice_offset + voice.samples
    covered, reached = 0, low
    for placed in sorted(placement.chains, key=lambda p: p.start):
        start, end = max(placed.start, reached), min(placed.end, high)
        if end > start:
            covered += end - start
            reached = end
    return covered / voice.samples
