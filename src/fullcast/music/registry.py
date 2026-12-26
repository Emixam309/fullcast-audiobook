"""``music/transitions.json``: every transition proposed, kept or refused, for the whole work.

One entry per transition (skills/reference/music.md, "The transitions register"): its kind, its
tracks, its points in samples of the canonical decoding, its fade, the facts shown at listening,
where it came from, its state, the sound heard and the proof that it still sounds as heard. Ids
(``x00041``) are given in order under the lock, never reused; no entry is ever removed.

Rules every write keeps (``update_registry`` refuses a change that breaks one):

- the points and the fade of an entry never change once it exists; the sound heard is written
  once, the state once decided; after that only ``verified`` and ``failed`` move;
- a refusal is never proposed again: a candidate whose points fall within ``NEAR`` of an entry
  of the same kind and tracks is left out, whatever its fade, whatever that entry's state; only
  a ``manual`` proposal may bring the same points back in another class of fade;
- hearing again (``reopen``) makes a new ``proposed`` entry that cites the old one, which
  stays as it is;
- nothing here makes a kept entry: only the owner's answer does.

The facts ``bars``, ``on_articulation`` and ``grid`` are information shown at listening, never
a reason to refuse an entry.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.music import paths, placing
from fullcast.music.library import Library, load_library
from fullcast.music.lock import music_lock
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
KINDS = ("loop", "jump", "entry", "stop", "cross")
STATES = ("proposed", "kept", "refused")
# ``imported``: decided elsewhere and taken in from a table (fullcast.music.importing)
ORIGINS = ("sections", "repeats", "silence", "source", "manual", "structure", "imported")
# The fade shapes of the geometry (fullcast.worker.music_geometry: the host may not import it;
# a test keeps the two copies equal). ``ramp`` and ``sqrt`` take an odd number of samples.
SHAPES = ("linear", "power", "ramp", "sqrt")
ODD_SHAPES = ("ramp", "sqrt")
GRIDS = ("full", "degraded", "manual", "none")
NEAR = 960  # 20 ms: two points closer than this are the same point
PRE_ROLL = 576  # 12 ms: taken up before the attack, already counted in ``to`` (information)
CUT_MAX = 480  # a fade up to 10 ms is a cut
SHORT_MAX = 4800  # up to 100 ms a short fade; beyond, a long one
LISTEN_FORMS = ("splice", "entry", "stop", "loop3")
HOWS = ("same", "rounding", "tolerance")

_ID_RE = re.compile(r"x\d{5}")
_TRACK_RE = re.compile(r"t\d+")
_SHA_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Fade:
    samples: int
    shape: str


@dataclass(frozen=True)
class Transition:
    """One entry of the register; ``from_`` and ``to`` in samples (``from`` is played up to,
    excluded; ``to`` is taken up, included, the pre-roll already counted)."""

    id: str
    kind: str
    track: str
    to_track: str | None
    from_: int | None
    to: int | None
    fade: Fade
    to_ending: bool = False
    pre_roll: int = PRE_ROLL
    silence_after_s: float | None = None
    bars: int | None = None
    on_articulation: bool = False
    grid: str = "none"
    origin: str = "manual"
    state: str = "proposed"
    proposed_at: str = ""
    decided_at: str | None = None
    request: str | None = None
    item: str | None = None
    remark: str | None = None
    defects: tuple[str, ...] = ()
    listen: dict[str, Any] | None = None
    verified: dict[str, Any] | None = None
    failed: dict[str, Any] | None = None
    supersedes: str | None = None


@dataclass(frozen=True)
class Registry:
    entries: tuple[Transition, ...] = ()
    next: int = 1

    def get(self, transition_id: str) -> Transition:
        for entry in self.entries:
            if entry.id == transition_id:
                return entry
        shown = transition_id if _ID_RE.fullmatch(transition_id) else "of that id"
        raise MusicError(f"no transition {shown} in the register (music/transitions.json)")


@dataclass(frozen=True)
class Candidate:
    kind: str
    track: str
    to_track: str | None
    from_: int | None
    to: int | None
    fade: Fade
    to_ending: bool = False
    pre_roll: int = PRE_ROLL
    silence_after_s: float | None = None
    bars: int | None = None
    on_articulation: bool = False
    grid: str = "none"


def _transition_id(number: int) -> str:
    return f"x{number:05d}"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# -- the rules of the register -----------------------------------------------------------------


def fade_class(samples: int) -> str:
    """``cut`` up to 10 ms, ``short`` up to 100 ms, ``long`` beyond."""
    if samples <= CUT_MAX:
        return "cut"
    return "short" if samples <= SHORT_MAX else "long"


def _close(one: int | None, other: int | None) -> bool:
    if one is None or other is None:
        return one is None and other is None
    return abs(one - other) < NEAR


def _all_near(registry: Registry, kind: str, track: str, to_track: str | None,
              from_: int | None, to: int | None) -> list[Transition]:  # fmt: skip
    return [e for e in registry.entries
            if e.kind == kind and e.track == track and e.to_track == to_track
            and _close(e.from_, from_) and _close(e.to, to)]  # fmt: skip


def near(registry: Registry, kind: str, track: str, to_track: str | None,
         from_: int | None, to: int | None) -> Transition | None:  # fmt: skip
    """An entry of the same kind and tracks whose every point is within ``NEAR``, whatever its
    state and its fade; None when there is none."""
    found = _all_near(registry, kind, track, to_track, from_, to)
    return found[0] if found else None


def _fade_span(entry: Transition | Candidate) -> list[str]:
    """What is wrong with the points and the fade of a new entry, against nothing but itself."""
    wrong = []
    kind, fade = entry.kind, entry.fade
    if kind not in KINDS:
        return [f"kind {kind!r}: expected one of {', '.join(KINDS)}"]
    if fade.shape not in SHAPES:
        wrong.append(f"fade shape {fade.shape!r}: expected one of {', '.join(SHAPES)}")
    if fade.samples < 0:
        wrong.append("fade samples: expected an integer >= 0")
    elif fade.samples % 2 and fade.shape not in ODD_SHAPES:
        wrong.append(f"fade of {fade.samples} samples: a {fade.shape} fade is an even number "
                     "of samples")  # fmt: skip
    if kind == "entry" and entry.from_ is not None:
        wrong.append("an entry has no from: it starts at to")
    if kind == "stop" and entry.to is not None:
        wrong.append("a stop has no to: it ends at from")
    if kind != "entry" and entry.from_ is None:
        wrong.append(f"a {kind} needs from")
    if kind != "stop" and entry.to is None:
        wrong.append(f"a {kind} needs to")
    if kind == "cross" and entry.to_track is None:
        wrong.append("a cross needs to_track")
    if kind != "cross" and entry.to_track is not None:
        wrong.append(f"a {kind} stays in its track: no to_track")
    if entry.to_ending and kind != "jump":
        wrong.append("to_ending is for a jump only")
    if kind == "loop" and None not in (entry.from_, entry.to) and entry.to >= entry.from_:
        wrong.append("a loop goes back: to before from")
    return wrong


def _inside(entry: Transition | Candidate, library: Library) -> list[str]:
    """The points and the fade of a new entry against the decodings of its tracks."""
    lengths: dict[str, int] = {}
    for track_id in (entry.track, entry.to_track):
        if track_id is None:
            continue
        track = next((t for t in library.tracks if t.id == track_id), None)
        if track is None:
            return [f"track {track_id} is not in the catalogue"]
        if track.decoded is None:
            return [f"track {track_id} is not decoded; run fullcast music analyze {track_id}"]
        lengths[track_id] = track.decoded.samples
    a = lengths[entry.track]
    b = lengths[entry.to_track or entry.track]
    count = entry.fade.samples
    half, rest = count // 2, count - count // 2
    wrong = []
    if entry.from_ is not None and not 0 < entry.from_ <= a:
        wrong.append(f"from {entry.from_} is outside the decoding of {entry.track} ({a} samples)")
    if entry.to is not None and not 0 <= entry.to < b:
        target = entry.to_track or entry.track
        wrong.append(f"to {entry.to} is outside the decoding of {target} ({b} samples)")
    if wrong:
        return wrong
    if entry.kind == "entry":
        leaves = entry.to + count > b
    elif entry.kind == "stop":
        leaves = entry.from_ - count < 0
    else:
        leaves = (entry.from_ - half < 0 or entry.from_ + rest > a
                  or entry.to - half < 0 or entry.to + rest > b)  # fmt: skip
    if leaves:
        wrong.append(f"its fade of {count} samples leaves a track")
    return wrong


_FIXED = ("kind", "track", "to_track", "from_", "to", "fade", "to_ending", "pre_roll",
          "silence_after_s", "origin", "proposed_at", "supersedes")  # fmt: skip
_ONCE_DECIDED = ("state", "decided_at", "request", "item", "remark", "defects", "listen")


def _kept_rules(before: Registry, after: Registry, library: Library) -> list[str]:
    """What a change breaks: an entry removed or changed where it may not change, an id
    reused, ``next`` gone back, a new entry refused at writing."""
    wrong = []
    if after.next < before.next:
        wrong.append(f"next went back from {before.next} to {after.next}")
    now = {e.id: e for e in after.entries}
    if len(now) != len(after.entries):
        wrong.append("an id is given twice")
    for old in before.entries:
        new = now.get(old.id)
        if new is None:
            wrong.append(f"{old.id}: an entry is never removed")
            continue
        for name in _FIXED:
            if getattr(new, name) != getattr(old, name):
                wrong.append(f"{old.id}: {name.rstrip('_')} never changes")
        if old.listen is not None and new.listen != old.listen:
            wrong.append(f"{old.id}: the sound heard is written once")
        if old.state != "proposed":
            for name in _ONCE_DECIDED:
                if getattr(new, name) != getattr(old, name):
                    wrong.append(f"{old.id}: {name} never changes once decided")
    known = {e.id for e in before.entries}
    for entry in after.entries:
        if entry.id in known:
            continue
        if not _ID_RE.fullmatch(entry.id) or int(entry.id[1:]) < before.next:
            wrong.append(f"{entry.id}: a new entry takes an id from next ({before.next})")
        problems = _fade_span(entry) or _inside(entry, library)
        wrong += [f"{entry.id}: {p}" for p in problems]
    return wrong


# -- reading and writing -----------------------------------------------------------------------

_TOP_KEYS = ("format", "next", "entries")
_ENTRY_KEYS = ("id", "kind", "to_ending", "track", "to_track", "from", "to", "fade", "pre_roll",
               "silence_after_s", "bars", "on_articulation", "grid", "origin", "state",
               "proposed_at", "decided_at", "request", "item", "remark", "defects", "listen",
               "verified", "failed", "supersedes")  # fmt: skip
_REQUIRED = ("id", "kind", "track", "fade", "origin", "state", "proposed_at")
_FADE_KEYS = ("samples", "shape")
_LISTEN_KEYS = ("media", "pcm_sha256", "form", "splices", "before_s", "after_s", "geometry", "pcm")
_VERIFIED_KEYS = ("pcm", "geometry", "at", "how", "max_diff", "residual_db")
_FAILED_KEYS = (*_VERIFIED_KEYS, "reason")


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value: object) -> bool:
    return (isinstance(value, int | float) and not isinstance(value, bool)
            and math.isfinite(value))  # fmt: skip


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _unknown(table: dict, allowed: tuple[str, ...], where: str) -> list[str]:
    return [f"{where} {key}: unknown key; allowed: {', '.join(allowed)}"
            for key in table if key not in allowed]  # fmt: skip


def _pcm(value: object, where: str, problems: list[str]) -> None:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and _TRACK_RE.fullmatch(k)
        and isinstance(v, str) and _SHA_RE.fullmatch(v)
        for k, v in value.items()
    ):  # fmt: skip
        problems.append(f"{where} pcm: expected {{track: pcm_sha256}}")


def _listen(value: object, where: str, problems: list[str]) -> None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table")
        return
    problems.extend(_unknown(value, _LISTEN_KEYS, where))
    if not _text(value.get("media")):
        problems.append(f"{where} media: expected a path")
    if not (isinstance(value.get("pcm_sha256"), str) and _SHA_RE.fullmatch(value["pcm_sha256"])):
        problems.append(f"{where} pcm_sha256: expected 64 lowercase hexadecimal digits")
    if value.get("form") not in LISTEN_FORMS:
        problems.append(f"{where} form: expected one of {', '.join(LISTEN_FORMS)}")
    splices = value.get("splices")
    if not (isinstance(splices, list) and all(_count(s) for s in splices)):
        problems.append(f"{where} splices: expected a list of samples")
    for key in ("before_s", "after_s"):
        if value.get(key) is not None and not _number(value[key]):
            problems.append(f"{where} {key}: expected a number or null")
    if not _count(value.get("geometry")):
        problems.append(f"{where} geometry: expected an integer")
    _pcm(value.get("pcm"), where, problems)


def _check(value: object, where: str, keys: tuple[str, ...], problems: list[str]) -> None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table")
        return
    problems.extend(_unknown(value, keys, where))
    _pcm(value.get("pcm"), where, problems)
    if not _count(value.get("geometry")):
        problems.append(f"{where} geometry: expected an integer")
    if not _text(value.get("at")):
        problems.append(f"{where} at: expected a date")
    failed = "reason" in keys
    if value.get("how") not in HOWS and not (failed and value.get("how") is None):
        problems.append(f"{where} how: expected one of {', '.join(HOWS)}")
    for key in ("max_diff", "residual_db"):
        if value.get(key) is not None and not _number(value[key]):
            problems.append(f"{where} {key}: expected a number or null")
    if failed and not _text(value.get("reason")):
        problems.append(f"{where} reason: expected a text")


def _optional(table: dict, key: str, ok: Callable[[object], bool], what: str, where: str,
              problems: list[str]) -> None:  # fmt: skip
    if table.get(key) is not None and not ok(table[key]):
        problems.append(f"{where} {key}: expected {what} or null")


def _entry(table: dict, number: int, problems: list[str]) -> Transition | None:
    where = f"entries[{number}]"
    problems.extend(_unknown(table, _ENTRY_KEYS, where))
    bad = len(problems)
    for key in _REQUIRED:
        if key not in table:
            problems.append(f"{where} {key}: required")
    if not (isinstance(table.get("id"), str) and _ID_RE.fullmatch(table["id"])):
        problems.append(f"{where} id: expected x and five digits, such as x00041")
    else:
        where = f"entries[{number}] ({table['id']})"
    if table.get("kind") not in KINDS:
        problems.append(f"{where} kind: expected one of {', '.join(KINDS)}")
    if not (isinstance(table.get("track"), str) and _TRACK_RE.fullmatch(table["track"])):
        problems.append(f"{where} track: expected a track id such as t0012")
    _optional(table, "to_track", lambda v: isinstance(v, str) and bool(_TRACK_RE.fullmatch(v)),
              "a track id", where, problems)  # fmt: skip
    for key in ("from", "to", "bars"):
        _optional(table, key, _count, "an integer >= 0", where, problems)
    _optional(table, "silence_after_s", _number, "a number", where, problems)
    for key in ("decided_at", "request", "item", "remark"):
        _optional(table, key, _text, "a text", where, problems)
    _optional(table, "supersedes", lambda v: isinstance(v, str) and bool(_ID_RE.fullmatch(v)),
              "a transition id", where, problems)  # fmt: skip
    if "pre_roll" in table and not _count(table["pre_roll"]):
        problems.append(f"{where} pre_roll: expected an integer >= 0")
    for key in ("to_ending", "on_articulation"):
        if key in table and not isinstance(table[key], bool):
            problems.append(f"{where} {key}: expected true or false")
    if table.get("grid", "none") not in GRIDS:
        problems.append(f"{where} grid: expected one of {', '.join(GRIDS)}")
    if table.get("origin") not in ORIGINS:
        problems.append(f"{where} origin: expected one of {', '.join(ORIGINS)}")
    if table.get("state") not in STATES:
        problems.append(f"{where} state: expected one of {', '.join(STATES)}")
    if not _text(table.get("proposed_at")):
        problems.append(f"{where} proposed_at: expected a date")
    defects = table.get("defects", [])
    if not (isinstance(defects, list) and all(_text(d) for d in defects)):
        problems.append(f"{where} defects: expected a list of texts")
    fade = table.get("fade")
    if not isinstance(fade, dict):
        problems.append(f"{where} fade: expected {{samples, shape}}")
    else:
        problems.extend(_unknown(fade, _FADE_KEYS, f"{where} fade"))
        if not _count(fade.get("samples")):
            problems.append(f"{where} fade samples: expected an integer >= 0")
        if fade.get("shape") not in SHAPES:
            problems.append(f"{where} fade shape: expected one of {', '.join(SHAPES)}")
    if table.get("listen") is not None:
        _listen(table["listen"], f"{where} listen", problems)
    if table.get("verified") is not None:
        _check(table["verified"], f"{where} verified", _VERIFIED_KEYS, problems)
    if table.get("failed") is not None:
        _check(table["failed"], f"{where} failed", _FAILED_KEYS, problems)
    if len(problems) > bad:
        return None
    return Transition(
        id=table["id"], kind=table["kind"], track=table["track"], to_track=table.get("to_track"),
        from_=table.get("from"), to=table.get("to"),
        fade=Fade(fade["samples"], fade["shape"]), to_ending=table.get("to_ending", False),
        pre_roll=table.get("pre_roll", PRE_ROLL), silence_after_s=table.get("silence_after_s"),
        bars=table.get("bars"), on_articulation=table.get("on_articulation", False),
        grid=table.get("grid", "none"), origin=table["origin"], state=table["state"],
        proposed_at=table["proposed_at"], decided_at=table.get("decided_at"),
        request=table.get("request"), item=table.get("item"), remark=table.get("remark"),
        defects=tuple(defects), listen=table.get("listen"), verified=table.get("verified"),
        failed=table.get("failed"), supersedes=table.get("supersedes"),
    )  # fmt: skip


def _parse(data: object, problems: list[str]) -> Registry:
    if not isinstance(data, dict):
        problems.append("expected a JSON object")
        return Registry()
    problems.extend(_unknown(data, _TOP_KEYS, "top level"))
    if type(data.get("format")) is not int or data["format"] != FORMAT:
        problems.append(f"format: expected {FORMAT}")
    next_number = data.get("next")
    if not _count(next_number) or next_number < 1:
        problems.append("next: expected an integer >= 1")
        next_number = 1
    tables = data.get("entries")
    if not isinstance(tables, list):
        problems.append("entries: expected a list")
        tables = []
    entries = []
    for number, table in enumerate(tables):
        if not isinstance(table, dict):
            problems.append(f"entries[{number}]: expected a table")
            continue
        entry = _entry(table, number, problems)
        if entry is not None:
            entries.append(entry)
    seen: set[str] = set()
    for entry in entries:
        if entry.id in seen:
            problems.append(f"{entry.id}: id given twice")
        seen.add(entry.id)
        if int(entry.id[1:]) >= next_number:
            problems.append(f"{entry.id}: id not below next ({next_number})")
    return Registry(tuple(entries), next_number)


def load_registry(project: Project) -> Registry:
    """``music/transitions.json`` read and checked (an empty register while there is none);
    ``MusicError`` names every fault of the file, which is left as it is."""
    path = paths.registry_path(project)
    return filememo.read("music registry", path, lambda: _registry_at(project, path))


def _registry_at(project: Project, path: Path) -> Registry:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        paths.require_music(project)
        return Registry()
    except UnicodeDecodeError:
        raise MusicError("{path}: not UTF-8 text", project=project, path=path) from None
    try:
        data = json.loads(text)
    except ValueError as error:
        raise MusicError(
            "{path}: not valid JSON; left as it is", [str(error)], project=project, path=path
        ) from None
    problems: list[str] = []
    registry = _parse(data, problems)
    if problems:
        raise MusicError(
            "{path}: {count} problem(s); left as it is", problems, project=project, path=path,
            count=len(problems),
        )  # fmt: skip
    return registry


def _entry_data(entry: Transition) -> dict[str, Any]:
    return {
        "id": entry.id, "kind": entry.kind, "to_ending": entry.to_ending, "track": entry.track,
        "to_track": entry.to_track, "from": entry.from_, "to": entry.to,
        "fade": {"samples": entry.fade.samples, "shape": entry.fade.shape},
        "pre_roll": entry.pre_roll, "silence_after_s": entry.silence_after_s,
        "bars": entry.bars, "on_articulation": entry.on_articulation, "grid": entry.grid,
        "origin": entry.origin, "state": entry.state, "proposed_at": entry.proposed_at,
        "decided_at": entry.decided_at, "request": entry.request, "item": entry.item,
        "remark": entry.remark, "defects": list(entry.defects), "listen": entry.listen,
        "verified": entry.verified, "failed": entry.failed, "supersedes": entry.supersedes,
    }  # fmt: skip


def _text_of(registry: Registry) -> str:
    data = {"format": FORMAT, "next": registry.next,
            "entries": [_entry_data(e) for e in registry.entries]}  # fmt: skip
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def update_registry(project: Project, change: Callable[[Registry], Registry]) -> Registry:
    """Take ``music/.lock`` (once), read the register again, apply ``change`` and write the
    result (only when it differs). Returns the register as written. ``change`` is pure: it
    takes no lock and starts no worker op. A change that breaks a rule of the register is
    refused and nothing is written; a register that cannot be read is never written over."""
    with music_lock(project):
        registry = load_registry(project)
        changed = change(registry)
        if changed != registry:
            problems = _kept_rules(registry, changed, load_library(project))
            text = _text_of(changed)
            _parse(json.loads(text), problems)
            if problems:
                raise MusicError(
                    "the change of the register is refused: {count} problem(s)", problems,
                    project=project, count=len(problems),
                )  # fmt: skip
            atomic_write_text(paths.registry_path(project), text)
        return changed


# -- what the commands and the generators call -------------------------------------------------


def add_proposed(project: Project, candidates: Sequence[Candidate], *, origin: str) -> list[str]:
    """Write ``candidates`` as ``proposed`` entries; the ids made, in order. A candidate near an
    entry already there (``near``, any state, any fade) is left out; with ``origin ==
    "manual"``, only when one of those entries has the same class of fade."""
    if origin not in ORIGINS:
        raise MusicError(f"origin {origin!r}: expected one of {', '.join(ORIGINS)}")
    made: list[str] = []

    def take_in(registry: Registry) -> Registry:
        made.clear()
        entries, number, at = list(registry.entries), registry.next, _now()
        for candidate in candidates:
            found = _all_near(Registry(tuple(entries), number), candidate.kind, candidate.track,
                              candidate.to_track, candidate.from_, candidate.to)  # fmt: skip
            wanted = fade_class(candidate.fade.samples)
            if found and (origin != "manual"
                          or any(fade_class(e.fade.samples) == wanted for e in found)):  # fmt: skip
                continue
            entry = Transition(
                id=_transition_id(number), kind=candidate.kind, track=candidate.track,
                to_track=candidate.to_track, from_=candidate.from_, to=candidate.to,
                fade=candidate.fade, to_ending=candidate.to_ending, pre_roll=candidate.pre_roll,
                silence_after_s=candidate.silence_after_s, bars=candidate.bars,
                on_articulation=candidate.on_articulation, grid=candidate.grid, origin=origin,
                proposed_at=at,
            )  # fmt: skip
            entries.append(entry)
            made.append(entry.id)
            number += 1
        return Registry(tuple(entries), number)

    update_registry(project, take_in)
    return list(made)


def reopen(project: Project, transition_id: str) -> str:
    """Hear a decided entry again: a new ``proposed`` entry with its points and fade, citing it
    (``supersedes``); the old one stays as it is. Its id."""
    made: list[str] = []

    def take_in(registry: Registry) -> Registry:
        old = registry.get(transition_id)
        if old.state == "proposed":
            raise MusicError(f"{old.id} is not decided yet: it is heard as it is")
        open_ = [e.id for e in registry.entries if e.supersedes == old.id and e.state == "proposed"]
        if open_:
            raise MusicError(f"{old.id} is already to be heard again: {open_[0]}")
        new = replace(
            old, id=_transition_id(registry.next), state="proposed", proposed_at=_now(),
            decided_at=None, request=None, item=None, remark=None, defects=(), listen=None,
            verified=None, failed=None, supersedes=old.id,
        )  # fmt: skip
        made[:] = [new.id]
        return Registry((*registry.entries, new), registry.next + 1)

    update_registry(project, take_in)
    return made[0]


def _same_points(one: Transition, other: Transition) -> bool:
    return (one.kind, one.track, one.to_track, one.from_, one.to) == (
        other.kind, other.track, other.to_track, other.from_, other.to)  # fmt: skip


def current(registry: Registry, transition_id: str) -> Transition:
    """The entry a plan citing ``transition_id`` plays: the entry itself, or, step by step,
    its latest hearing again that was kept at the same points."""
    entry = registry.get(transition_id)
    while True:
        after = [e for e in registry.entries if e.supersedes == entry.id
                 and e.state == "kept" and _same_points(e, entry)]  # fmt: skip
        if not after:
            return entry
        entry = max(after, key=lambda e: int(e.id[1:]))


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def status(entry: Transition, library: Library) -> str:
    """``not_kept``; ``to_relisten`` (its last check failed after its last success);
    ``to_verify`` (kept, but not verified for the decodings in place or the geometry in use);
    ``ok``."""
    if entry.state != "kept":
        return "not_kept"
    verified, failed = entry.verified, entry.failed
    if failed is not None and (verified is None or _when(failed["at"]) >= _when(verified["at"])):
        return "to_relisten"
    if verified is None or verified.get("geometry") != placing.GEOMETRY:
        return "to_verify"
    pcm = verified.get("pcm") or {}
    tracks = {t.id: t for t in library.tracks}
    for track_id in {entry.track, entry.to_track or entry.track}:
        track = tracks.get(track_id)
        if track is None or track.decoded is None or pcm.get(track_id) != track.decoded.pcm_sha256:
            return "to_verify"
    return "ok"


def decided_tracks(registry: Registry) -> frozenset[str]:
    """The tracks of every kept or refused entry: their decodings are never removed."""
    found: set[str] = set()
    for entry in registry.entries:
        if entry.state in ("kept", "refused"):
            found.add(entry.track)
            if entry.to_track is not None:
                found.add(entry.to_track)
    return frozenset(found)


# -- the facts shown at listening ----------------------------------------------------------------


def _usable(project: Project, track_id: str, library: Library) -> Any | None:
    """The track's analysis when it speaks of the decoding in place (degraded or not)."""
    from fullcast.music.analysis import is_current, load_analysis

    try:
        analysis = load_analysis(project, track_id)
    except MusicError:
        return None
    if analysis is None:
        return None
    if not is_current(analysis, library.get(track_id)):
        return None
    return analysis


def _articulated(analysis: Any, point: int) -> bool:
    from fullcast.music.analysis import TRANSITION_KINDS, TRANSITION_NOVELTY

    return any(abs(a["at"] - point) < NEAR
               and (a["kind"] in TRANSITION_KINDS or a["novelty"] >= TRANSITION_NOVELTY)
               for a in analysis.articulations)  # fmt: skip


def facts(project: Project, library: Library, candidate: Candidate) -> Candidate:
    """``candidate`` with its facts measured on the analyses of its tracks: ``grid`` (``none``
    without an analysis of the decoding in place; ``degraded`` when either analysis is),
    ``bars`` between the two points of a loop or a jump (``None`` without reliable bars),
    ``on_articulation`` when every point falls within ``NEAR`` of a section or phrase start or
    of a novelty of at least 0.3. Never a refusal."""
    a = _usable(project, candidate.track, library)
    b = _usable(project, candidate.to_track, library) if candidate.to_track else a
    if a is None or b is None:
        return replace(candidate, bars=None, on_articulation=False, grid="none")
    modes = {a.analyzer.mode, b.analyzer.mode}
    if "degraded" in modes:
        grid = "degraded"
    else:
        grid = "full" if modes == {"full"} else "manual"
    points = [(a, candidate.from_), (b, candidate.to)]
    on = all(_articulated(x, p) for x, p in points if p is not None)
    bars = None
    if (grid != "degraded" and candidate.kind in ("loop", "jump")
            and None not in (candidate.from_, candidate.to)):  # fmt: skip
        low, high = sorted((candidate.from_, candidate.to))
        bars = sum(low <= d < high for d in a.downbeats)
    return replace(candidate, bars=bars, on_articulation=on, grid=grid)
