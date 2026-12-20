"""Progress tracking: event log, current status and the pause/stop control file.

Everything here lives in ``build/`` and may be read by a future local web page, so it counts
as visible output: free text is only accepted for volumes the user has already read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import socket
import sys
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any, Literal

from fullcast import spoilers
from fullcast.project import Project
from fullcast.quality.report import format_takes, summarize_takes
from fullcast.spoilers import Label, atomic_write_text, check_label, is_label, public_path

Control = Literal["run", "pause", "stop"]
CONTROL_COMMANDS: tuple[Control, ...] = ("run", "pause", "stop")
_RESERVED = ("ts", "kind", "volume", "details", "details_file")
_VOLUME_FIELD_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})?")
UNKNOWN = "unknown"


def _valid_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not _TIMESTAMP_RE.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _machine() -> str:
    return hashlib.sha256(socket.gethostname().encode()).hexdigest()


def _process_started(pid: int) -> int | None:
    """When process ``pid`` started, as the system counts it (Windows: its creation time in
    100 ns units; Linux: its start in clock ticks since boot), or None when it cannot be read
    (no such process, no right to look, another system). With the pid, it tells a process
    from a later one given the same pid (after a reboot)."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(wintypes.HANDLE(handle), *map(ctypes.byref, times)):
                return None
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    if sys.platform.startswith("linux"):
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
            return int(text.rsplit(")", 1)[1].split()[19])  # field 22: starttime
        except (OSError, IndexError, ValueError):
            return None
    return None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _check_volume(volume: str | None) -> None:
    if volume is not None and not _VOLUME_FIELD_RE.fullmatch(volume):
        raise ValueError(f"invalid volume name {volume!r}")


def _visible_value(project: Project, volume: str | None, key: str, value: object) -> Any:
    """Check one event field. Returns the JSON value to store."""
    if value is None or isinstance(value, bool | int | Label):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"field {key!r} must be a finite number")
        return value
    if isinstance(value, PurePath):
        return public_path(project, value)
    if isinstance(value, str):
        if volume is not None and not project.is_restricted(volume):
            return value
        raise TypeError(
            f"field {key!r}: plain text is only accepted for a volume you have read; "
            "wrap a fixed token in Label(...) or pass the text as `details`"
        )
    raise TypeError(f"field {key!r}: unsupported type {type(value).__name__}")


class EventLog:
    """Appends events to ``build/events.jsonl`` and keeps ``build/status.json`` current."""

    def __init__(self, project: Project) -> None:
        self.project = project

    def emit(
        self,
        kind: str,
        /,
        volume: str | None = None,
        details: Mapping[str, Any] | str | None = None,
        **data: Any,
    ) -> None:
        """Record an event. ``details`` is private for restricted volumes, inline otherwise."""
        check_label(kind, "event kind")
        _check_volume(volume)
        record: dict[str, Any] = {"ts": _now(), "kind": kind}
        if volume is not None:
            record["volume"] = volume
        for key, value in data.items():
            check_label(key, "field name")
            if key in _RESERVED:
                raise ValueError(f"field name {key!r} is reserved")
            record[key] = _visible_value(self.project, volume, key, value)
        if details not in (None, "", {}):
            details = spoilers.normalise_details(self.project, details)
            if spoilers.is_hidden(self.project, volume):
                record["details_file"] = spoilers.write_private(
                    self.project, volume, {"event": kind, "details": details}
                )
            else:
                record["details"] = details
        line = json.dumps(record, ensure_ascii=False) + "\n"
        path = self.project.events_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            if handle.tell() > 0:
                with path.open("rb") as probe:
                    probe.seek(-1, os.SEEK_END)
                    if probe.read(1) != b"\n":  # a crash left a truncated line: do not merge
                        handle.write(b"\n")
            handle.write(line.encode("utf-8"))

    def write_status(self, status: Status) -> None:
        """Replace ``build/status.json`` atomically."""
        pid = os.getpid()
        stamped = Status(**{**asdict(status), "updated_at": _now(), "pid": pid,
                            "host": _machine(), "pid_started": _process_started(pid)})  # fmt: skip
        text = json.dumps(asdict(stamped), ensure_ascii=False, indent=2)
        atomic_write_text(self.project.status_path, text + "\n")


@dataclass(frozen=True)
class Status:
    """Where a command stands. Only tokens and numbers: safe for any volume."""

    state: str
    step: str | None = None
    volume: str | None = None
    done: int = 0
    total: int = 0
    retakes: int = 0
    errors: int = 0
    updated_at: str = ""
    # the GPU guard of a worker session: clear, busy or blind (cannot see); None when off
    guard: str | None = None
    pid: int | None = None
    host: str | None = None
    # when the writer started (``_process_started``): a pid alone does not prove it lives
    pid_started: int | None = None

    def __post_init__(self) -> None:
        check_label(self.state, "state")
        if self.guard is not None:
            check_label(self.guard, "guard")
        if self.updated_at and not _valid_timestamp(self.updated_at):
            raise ValueError("updated_at must be an ISO timestamp")
        if self.step is not None:
            check_label(self.step, "step")
        _check_volume(self.volume)
        for name in ("done", "total", "retakes", "errors"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        started = self.pid_started
        if started is not None and (type(started) is not int or started < 0):
            raise ValueError("pid_started must be a non-negative integer")


def _read_json_object(path: Path) -> dict[str, Any] | None:
    for attempt in range(3):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except PermissionError:  # being replaced right now on Windows
            time.sleep(0.01 * (attempt + 1))
            continue
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    return None


def read_status(project: Project) -> Status | None:
    """The last written status, or None when absent or unreadable."""
    data = _read_json_object(project.status_path)
    if data is None:
        return None
    values = {f.name: data[f.name] for f in fields(Status) if f.name in data}
    if not _valid_timestamp(values.get("updated_at")):
        values["updated_at"] = ""
    try:
        return Status(**values)
    except (TypeError, ValueError):
        return None


def read_events(project: Project) -> list[dict[str, Any]]:
    """All readable events. A truncated or corrupt line is skipped, never fatal."""
    try:
        raw = project.events_path.read_bytes()
    except FileNotFoundError:
        return []
    events = []
    # lines end with \n only: U+2028, U+2029 or U+0085 inside a text (written as they are,
    # ensure_ascii=False) are no line end, as str.splitlines would take them
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            events.append(record)
    return events


def read_control(project: Project) -> Control:
    """``run`` unless the control file clearly says ``pause`` or ``stop``."""
    data = _read_json_object(project.control_path)
    command = data.get("command") if data else None
    return command if command in ("pause", "stop") else "run"


def write_control(project: Project, command: str) -> None:
    """Ask a running command to ``run``, ``pause`` or ``stop``."""
    if command not in CONTROL_COMMANDS:
        raise ValueError(f"command must be one of {', '.join(CONTROL_COMMANDS)}")
    atomic_write_text(project.control_path, json.dumps({"command": command}) + "\n")


# -- fullcast status -----------------------------------------------------------------------


def _shown(value: object, valid: Any) -> str:
    return str(value) if valid(value) else UNKNOWN


def _volume_events(project: Project, volume: str | None) -> list[dict[str, Any]]:
    return [e for e in read_events(project) if volume is None or e.get("volume") == volume]


def _event_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "count": len(events),
        "errors": sum(1 for e in events if e.get("kind") == "error"),
        "last_kind": _shown(events[-1].get("kind"), is_label) if events else None,
        "last_at": _shown(events[-1].get("ts"), _valid_timestamp) if events else None,
    }


def _still_running(project: Project, status: Status) -> bool | None:
    """Whether the command that wrote an at-work status still runs: a ``produce`` by its
    volume lock; another by its pid and when that process started (``pid_started``: a pid
    alone may belong to another program after a reboot; a start that was not recorded or
    cannot be read leaves the live pid's answer). None when the pid cannot be checked
    (another machine, no right to look at it)."""
    from fullcast.produce import ACTIVE_STATES, is_produce_step
    from fullcast.produce_state import VolumeLock

    if status.state not in ACTIVE_STATES:
        return None
    if is_produce_step(status.step) and status.volume:
        return VolumeLock(project.root, status.volume).holder_alive()
    if status.host != _machine() or type(status.pid) is not int or not 0 < status.pid < 2**31:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x100000, False, status.pid)
        if not handle:
            return False if ctypes.get_last_error() == 87 else None
        try:
            result = kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0)
            alive = {0: False, 258: True}.get(result)
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
        if alive is not True:
            return alive
    else:
        try:
            os.kill(status.pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return None
    # the pid is alive: the writer unless its start, recorded and read now, says another
    # process got its pid (after a reboot); a start that cannot be read keeps the pid's answer
    if status.pid_started is None:
        return True
    started = _process_started(status.pid)
    if started is None:
        return True
    return started == status.pid_started


def collect_status(project: Project, volume: str | None = None) -> dict[str, Any]:
    status = read_status(project)
    if volume is not None and status is not None and status.volume != volume:
        status = None
    names = project.volumes() if volume is None else [volume]
    events = _volume_events(project, volume)
    shown = None
    if status is not None:
        shown = {**asdict(status), "running": _still_running(project, status)}
        shown.pop("host")
        shown.pop("pid")
        shown.pop("pid_started")
    return {
        "project": {
            "title": project.title,
            "author": project.author,
            "language": project.language,
            "read_up_to": project.read_up_to,
        },
        "control": read_control(project),
        "volumes": [{"name": n, "restricted": project.is_restricted(n)} for n in names],
        "status": shown,
        "events": _event_summary(events),
        "takes": summarize_takes(events),
    }


def format_status(data: Mapping[str, Any]) -> str:
    meta = data["project"]
    lines = [
        f"{meta['title']} ({meta['language']})" + (f", {meta['author']}" if meta["author"] else "")
    ]
    boundary = meta["read_up_to"]
    lines.append(
        f"Read up to: {boundary}" if boundary else "Read up to: not set, nothing restricted"
    )
    lines.append(f"Control: {data['control']}")
    for vol in data["volumes"]:
        lines.append(f"Volume {vol['name']}" + (" (restricted)" if vol["restricted"] else ""))
    status = data["status"]
    if status is None:
        lines.append("Activity: none recorded")
    else:
        where = f" on {status['volume']}" if status["volume"] else ""
        step = f", step {status['step']}" if status["step"] else ""
        lines.append(
            f"Activity: {status['state']}{where}{step}, {status['done']}/{status['total']} done, "
            f"{status['retakes']} retakes, {status['errors']} errors "
            f"(updated {status['updated_at'] or UNKNOWN})"
        )
        if status.get("guard") == "blind":
            lines.append("  the GPU guard cannot see the GPU's activity (event guard_blind)")
        if status.get("running") is False:
            lines.append(
                f"  the run that wrote it is no longer running (killed or crashed): "
                f"fullcast produce {status['volume']} resumes it"
            )
    events = data["events"]
    noun = "error" if events["errors"] == 1 else "errors"
    if data.get("takes"):
        lines.append(format_takes(data["takes"]))
    lines.append(f"Log: {events['count']} events, {events['errors']} {noun}")
    if events["last_kind"]:
        lines.append(f"Last event: {events['last_kind']} at {events['last_at']}")
    return "\n".join(lines)


def _run_status(args: argparse.Namespace) -> int:
    project = Project.load(args.project) if args.project else Project.find()
    data = collect_status(project, args.volume)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else format_status(data))
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast status``."""
    parser = subparsers.add_parser("status", help="show where a work or volume stands")
    parser.add_argument("volume", nargs="?", help="a volume such as vol03 (default: all)")
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.set_defaults(handler=_run_status)
