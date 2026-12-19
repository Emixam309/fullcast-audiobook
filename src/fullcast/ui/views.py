"""Read models of the page, and the spoiler filter every volume's data goes through.

**The rule** is ``fullcast status``'s: for a volume past ``read_up_to`` (``project
.is_restricted``) the page gets counts and fixed words only: no text, no transcript, no name,
no sound. A handler never builds a volume's response itself: it calls ``volume_view`` with two
functions, one for a volume the owner has read and one for a restricted volume. Only one of
them runs, and what the restricted one returns is checked by ``counts_only``: numbers,
booleans, None, timestamps, and strings **the code owns** (``vocabulary``: a ``Label`` built
by code, or a word lot 1 declares, such as a state, a step or a refusal code), under field
names the code owns. A word shaped like a label but owned by no code (a character's or a
voice's slug) is refused like text: the request fails (500, nothing of the value in it).
Sounds go through ``App.media_url``, which gives no URL for a restricted volume.

What is read back from lot 1's files (the overview, the events of a hidden volume) is not
refused but cleaned (``fixed_only``): a word the code does not own becomes ``unknown``, a
field it does not own is left out, so one odd line never breaks the page.

Data that belongs to no volume follows ``spoilers.is_hidden``: hidden whenever a boundary is
set (fail closed).
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from fullcast import events as event_log
from fullcast.produce_state import STATE_DIR, State
from fullcast.project import Project
from fullcast.quality.report import summarize_takes
from fullcast.spoilers import is_hidden, is_label, volume_number
from fullcast.ui.vocabulary import EVENT_KINDS, is_fixed_key, is_fixed_value

EVENTS_LIMIT = 500  # events in one answer at most
TAIL_EVENTS = 200  # events of a first call, without ``since``
_READ_CHUNK = 1 << 20
_RESERVED = ("ts", "kind", "volume", "details", "details_file")


class LeakError(ValueError):
    """Text, or a word the code does not own, where a restricted volume's view allows counts
    and fixed words only. Its message never holds the value."""


def _is_timestamp(value: object) -> bool:
    return event_log._valid_timestamp(value)


def _is_number(value: object) -> bool:
    if value is None or isinstance(value, bool | int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def counts_only(value: Any, where: str = "value", *, fields: Iterable[str] = ()) -> Any:
    """``value`` itself when it holds only numbers, booleans, None, timestamps and fixed words
    (``vocabulary.is_fixed_value``), in lists and in objects whose keys are field names the
    code owns (``vocabulary.FIELDS``, ``fields``) or fixed words; ``LeakError`` otherwise."""
    extra = frozenset(fields)
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not is_fixed_key(key, extra):
                raise LeakError(f"{where}: a field name the code does not own")
            counts_only(item, f"{where}.{key}", fields=extra)
        return value
    if isinstance(value, list | tuple):
        for item in value:
            counts_only(item, where, fields=extra)
        return value
    if not (_is_number(value) or _is_timestamp(value) or is_fixed_value(value)):
        raise LeakError(f"{where}: text or a word the code does not own")
    return value


def fixed_only(value: Any) -> Any:
    """A cleaned copy of data read from disk: a string the code does not own becomes
    ``unknown``, a field it does not own is left out (``counts_only`` then passes)."""
    if isinstance(value, Mapping):
        return {k: fixed_only(v) for k, v in value.items() if is_fixed_key(k)}
    if isinstance(value, list | tuple):
        return [fixed_only(item) for item in value]
    if _is_number(value) or _is_timestamp(value) or is_fixed_value(value):
        return value
    return None if isinstance(value, float) else event_log.UNKNOWN


def is_volume_name(volume: object) -> bool:
    return isinstance(volume, str) and volume_number(volume) is not None


def volume_view(
    project: Project,
    volume: str,
    readable: Callable[[], Mapping[str, Any]],
    restricted: Callable[[], Mapping[str, Any]],
    *,
    fields: Iterable[str] = (),
) -> dict[str, Any]:
    """A volume's data for the page: ``readable()`` for a volume the owner has read,
    ``restricted()`` (checked by ``counts_only``, ``fields``: the view's own field names
    beyond ``vocabulary.FIELDS``) otherwise. The answer always carries ``volume`` and
    ``restricted``. A name that is not ``vol`` and a number is refused."""
    if not is_volume_name(volume):
        raise LeakError("not a volume name")
    hidden = project.is_restricted(volume)
    data = dict(counts_only(restricted(), "view", fields=fields) if hidden else readable())
    return {**data, "volume": volume, "restricted": hidden}


# -- the overview -------------------------------------------------------------------------


def _known_volumes(project: Project, status_volume: str | None) -> list[str]:
    names = set(project.volumes())
    folder = project.root / STATE_DIR
    if folder.is_dir():
        names.update(p.stem for p in folder.glob("*.json") if is_volume_name(p.stem))
    if is_volume_name(status_volume):
        names.add(status_volume)  # type: ignore[arg-type]
    return sorted(names, key=lambda n: volume_number(n) or 0)


def _volume_facts(
    project: Project, volume: str, activity: dict[str, Any] | None, events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Numbers and step names only: the same for a restricted volume."""
    from fullcast.produce import STEPS

    try:  # any JSON value may stand in the file; State.load trusts its shape
        recorded = State.load(project.root, volume).steps
    except (TypeError, ValueError, AttributeError):
        recorded = {}
    if not isinstance(recorded, dict):
        recorded = {}
    steps = []
    for name in STEPS:
        entry = recorded.get(name)
        if not isinstance(entry, dict) or not entry.get("fingerprint"):
            continue
        step: dict[str, Any] = {"step": name}
        for key in ("seconds", "waited_seconds"):
            value = entry.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                step[key] = value
        steps.append(step)
    return fixed_only({
        "activity": activity,
        "steps_done": steps,
        "book_made": any(s["step"] == "m4b" for s in steps),
        "events": event_log._event_summary(events),
        "takes": summarize_takes(events),
    })  # fmt: skip


def overview(project: Project) -> dict[str, Any]:
    """The work, the current activity and each volume's state (``fullcast status``'s read
    path, plus the steps each volume has done)."""
    data = event_log.collect_status(project)
    status = data["status"]
    status_volume = status["volume"] if status else None
    all_events = event_log.read_events(project)
    volumes = []
    for name in _known_volumes(project, status_volume):
        activity = status if status and status_volume == name else None
        own = [e for e in all_events if e.get("volume") == name]

        def facts(name: str = name, activity: Any = activity, own: Any = own) -> dict[str, Any]:
            return _volume_facts(project, name, activity, own)

        volumes.append(volume_view(project, name, readable=facts, restricted=facts))
    return {
        "project": data["project"],
        "control": data["control"],
        # read back from build/: cleaned, then checked
        "status": counts_only(fixed_only(status), "status"),
        "events": counts_only(fixed_only(data["events"]), "events"),
        "volumes": volumes,
    }


# -- the event log ------------------------------------------------------------------------


def _shown_kind(kind: object, hidden: bool) -> bool:
    """A kind read from the log is any JSON value: a string, and an owned one when hidden."""
    if not isinstance(kind, str):
        return False
    return kind in EVENT_KINDS if hidden else is_label(kind)


def _event_view(project: Project, record: Mapping[str, Any]) -> dict[str, Any]:
    volume = record.get("volume")
    if volume is not None and not is_volume_name(volume):
        volume, hidden = None, True  # a malformed volume field may itself be text
    else:
        hidden = is_hidden(project, volume)
    kind = record.get("kind")
    ts = record.get("ts")
    fields: dict[str, Any] = {}
    for key, value in record.items():
        if key in _RESERVED or not is_label(key):
            continue
        if hidden:
            try:
                if is_fixed_key(key):
                    fields[key] = counts_only(value)
            except LeakError:
                continue
        elif isinstance(value, str | int | float | bool | list | dict) or value is None:
            fields[key] = value
    view: dict[str, Any] = {
        "ts": ts if _is_timestamp(ts) else None,
        "kind": kind if _shown_kind(kind, hidden) else event_log.UNKNOWN,
        "volume": volume,
        "hidden": hidden,
        "fields": fields,
    }
    if not hidden and record.get("details") not in (None, "", {}):
        view["details"] = record["details"]
    return view


def events(project: Project, since: int | None = None) -> dict[str, Any]:
    """Events written after byte ``since`` of ``build/events.jsonl``, filtered by volume.

    Returns ``{"events": [...], "next": offset, "reset": bool}``: the page asks again with
    ``since=next``. Without ``since`` (a first call) the last ``TAIL_EVENTS`` events come.
    ``reset`` is true when the log is shorter than ``since`` (it was replaced): the events
    then start over from the beginning. A line still being written is left for next time.
    """
    path = project.events_path
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return {"events": [], "next": 0, "reset": bool(since)}
    reset = False
    tail = since is None
    if since is None:
        start = max(0, size - _READ_CHUNK)
    elif since > size:
        start, reset = 0, True
    else:
        start = since
    if start > 0:
        with open(path, "rb") as handle:  # an offset inside a line starts at the next one
            handle.seek(start - 1)
            if handle.read(1) != b"\n":
                line = handle.readline()
                start += len(line)
    raw = _read_complete(path, start, size) if start < size else b""
    records = []
    offset = start
    for line in raw.split(b"\n")[:-1]:
        if not tail and len(records) >= EVENTS_LIMIT:
            break
        offset += len(line) + 1
        try:
            record = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(_event_view(project, record))
    if tail:
        records = records[-TAIL_EVENTS:]
    return {"events": records, "next": offset, "reset": reset}


def _read_complete(path: os.PathLike[str], start: int, size: int) -> bytes:
    """The complete lines from ``start``, up to ``_READ_CHUNK`` bytes (more when one line
    alone is longer)."""
    with open(path, "rb") as handle:
        handle.seek(start)
        raw = handle.read(min(_READ_CHUNK, size - start))
        end = raw.rfind(b"\n")
        if end < 0:  # one line longer than the chunk, or a line still being written
            raw += handle.readline()
            end = raw.rfind(b"\n")
    return raw[: end + 1] if end >= 0 else b""
