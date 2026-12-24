"""The Guard tab's read model: the machine's switch, the rule in force, the GPU lock and its
queue, the last reading, the history of the guard's pauses.

**Which reading.** While a production of this work runs, its own guard reads the GPU every
few seconds and writes what it decided to ``status.json`` (``guard``) and to the log
(``guard_paused``, ``guard_blind``): the page shows that state and the program behind a
pause, and the server reads nothing itself. Otherwise, and only when the Guard tab asks
(``live``), the server reads the probe once per interval of the rule at most (a reading
costs about 20 ms; the first one after opening the counters 1 to 2 s, once an hour), and
runs these readings through a ``Guard`` of its own, so that the owner sees what the guard
would decide: busy only after the readings in a row the rule asks for.

**The rule shown** is the one a run of this work applies (``gpu_activity.effective_rule``:
the machine's, with the project's old ``[gpu] games`` list as names always busy), and the
guard is on for this work as ``gpu_activity.guard_active`` says. Process names and
percentages come from the machine, not from the book: they are shown, as text. The name of
the program behind a pause is in the event's ``details``, so it shows only for a volume read
(``views._event_view``).

**The lock.** Whether the GPU lock is held is tried as ``produce_state.VolumeLock`` does
for a volume: the byte is locked and unlocked at once (a job that wants it at that very
instant tries again at its next poll). The queue is the tickets' names and times; nothing
is removed. Both only when the tab asks.
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fullcast import events as event_log
from fullcast import gpu, gpu_activity, machine
from fullcast.gpu_activity import GB, MAX_PERCENT, Decision, Guard, Reading
from fullcast.project import Project
from fullcast.spoilers import Label
from fullcast.ui import views

GUARD_KINDS = ("guard_paused", "guard_resumed", "guard_blind")
HISTORY = 50  # guard events shown at most
SHOWN_PROCESSES = 12
TICKET_TTL = 60.0  # seconds: a ticket not refreshed for this long is dead (gpu.GpuLock)
_TICKET = re.compile(r"([0-9]+)_([0-9]+)")

_lock = threading.Lock()
_last: tuple[float, Reading, str, Decision] | None = None
_guard: Guard | None = None  # the server's own readings, through the rule (busy on N in a row)


def forget_reading() -> None:
    """Drop the reading kept for the interval, and the server's guard (tests)."""
    global _last, _guard
    with _lock:
        _last = _guard = None


def _server_reading(rule: machine.GuardRule) -> tuple[Reading, str, Decision]:
    """The probe's reading, read at most once per ``rule.interval``; when it was read; and
    what a guard fed with the server's readings decides."""
    global _last, _guard
    with _lock:
        now = time.monotonic()
        if _last is not None and now - _last[0] < rule.interval:
            return _last[1], _last[2], _last[3]
        try:
            reading = gpu_activity.default_probe().read()
        except Exception as error:  # noqa: BLE001 - as in the session: blind, never an error
            reading = Reading.cannot_see("probe_failed", f"{type(error).__name__}: {error}")
        if _guard is None or (_last is not None and now - _last[0] > 2 * rule.clear_seconds):
            _guard = Guard(rule)  # readings far apart (the tab was not shown) are no series
        _guard.rule = rule
        decision = _guard.update(reading, now)
        at = datetime.now(UTC).isoformat(timespec="seconds")
        _last = (now, reading, at, decision)
        return reading, at, decision


def _gb(memory: int) -> float:
    return round(memory / GB, 2)


def _server_view(
    reading: Reading, at: str, decision: Decision, rule: machine.GuardRule
) -> dict[str, Any]:
    shown = sorted(
        (p for p in reading.processes if p.percent >= 0.5 or p.memory >= 100_000_000),
        key=lambda p: (-p.percent, -p.memory),
    )[:SHOWN_PROCESSES]
    busy = gpu_activity.busy_process(reading, rule)
    own_percent = min(sum(p.percent for p in reading.own), MAX_PERCENT)
    return {
        "source": "server",
        "at": at,
        "state": decision.state,
        "blind": reading.blind,
        "message": reading.message if reading.blind else None,
        "processes": [
            {
                "name": p.name,
                "pid": p.pid,
                "kind": p.kind,
                "percent": round(min(p.percent, MAX_PERCENT), 1),
                "memory_gb": _gb(p.memory),
                "counted": gpu_activity.counted(p, rule),
            }
            for p in shown
        ],  # fmt: skip
        # over the thresholds in this one reading (busy only after enough readings in a row)
        "busy_process": busy.name if busy else None,
        "engine": {
            "percent": round(own_percent, 1),
            "memory_gb": _gb(sum(p.memory for p in reading.own)),
        },  # fmt: skip
    }


def _last_of(project: Project, volume: str, kind: str) -> dict[str, Any] | None:
    for record in reversed(views.volume_events(project, volume)):
        if record.get("kind") in ("session_start", "produce_start"):
            return None  # only this run's
        if record.get("kind") == kind:
            return views._event_view(project, record)
    return None


def _production_view(project: Project, status: event_log.Status) -> dict[str, Any]:
    volume = status.volume or ""
    state = status.guard or "off"
    view: dict[str, Any] = {"source": "production", "volume": status.volume,
                            "at": status.updated_at or None, "state": state, "blind": None,
                            "pause": None}  # fmt: skip
    if state == "blind":
        found = _last_of(project, volume, "guard_blind")
        reason = (found or {}).get("fields", {}).get("reason")
        view["blind"] = reason if isinstance(reason, str) else "unknown"
    if state == "busy" or status.state == "paused_game":
        found = _last_of(project, volume, "guard_paused")
        if found is not None:
            fields = found["fields"]
            details = found.get("details")
            name = details.get("program") if isinstance(details, dict) else None
            view["pause"] = {
                "pid": fields.get("pid"), "percent": fields.get("percent"),
                "memory_gb": fields.get("memory_gb"), "use": fields.get("use"),
                "name": name if isinstance(name, str) and name else None, "since": found["ts"],
            }  # fmt: skip
    return view


def _lock_view(project: Project) -> dict[str, Any]:
    lock_file, queue_dir = gpu.lock_paths(project.gpu)
    held: bool | None = False
    if lock_file.is_file():
        try:
            with open(lock_file, "rb") as handle:
                if gpu._try_lock(handle):
                    gpu._unlock(handle)
                else:
                    held = True
        except OSError:
            held = None
    queue = []
    now_ns, now = time.time_ns(), time.time()
    with contextlib.suppress(OSError):
        for entry in os.scandir(queue_dir):
            match = _TICKET.fullmatch(entry.name)
            if not match:
                continue
            with contextlib.suppress(OSError):
                if now - entry.stat().st_mtime < TICKET_TTL:
                    queue.append(round(max(now_ns - int(match.group(1)), 0) / 1e9, 1))
    return {"held": held, "queue": [{"waiting_seconds": s} for s in sorted(queue, reverse=True)]}


def guard_word(project: Project) -> Label:
    """Where the guard stands, in one word for the left column: ``off``, ``on``, or, while the
    production at work says so, ``paused`` (another program uses the GPU) or ``blind``. Never
    a reading of the GPU: that is the Guard view's own."""
    if not gpu_activity.guard_active(machine.guard_settings(), project.gpu):
        return Label("off")
    status = event_log.read_status(project)
    if status is not None and views.at_work(status, event_log._still_running(project, status)):
        if status.state == "paused_game":
            return Label("paused")
        if status.guard == "blind":
            return Label("blind")
    return Label("on")


def gpu_view(project: Project, *, live: bool) -> dict[str, Any]:
    """The Guard tab's data (module docstring). ``live``: the tab is shown; only then does
    the server read the probe and the lock itself."""
    settings = machine.guard_settings()
    rule = gpu_activity.effective_rule(settings, project.gpu)
    status = event_log.read_status(project)
    running = event_log._still_running(project, status) if status is not None else None
    working = views.at_work(status, running)
    lock = _lock_view(project) if live else None
    reading: dict[str, Any] | None = None
    if working and status is not None:
        reading = _production_view(project, status)
    elif live and lock is not None and lock["held"] is not False:
        # another job holds the card (another work's, or a command of no status): its own
        # guard reads the GPU; the server does not read beside it
        reading = {"source": "skipped", "reason": "lock_held"}
    elif live:
        reading = _server_view(*_server_reading(rule), rule)
    history = [
        views._event_view(project, record)
        for record in views.event_cache(project).read()
        if record.get("kind") in GUARD_KINDS
    ][-HISTORY:]
    guarded = gpu_activity.guard_active(settings, project.gpu)
    work = None
    if working and status is not None:
        shown = asdict(status)
        work = {"state": shown["state"], "step": shown["step"], "volume": shown["volume"],
                "running": running}  # fmt: skip
    return {
        "switch": settings.enabled,
        "settings_unreadable": settings.unreadable is not None,
        "project_guarded": guarded,
        "legacy_keys": gpu_activity.legacy_notice(project.gpu) is not None,
        # the project's old list of program names: always busy while the guard is on
        "legacy_games": list(project.gpu.games),
        "rule": {
            "interval_seconds": rule.interval,
            "busy_percent": rule.busy_percent,
            "busy_memory_gb": rule.busy_memory_gb,
            "busy_memory_percent": rule.busy_memory_percent,
            "busy_readings": rule.busy_readings,
            "clear_seconds": rule.clear_seconds,
            "ignore": list(rule.ignore),
            "always_busy": list(rule.always_busy),
        },  # fmt: skip
        "work": work,
        "lock": lock,
        "reading": reading,
        "history": history,
    }
