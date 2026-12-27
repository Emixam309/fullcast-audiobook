"""The machine's own settings: one file per user, beside the per-user GPU lock.

What belongs to the machine rather than to a project lives here: the GPU guard (its switch,
its thresholds, two lists of process names), the folder of the voice bank
(``fullcast.casting.bank``) and, on Windows, the folder of the engine that runs without Docker
(``fullcast.native``). Every project of the user shares it.

The file is read at every check by running productions and written by ``fullcast guard
on|off``, ``fullcast engine install``, ``fullcast bank folder`` and the review page, so:

- **writes are atomic** (a temp file in the same folder, then a replace), and keep the keys
  the writer does not know; a file that exists but cannot be read (it does not parse, it is
  no JSON object, it stays held by another program) is never written over: the switch
  refuses (``MachineSettingsError``) with the file and what to do;
- **reads are tolerant**: a missing, half-written or wrong file, or one wrong value, gives
  the default for what cannot be read, never an error in the middle of a night's work; a
  file that cannot be read says so (``GuardSettings.unreadable``), for ``fullcast guard
  status`` and the page to say that the defaults are in force.

The switch has three states: never set (``None``), on, off. While it was never set, a
project's ``[gpu] pause_for_games = true`` still turns the guard on for that project's runs;
once the owner sets it, it wins over every project.

Format (JSON, every key optional)::

    {"guard": {"enabled": true, "interval_seconds": 3, "busy_percent": 25,
               "busy_memory_gb": 1.5, "busy_memory_percent": 5, "busy_readings": 3,
               "clear_seconds": 120, "ignore": [], "always_busy": []},
     "engine": {"folder": "D:/fullcast-engine"},
     "voice_bank": {"folder": "D:/voice-bank"}}
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.spoilers import FullcastError, atomic_write_text

SETTINGS_NAME = "machine.json"

# -- the rule's defaults, each from a measurement on one Windows 11 machine (NVIDIA card) ----

# One reading every 3 s: a reading costs about 20 ms of wall time (PDH about 2 ms, the
# snapshot of the process names the rest), and 1 to 2 s for the first one after opening.
INTERVAL_SECONDS = 3.0
# Busy at 25 % of "3D": the highest non-game process measured was a browser playing a video,
# 9.1 % (the compositor, 3.4 %, is left out anyway).
BUSY_PERCENT = 25.0
# ...or 1.5 GB of dedicated memory: the most a non-game process held was 0.70 GB (a browser
# playing a video); the compositor holds about 1 GB but is left out.
BUSY_MEMORY_GB = 1.5
# ...together with at least 5 % of "3D", so that an idle program holding memory is not a game.
BUSY_MEMORY_PERCENT = 5.0
# 3 readings in a row: single samples of 264 % and 171 % were read for a process at rest.
BUSY_READINGS = 3
# Work resumes after 120 s without a busy reading: the resume delay of the old game pause.
CLEAR_SECONDS = 120.0


def state_dir() -> Path:
    """The per-user folder of the GPU lock and of the machine's settings."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "fullcast"


def settings_path() -> Path:
    return state_dir() / SETTINGS_NAME


@dataclass(frozen=True)
class GuardRule:
    """When the GPU counts as busy (see ``fullcast.gpu_activity.Guard``)."""

    interval: float = INTERVAL_SECONDS
    busy_percent: float = BUSY_PERCENT
    busy_memory_gb: float = BUSY_MEMORY_GB
    busy_memory_percent: float = BUSY_MEMORY_PERCENT
    busy_readings: int = BUSY_READINGS
    clear_seconds: float = CLEAR_SECONDS
    # process names never counted, and names counted as busy while they run (lowercase)
    ignore: tuple[str, ...] = ()
    always_busy: tuple[str, ...] = ()


@dataclass(frozen=True)
class GuardSettings:
    """The guard's part of the machine's settings. ``enabled`` None: never set.
    ``unreadable``: why the file, which exists, could not be read (then every value is the
    default); None when it was read or is absent."""

    enabled: bool | None = None
    rule: GuardRule = field(default_factory=GuardRule)
    unreadable: str | None = None


class MachineSettingsError(FullcastError):
    """The machine's settings file exists but cannot be read: nothing is written over it."""


class MachineSettingsUnwritable(MachineSettingsError):
    """The machine's settings file cannot be written (read-only, refused): nothing changed."""


# key in the file -> (field of GuardRule, smallest, largest value allowed). Out of range is
# read as the default: an interval near 0 would turn the wait into a busy loop, a busy
# threshold of 0 % would pause for ever.
_NUMBERS = {
    "interval_seconds": ("interval", 1.0, 60.0),
    "busy_percent": ("busy_percent", 1.0, 100.0),
    "busy_memory_gb": ("busy_memory_gb", 0.1, 1000.0),
    "busy_memory_percent": ("busy_memory_percent", 0.0, 100.0),
    "clear_seconds": ("clear_seconds", 0.0, 86400.0),
}
BUSY_READINGS_RANGE = (1, 100)


# A sharing violation while another writer replaces the file (Windows): tried again for
# about a second in all before the file is said to be unreadable.
READ_ATTEMPTS = 12


def _read_raw(path: Path) -> tuple[dict[str, Any], str | None]:
    """The file's object ({} when absent), and why it could not be read (None when read or
    absent). Never raises."""
    for attempt in range(READ_ATTEMPTS):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}, None
        except PermissionError:  # being replaced right now on Windows
            time.sleep(0.015 * (attempt + 1))
            continue
        except ValueError:
            return {}, "it is not valid JSON"
        except OSError:
            return {}, "it cannot be opened"
        if not isinstance(data, dict):
            return {}, "it is not a JSON object"
        return data, None
    return {}, "another program keeps it open"


def _names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(v.strip().lower() for v in value if isinstance(v, str) and v.strip())


def _rule(table: dict[str, Any]) -> GuardRule:
    values: dict[str, Any] = {}
    for key, (name, low, high) in _NUMBERS.items():
        value = table.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool) and low <= value <= high:
            values[name] = float(value)
    readings = table.get("busy_readings")
    low, high = BUSY_READINGS_RANGE
    if isinstance(readings, int) and not isinstance(readings, bool) and low <= readings <= high:
        values["busy_readings"] = readings
    return GuardRule(
        **values, ignore=_names(table.get("ignore")), always_busy=_names(table.get("always_busy"))
    )


def guard_settings(path: Path | None = None) -> GuardSettings:
    """The guard's settings as the file says, defaults for whatever it does not say."""
    raw, problem = _read_raw(path or settings_path())
    table = raw.get("guard")
    if not isinstance(table, dict):
        return GuardSettings(unreadable=problem)
    enabled = table.get("enabled")
    return GuardSettings(enabled if isinstance(enabled, bool) else None, _rule(table))


def guard_enabled(path: Path | None = None) -> bool | None:
    """The machine's switch: True, False, or None when it was never set."""
    return guard_settings(path).enabled


def set_guard(enabled: bool, path: Path | None = None) -> Path:
    """Set the machine's switch; every other key of the file is kept. Returns the file.
    Raises ``MachineSettingsError`` for a file that exists but cannot be read: writing would
    lose what it holds (the owner's thresholds and lists)."""
    target = path or settings_path()
    raw, problem = _read_raw(target)
    if problem is not None:
        state = "on" if enabled else "off"
        raise MachineSettingsError(
            "{path}: the machine's settings file cannot be read (" + problem + "); nothing "
            "was written. Correct the file (or delete it to start from the defaults), then "
            f"turn the guard {state} again.",
            path=target,
        )
    table = raw.get("guard")
    raw["guard"] = {**(table if isinstance(table, dict) else {}), "enabled": bool(enabled)}
    try:
        atomic_write_text(target, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    except OSError as error:
        raise MachineSettingsUnwritable(
            "{path}: the machine's settings file cannot be written ("
            + type(error).__name__
            + "); the switch is unchanged. Make the file writable, then turn the guard "
            + ("on" if enabled else "off")
            + " again.",
            path=target,
        ) from None
    return target


def _folder(section: str, path: Path | None) -> Path | None:
    table = _read_raw(path or settings_path())[0].get(section)
    folder = table.get("folder") if isinstance(table, dict) else None
    return Path(folder) if isinstance(folder, str) and folder.strip() else None


def _set_folder(section: str, folder: Path, path: Path | None, command: str) -> Path:
    """Name the folder of ``section``; every other key of the file is kept. Returns the file."""
    target = path or settings_path()
    raw, problem = _read_raw(target)
    if problem is not None:
        raise MachineSettingsError(
            "{path}: the machine's settings file cannot be read (" + problem + "); nothing "
            "was written. Correct the file (or delete it to start from the defaults), then "
            f"run {command} again.",
            path=target,
        )
    table = raw.get(section)
    raw[section] = {**(table if isinstance(table, dict) else {}), "folder": folder.as_posix()}
    try:
        atomic_write_text(target, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    except OSError as error:
        raise MachineSettingsUnwritable(
            "{path}: the machine's settings file cannot be written ("
            + type(error).__name__
            + f"). Make the file writable, then run {command} again.",
            path=target,
        ) from None
    return target


def engine_folder(path: Path | None = None) -> Path | None:
    """The folder of the engine that runs on Windows without Docker, None if none is named."""
    return _folder("engine", path)


def set_engine_folder(folder: Path, path: Path | None = None) -> Path:
    """Name the engine's folder. Returns the settings file."""
    return _set_folder("engine", folder, path, "fullcast engine install")


def bank_folder(path: Path | None = None) -> Path | None:
    """The folder of the voice bank (``fullcast.casting.bank``), None if none is named."""
    return _folder("voice_bank", path)


def set_bank_folder(folder: Path, path: Path | None = None) -> Path:
    """Name the voice bank's folder. Returns the settings file."""
    return _set_folder("voice_bank", folder, path, "fullcast bank folder")
