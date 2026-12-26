"""The ``music_candidates`` op: transitions the structure of a track suggests (no GPU).

A port of the generators whose proposals the owner listened to for months; their thresholds
are kept as they were. Every candidate comes from the form of the track (``music_form``, read
from its analysis): sections, downbeats, real repeats, real silences, articulations. None is
found by looking for a similar sound beat by beat, and none goes to another track.

- ``sections``: a loop over a whole stable section of 8 to 60 s, on downbeats; the return from
  the start of the final part to the first section; two jumps from section ends of the middle
  to the start of the final part (``to_ending``); up to three entries at section starts.
- ``repeats``: a loop over a real repeat; two repeats in a row of the same length give the whole
  loop, proposed first; one pair per repeat, the eight best.
- ``silence``: a stop where a real silence starts; a silence to an attack at the same place in
  the bar under the same tempo (3 %), without a long fade, the eight best; an arrival on the
  first attack after the opening silence.

The common rules (``admissible``) then leave out what the owner refused by ear. Splices are
written as they were heard: the old chain mixed the ``k`` samples before the departure with the
first ``k`` of the arrival, which is ``from = d - (k - k // 2)``, ``to = v + k // 2`` in the
geometry (skills/reference/music.md, "Fade shapes of a change"); its "power" curve is ``sqrt`` and
its linear one ``ramp``. ``to`` is taken up ``PRE_ROLL`` before the real attack (``v`` is moved with
its departure ``d``, so the length played is kept).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.music.analysis import TRANSITION_KINDS, TRANSITION_NOVELTY
from fullcast.worker import music_form, music_io
from fullcast.worker.music_files import RATE, OutsideRoot, confined, pcm_sha256
from fullcast.worker.protocol import MusicCandidate, MusicCandidates

CUT = 240  # 5 ms: a clean cut on the beat
PRE_ROLL = 576  # 12 ms: taken up before the real attack
NEAR = 960  # 20 ms: two points closer are the same point (the register's rule)
AMBIENT_FADE = 36000  # 0.75 s: an ambient intro, a track without bars
ENTRY_FADE = 1440  # 30 ms fade-in of an entry
REPEAT_FADE = 480  # 10 ms: a repeat, a silence
SPLICE_SHAPE = "sqrt"  # the old chain's "power" curve
LINEAR_SHAPE = "ramp"  # the old chain's linear curve
INTRO_KIND = "settle"
NOT_LOOPED = ("end", "silence", "stop", "rise")  # sections never looped on themselves
SEGMENT_LEFT = ("start",)  # the silence before the music: not a segment of it
SEGMENT_NOT_LOOPED = ("end", "break")
SEGMENT_FINAL = ("end", "outro")

# -- sections
SECTION_MIN_S, SECTION_MAX_S = 8.0, 60.0
RETURN_MIN_S = 20.0  # a return to the start only over more than this
JUMP_FROM_MIN_S, JUMP_BEFORE_END_S, JUMPS_MAX = 20.0, 15.0, 2
ENTRY_FROM_S, ENTRY_BEFORE_END_S, ENTRIES_MAX = 15.0, 5.0, 3
ATTACK_WINDOW_S = 0.15  # the real attack is looked for this far around an arrival
ATTACK_FRAME = 64  # samples per frame of the attack envelope

# -- repeats
REPEATS_MAX = 8
CHAIN_BARS = 0.3  # (p, q) then (q, q2) of the same length, to 0.3 bar
SAME_LENGTH_BARS, SAME_PLACE_BARS = 0.5, 4.0  # one pair per repeat

# -- silences
MIN_BEATS = 8
DELTA_S = 0.04  # left and taken up this long before the attacks
ATTACK_STEP_S = 0.005
ATTACK_BELOW_DB = 30.0  # an attack: a frame over the loud level minus this
ATTACK_AFTER_S = 0.3
ON_BEAT_S = 0.08
TEMPO_TOLERANCE = 0.03
APART_MIN_S = 4.0
END_WITHIN_S = 30.0  # the last silence this close to the end leads to the end
OPENING_S = 0.5  # a silence starting this early is the opening one
LAST_MARGIN_S = 0.5
LOOK_BEFORE_S, LOOK_AFTER_S, LOOK_S = 3.2, 0.1, 3.0
AFTER_SILENCE_START_S = 0.01  # the point left stays inside the silence
BAR_SLACK_S = 0.05  # a beat this close after a downbeat counts in its bar
SILENCE_PAIRS_MAX = 8
LEVEL_FRAME_S = 0.02
LEVEL_PERCENTILE = 95.0
STOP_AFTER_S, STOP_BEFORE_END_S, STOPS_MAX = 15.0, 1.0, 8

BEAT_FALLBACK_S = 0.5  # "a beat" when the track has no beats


# -- shared ------------------------------------------------------------------------------------


def _nearest(at: int, points: list[int]) -> int:
    if not points:
        return int(at)
    return int(min(points, key=lambda p: abs(p - at)))


def _attack(mono: np.ndarray, at: int) -> int:
    """The real attack near ``at``: the strongest rise of the energy envelope within
    ``ATTACK_WINDOW_S``."""
    reach = int(ATTACK_WINDOW_S * RATE)
    low, high = max(0, at - reach), min(len(mono), at + reach)
    count = (high - low) // ATTACK_FRAME
    if count < 2:
        return at
    frames = mono[low : low + count * ATTACK_FRAME].reshape(count, ATTACK_FRAME)
    energy = np.log10(np.mean(frames**2, axis=1) + 1e-12)
    rise = np.diff(energy)
    return low + (int(np.argmax(rise)) + 1) * ATTACK_FRAME


def _splice(kind: str, mono: np.ndarray, depart: int, arrive: int, fade: int, shape: str,
            origin: str, **facts: Any) -> MusicCandidate:  # fmt: skip
    """A loop or a jump from ``depart`` to ``arrive``, both moved so that ``arrive`` falls
    ``PRE_ROLL`` before its real attack, then written as the old chain made it heard."""
    shift = max(_attack(mono, arrive) - PRE_ROLL, 0) - arrive  # never before the track
    depart, arrive = depart + shift, arrive + shift
    from_, to = depart - (fade - fade // 2), arrive + fade // 2
    return MusicCandidate(kind, from_, to, fade, shape, origin, pre_roll=PRE_ROLL, **facts)


def _bars(analysis: dict, one: int, other: int) -> int | None:
    downbeats = analysis["downbeats"]
    if analysis["analyzer"]["mode"] == "degraded" or not downbeats:
        return None
    low, high = sorted((one, other))
    return sum(low <= d < high for d in downbeats)


def _musical(candidate: MusicCandidate) -> tuple[int | None, int | None]:
    """The departure and the arrival in the music: the points as heard moved together onto
    the real attack (the arrival heard plus ``pre_roll``), where sections and articulations
    are measured."""
    depart, arrive = _points(candidate)
    if arrive is None:
        return depart, None
    lead = candidate.pre_roll
    return (None if depart is None else depart + lead), arrive + lead


def _points(candidate: MusicCandidate) -> tuple[int | None, int | None]:
    """The departure and the arrival as heard: where the fade of a splice starts and ends."""
    fade = candidate.fade_samples
    if candidate.kind == "entry":
        return None, candidate.to_sample
    if candidate.kind == "stop":
        return candidate.from_sample, None
    return candidate.from_sample + (fade - fade // 2), candidate.to_sample - fade // 2


# -- the generators ----------------------------------------------------------------------------


def _from_parts(samples: np.ndarray, analysis: dict, parts: list[tuple[int, int, str]], *,
                origin: str, intro: str, skipped: tuple[str, ...], final: tuple[str, ...],
                on_attack: bool) -> list[MusicCandidate]:  # fmt: skip
    """The old chain's folder of a track, from its parts ``(start, end, label)``: a loop over
    each part of 8 to 60 s (on downbeats; an intro with a 0.75 s fade), the return from the
    start of the final part to the first part, two jumps from part ends of the middle to the
    final part, three entries at part bounds. ``on_attack``: arrivals moved to 12 ms before
    their real attack (the later rule); else on the downbeats, as those loops were heard."""
    mono = music_form._mono(samples)
    downbeats = list(analysis["downbeats"])
    near = lambda t: _nearest(t, downbeats)  # noqa: E731
    cut = CUT if downbeats else AMBIENT_FADE  # a track without bars: 0.75 s

    def splice(kind: str, depart: int, arrive: int, fade: int, **facts: Any) -> MusicCandidate:
        bars = _bars(analysis, depart, arrive)
        if on_attack:
            return _splice(kind, mono, depart, arrive, fade, SPLICE_SHAPE, origin, bars=bars,
                           **facts)  # fmt: skip
        return MusicCandidate(kind, depart - (fade - fade // 2), arrive + fade // 2, fade,
                              SPLICE_SHAPE, origin, pre_roll=0, bars=bars, **facts)  # fmt: skip

    bounds = sorted({near(a) for a, _, _ in parts} | {near(b) for _, b, _ in parts})
    last_part = next((a for a, _, label in parts if label in final), None)
    final_start = near(last_part) if last_part is not None else None
    found: list[MusicCandidate] = []
    for a, b, label in parts:
        if label in skipped or not SECTION_MIN_S <= (b - a) / RATE <= SECTION_MAX_S:
            continue
        start, end = near(a), near(b)
        if end - start < SECTION_MIN_S * RATE:
            continue
        found.append(splice("loop", end, start, AMBIENT_FADE if label == intro else cut))
    if parts and final_start is not None:
        first = near(parts[0][0])
        if final_start - first > RETURN_MIN_S * RATE:
            fade = AMBIENT_FADE if parts[0][2] == intro else cut
            found.append(splice("loop", final_start, first, fade))
        latest = final_start - JUMP_BEFORE_END_S * RATE
        middle = [b for b in bounds if JUMP_FROM_MIN_S * RATE < b < latest]
        third = len(middle) // 3
        for b in middle[third :: max(1, third)][:JUMPS_MAX]:
            found.append(splice("jump", b, final_start, cut, to_ending=True))
    last = final_start if final_start is not None else len(mono)
    inner = [b for b in bounds if ENTRY_FROM_S * RATE < b < last - ENTRY_BEFORE_END_S * RATE]
    for b in inner[:: max(1, len(inner) // 3)][:ENTRIES_MAX]:
        to = max(_attack(mono, b) - PRE_ROLL, 0) if on_attack else b
        found.append(MusicCandidate("entry", None, to, ENTRY_FADE, LINEAR_SHAPE, origin,
                                    pre_roll=PRE_ROLL if on_attack else 0))  # fmt: skip
    return found


def from_sections(samples: np.ndarray, analysis: dict) -> list[MusicCandidate]:
    """The old chain's folder on the sections of the form (level and brightness parts): stable
    sections only, the settling part as the intro, arrivals on their real attack."""
    parts = [(s["start"], s["end"], s["kind"]) for s in analysis["sections"]
             if s["kind"] != "silence"]  # fmt: skip
    return _from_parts(samples, analysis, parts, origin="sections", intro=INTRO_KIND,
                       skipped=NOT_LOOPED, final=("end",), on_attack=True)  # fmt: skip


def from_segments(samples: np.ndarray, analysis: dict) -> list[MusicCandidate]:
    """The old chain's folder on the segments of the structure model (``segments`` of the
    analysis), as the owner heard and kept them: every segment but ``start``, loops of 8 to
    60 s except ``end`` and ``break``, the ``intro`` with a 0.75 s fade, the final part from
    ``end`` or ``outro``, points on the downbeats. Origin ``structure``."""
    parts = [(s["start"], s["end"], s["label"]) for s in analysis.get("segments", [])
             if s["label"] not in SEGMENT_LEFT]  # fmt: skip
    return _from_parts(samples, analysis, parts, origin="structure", intro="intro",
                       skipped=SEGMENT_NOT_LOOPED, final=SEGMENT_FINAL,
                       on_attack=False)  # fmt: skip


def _chained(repeats: list[tuple], bar: float) -> list[tuple]:
    """``(p, q)`` then ``(q, q2)`` of the same length: the whole loop ``(p, q2)``."""
    chains = []
    for gap, p, q, score in repeats:
        for gap2, p2, q2, score2 in repeats:
            if abs(p2 - q) < CHAIN_BARS * bar and abs((q2 - p2) - (q - p)) < CHAIN_BARS * bar:
                chains.append((max(gap, gap2), p, q2, min(score, score2)))
    return chains


def from_repeats(samples: np.ndarray, analysis: dict) -> list[MusicCandidate]:
    """Loops over the real repeats of the analysis: chained repeats first, then single ones,
    best first, one pair per repeat, the eight best; a 10 ms linear fade."""
    downbeats = analysis["downbeats"]
    if len(downbeats) < 2 or not analysis["repeats"]:
        return []
    mono = music_form._mono(samples)
    bar = float(np.median(np.diff(sorted(downbeats))))
    pairs = [(r["gap_db"], r["a"], r["b"], r["score"]) for r in analysis["repeats"]]
    rank = lambda r: r[0] - 2 * r[3]  # noqa: E731
    kept: list[tuple] = []
    for gap, p, q, score in sorted(_chained(pairs, bar), key=rank) + sorted(pairs, key=rank):
        if all(abs((q - p) - (q2 - p2)) > SAME_LENGTH_BARS * bar
               or abs(p - p2) > SAME_PLACE_BARS * bar for _, p2, q2, _ in kept):  # fmt: skip
            kept.append((gap, p, q, score))
    return [_splice("loop", mono, q, p, REPEAT_FADE, LINEAR_SHAPE, "repeats",
                    bars=_bars(analysis, p, q))
            for _, p, q, _ in kept[:REPEATS_MAX]]  # fmt: skip


def _loud_db(mono: np.ndarray) -> float:
    size = int(LEVEL_FRAME_S * RATE)
    count = len(mono) // size
    if count == 0:
        return -120.0
    rms = np.sqrt(np.mean(mono[: count * size].reshape(count, size) ** 2, axis=1) + 1e-12)
    return float(np.percentile(20 * np.log10(rms), LEVEL_PERCENTILE))


def _first_attack(mono: np.ndarray, start: int, end: int, loud: float) -> int | None:
    step = int(ATTACK_STEP_S * RATE)
    part = mono[start : end + int(ATTACK_AFTER_S * RATE)]
    count = len(part) // step
    if count == 0:
        return None
    rms = np.sqrt(np.mean(part[: count * step].reshape(count, step) ** 2, axis=1) + 1e-12)
    over = np.flatnonzero(20 * np.log10(rms) > loud - ATTACK_BELOW_DB)
    return start + int(over[0]) * step if len(over) else None


def _likeness(chroma: np.ndarray, hop: int, one: float, other: float) -> float:
    a, b, n = int(one * RATE / hop), int(other * RATE / hop), int(LOOK_S * RATE / hop)
    if min(a, b) < 0 or max(a, b) + n > chroma.shape[1]:
        return 0.0
    return float(np.mean(np.sum(chroma[:, a : a + n] * chroma[:, b : b + n], axis=0)))


def from_silences(samples: np.ndarray, analysis: dict) -> list[MusicCandidate]:
    """Stops where a real silence starts, and splices from a silence to an attack at the same
    place in the bar under the same tempo."""
    mono = music_form._mono(samples)
    length = len(mono)
    silences = [tuple(s) for s in analysis["silences"]]
    found: list[MusicCandidate] = []
    inside = [(a, b) for a, b in silences
              if a >= STOP_AFTER_S * RATE and b < length - STOP_BEFORE_END_S * RATE]  # fmt: skip
    if len(inside) > STOPS_MAX:
        picks = np.linspace(0, len(inside) - 1, STOPS_MAX).round().astype(int)
        inside = [inside[k] for k in picks]
    for a, b in inside:
        found.append(MusicCandidate("stop", a, None, 0, LINEAR_SHAPE, "silence",
                                    silence_after_s=round((b - a) / RATE, 3)))  # fmt: skip
    beats = np.asarray(analysis["beats"], dtype=np.int64)
    downbeats = np.asarray(analysis["downbeats"], dtype=np.int64)
    if len(beats) < MIN_BEATS:
        return found
    loud, delta = _loud_db(mono), int(DELTA_S * RATE)
    points = []  # (attack, place in the bar, beat period, opening)
    for a, b in silences:
        if b > length - LAST_MARGIN_S * RATE:
            continue
        t = _first_attack(mono, a, b, loud)
        if t is None:
            continue
        k = int(np.argmin(np.abs(beats - t)))
        if abs(beats[k] - t) > ON_BEAT_S * RATE or t - delta < a + AFTER_SILENCE_START_S * RATE:
            continue
        slack = int(BAR_SLACK_S * RATE)
        before = downbeats[downbeats <= beats[k] + slack]
        place = (int(np.sum((beats > before[-1] + slack) & (beats <= beats[k] + slack)))
                 if len(before) else -1)  # fmt: skip
        period = float(np.median(np.diff(beats[max(0, k - 4) : k + 5])))
        points.append((t, place, period, a < OPENING_S * RATE))
    inner = [p for p in points if not p[3]]
    if not inner:
        return found
    ending = max((p for p in inner if length - p[0] <= END_WITHIN_S * RATE), key=lambda p: p[0],
                 default=None)  # fmt: skip
    pairs = [(p, q) for p in inner for q in points
             if q is not p and q[1] == p[1] and p[1] >= 0
             and abs(q[2] - p[2]) <= TEMPO_TOLERANCE * p[2]
             and abs(q[0] - p[0]) >= APART_MIN_S * RATE]  # fmt: skip
    if not pairs:
        return found
    spectrum = music_form._spectrum(mono, RATE)
    chroma = spectrum.chroma / (np.linalg.norm(spectrum.chroma, axis=0, keepdims=True) + 1e-9)
    hop = spectrum.hop

    def score(pair: tuple) -> float:
        p, q = pair[0][0] / RATE, pair[1][0] / RATE
        return (_likeness(chroma, hop, p - LOOK_BEFORE_S, q - LOOK_BEFORE_S)
                + _likeness(chroma, hop, p + LOOK_AFTER_S, q + LOOK_AFTER_S))  # fmt: skip

    for p, q in sorted(pairs, key=lambda pair: -score(pair))[:SILENCE_PAIRS_MAX]:
        depart, arrive = p[0] - delta, q[0] - delta
        kind = "loop" if arrive < depart else "jump"
        from_, to = depart - (REPEAT_FADE - REPEAT_FADE // 2), arrive + REPEAT_FADE // 2
        found.append(MusicCandidate(kind, from_, to, REPEAT_FADE, LINEAR_SHAPE, "silence",
                                    to_ending=q is ending and kind == "jump",
                                    pre_roll=delta,
                                    bars=_bars(analysis, depart, arrive)))  # fmt: skip
    return found


def from_source(kind: str, from_sample: int | None, to_sample: int, analysis: dict,
                samples: np.ndarray) -> MusicCandidate | None:  # fmt: skip
    """An edit a source makes with the track (``music_align``, its points already on the
    beats), written as the other generators write theirs: a loop or a jump spliced with the
    5 ms cut (0.75 s on a track without bars) and taken up 12 ms before the real attack, the
    length played kept; an entry with its 30 ms fade-in, 12 ms before its attack. None when a
    point is outside the track."""
    mono = music_form._mono(samples)
    length = len(mono)
    if not 0 <= to_sample < length:
        return None
    if kind == "entry":
        to = max(_attack(mono, to_sample) - PRE_ROLL, 0)
        return MusicCandidate("entry", None, to, ENTRY_FADE, LINEAR_SHAPE, "source",
                              pre_roll=PRE_ROLL)  # fmt: skip
    if from_sample is None or not 0 < from_sample < length:
        return None
    cut = CUT if analysis["downbeats"] else AMBIENT_FADE
    return _splice(kind, mono, from_sample, to_sample, cut, SPLICE_SHAPE, "source",
                   bars=_bars(analysis, from_sample, to_sample))  # fmt: skip


# -- the common rules --------------------------------------------------------------------------


def _beat(analysis: dict) -> int:
    beats = analysis["beats"]
    if len(beats) >= 2:
        return int(np.median(np.diff(sorted(beats))))
    return int(BEAT_FALLBACK_S * RATE)


def _articulated(analysis: dict, point: int, origin: str) -> bool:
    """Within a beat of a section or phrase start or of a novelty of at least 0.3; a silence's
    edges are the articulations of what the silence generator proposes, a segment's of what
    the structure generator does."""
    reach = _beat(analysis)
    marks = [a["at"] for a in analysis["articulations"]
             if a["kind"] in TRANSITION_KINDS or a["novelty"] >= TRANSITION_NOVELTY]  # fmt: skip
    if origin == "silence":
        marks += [edge for s in analysis["silences"] for edge in s]
    if origin == "structure":
        marks += [edge for s in analysis.get("segments", []) for edge in (s["start"], s["end"])]
    return any(abs(point - m) <= reach for m in marks)


def _in_section(analysis: dict, point: int, kind: str, *, arriving: bool) -> bool:
    """Whether ``point`` falls in a section of ``kind``, its bounds to ``NEAR``: an arrival at
    the start of a rise is in it, a departure at its start is not (the rise is never played);
    only an arrival strictly inside the intro counts (its start is the track's start)."""
    for s in analysis["sections"]:
        if s["kind"] != kind:
            continue
        start, end = s["start"], s["end"]
        if kind == INTRO_KIND:
            inside = start + NEAR < point < end - NEAR
        elif arriving:
            inside = start - NEAR <= point < end - NEAR
        else:
            inside = start + NEAR < point <= end + NEAR
        if inside:
            return True
    return False


def _close(one: int | None, other: int | None) -> bool:
    if one is None or other is None:
        return one is None and other is None
    return abs(one - other) < NEAR


def _form_rules(candidate: MusicCandidate, analysis: dict, depart: int | None,
                arrive: int | None) -> bool:  # fmt: skip
    """The rules of the form: departure and arrival on an articulation (a stop excepted),
    nothing in a rising section, no arrival inside the intro."""
    if candidate.kind != "stop":
        for point in (depart, arrive):
            if point is not None and not _articulated(analysis, point, candidate.origin):
                return False
    if depart is not None and _in_section(analysis, depart, "rise", arriving=False):
        return False
    return arrive is None or not any(_in_section(analysis, arrive, kind, arriving=True)
                                     for kind in ("rise", INTRO_KIND))  # fmt: skip


def admissible(candidate: MusicCandidate, analysis: dict, spec: dict) -> bool:
    """The rules every generator keeps: no crossing; the rules of the form (``_form_rules``),
    except for a segment of the structure model and an edit of a source, proposed as they are:
    the owner's ear decides; no arrival in a forbidden range; no going back on a track that only
    goes forward; no part of a kept loop; nothing within 20 ms of an entry of the register,
    whatever its state and fade."""
    if candidate.kind == "cross":
        return False
    depart, arrive = _musical(candidate)
    as_it_is = candidate.origin in ("structure", "source")
    if not as_it_is and not _form_rules(candidate, analysis, depart, arrive):
        return False
    if arrive is not None and any(low * RATE <= arrive <= high * RATE
                                  for low, high in spec.get("forbidden_arrivals", [])):  # fmt: skip
        return False
    backward = depart is not None and arrive is not None and arrive < depart
    if spec.get("forward_only") and backward:
        return False
    if candidate.kind == "loop":
        for to, from_ in spec.get("kept_loops", []):
            within = to - NEAR < candidate.to_sample and candidate.from_sample < from_ + NEAR
            if within and not (_close(to, candidate.to_sample)
                               and _close(from_, candidate.from_sample)):  # fmt: skip
                return False
    return not any(
        t["kind"] == candidate.kind and t.get("to_track") is None
        and _close(t["from"], candidate.from_sample) and _close(t["to"], candidate.to_sample)
        for t in spec.get("taken", [])
    )  # fmt: skip


def _fits(candidate: MusicCandidate, length: int) -> bool:
    """Whether its points and its fade stay in the decoding (the register refuses otherwise)."""
    fade, half = candidate.fade_samples, candidate.fade_samples // 2
    f, t = candidate.from_sample, candidate.to_sample
    if candidate.kind == "entry":
        return 0 <= t and t + fade <= length
    if candidate.kind == "stop":
        return 0 < f <= length and f - fade >= 0
    return (f - half >= 0 and f + fade - half <= length and t - half >= 0
            and t + fade - half <= length)  # fmt: skip


def generate(samples: np.ndarray, spec: dict) -> list[MusicCandidate]:
    """Every admissible candidate of a track, once, with its facts (``grid`` the analysis's
    mode; ``on_articulation``)."""
    analysis = spec["analysis"]
    grid = analysis["analyzer"]["mode"]
    length = len(samples)
    found: list[MusicCandidate] = []
    # with the structure model's segments, they replace the form's sections as the parts
    first = from_segments if analysis.get("segments") else from_sections
    for make in (first, from_repeats, from_silences):
        for candidate in make(samples, analysis):
            if not _fits(candidate, length) or not admissible(candidate, analysis, spec):
                continue
            if any(c.kind == candidate.kind and _close(c.from_sample, candidate.from_sample)
                   and _close(c.to_sample, candidate.to_sample) for c in found):  # fmt: skip
                continue
            depart, arrive = _musical(candidate)
            on = all(_articulated(analysis, p, candidate.origin)
                     for p in (depart, arrive) if p is not None)  # fmt: skip
            found.append(replace(candidate, grid=grid, on_articulation=on))
    return found


def music_candidates(
    ctx: Any, params: Any, *, read: Callable[[Path], np.ndarray] = music_io.read_pcm16
) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            spec = json.loads(item.spec)
            source = confined(ctx, spec["decoded"])
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        except (ValueError, KeyError, TypeError):
            ctx.item_error(item.id, "bad_request", f"{item.id}: the spec cannot be read")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{spec['decoded']} does not exist")
            continue
        try:
            samples = read(source)
            if pcm_sha256(samples) != spec["pcm_sha256"]:
                ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                continue
            found = generate(samples, spec)
        except Exception as exc:  # noqa: BLE001 - one track that cannot be read
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}: {exc}")
            continue
        ctx.result(item.id, MusicCandidates(tuple(found)))
    ctx.progress(total, total)
