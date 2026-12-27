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
import re
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fullcast import events as event_log
from fullcast.produce import STEPS
from fullcast.produce_state import STATE_DIR, STATE_FORMAT, State
from fullcast.project import Project
from fullcast.quality.report import summarize_takes
from fullcast.spoilers import Label, is_hidden, is_label, public_path, volume_number
from fullcast.ui import facts, standing
from fullcast.ui.vocabulary import EVENT_KINDS, is_fixed_key, is_fixed_value

EVENTS_LIMIT = 500  # events in one answer at most
# events of a first call, without ``since``: as many as the page keeps (``sources.js``), since
# the folded journal leaves out the engine's sessions, four lines each
TAIL_EVENTS = 500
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


def fixed_only(value: Any, *, fields: Iterable[str] = ()) -> Any:
    """A cleaned copy of data read from disk: a string the code does not own becomes
    ``unknown``, a field it does not own (``fields``: the view's own names) is left out, a
    number that is not finite becomes None (``counts_only`` then passes)."""
    extra = frozenset(fields)
    if isinstance(value, Mapping):
        return {k: fixed_only(v, fields=extra) for k, v in value.items() if is_fixed_key(k, extra)}
    if isinstance(value, list | tuple):
        return [fixed_only(item, fields=extra) for item in value]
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


_UNREAD: Any = object()
# the name the tool logs the work's shared jobs under (music analysis, voices, media: the
# ``NO_VOLUME`` of those packages). Not a volume: in no list of volumes, only in the journal,
# in what is at work now and in the GPU's state (``strings.js`` gives it its words)
COMMON_WORK = "vol00"


def is_common_work(volume: object) -> bool:
    return volume == COMMON_WORK


def known_volumes(project: Project, status_volume: str | None = _UNREAD) -> list[str]:
    """The volumes of the work, the one list the overview and every tab's route use: those
    with a text or an annotations folder (``Project.volumes``), with a ``produce`` state file,
    with a folder of assembled chapters, and the volume of the status. ``status_volume``: the
    status's volume when the caller has read it already. Never ``COMMON_WORK``."""
    from fullcast.assembly.chapter import CHAPTERS_DIR

    if status_volume is _UNREAD:
        status = event_log.read_status(project)
        status_volume = status.volume if status else None
    names = set(project.volumes())
    for folder, pick in ((project.root / STATE_DIR, "file"), (project.root / CHAPTERS_DIR, "dir")):
        if folder.is_dir():
            names.update(p.stem for p in folder.iterdir()
                         if is_volume_name(p.stem)
                         and (p.suffix == ".json" if pick == "file" else p.is_dir()))  # fmt: skip
    if is_volume_name(status_volume):
        names.add(status_volume)
    names = {name for name in names if not is_common_work(name)}
    return sorted(names, key=lambda n: volume_number(n) or 0)


def _volume_facts(
    project: Project, volume: str, activity: dict[str, Any] | None, events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Numbers and step names only: the same for a restricted volume."""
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


def status_view(status: event_log.Status, running: bool | None) -> dict[str, Any]:
    """A status as the page shows it: as ``fullcast status`` prints it (without the pid and
    the machine's hashed name that lot 1 records to tell a killed run), and whether it runs."""
    shown = {**asdict(status), "running": running}
    for name in ("pid", "host", "pid_started"):
        shown.pop(name, None)
    return shown


def overview(project: Project) -> dict[str, Any]:
    """The work, the current activity and each volume's state (``fullcast status``'s read
    path, plus the steps each volume has done). The log is read through ``event_cache``:
    once, and then only what was added."""
    status = event_log.read_status(project)
    shown = common = None
    if status is not None:
        running = event_log._still_running(project, status)
        shown = status_view(status, running)
        if is_common_work(status.volume) and at_work(status, running):
            common = Label(status.state)  # one of ``ACTIVE_STATES``
    status_volume = status.volume if status else None
    all_events = event_cache(project).read()
    by_volume = _by_volume(all_events)
    volumes = []
    for name in known_volumes(project, status_volume):
        activity = shown if shown and status_volume == name else None
        own = by_volume.get(name, [])

        def facts(name: str = name, activity: Any = activity, own: Any = own) -> dict[str, Any]:
            return _volume_facts(project, name, activity, own)

        volumes.append(volume_view(project, name, readable=facts, restricted=facts))
    return {
        "project": {
            "title": project.title,
            "author": project.author,
            "language": project.language,
            "read_up_to": project.read_up_to,
            "music_only": project.music_only,  # no book: the page shows no view of one
            "one_book": project.one_book,  # the page names no volume
            # project.toml cannot be read now: every volume is restricted (``ProjectFile``)
            "unreadable": project.read_up_to == UNREADABLE_BOUNDARY,
        },
        "control": event_log.read_control(project),
        # a volume at work (one at a time): the page offers no other start meanwhile
        "at_work": work_at_work(project),
        # the state of a job of ``COMMON_WORK`` at work now, else None: the page pauses,
        # resumes and stops it (also while it serves a production, which ``at_work`` may name)
        "common_work": common,
        # read back from build/: cleaned, then checked
        "status": counts_only(fixed_only(shown), "status"),
        "events": counts_only(fixed_only(event_log._event_summary(all_events)), "events"),
        "volumes": volumes,
    }


# -- one volume in detail (the Follow-up tab) ---------------------------------------------

# the field names of ``volume_detail`` beyond ``vocabulary.FIELDS``
DETAIL_FIELDS = (
    "control", "state_file", "steps", "working_seconds", "waiting_seconds", "run", "started_at",
    "ended_at", "planned", "to_make", "failed", "estimate_seconds", "below", "book", "job",
    "at_work", "generating", "retake", "elsewhere", "what", "stale", "standing", "complete",
    "exists", "plan", "chapters", "annotated", "assembled", "to_mix", "mixed", "library",
    "followed", "seconds", "size", "made_at", "library_at", "voices", "known", "count",
    "missing", "incomplete", "to_approve", "refused", "listen", "music", "bookends", "coverage",
    "next_step", "next_step_no_retakes",
)  # fmt: skip
# the boundary of a work whose project.toml cannot be read now: it compares with no volume,
# so every volume is restricted (``server.ProjectFile``)
UNREADABLE_BOUNDARY = "unreadable"
RECENT = timedelta(days=3)  # a volume whose last event is older has no news (``_is_followed``)
STALE_STATUS = 600.0  # seconds: a status of a command whose run cannot be told alive
_CHAPTER = re.compile(r"[0-9]{1,4}")  # a chapter key as lot 1 writes it (``CC``)
STATE_NONE, STATE_OK, STATE_UNREADABLE = Label("none"), Label("ok"), Label("unreadable")


class _FileMemo:
    """A value computed from a file, kept while the file's size and time do not change."""

    def __init__(self, limit: int = 512) -> None:
        self._memo: dict[str, tuple[Any, Any]] = {}
        self._lock = threading.Lock()
        self._limit = limit  # files kept at most (all forgotten past it)

    def get(self, path: Path, compute: Callable[[Path], Any]) -> Any:
        try:
            found = path.stat()
            stamp: Any = (found.st_size, found.st_mtime_ns, found.st_ino)
        except OSError:
            stamp = None
        key = str(path)
        with self._lock:
            kept = self._memo.get(key)
            if kept is not None and kept[0] == stamp:
                return kept[1]
        value = compute(path) if stamp is not None else None
        with self._lock:
            if len(self._memo) > self._limit:
                self._memo.clear()
            self._memo[key] = (stamp, value)
        return value


_files = _FileMemo()


def at_work(status: event_log.Status | None, running: bool | None) -> bool:
    """Whether the command that wrote ``status`` is at work now: an active state and its
    lock held, or, for a command whose lock cannot be told, a status updated lately."""
    from fullcast.produce import ACTIVE_STATES

    if status is None or status.state not in ACTIVE_STATES or running is False:
        return False
    if running is True:
        return True
    updated = _when(status.updated_at)
    return updated is not None and (datetime.now(UTC) - updated).total_seconds() < STALE_STATUS


# what may be at work on a volume of the work, or for all of it (``work_at_work``)
AT_WORK = ("production", "retake", "audition", "common")


def _work(
    project: Project, status: event_log.Status | None, running: bool | None
) -> Iterator[dict[str, Any]]:
    """Everything of this work at work now, as ``{"volume", "what"}`` (``what``: production,
    retake or audition; common for a job of ``COMMON_WORK``): the page's own jobs,
    then the status (``at_work``; ``running``: its ``_still_running``), then the volumes'
    ``produce`` locks held by a live run."""
    from fullcast.produce_state import VolumeLock
    from fullcast.ui import jobs

    for job in jobs.running_jobs(project):
        kind, _, volume = (job.key or "").partition(":")
        if kind in ("produce", "audition") and is_volume_name(volume):
            what = (
                "audition"
                if kind == "audition"
                else ("retake" if "--retake" in job.args else "production")
            )
            yield {"volume": volume, "what": Label(what)}
    if status is not None and is_volume_name(status.volume) and at_work(status, running):
        step = status.step or ""
        what = "audition" if step.split(".")[0].split(":")[0] == "audition" else "production"
        if is_common_work(status.volume):
            what = "common"
        yield {"volume": status.volume, "what": Label(what)}
    for volume in known_volumes(project, status.volume if status else None):
        if VolumeLock(project.root, volume).holder_alive() is True:
            yield {"volume": volume, "what": Label("production")}


def _elsewhere(work: Iterable[dict[str, Any]], besides: str | None) -> dict[str, Any] | None:
    return next((found for found in work if found["volume"] != besides), None)


def work_at_work(project: Project, besides: str | None = None) -> dict[str, Any] | None:
    """What of this work is at work on a volume other than ``besides``: ``{"volume", "what"}``
    (``_work``), or None. One control file and one status serve the whole work, so one volume
    at a time (C/I-2)."""
    status = event_log.read_status(project)
    running = event_log._still_running(project, status) if status is not None else None
    return _elsewhere(_work(project, status, running), besides)


def _finite(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _read_state(project: Project, volume: str) -> tuple[Label, dict[str, Any], dict[str, Any]]:
    """The production state file as it is: none, ok or unreadable, its steps and chapters."""
    path = project.root / STATE_DIR / f"{volume}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return STATE_NONE, {}, {}
    except (OSError, ValueError):
        return STATE_UNREADABLE, {}, {}
    if not isinstance(data, dict) or data.get("format") != STATE_FORMAT:
        return STATE_UNREADABLE, {}, {}
    steps, chapters = data.get("steps", {}), data.get("chapters", {})
    if not isinstance(steps, dict) or not isinstance(chapters, dict):
        return STATE_UNREADABLE, {}, {}
    return STATE_OK, steps, chapters


def _segments(path: Path) -> dict[str, tuple[str, str | None]]:
    """Each segment of an annotation: its text and its voice (empty when unreadable)."""
    from fullcast.annotation.model import load_annotation

    try:
        annotation = load_annotation(path)
    except Exception:  # noqa: BLE001 - a broken annotation only hides its lines here
        return {}
    return {s.id: (s.text, s.voice) for s in annotation.segments}


def _when(value: object) -> datetime | None:
    if not _is_timestamp(value):
        return None
    try:
        found = datetime.fromisoformat(value)  # type: ignore[arg-type]
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _last_index(events: list[dict[str, Any]], kind: str) -> int | None:
    for index in range(len(events) - 1, -1, -1):
        if events[index].get("kind") == kind:
            return index
    return None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _takes(run: list[dict[str, Any]], planned: int | None) -> tuple[dict[str, Any], float | None]:
    """The takes of the last generation of this run, and the time it still needs at its
    pace so far (None until ``ESTIMATE_MIN_TAKES`` takes are made, or once it ended)."""
    from fullcast.produce import ESTIMATE_MIN_TAKES

    summary = summarize_takes(run) or {}
    start = _last_index(run, "generate_start")
    after = run[start + 1 :] if start is not None else []
    to_make = _count(run[start].get("takes")) if start is not None else None
    kept = [e for e in after if e.get("kind") == "take_kept"]
    failed = sum(1 for e in after if e.get("kind") == "take_failed")
    ended = any(e.get("kind") == "generate_end" for e in after)
    takes = {
        "generating": start is not None and not ended,
        "planned": planned, "to_make": to_make, "made": len(kept), "failed": failed,
        "mean_attempts": summary.get("mean_attempts"),
        "below_threshold": summary.get("below_threshold", 0),
        "refusals": summary.get("refusals", {}),
    }  # fmt: skip
    estimate = None
    pace = _working_pace(after)
    if not ended and to_make is not None and pace is not None and len(kept) >= ESTIMATE_MIN_TAKES:
        left = to_make - len(kept) - failed
        if pace > 0 and left > 0:
            estimate = round(left * pace, 1)
    return takes, estimate


# a wait inside a generation, and what ends it: a pause asked, the GPU guard pausing for
# another program, the wait for the GPU lock (none of it is work)
WAITS = {"paused": "resumed", "guard_paused": "guard_resumed", "gpu_wait": "gpu_acquired"}


def _working_pace(events: list[dict[str, Any]]) -> float | None:
    """Seconds of work per take kept: the time between two takes kept one after the other,
    leaving out each stretch that holds a wait (``WAITS``: its start, or the engine started
    again after it), so that a pause, a game or a held lock never counts as work. None when
    no stretch is left."""
    total, stretches = 0.0, 0
    previous: datetime | None = None
    waited = False
    for event in events:
        kind = event.get("kind")
        if kind in WAITS:
            waited = True
            continue
        if kind != "take_kept":
            continue
        when = _when(event.get("ts"))
        if when is None:
            continue
        if previous is not None and not waited:
            seconds = (when - previous).total_seconds()
            if seconds >= 0:
                total, stretches = total + seconds, stretches + 1
        previous, waited = when, False
    return total / stretches if stretches else None


def _run(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The events of the last production of the volume (all of them when it never ran)."""
    start = _last_index(events, "produce_start")
    run = events[start:] if start is not None else events
    end = _last_index(run, "produce_end") if start is not None else None
    ending = run[end] if end is not None else {}
    ok = ending.get("ok") if isinstance(ending.get("ok"), bool) else None
    info = {
        "started_at": events[start].get("ts") if start is not None else None,
        "ended_at": ending.get("ts") if end is not None else None,
        "ok": ok if end is not None else None,
        "step": ending.get("step") if end is not None else None,
    }
    return run, info


@dataclass(frozen=True)
class _Shared:
    """What every volume's detail reads of the work, read once for one answer."""

    status: event_log.Status | None
    running: bool | None
    control: str
    events: Mapping[str, list[dict[str, Any]]]  # by volume
    work: list[dict[str, Any]]  # ``_work``


def _by_volume(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        volume = event.get("volume")
        if isinstance(volume, str):
            found.setdefault(volume, []).append(event)
    return found


def _read_shared(project: Project) -> _Shared:
    status = event_log.read_status(project)
    running = event_log._still_running(project, status) if status is not None else None
    return _Shared(
        status=status,
        running=running,
        control=event_log.read_control(project),
        events=_by_volume(event_cache(project).read()),
        work=list(_work(project, status, running)),
    )


def _is_followed(shared: _Shared, volume: str, job: Mapping[str, Any] | None) -> bool:
    """Whether the volume is at work or has news: it wrote the last status, or it has an event
    or a start from the page of the last ``RECENT``."""
    if (shared.status is not None and shared.status.volume == volume) or (job and job["running"]):
        return True
    last = event_log._event_summary(shared.events.get(volume, []))["last_at"]
    times = (_when(last), _when(job.get("started")) if job else None)
    return any(when is not None and datetime.now(UTC) - when < RECENT for when in times)


def volume_cards(
    project: Project,
    job_of: Callable[[str], Mapping[str, Any] | None],
    busy: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Every known volume's ``volume_detail`` without the lines below the threshold (their
    count only), in order, for the page's one request per turn; ``followed``: whether it is at
    work or has news. ``job_of``: a volume's job; ``busy``: whether a request is being
    answered."""
    shared = _read_shared(project)
    names = known_volumes(project, shared.status.volume if shared.status else None)
    jobs = {name: job_of(name) for name in names}
    standing.look_at_library(project, names)
    facts.look(project, names, busy, lambda: work_at_work(project) is not None)
    return {"volumes": [
        {**volume_detail(project, name, jobs[name], shared=shared, lines=False, busy=busy),
         "followed": _is_followed(shared, name, jobs[name])}
        for name in names
    ]}  # fmt: skip


def volume_detail(
    project: Project,
    volume: str,
    job: Mapping[str, Any] | None = None,
    *,
    shared: _Shared | None = None,
    lines: bool = True,
    busy: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Where a volume's production stands (the Follow-up tab): what exists of it on the disk
    (``standing``), its state, its steps and their times, its takes, the estimate, the takes
    kept below the threshold (a list with the text and the voice only for a volume read), its
    book, the job the page started.
    ``job``: ``{"running", "code", "log", "retake"}`` of that job, or None. ``shared``: the
    work's part when the caller has read it already; ``lines=False`` leaves the list out."""
    from fullcast.assembly import m4b

    if shared is None:
        shared = _read_shared(project)
        standing.look_at_library(project, [volume])
        facts.look(project, [volume], busy, lambda: work_at_work(project) is not None)
    status = shared.status
    activity = None
    working = False
    if status is not None and status.volume == volume:
        activity = status_view(status, shared.running)
        working = at_work(status, shared.running)
    state_file, recorded, chapters = _read_state(project, volume)
    steps = []
    for name in STEPS:
        entry = recorded.get(name)
        if isinstance(entry, dict) and entry.get("fingerprint"):
            steps.append({"step": name, "seconds": _finite(entry.get("seconds")),
                          "waited_seconds": _finite(entry.get("waited_seconds"))})  # fmt: skip
    plan = _files.get(project.root / STATE_DIR / f"{volume}.plan.json", standing.read_plan)
    planned = None if plan is None else len(standing.all_keys(plan))
    run, info = _run(shared.events.get(volume, []))
    takes, estimate = _takes(run, planned)
    below: list[tuple[str, str]] = []
    for chapter, record in chapters.items():
        ids = record.get("below") if isinstance(record, dict) else None
        if isinstance(chapter, str) and _CHAPTER.fullmatch(chapter) and isinstance(ids, list):
            below.extend((chapter, i) for i in ids if isinstance(i, str))
    # planning is work for the processor: never beside a production, of this volume or another
    plannable = not shared.work and not project.is_restricted(volume)
    stands = standing.standing(
        project, volume, plan, plannable=plannable, busy=busy,
        at_work=lambda: work_at_work(project) is not None,
    )  # fmt: skip
    book, library = m4b.book_path(project, volume), m4b.library_path(project, volume)
    beyond = facts.card(project, volume)
    shown = fixed_only({
        "activity": activity,
        "at_work": working,
        "control": shared.control,
        "state_file": state_file,
        "steps": steps,
        "working_seconds": round(sum(s["seconds"] or 0.0 for s in steps), 1),
        "waiting_seconds": round(sum(s["waited_seconds"] or 0.0 for s in steps), 1),
        "run": info,
        "takes": takes,
        "estimate_seconds": estimate,
        "standing": stands.word,
        "complete": stands.complete,
        "exists": stands.exists,
        "job": {"running": job["running"], "code": job["code"],
                "retake": job.get("retake") is True, "started": job.get("started")}
        if job else None,
        "elsewhere": None if working else _elsewhere(shared.work, volume),
        "voices": beyond["voices"],
        "music": beyond["music"],
        "next_step": beyond["next_step"],
        "next_step_no_retakes": beyond["next_step_no_retakes"],
    }, fields=DETAIL_FIELDS)  # fmt: skip

    def listed() -> list[dict[str, Any]]:
        rows = []
        for chapter, segment in below:
            path = project.annotations_dir / volume / f"{chapter}.json"
            found = _files.get(path, _segments)
            text, voice = (found or {}).get(segment, (None, None))
            rows.append({"chapter": chapter, "segment": segment, "text": text, "voice": voice})
        return rows

    def readable() -> dict[str, Any]:
        return {
            **shown,
            "listen": beyond["listen"],
            "below": {"count": len(below), **({"lines": listed()} if lines else {})},
            "book": {
                **stands.book,
                "path": public_path(project, book),
                "library_path": str(library)
                if stands.book["library"] in standing.IN_LIBRARY
                else None,
                # where a copy would put it, whether or not a book is there
                "copy_to": None if library is None else str(library),
            },  # fmt: skip
            "job": {**shown["job"], "log": public_path(project, Path(job["log"]))}
            if job and shown["job"]
            else shown["job"],
        }

    def restricted() -> dict[str, Any]:
        return {**shown, "below": {"count": len(below)}, "book": stands.book}

    return volume_view(project, volume, readable, restricted, fields=DETAIL_FIELDS)


# -- the event log, read once and then from where it stopped ------------------------------


class EventCache:
    """The records of ``build/events.jsonl``, kept between polls: each call reads only the
    lines added since the last one (``bytes_read`` counts what was read, for the tests). A
    log that got shorter, or another file put in its place, is read again from the start;
    a line still being written waits for the next call."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.bytes_read = 0
        self._offset = 0
        self._identity: tuple[int, int] | None = None
        self._records: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def read(self) -> list[dict[str, Any]]:
        """Every readable record, oldest first (a corrupt line is skipped). The list is
        shared: callers do not change it."""
        with self._lock:
            try:
                found = self.path.stat()
            except OSError:
                self._offset, self._identity, self._records = 0, None, []
                return self._records
            identity = (found.st_dev, found.st_ino)
            if found.st_size < self._offset or identity != self._identity:
                self._offset, self._records = 0, []
            self._identity = identity
            if found.st_size > self._offset:
                self._read_from(self._offset, found.st_size)
            return self._records

    def _read_from(self, start: int, size: int) -> None:
        try:
            with open(self.path, "rb") as handle:
                handle.seek(start)
                raw = handle.read(size - start)
        except OSError:
            return
        self.bytes_read += len(raw)
        end = raw.rfind(b"\n")
        if end < 0:
            self.bytes_read -= len(raw)  # read again once the line is complete
            return
        complete, self._offset = raw[: end + 1], start + end + 1
        self.bytes_read -= len(raw) - len(complete)
        for line in complete.split(b"\n")[:-1]:
            try:
                record = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(record, dict):
                self._records.append(record)


_caches: dict[str, EventCache] = {}
_caches_lock = threading.Lock()


def event_cache(project: Project) -> EventCache:
    """The cache of this work's log, shared by every route of the server."""
    key = str(Path(project.events_path).resolve())
    with _caches_lock:
        if key not in _caches:
            _caches[key] = EventCache(Path(project.events_path))
        return _caches[key]


def volume_events(project: Project, volume: str) -> list[dict[str, Any]]:
    return [e for e in event_cache(project).read() if e.get("volume") == volume]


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

    Returns ``{"events": [...], "next": offset, "reset": bool, "earlier": bool}``: the page
    asks again with ``since=next``. Without ``since`` (a first call) the last ``TAIL_EVENTS``
    events come, and ``earlier`` says whether the log holds lines before them.
    ``reset`` is true when the log is shorter than ``since`` (it was replaced): the events
    then start over from the beginning. A line still being written is left for next time.
    """
    path = project.events_path
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return {"events": [], "next": 0, "reset": bool(since), "earlier": False}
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
    earlier = False
    if tail:
        earlier = start > 0 or len(records) > TAIL_EVENTS
        records = records[-TAIL_EVENTS:]
    return {"events": records, "next": offset, "reset": reset, "earlier": earlier}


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
