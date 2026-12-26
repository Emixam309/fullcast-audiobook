"""The GPU guard on measured activity: probes (from recorded outputs), the rule, the switch."""

import io
import sys
from types import SimpleNamespace

import pytest

from fullcast import gpu_activity, machine
from fullcast.cli import main
from fullcast.gpu_activity import (
    CounterSample,
    Guard,
    LinuxProbe,
    Monitor,
    NoProbe,
    ProbeBlind,
    ProcessUse,
    Reading,
    WindowsProbe,
    legacy_notice,
    watch,
)
from fullcast.machine import GuardRule, GuardSettings
from fullcast.project import GpuSettings

GB = 1_000_000_000
NVIDIA = (0x0, 0x10EA5)
NV = "luid_0x00000000_0x00010EA5_phys_0"
IGPU = "luid_0x00000000_0x000121C5_phys_0"


def eng(pid, luid, k, kind):
    return f"pid_{pid}_{luid}_eng_{k}_engtype_{kind}"


def mem(pid, luid):
    return f"pid_{pid}_{luid}"


NAMES = {4: "System", 900: "csrss.exe", 2212: "dwm.exe", 38612: "vmwp.exe",
         5000: "firefox.exe", 6000: "Game.exe", 7000: "Mystify.scr"}  # fmt: skip


def sample(engine=None, memory=None, names=None, nvidia=(NVIDIA,)):
    return CounterSample(
        engine=engine or {}, memory=memory or {}, names=names or NAMES, nvidia=frozenset(nvidia)
    )


class Reader:
    """Recorded counter rows, one sample per read; an exception stands for a failure."""

    def __init__(self, *samples):
        self.samples = list(samples)
        self.closed = 0

    def sample(self):
        item = self.samples.pop(0) if len(self.samples) > 1 else self.samples[0]
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed += 1


DESKTOP = sample(
    engine={
        eng(2212, NV, 0, "3D"): 3.4,
        eng(5000, NV, 0, "3D"): 9.1,
        eng(5000, NV, 3, "VideoDecode"): 15.4,
        eng(7000, NV, 0, "3D"): 5.6,
        eng(38612, NV, 0, "3D"): 0.0,
        eng(4, NV, 1, "Copy"): 0.5,
    },
    memory={mem(2212, NV): 0.98 * GB, mem(5000, NV): 0.70 * GB, mem(7000, NV): 85e6,
            mem(38612, NV): 2e6, mem(4, NV): 4e6},
)  # fmt: skip


def by_name(reading):
    return {p.name: p for p in reading.processes}


# -- the Windows probe ---------------------------------------------------------------------------


def test_windows_probe_sums_3d_per_process_on_the_nvidia_adapter_only():
    rows = sample(
        engine={
            eng(6000, NV, 0, "3D"): 40.0,
            eng(6000, NV, 1, "3D"): 30.0,
            eng(6000, NV, 3, "VideoDecode"): 50.0,  # not 3D: left out
            eng(6000, IGPU, 0, "3D"): 90.0,  # another adapter: left out
            eng(2212, IGPU, 0, "3D"): 50.0,
        },
        memory={mem(6000, NV): 3.2 * GB, mem(6000, IGPU): 1 * GB, mem(2212, NV): 0.9 * GB},
    )
    reading = WindowsProbe(Reader(rows)).read()
    assert reading.blind is None
    game = by_name(reading)["Game.exe"]
    assert game == ProcessUse("Game.exe", 6000, "3D", 70.0, int(3.2 * GB))
    assert by_name(reading)["dwm.exe"].percent == 0.0
    assert "Game.exe".lower() in reading.running


def test_windows_probe_caps_a_process_at_100_percent_and_leaves_the_engine_out():
    rows = sample(
        engine={eng(38612, NV, 0, "3D"): 97.0, eng(6000, NV, 0, "3D"): 200.0,
                eng(6000, NV, 1, "3D"): 64.0},
        memory={mem(38612, NV): 9.63 * GB},
    )  # fmt: skip
    reading = WindowsProbe(Reader(rows)).read()
    assert by_name(reading)["Game.exe"].percent == 100.0
    assert "vmwp.exe" not in by_name(reading)
    assert [(p.name, p.percent) for p in reading.own] == [("vmwp.exe", 97.0)]


def test_windows_probe_is_blind_when_the_counters_are_missing():
    missing = ProbeBlind("no_counters", "the GPU performance counters are missing (0xC0000BB8)")
    reader = Reader(missing)
    reading = WindowsProbe(reader).read()
    assert reading.blind == "no_counters"
    assert "0xC0000BB8" in reading.message
    assert reader.closed == 1  # reopened at the next reading


def test_windows_probe_is_blind_without_an_nvidia_adapter_or_with_nothing_on_it():
    assert WindowsProbe(Reader(sample(nvidia=()))).read().blind == "no_nvidia_adapter"
    only_igpu = sample(engine={eng(2212, IGPU, 0, "3D"): 2.0}, memory={mem(2212, IGPU): 1e9})
    assert WindowsProbe(Reader(only_igpu)).read().blind == "nothing_on_adapter"


def test_windows_probe_counts_every_nvidia_adapter():
    second = (0x0, 0x20000)
    rows = sample(
        engine={eng(6000, "luid_0x00000000_0x00020000_phys_0", 0, "3D"): 60.0},
        nvidia=(NVIDIA, second),
    )
    assert by_name(WindowsProbe(Reader(rows)).read())["Game.exe"].percent == 60.0


def test_an_unnamed_pid_still_counts():
    rows = sample(engine={eng(8123, NV, 0, "3D"): 80.0}, names={})
    assert by_name(WindowsProbe(Reader(rows)).read())["pid 8123"].percent == 80.0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows performance counters")
def test_the_real_windows_probe_reads_this_machine_when_it_can():
    probe = WindowsProbe()
    try:
        reading = probe.read()
    finally:
        probe.close()
    if reading.blind in ("no_counters", "no_nvidia_adapter"):
        pytest.skip(f"cannot see here: {reading.message}")
    assert reading.blind in (None, "nothing_on_adapter")
    assert reading.running  # the process list is always there
    for process in reading.processes:
        assert 0.0 <= process.percent <= 100.0 and process.memory >= 0


# -- the Linux probe (never run on real hardware) ------------------------------------------------

PMON = """\
# gpu         pid   type     sm    mem    enc    dec    jpg    ofa     fb   ccpm    command
# Idx           #    C/G      %      %      %      %      %      %     MB     MB    name
    0       1200     G      3      1      -      -      -      -     95      0    Xorg
    0       4321     G     71     30      -      -      -      -   3100      0    My Game
    0       5555     C     96     40      -      -      -      -   9600      0    python
    0       6666     C      -      -      -      -      -      -    300      0    ollama
    0       7777   C+G     55     20      -      -      -      -   2048      0    Hybrid App
"""
CGROUPS = {5555: "0::/system.slice/docker-0123abcd.scope\n", 4321: "0::/user.slice\n"}


def linux_run(outputs):
    def run(argv, **kwargs):
        value = outputs.get(argv[0])
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(stdout=value or "", returncode=0)

    return run


def test_linux_probe_reads_pmon_and_leaves_container_processes_out():
    run = linux_run({"nvidia-smi": PMON, "ps": "Xorg\nMy Game\npython\nbash\n"})
    reading = LinuxProbe(run=run, cgroup=lambda pid: CGROUPS.get(pid, "")).read()
    assert reading.blind is None
    assert by_name(reading)["My Game"] == ProcessUse("My Game", 4321, "G", 71.0, 3100 * 1024**2)
    assert by_name(reading)["ollama"].percent == 0.0
    assert by_name(reading)["Hybrid App"].kind == "C+G"  # graphics and compute (B1)
    assert [p.name for p in reading.own] == ["python"]
    assert "bash" in reading.running


def test_linux_probe_is_blind_without_nvidia_smi_or_with_garbage():
    missing = linux_run({"nvidia-smi": FileNotFoundError(), "ps": ""})
    assert LinuxProbe(run=missing, cgroup=lambda pid: "").read().blind == "no_nvidia_smi"
    garbage = linux_run({"nvidia-smi": "NVIDIA-SMI has failed\n", "ps": ""})
    assert LinuxProbe(run=garbage, cgroup=lambda pid: "").read().blind == "probe_failed"


def test_a_system_without_a_probe_is_blind():
    assert NoProbe().read().blind == "no_probe"


# -- the rule, on simulated series ---------------------------------------------------------------


def series(guard, readings, start=0.0, step=3.0):
    states = []
    for i, reading in enumerate(readings):
        states.append(guard.update(reading, start + i * step).state)
    return states


def windows(rows):
    return WindowsProbe(Reader(rows)).read()


def game(percent, memory_gb=3.0):
    return windows(sample(
        engine={**DESKTOP.engine, eng(6000, NV, 0, "3D"): percent},
        memory={**DESKTOP.memory, mem(6000, NV): memory_gb * GB},
    ))  # fmt: skip


IDLE = windows(DESKTOP)


def test_a_game_starting_pauses_after_three_readings_and_resumes_120_s_after_it_ends():
    guard = Guard(GuardRule())
    states = series(guard, [IDLE, game(64), game(70), game(68), game(66), IDLE])
    assert states == ["clear", "clear", "clear", "busy", "busy", "busy"]
    decision = guard.update(game(66), 15.0)
    assert decision.process.name == "Game.exe" and decision.process.percent == 66.0
    # gone after 15 s: still busy until 120 s without a busy reading
    assert guard.update(IDLE, 15.0 + 119.0).state == "busy"
    assert guard.update(IDLE, 15.0 + 120.0).state == "clear"


def test_a_game_flickering_in_the_menu_does_not_flap():
    guard = Guard(GuardRule())
    states = series(guard, [game(80)] * 3 + [game(3, 0.5), game(30)] * 20)
    assert states[2:] == ["busy"] * (len(states) - 2)


def test_a_memory_heavy_game_at_low_use_counts_but_an_idle_one_does_not():
    assert series(Guard(GuardRule()), [game(8, 2.0)] * 3)[-1] == "busy"
    assert series(Guard(GuardRule()), [game(2, 6.0)] * 10)[-1] == "clear"


def test_desktop_noise_and_a_video_never_trigger():
    noisy = windows(sample(
        engine={eng(2212, NV, 0, "3D"): 24.0, eng(900, NV, 0, "3D"): 30.0,
                eng(4, NV, 0, "3D"): 40.0, eng(5000, NV, 0, "3D"): 9.1,
                eng(5000, NV, 1, "VideoDecode"): 15.4},
        memory={mem(2212, NV): 0.98 * GB, mem(5000, NV): 0.70 * GB},
    ))  # fmt: skip
    assert set(series(Guard(GuardRule()), [noisy] * 50)) == {"clear"}


def test_our_own_engine_at_full_use_never_triggers():
    engine = windows(sample(
        engine={**DESKTOP.engine, eng(38612, NV, 0, "3D"): 98.3},
        memory={**DESKTOP.memory, mem(38612, NV): 9.63 * GB},
    ))  # fmt: skip
    spike = windows(sample(engine={**DESKTOP.engine, eng(5000, NV, 0, "3D"): 264.0}))
    assert set(series(Guard(GuardRule()), [engine] * 10 + [spike] + [engine] * 10)) == {"clear"}


def test_counters_absent_means_blind_and_no_pause():
    blind = WindowsProbe(Reader(ProbeBlind("no_counters", "missing"))).read()
    guard = Guard(GuardRule())
    assert set(series(guard, [blind] * 10)) == {"blind"}
    assert guard.update(blind, 40.0).reason == "no_counters"


def test_the_ignore_list_and_the_always_busy_list():
    rule = GuardRule(ignore=("game.exe",))
    assert set(series(Guard(rule), [game(90)] * 5)) == {"clear"}
    hidden = Reading(running=frozenset({"starrail.exe", "explorer.exe"}))
    rule = GuardRule(always_busy=("starrail.exe",))
    assert series(Guard(rule), [hidden] * 3)[-1] == "busy"
    # still busy while it runs even when the counters are missing
    blind = Reading.cannot_see("no_counters", "missing", running=frozenset({"starrail.exe"}))
    assert series(Guard(rule), [blind] * 3)[-1] == "busy"


# -- the switch -------------------------------------------------------------------------------


class Series:
    def __init__(self, *readings):
        self.readings = list(readings)
        self.reads = 0

    def read(self):
        self.reads += 1
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]


def settings(enabled, **rule):
    return lambda: GuardSettings(enabled, GuardRule(**rule))


@pytest.mark.parametrize(
    ("switch", "pause_for_games", "active"),
    [(None, False, False), (None, True, True), (False, True, False), (True, False, True)],
)
def test_the_machine_switch_wins_once_set_and_the_project_key_counts_until_then(
    switch, pause_for_games, active
):
    probe = Series(game(90))
    monitor = Monitor(
        GpuSettings(pause_for_games=pause_for_games), probe=probe, settings=settings(switch)
    )
    states = [monitor.poll(t * 3.0).state for t in range(4)]
    assert states[-1] == ("busy" if active else "off")
    assert probe.reads == (4 if active else 0)


def test_project_games_are_always_busy_names_for_its_runs():
    probe = Series(Reading(running=frozenset({"hidden.exe"})))
    monitor = Monitor(GpuSettings(pause_for_games=True, games=("Hidden.exe",)), probe=probe,
                      settings=settings(None))  # fmt: skip
    assert [monitor.poll(t * 3.0).state for t in range(3)][-1] == "busy"


def test_the_switch_is_read_at_every_check_and_the_interval_is_kept(tmp_path):
    path = tmp_path / "machine.json"
    probe = Series(IDLE)
    monitor = Monitor(GpuSettings(), probe=probe, settings=lambda: machine.guard_settings(path))
    assert monitor.poll(0.0).state == "off"
    machine.set_guard(True, path)
    assert monitor.poll(1.0).state == "off"  # within the interval: the last decision
    assert monitor.poll(3.0).state == "clear"
    assert monitor.poll(4.0).state == "clear" and probe.reads == 1
    machine.set_guard(False, path)
    assert monitor.poll(6.0).state == "off"


def test_settled_needs_a_recent_reading_and_no_pending_streak():
    probe = Series(game(90))
    monitor = Monitor(GpuSettings(), probe=probe, settings=settings(True))
    assert not monitor.settled(0.0)
    monitor.poll(0.0)
    assert not monitor.settled(0.0)  # one busy reading: two more needed
    monitor.poll(3.0, force=True)
    monitor.poll(6.0, force=True)
    assert monitor.settled(6.0) and monitor.decision.state == "busy"
    assert not monitor.settled(60.0)  # too old


def test_the_notice_on_the_superseded_project_keys():
    assert legacy_notice(GpuSettings()) is None
    text = legacy_notice(GpuSettings(pause_for_games=True, games=("a.exe",)))
    assert "superseded" in text and "fullcast guard" in text


# -- fullcast guard ------------------------------------------------------------------------------


def test_watch_prints_each_reading_with_the_decision():
    out = io.StringIO()
    probe = Series(IDLE, game(64), game(64), game(64))
    clock = iter(float(t) for t in range(0, 100, 3))
    watch(probe, GuardRule(), seconds=10, out=out, sleep=lambda s: None,
          clock=lambda: next(clock))  # fmt: skip
    lines = out.getvalue().splitlines()
    assert len(lines) == 4
    assert "clear" in lines[0] and "firefox.exe 9.1 % 0.70 GB" in lines[0]
    assert "dwm.exe 3.4 % 0.98 GB (left out)" in lines[0]
    assert "busy" in lines[3] and "Game.exe 64.0 % 3.00 GB" in lines[3]


def test_watch_says_when_it_cannot_see():
    out = io.StringIO()
    watch(NoProbe(), GuardRule(), seconds=0, out=out, sleep=lambda s: None, clock=lambda: 0.0)
    assert "cannot see" in out.getvalue()


def test_guard_on_off_and_status(capsys):
    assert main(["guard", "status"]) == 0
    assert "never set" in capsys.readouterr().out
    assert main(["guard", "on"]) == 0
    assert machine.guard_enabled() is True
    assert main(["guard", "status"]) == 0
    shown = capsys.readouterr().out
    assert "on" in shown and "25" in shown and str(machine.settings_path()) in shown
    assert main(["guard", "off"]) == 0
    assert machine.guard_enabled() is False


def test_guard_status_names_the_superseded_keys_of_a_project(project, capsys):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("[gpu]\n", '[gpu]\npause_for_games = true\ngames = ["a.exe"]\n'),
                      encoding="utf-8")  # fmt: skip
    assert main(["guard", "status", "--project", str(project.root)]) == 0
    assert "superseded" in capsys.readouterr().out


def test_the_default_probe_matches_the_system(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(gpu_activity, "_DEFAULT", None)
    monkeypatch.setattr(gpu_activity.sys, "platform", "darwin")
    assert isinstance(gpu_activity.default_probe(), NoProbe)


# -- failures never reach the session ------------------------------------------------------------


class FakeWin:
    """Stands for ``fullcast._win_gpu``: counts calls, fails where told."""

    class PdhError(OSError):
        def __init__(self, call, status):
            super().__init__(f"{call} 0x{status:08X}")
            self.status = status

    def __init__(self, *, luids=(NVIDIA,), open_error=None, collect_errors=0, read_error=None):
        self.luids = list(luids)
        self.open_error, self.read_error = open_error, read_error
        self.collect_errors = collect_errors
        self.opened = self.closed = self.collected = 0
        self.counter_luid = NVIDIA[1]  # the luid the counters list

    def nvidia_luids(self):
        return self.luids

    def open_query(self, paths):
        self.opened += 1
        if self.open_error is not None:
            raise self.open_error
        return "query", ["engine", "memory"]

    def collect(self, query):
        self.collected += 1
        if self.collect_errors:
            self.collect_errors -= 1
            raise self.PdhError("PdhCollectQueryData", 0x800007D5)

    def read_array(self, counter):
        if self.read_error is not None:
            raise self.read_error
        if counter == "engine":
            return {eng(6000, f"luid_0x00000000_0x{self.counter_luid:08X}_phys_0", 0, "3D"): 50.0}
        return {}

    def process_names(self):
        return {6000: "Game.exe"}

    def close_query(self, query):
        self.closed += 1


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def pdh(win, clock=None):
    return gpu_activity.PdhReader(clock=clock or Clock(), win=win, sleep=lambda s: None)


def test_a_collection_that_cannot_be_compared_is_made_again_at_once():
    """Our engine's processes coming onto the card gave one; the guard was blind for a minute."""
    win = FakeWin()
    invalid = [win.PdhError("PdhGetFormattedCounterArray", 0xC0000BBA)]
    read = win.read_array
    win.read_array = lambda counter: read(counter) if not invalid else _raise(invalid.pop())
    reading = WindowsProbe(pdh(win)).read()
    assert reading.blind is None and [p.name for p in reading.processes] == ["Game.exe"]
    assert win.opened == 1 and win.closed == 0


def _raise(error):
    raise error


def test_a_failing_first_collection_is_a_blind_reading_not_an_error():
    win = FakeWin(collect_errors=1)
    reading = WindowsProbe(pdh(win)).read()
    assert reading.blind == "probe_failed" and "0x800007D5" in reading.message
    assert win.closed == 1  # the half-open query is closed


def test_pdh_dll_that_will_not_load_is_a_blind_reading():
    reading = WindowsProbe(pdh(FakeWin(open_error=FileNotFoundError("pdh.dll")))).read()
    assert reading.blind == "probe_failed"


def test_a_missing_counter_set_maps_to_no_counters():
    win = FakeWin(open_error=FakeWin.PdhError("PdhAddEnglishCounter", 0xC0000BB8))
    reading = WindowsProbe(pdh(win)).read()
    assert reading.blind == "no_counters" and "0xC0000BB8" in reading.message


def test_a_failing_read_closes_the_query():
    win = FakeWin(read_error=ValueError("garbled"))
    assert WindowsProbe(pdh(win)).read().blind == "probe_failed"
    assert win.closed == 1


def test_the_query_is_reopened_every_hour():
    win, clock = FakeWin(), Clock()
    reader = pdh(win, clock)
    reader.sample()
    clock.now += 3000
    reader.sample()
    assert (win.opened, win.closed) == (1, 0)
    clock.now += 700
    assert reader.sample().engine
    assert (win.opened, win.closed) == (2, 1)


def test_repeated_failures_reopen_once_a_minute_only():
    win, clock = FakeWin(collect_errors=100), Clock()
    probe = WindowsProbe(pdh(win, clock))
    for _ in range(19):  # a reading every 3 s for 57 s
        assert probe.read().blind == "probe_failed"
        clock.now += 3
    assert win.opened == 1
    clock.now += 3
    assert probe.read().blind == "probe_failed"
    assert win.opened == 2


def test_a_lost_adapter_reopens_after_the_back_off_with_fresh_luids():
    win, clock = FakeWin(), Clock()
    probe = WindowsProbe(pdh(win, clock))
    assert by_name(probe.read())["Game.exe"].percent == 50.0
    win.luids, win.counter_luid = [(0x0, 0x30000)], 0x30000  # a driver reset: a new luid
    clock.now += 3
    assert probe.read().blind == "nothing_on_adapter"  # the luid known is the old one
    assert win.closed == 1
    for _ in range(19):  # backing off: no reopen within a minute
        clock.now += 3
        assert probe.read().blind == "nothing_on_adapter"
    assert win.opened == 1
    clock.now += 3
    assert by_name(probe.read())["Game.exe"].percent == 50.0
    assert win.opened == 2


class Raising:
    def read(self):
        raise RuntimeError("unexpected")


def test_the_monitor_never_raises_into_the_session():
    monitor = Monitor(GpuSettings(), probe=Raising(), settings=settings(True))
    decision = monitor.poll(0.0)
    assert decision.state == "blind" and decision.reason == "probe_failed"
    assert "unexpected" in decision.message


# -- names with or without .exe ----------------------------------------------------------------


@pytest.mark.parametrize(("listed", "running"), [("game", "game.exe"), ("game.exe", "game"),
                                                  ("Game.EXE", "game.exe")])  # fmt: skip
def test_always_busy_names_match_with_or_without_exe(listed, running):
    rule = GuardRule(always_busy=(listed.lower(),))
    reading = Reading(running=frozenset({running}))
    assert series(Guard(rule), [reading] * 3)[-1] == "busy"


def test_ignore_names_match_with_or_without_exe():
    assert set(series(Guard(GuardRule(ignore=("game",))), [game(90)] * 5)) == {"clear"}


def test_project_games_without_exe_still_count():
    probe = Series(Reading(running=frozenset({"hidden.exe"})))
    monitor = Monitor(GpuSettings(pause_for_games=True, games=("Hidden",)), probe=probe,
                      settings=settings(None))  # fmt: skip
    assert [monitor.poll(t * 3.0).state for t in range(3)][-1] == "busy"


# -- fix wave of lot 4 (area B) -----------------------------------------------------------------


def test_without_process_names_the_windows_probe_cannot_see_rather_than_count_itself():
    """B3: our engine (vmwp.exe) is told apart by its name; without names it would be a
    "pid N" counted as another program, and the guard would pause for itself."""

    class NoNames(FakeWin):
        def process_names(self):
            raise OSError("CreateToolhelp32Snapshot failed")

    win = NoNames()
    reading = WindowsProbe(pdh(win)).read()
    assert reading.blind == "probe_failed" and "names" in reading.message
    assert reading.processes == ()
    assert win.closed == 0  # the counters stay open: only the names are missing


def test_without_a_readable_control_group_the_linux_probe_cannot_see():
    """B3, Linux twin: /proc mounted hidepid=2 hides the cgroup of our container's process."""
    run = linux_run({"nvidia-smi": PMON, "ps": ""})
    reading = LinuxProbe(run=run, cgroup=lambda pid: None).read()
    assert reading.blind == "probe_failed" and reading.processes == ()
    gone = LinuxProbe(run=run, cgroup=lambda pid: "" if pid != 5555 else CGROUPS[5555]).read()
    assert gone.blind is None  # a cgroup read as empty (the process ended) is no blindness


def test_the_real_control_group_reader_cannot_see_a_process_proc_hides():
    """Corrective round (B3, Linux half): ``_cgroup`` itself, with a reader of /proc injected.
    Under hidepid=2 another user's /proc/<pid> is not there (ENOENT) although nvidia-smi has
    just listed that pid: "cannot see", never "not ours" (it would count our own engine);
    hidepid=1 (EACCES) likewise; a readable file is classified as before."""
    run = linux_run({"nvidia-smi": PMON, "ps": ""})

    def proc(found):
        def read(path):
            pid = int(str(path).split("/")[2])
            value = found.get(pid, FileNotFoundError(2, "No such file or directory"))
            if isinstance(value, Exception):
                raise value
            return value

        return lambda pid: gpu_activity._cgroup(pid, read=read)

    hidden = LinuxProbe(run=run, cgroup=proc({})).read()
    assert hidden.blind == "probe_failed" and hidden.processes == ()
    pids = (1200, 4321, 5555, 6666, 7777)
    denied = LinuxProbe(run=run, cgroup=proc({p: PermissionError(13, "denied")
                                              for p in pids})).read()  # fmt: skip
    assert denied.blind == "probe_failed"
    seen = LinuxProbe(run=run, cgroup=proc({p: CGROUPS.get(p, "0::/user.slice\n")
                                            for p in pids})).read()  # fmt: skip
    assert seen.blind is None and 5555 not in [p.pid for p in seen.processes]


def test_the_project_list_of_games_is_in_the_rule_everyone_shows():
    """B7: the run, the page and the commands use one rule: the project's old games list
    counts as always busy in each."""
    rule = gpu_activity.effective_rule(GuardSettings(True, GuardRule(always_busy=("a.exe",))),
                                       GpuSettings(games=("Old.exe", "A.EXE")))  # fmt: skip
    assert rule.always_busy == ("a.exe", "old.exe")
    assert gpu_activity.guard_active(GuardSettings(None), GpuSettings(pause_for_games=True))
    assert not gpu_activity.guard_active(GuardSettings(False), GpuSettings(pause_for_games=True))


def test_with_the_switch_off_nothing_pauses_the_old_games_list_included():
    """B7 + B11 ruling: guard off means nothing pauses."""
    probe = Series(Reading(running=frozenset({"old.exe"})))
    monitor = Monitor(GpuSettings(pause_for_games=True, games=("old.exe",)), probe=probe,
                      settings=settings(False))  # fmt: skip
    assert [monitor.poll(t * 3.0).state for t in range(4)] == ["off"] * 4
    assert probe.reads == 0


def test_the_notice_says_the_old_list_still_pauses_and_how_to_remove_it():
    text = legacy_notice(GpuSettings(games=("old.exe",)))
    assert "old.exe" in text and "remove" in text and "games" in text
    assert "guard is off, nothing pauses" in text


def test_guard_status_and_watch_show_the_projects_old_list(project, capsys):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("[gpu]\n", '[gpu]\ngames = ["old.exe"]\n'), encoding="utf-8")
    assert main(["guard", "status", "--project", str(project.root)]) == 0
    shown = capsys.readouterr().out
    assert "Always busy: old.exe" in shown and "remove" in shown
    seen = []
    import fullcast.gpu_activity as module

    def fake_watch(probe, rule, **kwargs):
        seen.append(rule)

    original = module.watch
    module.watch = fake_watch
    try:
        assert main(["guard", "watch", "--seconds", "0", "--project", str(project.root)]) == 0
    finally:
        module.watch = original
    assert seen[0].always_busy == ("old.exe",)
    assert "remove" in capsys.readouterr().out


def test_guard_status_with_a_wrong_project_folder_says_so(tmp_path, capsys):
    """B8: a mistyped --project is said, not taken for a project without old keys."""
    assert main(["guard", "status", "--project", str(tmp_path / "nowhere")]) == 1
    assert "nowhere" in capsys.readouterr().err


def test_an_unreadable_settings_file_is_said_and_never_written_over(capsys):
    """B2, from the command line."""
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    broken = '{"guard": {"busy_percent": 40, "always_busy": ["game.exe"],}}'
    path.write_text(broken, encoding="utf-8")
    assert main(["guard", "status"]) == 0
    shown = capsys.readouterr().out
    assert "cannot be read" in shown
    # corrective round: an unreadable file is not "never set": the runs are guarded
    assert "GPU guard: on with its default rule" in shown and "never set" not in shown
    assert gpu_activity.guard_active(machine.guard_settings(), GpuSettings()) is True
    assert main(["guard", "on"]) == 1
    said = capsys.readouterr().err
    assert path.as_posix() in said and "nothing was written" in said
    assert path.read_text(encoding="utf-8") == broken


def test_a_settings_file_that_cannot_be_written_is_refused_in_one_plain_line(capsys, monkeypatch):
    """Corrective round (B2 b): a read-only machine.json: the switch says so, names the file
    and writes nothing; no internal-error report."""
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"guard": {"enabled": false}}', encoding="utf-8")

    def refused(target, text):
        raise PermissionError(13, "Access is denied", str(target))

    monkeypatch.setattr(machine, "atomic_write_text", refused)
    assert main(["guard", "on"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("error: ") and path.as_posix() in said and "cannot be written" in said
    assert "internal error" not in said and "Traceback" not in said
