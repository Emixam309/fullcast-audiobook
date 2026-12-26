"""The GPU guard: pause the work while another program uses the GPU, from measured activity.

Probes
------
A probe gives a ``Reading``: per process, its name, pid, kind of use, percent of use and
dedicated memory on the NVIDIA card, or "cannot see" with a reason. The engine's own use is
kept apart (``Reading.own``) and never counted.

- **Windows** (``WindowsProbe``): the performance counters ``\\GPU Engine(*)\\Utilization
  Percentage`` and ``\\GPU Process Memory(*)\\Dedicated Usage``, read through PDH with
  ``ctypes``; the query is opened once and kept open, reopened every hour and after a
  failure. A reading costs about 20 ms (PDH about 2 ms, the snapshot of the process names the
  rest), 1 to 2 s for the first one. Instance names carry the pid, the adapter's luid and the engine
  type. Only NVIDIA adapters count: their luids come from DXGI (every adapter whose vendor
  id is NVIDIA's, so two NVIDIA cards both count). CUDA work shows as engine type ``3D``
  there; the other engine types (video decoding, copies...) are ignored. Process names come
  from a Toolhelp snapshot, which names protected processes too. Our engine shows as
  ``vmwp.exe`` in Docker (the WSL2 virtual machine), and as ``fullcast-engine.exe`` without it
  (``fullcast.native`` gives it that name): those are ``own``. Without the names, our
  engine could not be told apart: the probe then cannot see (``probe_failed``).
- **Linux** (``LinuxProbe``, never run on real hardware): ``nvidia-smi pmon -c 1 -s um``
  gives per process (host pids) the SM use and the memory; a process in a container
  (``/proc/<pid>/cgroup``) is ``own``. A control group that cannot be read (``/proc``
  mounted ``hidepid``) makes the probe blind: our engine could not be told apart.
- Elsewhere (``NoProbe``): cannot see.

The rule
--------
``Guard.update(reading, now)`` says ``clear``, ``busy`` or ``blind``. A reading is busy when
one counted process uses the GPU above the thresholds (``machine.GuardRule``, with the
measurements behind each default), or when a process named in ``always_busy`` runs. The
guard turns busy after ``busy_readings`` busy readings in a row and clear again after
``clear_seconds`` without one: no flapping, and no decision on one sample. Left out: the
desktop's compositor and system processes (``LEFT_OUT``) and the names in ``ignore``. When
the probe cannot see, the guard says ``blind`` and never pauses for it.

``Monitor`` joins a probe, a guard and the machine's switch (read at every reading, see
``fullcast.machine``) for a worker session.
"""

from __future__ import annotations

import argparse
import locale
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Protocol

from fullcast import machine
from fullcast.machine import GuardRule, GuardSettings
from fullcast.project import GpuSettings
from fullcast.spoilers import FullcastError

GB = 1_000_000_000
# Never counted: the compositor (up to 3.4 % and 1 GB on a plain desktop), the System
# process and csrss on Windows, the display servers on Linux. Our own engine (OWN) is kept
# apart by the probe, and listed here as well.
OWN = frozenset({"vmwp.exe", "fullcast-engine.exe"})  # the WSL2 virtual machine, fullcast.native
LEFT_OUT = OWN | frozenset(
    {"dwm.exe", "csrss.exe", "system", "xorg", "xwayland", "gnome-shell",
     "kwin_wayland", "kwin_x11"}
)  # fmt: skip
SYSTEM_PID = 4  # the System process on Windows: copies of our own model weights land there
# Each process is capped at 100 %: right after its instances appear, a process at rest
# was read at 264 % and 171 % once.
MAX_PERCENT = 100.0
# Engine type that carries games and CUDA work on the NVIDIA adapter (there is no Cuda or
# Compute engine type there).
ENGINE_TYPE = "3D"
# The PDH query is reopened every hour as a precaution (a run of hours was never measured).
REOPEN_SECONDS = 3600.0
# After a failure, or once the NVIDIA adapter is lost, the query (DXGI, PDH and a 1 s wait)
# is opened again at most once a minute: a failure that lasts never slows the work for long.
RETRY_SECONDS = 60.0


def bare(name: str) -> str:
    """A program name for comparison: lowercase, without ``.exe`` (``Game.EXE`` = ``game``)."""
    name = name.strip().lower()
    return name[:-4] if name.endswith(".exe") else name


_LEFT_OUT_BARE = frozenset(bare(n) for n in LEFT_OUT)


@dataclass(frozen=True)
class ProcessUse:
    """One process on the NVIDIA card. ``memory`` in bytes; ``kind``: 3D (Windows), C or G
    (Linux: compute or graphics), running (named in ``always_busy``)."""

    name: str
    pid: int
    kind: str
    percent: float
    memory: int

    def describe(self) -> str:
        return f"{self.name} {self.percent:.1f} % {self.memory / GB:.2f} GB"


@dataclass(frozen=True)
class Reading:
    """What a probe saw. ``blind``: a reason code when it could not see (then ``message``)."""

    processes: tuple[ProcessUse, ...] = ()
    own: tuple[ProcessUse, ...] = ()
    running: frozenset[str] = frozenset()  # lowercase names of every running process
    blind: str | None = None
    message: str = ""

    @classmethod
    def cannot_see(
        cls, reason: str, message: str, running: frozenset[str] = frozenset()
    ) -> Reading:
        return cls(running=running, blind=reason, message=message)


class Probe(Protocol):
    def read(self) -> Reading: ...


class ProbeBlind(Exception):
    """The probe cannot see: ``reason`` is a short code, ``message`` says why. ``keep_open``:
    the counters themselves were read; the query need not be opened again."""

    def __init__(self, reason: str, message: str, *, keep_open: bool = False) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.keep_open = keep_open


# -- Windows -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CounterSample:
    """One collection of the counters: instance name -> value, and what names them."""

    engine: Mapping[str, float]  # \GPU Engine(*)\Utilization Percentage
    memory: Mapping[str, float]  # \GPU Process Memory(*)\Dedicated Usage, bytes
    names: Mapping[int, str]  # pid -> program name (Toolhelp)
    nvidia: frozenset[tuple[int, int]]  # luids (high, low) of the NVIDIA adapters


_INSTANCE_RE = re.compile(
    r"pid_(\d+)_luid_(0x[0-9a-fA-F]+)_(0x[0-9a-fA-F]+)_phys_\d+(?:_eng_\d+_engtype_(.+))?"
)


def _instance(name: str) -> tuple[int, tuple[int, int], str | None] | None:
    match = _INSTANCE_RE.fullmatch(name)
    if not match:
        return None
    pid, high, low, kind = match.groups()
    return int(pid), (int(high, 16), int(low, 16)), kind


class WindowsProbe:
    """Readings from the Windows GPU counters. ``reader`` (tests): gives ``CounterSample``s."""

    OWN = OWN

    def __init__(self, reader: Any = None) -> None:
        self._reader = reader

    def read(self) -> Reading:
        if self._reader is None:
            self._reader = PdhReader()
        try:
            rows = self._reader.sample()
            reading = parse_counters(rows, self.OWN)
        except ProbeBlind as blind:
            if not blind.keep_open:
                self.close()  # opened again at a later reading
            return Reading.cannot_see(blind.reason, blind.message, _running_names())
        except Exception as error:  # noqa: BLE001 - a probe never stops the work
            self.close()
            message = f"reading the GPU counters failed: {type(error).__name__}: {error}"
            return Reading.cannot_see("probe_failed", message, _running_names())
        if reading.blind in ("nothing_on_adapter", "no_nvidia_adapter"):
            # the adapter's luid may have changed (a driver reset): open again, with the
            # luids asked anew, after the back-off
            lost = getattr(self._reader, "lost", None)
            if lost is not None:
                lost(ProbeBlind(reading.blind, reading.message))
        return reading

    def close(self) -> None:
        """Close the counters; the next reading opens them again."""
        if self._reader is not None:
            self._reader.close()


def parse_counters(rows: CounterSample, own: frozenset[str]) -> Reading:
    running = frozenset(n.lower() for n in rows.names.values())
    if not rows.nvidia:
        return Reading.cannot_see("no_nvidia_adapter", "no NVIDIA adapter was found", running)
    percent: dict[int, float] = {}
    memory: dict[int, float] = {}
    seen = False
    for name, value in rows.engine.items():
        parsed = _instance(name)
        if parsed is None or parsed[1] not in rows.nvidia:
            continue
        seen = True
        pid, _, kind = parsed
        percent.setdefault(pid, 0.0)
        if kind == ENGINE_TYPE and value > 0:
            percent[pid] += value
    for name, value in rows.memory.items():
        parsed = _instance(name)
        if parsed is None or parsed[1] not in rows.nvidia or parsed[2] is not None:
            continue
        seen = True
        memory[parsed[0]] = memory.get(parsed[0], 0.0) + max(value, 0.0)
        percent.setdefault(parsed[0], 0.0)
    if not seen:
        message = "nothing shows on the NVIDIA adapter in the GPU counters"
        return Reading.cannot_see("nothing_on_adapter", message, running)
    counted, ours = [], []
    for pid in sorted(percent):
        name = rows.names.get(pid) or f"pid {pid}"
        use = ProcessUse(
            name, pid, ENGINE_TYPE, min(percent[pid], MAX_PERCENT), int(memory.get(pid, 0.0))
        )
        (ours if name.lower() in own else counted).append(use)
    return Reading(tuple(counted), tuple(ours), running)


class PdhReader:
    """The counters through PDH (``pdh.dll``), DXGI for the NVIDIA luids, Toolhelp for names.

    Windows only; imported lazily. Raises ``ProbeBlind`` when it cannot read.
    """

    COUNTERS = (
        r"\GPU Engine(*)\Utilization Percentage",
        r"\GPU Process Memory(*)\Dedicated Usage",
    )
    NO_OBJECT = 0xC0000BB8  # PDH_CSTATUS_NO_OBJECT: the counter set does not exist
    # PDH_CSTATUS_INVALID_DATA: this collection cannot be compared with the one before, seen each
    # time our engine starts without Docker (its processes come onto the card)
    INVALID_DATA = 0xC0000BBA

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        win: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._clock = clock
        self._win = win  # fullcast._win_gpu, or a stand-in in tests
        self._sleep = sleep
        self._query: Any = None
        self._counters: list[Any] = []
        self._opened = 0.0
        self._nvidia: frozenset[tuple[int, int]] = frozenset()
        self._failure: ProbeBlind | None = None  # the last failure, said until a retry
        self._failed_at = 0.0

    def _module(self) -> Any:
        if self._win is None:
            from fullcast import _win_gpu

            self._win = _win_gpu
        return self._win

    def sample(self) -> CounterSample:
        win = self._module()
        now = self._clock()
        if self._query is not None and now - self._opened > REOPEN_SECONDS:
            self.close()
        if self._query is None:
            if self._failure is not None and now - self._failed_at < RETRY_SECONDS:
                raise ProbeBlind(self._failure.reason, self._failure.message)
            try:
                self._open(win)
            except ProbeBlind as blind:
                self.lost(blind)
                raise
            except Exception as error:  # noqa: BLE001 - pdh.dll missing, a ctypes error...
                blind = ProbeBlind("probe_failed", f"the GPU counters cannot be opened: {error}")
                self.lost(blind)
                raise blind from error
            self._failure = None
        try:
            try:
                engine, memory = self._collected(win)
            except win.PdhError as error:
                if error.status != self.INVALID_DATA:
                    raise
                self._sleep(1.0)
                engine, memory = self._collected(win)
        except Exception as error:  # noqa: BLE001
            blind = ProbeBlind("probe_failed", f"reading the GPU counters failed: {error}")
            self.lost(blind)
            raise blind from error
        try:
            names = win.process_names()
        except Exception as error:  # noqa: BLE001
            # without names our own engine would count as another program
            message = f"the names of the processes cannot be read: {error}"
            raise ProbeBlind("probe_failed", message, keep_open=True) from error
        return CounterSample(engine, memory, names, self._nvidia)

    def _collected(self, win: Any) -> list[dict[str, float]]:
        win.collect(self._query)
        return [win.read_array(counter) for counter in self._counters]

    def lost(self, blind: ProbeBlind) -> None:
        """Close the query; it is opened again (luids asked anew) after ``RETRY_SECONDS``,
        and ``blind`` is what the readings say until then."""
        self.close()
        self._failure, self._failed_at = blind, self._clock()

    def _open(self, win: Any) -> None:
        try:
            self._nvidia = frozenset(win.nvidia_luids())
        except OSError:
            self._nvidia = frozenset()
        try:
            query, counters = win.open_query(self.COUNTERS)
        except win.PdhError as error:
            if error.status == self.NO_OBJECT:
                message = f"the GPU performance counters are missing (0x{error.status:08X})"
                raise ProbeBlind("no_counters", message) from error
            message = f"the GPU counters cannot be opened (0x{error.status:08X})"
            raise ProbeBlind("probe_failed", message) from error
        self._query, self._counters, self._opened = query, counters, self._clock()
        win.collect(query)  # a failure here closes the query (``sample``)
        self._sleep(1.0)  # a percentage needs two collections some time apart

    def close(self) -> None:
        query, self._query, self._counters = self._query, None, []
        if query is not None:
            try:
                self._module().close_query(query)
            except Exception:  # noqa: BLE001 - closing never fails a reading
                pass


def _running_names() -> frozenset[str]:
    if sys.platform != "win32":
        return frozenset()
    from fullcast import _win_gpu

    try:
        return frozenset(n.lower() for n in _win_gpu.process_names().values())
    except Exception:  # noqa: BLE001
        return frozenset()


# -- Linux (not run on real hardware) ----------------------------------------------------------

Runner = Callable[..., Any]
CONTAINER_MARKS = ("docker", "containerd", "libpod", "kubepods")


def _output(run: Runner, argv: list[str]) -> str | None:
    """A tool's output as text, or None when it cannot run. Never raises."""
    try:
        result = run(argv, capture_output=True, timeout=15)
    except FileNotFoundError:
        return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    data = result.stdout or b""
    if isinstance(data, str):
        return data
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def _read_proc(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _cgroup(pid: int, *, read: Callable[[str], str] = _read_proc) -> str | None:
    """The control groups of a process ``nvidia-smi`` has just listed; None when they cannot
    be read. A file that is not there counts as "cannot be read" too: under ``hidepid=2``
    another user's process is invisible in /proc (our engine's, run by the container's
    user), and taking it for a process that ended would count our engine as another program;
    a process that really ended costs one blind reading."""
    try:
        return read(f"/proc/{pid}/cgroup")
    except OSError:
        return None


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return 0.0  # "-": no sample


class LinuxProbe:
    """Readings from ``nvidia-smi pmon`` (host pids); container processes are ``own``."""

    def __init__(
        self, *, run: Runner = subprocess.run, cgroup: Callable[[int], str | None] = _cgroup
    ):
        self._run = run
        self._cgroup = cgroup

    def read(self) -> Reading:
        names = _output(self._run, ["ps", "-eo", "comm="]) or ""
        running = frozenset(n.strip().lower() for n in names.splitlines() if n.strip())
        text = _output(self._run, ["nvidia-smi", "pmon", "-c", "1", "-s", "um"])
        if text is None:
            return Reading.cannot_see("no_nvidia_smi", "nvidia-smi was not found", running)
        lines = text.splitlines()
        header = next((ln.lstrip("#").split() for ln in lines if ln.startswith("#")), None)
        needed = ("pid", "type", "sm", "fb", "command")
        if header is None or not all(n in header for n in needed):
            return Reading.cannot_see("probe_failed", "nvidia-smi pmon gave no table", running)
        at = {n: header.index(n) for n in needed}
        use: dict[int, list[Any]] = {}
        for line in lines:
            if line.startswith("#"):
                continue
            cells = line.split()
            if len(cells) <= at["command"] or not cells[at["pid"]].isdigit():
                continue
            pid = int(cells[at["pid"]])
            name = " ".join(cells[at["command"] :])
            entry = use.setdefault(pid, [name, cells[at["type"]], 0.0, 0.0])
            entry[2] += _number(cells[at["sm"]])
            entry[3] += _number(cells[at["fb"]]) * 1024**2
        counted, ours = [], []
        for pid, (name, kind, percent, memory) in sorted(use.items()):
            process = ProcessUse(name, pid, kind, min(percent, MAX_PERCENT), int(memory))
            group = self._cgroup(pid)
            if group is None:  # our engine could not be told apart from another program
                message = f"the control group of process {pid} cannot be read"
                return Reading.cannot_see("probe_failed", message, running)
            (ours if any(m in group for m in CONTAINER_MARKS) else counted).append(process)
        return Reading(tuple(counted), tuple(ours), running)


class NoProbe:
    def __init__(self, message: str = "no GPU probe for this system") -> None:
        self.message = message

    def read(self) -> Reading:
        return Reading.cannot_see("no_probe", self.message)


_DEFAULT: Probe | None = None


def default_probe() -> Probe:
    """The probe of this system, made once per process."""
    global _DEFAULT
    if _DEFAULT is None:
        if sys.platform == "win32":
            _DEFAULT = WindowsProbe()
        elif sys.platform.startswith("linux"):
            _DEFAULT = LinuxProbe()
        else:
            _DEFAULT = NoProbe()
    return _DEFAULT


def probe() -> Reading:
    """One reading of this system's GPU."""
    return default_probe().read()


# -- the rule ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """``state``: clear, busy, blind, or off (the guard is not on for this run).

    ``process``: what made it busy (or the busiest one); ``reason``: why it is blind."""

    state: str
    process: ProcessUse | None = None
    reason: str | None = None
    message: str = ""


def counted(process: ProcessUse, rule: GuardRule) -> bool:
    name = bare(process.name)
    ignored = {bare(n) for n in rule.ignore}
    return process.pid != SYSTEM_PID and name not in _LEFT_OUT_BARE and name not in ignored


def busy_process(reading: Reading, rule: GuardRule) -> ProcessUse | None:
    """The process that makes this one reading busy, or None."""
    running = {bare(n): n for n in reading.running}
    for name in rule.always_busy:
        if bare(name) in running:
            return ProcessUse(running[bare(name)], 0, "running", 0.0, 0)
    hits = [
        p
        for p in reading.processes
        if counted(p, rule)
        and (
            p.percent >= rule.busy_percent
            or (p.memory >= rule.busy_memory_gb * GB and p.percent >= rule.busy_memory_percent)
        )
    ]
    return max(hits, key=lambda p: (p.percent, p.memory), default=None)


class Guard:
    """The rule's state over successive readings. See the module docstring."""

    def __init__(self, rule: GuardRule) -> None:
        self.rule = rule
        self.streak = 0  # busy readings in a row
        self.busy = False
        self._last_busy = 0.0
        self._culprit: ProcessUse | None = None

    def reset(self) -> None:
        self.streak, self.busy, self._culprit = 0, False, None

    def update(self, reading: Reading, now: float) -> Decision:
        hit = busy_process(reading, self.rule)
        self.streak = self.streak + 1 if hit else 0
        if hit and (self.busy or self.streak >= self.rule.busy_readings):
            self.busy, self._last_busy, self._culprit = True, now, hit
        elif self.busy and not hit and now - self._last_busy >= self.rule.clear_seconds:
            self.busy, self._culprit = False, None
        if self.busy:
            return Decision("busy", self._culprit)
        if reading.blind:
            return Decision("blind", reason=reading.blind, message=reading.message)
        return Decision("clear", hit)


def legacy_notice(gpu: GpuSettings) -> str | None:
    """What a project's superseded ``[gpu]`` keys still do, or None when it has none."""
    if not gpu.pause_for_games and not gpu.games:
        return None
    text = (
        "[gpu] pause_for_games and games in project.toml are superseded by the machine's GPU "
        "guard (fullcast guard on|off). While that switch was never set, pause_for_games = "
        "true still turns the guard on for this project's runs; once set, the switch wins."
    )
    if gpu.games:
        text += (
            f" This project still carries an old list of program names (games: "
            f"{', '.join(gpu.games)}): while the guard is on, each of them pauses this "
            "project's work as long as it runs, whatever it uses of the GPU. To stop that, "
            "remove the games line from [gpu] in project.toml."
        )
    return text + " While the guard is off, nothing pauses, that list included."


def guard_active(settings: GuardSettings, gpu: GpuSettings) -> bool:
    """Whether the guard is on for a run of a project: the machine's switch once set, else
    the project's old ``pause_for_games``. A settings file that exists but cannot be read is
    not "never set": until it is fixed, the guard is on with the default rule."""
    if settings.unreadable is not None:
        return True
    return settings.enabled if settings.enabled is not None else gpu.pause_for_games


def unreadable_settings_line(settings: GuardSettings, path: Path) -> str | None:
    """The one line a run prints when the machine's settings file cannot be read."""
    if settings.unreadable is None:
        return None
    return (
        f"{path}: the machine's settings file cannot be read ({settings.unreadable}): until "
        "it is corrected (or deleted), the guard is on with its default rule"
    )


def effective_rule(settings: GuardSettings, gpu: GpuSettings) -> GuardRule:
    """The rule a run of a project applies: the machine's, with the project's old ``games``
    as names always busy. The page and ``fullcast guard`` show this one."""
    names = settings.rule.always_busy
    known = {bare(n) for n in names}
    extra: list[str] = []
    for game in gpu.games:
        if bare(game) not in known:
            known.add(bare(game))
            extra.append(game.lower())
    return replace(settings.rule, always_busy=names + tuple(extra))


class Monitor:
    """The guard of one run: the machine's switch, a probe and the rule, read every
    ``interval`` seconds (``poll``)."""

    def __init__(
        self,
        gpu: GpuSettings,
        *,
        probe: Probe | None = None,
        settings: Callable[[], GuardSettings] | None = None,
    ) -> None:
        self.gpu = gpu
        self._probe = probe
        self._settings = settings or (lambda: machine.guard_settings())
        self.guard = Guard(GuardRule())
        self.decision = Decision("off")
        self.active = False
        self._next = float("-inf")
        self._last: float | None = None

    @property
    def interval(self) -> float:
        return self.guard.rule.interval

    def poll(self, now: float, *, force: bool = False) -> Decision:
        """The guard's decision: a new reading once ``interval`` has passed (or ``force``),
        the last decision otherwise."""
        if not force and now < self._next:
            return self.decision
        settings = self._settings()
        self.guard.rule = effective_rule(settings, self.gpu)
        self._next = now + self.interval
        self.active = guard_active(settings, self.gpu)
        if not self.active:
            self.guard.reset()
            self._last = None
            self.decision = Decision("off")
            return self.decision
        if self._probe is None:
            self._probe = default_probe()
        try:
            reading = self._probe.read()
        except Exception as error:  # noqa: BLE001 - the guard never stops the work
            message = f"the GPU probe failed: {type(error).__name__}: {error}"
            reading = Reading.cannot_see("probe_failed", message)
        self.decision = self.guard.update(reading, now)
        self._last = now
        return self.decision

    def settled(self, now: float) -> bool:
        """Whether the last decision can be trusted to start work: a recent reading and no
        busy streak waiting for its confirmation."""
        if self._last is None or now - self._last > 2 * self.interval:
            return False
        return self.guard.busy or self.guard.streak == 0


# -- fullcast guard ------------------------------------------------------------------------------


def _shown(process: ProcessUse, rule: GuardRule) -> str:
    return process.describe() + ("" if counted(process, rule) else " (left out)")


def format_reading(reading: Reading, decision: Decision, rule: GuardRule) -> str:
    stamp = time.strftime("%H:%M:%S")
    if reading.blind and decision.state != "busy":
        return f"{stamp}  {decision.state:5}  cannot see: {reading.message}"
    shown = sorted(
        (p for p in reading.processes if p.percent >= 0.5 or p.memory >= 100_000_000),
        key=lambda p: (-p.percent, -p.memory),
    )
    parts = [_shown(p, rule) for p in shown[:8]]
    if len(shown) > 8:
        parts.append(f"{len(shown) - 8} more")
    own = sum(p.percent for p in reading.own), sum(p.memory for p in reading.own)
    engine = f"engine {min(own[0], MAX_PERCENT):.1f} % {own[1] / GB:.2f} GB"
    return f"{stamp}  {decision.state:5}  " + " | ".join([*parts, engine])


def watch(
    probe: Probe,
    rule: GuardRule,
    *,
    seconds: float | None = None,
    out: IO[str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Print each reading and the rule's decision, every ``rule.interval`` seconds."""
    out = out or sys.stdout
    guard = Guard(rule)
    start: float | None = None
    while True:
        now = clock()
        start = now if start is None else start
        reading = probe.read()
        print(format_reading(reading, guard.update(reading, now), rule), file=out, flush=True)
        if seconds is not None and now - start + rule.interval > seconds:
            return
        sleep(rule.interval)


def _switch_text(settings: GuardSettings) -> str:
    if settings.unreadable is not None:
        return "on with its default rule, until the settings file below can be read"
    enabled = settings.enabled
    if enabled is None:
        return "never set (a project with [gpu] pause_for_games = true is guarded)"
    return "on" if enabled else "off"


def _project_of(args: argparse.Namespace) -> Any:
    """The project named by ``--project`` (a wrong folder is said: ``FullcastError``), else
    the one of the current folder, if any."""
    from fullcast.project import Project

    if getattr(args, "project", None):
        return Project.load(args.project)
    try:
        return Project.find()
    except FullcastError:
        return None


def _unreadable_line(settings: GuardSettings) -> str | None:
    if settings.unreadable is None:
        return None
    return (
        f"the machine's settings file cannot be read ({settings.unreadable}): the guard is on "
        "with its default rule; correct or delete it"
    )


def _run_status(args: argparse.Namespace) -> int:
    settings = machine.guard_settings()
    project = _project_of(args)
    rule = effective_rule(settings, project.gpu if project is not None else GpuSettings())
    print(f"GPU guard: {_switch_text(settings)}")
    unreadable = _unreadable_line(settings)
    print(f"Settings: {machine.settings_path()}" + (f" ({unreadable})" if unreadable else ""))
    print(
        f"Busy: one process at {rule.busy_percent:g} % or more, or {rule.busy_memory_gb:g} GB "
        f"with {rule.busy_memory_percent:g} %, on {rule.busy_readings} readings in a row "
        f"({rule.interval:g} s apart); clear after {rule.clear_seconds:g} s"
    )
    if rule.ignore:
        print(f"Ignored: {', '.join(rule.ignore)}")
    if rule.always_busy:
        print(f"Always busy: {', '.join(rule.always_busy)}")
    reading = default_probe().read()
    print("Probe: " + (f"cannot see, {reading.message}" if reading.blind else "sees the GPU"))
    notice = legacy_notice(project.gpu) if project is not None else None
    if notice:
        print(f"Project {project.root}: {notice}")
    return 0


def _run_switch(args: argparse.Namespace) -> int:
    path = machine.set_guard(args.guard_command == "on")
    print(f"GPU guard {args.guard_command} for every project of this user ({path})")
    return 0


def _run_watch(args: argparse.Namespace) -> int:
    settings = machine.guard_settings()
    project = _project_of(args)
    gpu = project.gpu if project is not None else GpuSettings()
    for line in (_unreadable_line(settings), legacy_notice(gpu)):
        if line:
            print(f"note: {line}", flush=True)
    try:
        watch(default_probe(), effective_rule(settings, gpu), seconds=args.seconds)
    except KeyboardInterrupt:
        pass
    return 0


def _run_guard(args: argparse.Namespace) -> int:
    command = getattr(args, "guard_command", None)
    if command == "status":
        return _run_status(args)
    if command in ("on", "off"):
        return _run_switch(args)
    if command == "watch":
        return _run_watch(args)
    args.guard_parser.print_help()
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast guard``."""
    parser = subparsers.add_parser(
        "guard", help="the GPU guard: pause the work while another program uses the GPU"
    )
    commands = parser.add_subparsers(dest="guard_command", metavar="<guard command>")
    status = commands.add_parser("status", help="the switch, the thresholds, what the probe sees")
    status.add_argument("--project", help="also say what this project's [gpu] keys do")
    status.set_defaults(handler=_run_guard)
    for name, text in (("on", "turn the guard on"), ("off", "turn the guard off")):
        commands.add_parser(name, help=f"{text} for every project of this user").set_defaults(
            handler=_run_guard
        )
    watching = commands.add_parser("watch", help="print the readings live, to calibrate")
    watching.add_argument("--seconds", type=float, help="stop after this long (default: Ctrl+C)")
    watching.add_argument("--project", help="also apply this project's [gpu] games list")
    watching.set_defaults(handler=_run_guard)
    parser.set_defaults(handler=_run_guard, guard_parser=parser)
