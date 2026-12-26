"""WorkerSession against a fake worker (a plain process with the real message loop)."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from fullcast import machine
from fullcast.container import ProcessLauncher
from fullcast.events import read_events, read_status, write_control
from fullcast.gpu import GpuLock
from fullcast.gpu_activity import Monitor, NoProbe, ProcessUse, Reading
from fullcast.machine import GuardRule, GuardSettings
from fullcast.project import Project
from fullcast.session import (
    SessionMisuse,
    StopRequested,
    Timings,
    WorkerCrashed,
    WorkerHang,
    WorkerRequestError,
    WorkerSession,
    WorkerStartError,
)
from fullcast.worker.protocol import AlignItem, PhonemeItem, Take, TakeOutput, Transcript

FAKE = Path(__file__).resolve().parent / "fake_worker.py"
FAST = Timings(
    start_timeout=10,
    hang_timeout=1.0,
    load_timeout=3.0,
    heartbeat_interval=0.2,
    worker_heartbeat_timeout=5,
    tick=0.02,
    control_poll=0.02,
    release_timeout=5,
    shutdown_timeout=5,
    status_interval=0,
)
SECRET = "The heir sealed the northern gate"
# the guard's rule, shrunk: a reading every 20 ms, clear after 0.2 s without a busy one
FAST_RULE = GuardRule(interval=0.02, clear_seconds=0.2)
IDLE = Reading(processes=(ProcessUse("browser.exe", 500, "3D", 2.0, 300_000_000),))
GAME = Reading(processes=(ProcessUse("Game.exe", 600, "3D", 90.0, 3_000_000_000),))


class Readings:
    """A probe: ``busy`` says, from the count of readings so far, whether a game runs."""

    def __init__(self, busy, on_read=None):
        self.busy, self.on_read, self.reads = busy, on_read, 0

    def read(self):
        self.reads += 1
        playing = self.busy(self.reads)
        if self.on_read is not None:
            self.on_read(self.reads, playing)
        return GAME if playing else IDLE


def guard(project, probe, switch=True, rule=FAST_RULE):
    return Monitor(project.gpu, probe=probe, settings=lambda: GuardSettings(switch, rule))


def turn_on_the_project_key(project):
    """An older project.toml: [gpu] pause_for_games = true."""
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("[gpu]\n", "[gpu]\npause_for_games = true\n"), "utf-8")
    return Project.load(project.root)


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # exited but never reaped: a container whose first process is not an init
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except (OSError, IndexError):
        return True
    return state != "Z"


def wait_dead(pid: int, seconds: float = 15) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


class Harness:
    def __init__(self, project: Project, tmp_path: Path) -> None:
        self.project = project
        self.state = tmp_path / "state"
        self.lock_dir = tmp_path / "lock"

    def lock(self) -> GpuLock:
        return GpuLock(
            self.lock_dir / "gpu.lock",
            self.lock_dir / "queue",
            poll=0.02,
            ticket_ttl=5.0,
            touch_interval=0.05,
        )

    def session(self, scenario: str = "", delay: float = 0.0, **kwargs) -> WorkerSession:
        command = [
            sys.executable,
            str(FAKE),
            "--state",
            str(self.state),
            "--scenario",
            scenario,
            "--delay",
            str(delay),
        ]
        options = {"timings": FAST, **kwargs}
        return WorkerSession(
            self.project,
            kwargs.pop("volume", "vol01"),
            launcher=ProcessLauncher(command, self.project.root),
            lock=self.lock(),
            **{k: v for k, v in options.items() if k != "volume"},
        )

    def launches(self) -> list[dict]:
        path = self.state / "launches.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def requests(self) -> list[dict]:
        path = self.state / "requests.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def lock_is_free(self) -> bool:
        other = self.lock()
        free = other.acquire(should_abort=lambda: True)
        other.release()
        return free


@pytest.fixture
def harness(project, tmp_path):
    return Harness(project, tmp_path)


def takes(n: int, steps=(10,)) -> list[Take]:
    return [
        Take(
            id=f"t{i}",
            text=f"Line {i}.",
            output=f"build/takes/t{i}.wav",
            reference="voices/ref.wav",
            reference_text="Reference words.",
            seeds=(42,),
            steps=steps[i % len(steps)],
            cfg=2.0,
        )
        for i in range(n)
    ]


def kinds(project) -> list[str]:
    return [e["kind"] for e in read_events(project)]


# -- normal runs ---------------------------------------------------------------------------


def test_synthesize_groups_by_steps_in_one_container(harness, project):
    with harness.session() as session:
        results = list(session.synthesize(takes(5, steps=(10, 16, 10, 25, 16))))
    assert sorted(r.item for r in results) == [f"t{i}" for i in range(5)]
    assert all(r.ok and isinstance(r.data, TakeOutput) for r in results)
    assert results[0].source.id == results[0].item
    requests = harness.requests()
    assert [r["params"]["engine"]["steps"] for r in requests] == [10, 16, 25]
    assert all(r["params"]["engine"]["max_sequences"] == 6 for r in requests)
    assert len(harness.launches()) == 1
    assert (project.root / "build" / "takes" / "t3.wav").read_bytes() == b"RIFF"
    assert harness.lock_is_free()
    assert not alive(harness.launches()[0]["pid"]) or wait_dead(harness.launches()[0]["pid"])
    assert read_status(project).state == "idle"
    assert {"session_start", "worker_start", "worker_ready", "gpu_acquired", "session_end"} <= set(
        kinds(project)
    )


def test_the_largest_group_goes_first_then_the_running_step_count(harness):
    # a problem shows on the bulk first; the next request reuses the engine still running
    with harness.session() as session:
        list(session.synthesize(takes(5, steps=(10, 16, 16, 10, 16))))
        list(session.synthesize(takes(4, steps=(16, 10, 16, 16))))  # 10 runs: it goes first
    assert [r["params"]["engine"]["steps"] for r in harness.requests()] == [16, 10, 10, 16]


def test_voices_and_the_volume_loras_reach_the_worker_as_worker_paths(harness, project):
    (project.root / "loras" / "a").mkdir(parents=True)
    with harness.session() as session:
        list(session.synthesize(takes(1), language="fr", voices={"Ilse": ["voices/ref.wav"]},
                                loras=[project.root / "loras" / "a"],
                                bounds={"Ilse": (0.37, "abc")}))  # fmt: skip
    (request,) = harness.requests()
    assert request["params"]["language"] == "fr"
    assert request["params"]["voices"] == [{"name": "Ilse", "references": ["voices/ref.wav"],
                                            "drift_max": 0.37, "drift_centre": "abc"}]  # fmt: skip
    assert request["params"]["engine"]["loras"] == ["loras/a"]


def test_one_worker_serves_every_op(harness):
    with harness.session() as session:
        assert len(list(session.synthesize(takes(2)))) == 2
        transcripts = list(session.transcribe(["a.wav", Path("b.wav")]))
        assert [t.data for t in transcripts][0] == Transcript("text of a.wav", "en")
        assert transcripts[1].source == Path("b.wav")
        assert len(list(session.embed(["a.wav"]))) == 1
        assert len(list(session.align_text([AlignItem("x", "a.wav", "words")]))) == 1
    assert len(harness.launches()) == 1
    assert [r["op"] for r in harness.requests()] == [
        "synthesize",
        "transcribe",
        "embed",
        "align_text",
    ]


def test_an_item_error_does_not_stop_the_others(harness):
    with harness.session("item-error=t1") as session:
        results = {r.item: r for r in session.synthesize(takes(3))}
    assert results["t1"].error_code == "failed" and not results["t1"].ok
    assert results["t0"].ok and results["t2"].ok


def test_the_real_worker_loop_refuses_to_synthesize_outside_the_engine_image(project, harness):
    launcher = ProcessLauncher([sys.executable, "-m", "fullcast.worker.main"], project.root)
    session = WorkerSession(project, "vol01", launcher=launcher, lock=harness.lock(), timings=FAST)
    with session:
        with pytest.raises(WorkerRequestError) as caught:  # not the engine image
            list(session.synthesize(takes(1)))
        assert caught.value.code == "failed"
        (missing,) = session.transcribe(["a.wav"])  # the real op, on a file not there
        assert missing.error_code == "missing_file"
        assert session.probe(megabytes=1, use_gpu=False).device == "cpu"
        session.release_gpu()
        assert harness.lock_is_free()


# -- failures ------------------------------------------------------------------------------


def test_crash_in_the_middle_keeps_the_results_already_given(harness):
    got = []
    with harness.session("crash-after=2") as session:
        with pytest.raises(WorkerCrashed) as caught:
            for result in session.synthesize(takes(5)):
                got.append(result.item)
    assert got == ["t0", "t1"]
    assert "exit code 5" in str(caught.value)
    assert "3 items left" in str(caught.value)
    assert wait_dead(harness.launches()[0]["pid"])
    assert harness.lock_is_free()


def test_a_stall_restarts_once_with_fewer_sequences(harness, project):
    with harness.session("hang-after=1,once") as session:
        results = list(session.synthesize(takes(4)))
    assert sorted(r.item for r in results) == ["t0", "t1", "t2", "t3"]
    first, second = harness.requests()
    assert (first["launch"], first["params"]["engine"]["max_sequences"]) == (1, 6)
    assert (second["launch"], second["params"]["engine"]["max_sequences"]) == (2, 4)
    assert [t["id"] for t in second["params"]["takes"]] == ["t1", "t2", "t3"]
    assert wait_dead(harness.launches()[0]["pid"])
    assert "worker_hang" in kinds(project)


def test_a_second_stall_gives_up(harness):
    got = []
    with harness.session("hang-after=1") as session:
        with pytest.raises(WorkerHang) as caught:
            for result in session.synthesize(takes(4)):
                got.append(result.item)
    assert got == ["t0", "t1"]  # one take per launch before each stall
    assert "4 sequences" in str(caught.value)
    assert "2 items left" in str(caught.value)
    assert len(harness.launches()) == 2
    assert all(wait_dead(launch["pid"]) for launch in harness.launches())
    assert harness.lock_is_free()


def test_model_loading_has_a_longer_limit(harness):
    # 1.5 s in "loading" is over hang_timeout (1 s) but under load_timeout (3 s).
    with harness.session("load-seconds=1.5") as session:
        assert len(list(session.synthesize(takes(2)))) == 2
    assert len(harness.launches()) == 1


def test_garbage_on_stdout_is_ignored(harness):
    with harness.session("garbage") as session:
        assert len(list(session.synthesize(takes(3)))) == 3
        log = session.log_path
    assert "ignored a line of worker output" in log.read_text(encoding="utf-8")


def test_slow_start_is_waited_for(harness):
    with harness.session("slow-start=1.0") as session:
        assert len(list(session.synthesize(takes(1)))) == 1


def test_too_slow_a_start_fails_and_leaves_nothing(harness):
    # The worker records its launch once its modules are loaded, about half a second on a slow
    # machine: the timeout leaves it that time, and the start lasts well beyond the timeout.
    timings = Timings(**{**FAST.__dict__, "start_timeout": 3})
    with harness.session("slow-start=30", timings=timings) as session:
        with pytest.raises(WorkerStartError):
            list(session.synthesize(takes(1)))
    assert wait_dead(harness.launches()[0]["pid"])
    assert harness.lock_is_free()


def test_exit_during_start_and_wrong_protocol(harness):
    with harness.session("exit-on-start") as session:
        with pytest.raises(WorkerStartError) as caught:
            list(session.synthesize(takes(1)))
    assert "exit code 4" in str(caught.value)
    with harness.session("bad-protocol") as session:
        with pytest.raises(WorkerStartError) as caught:
            list(session.synthesize(takes(1)))
    assert "protocol 99" in str(caught.value)


def test_large_output_and_stderr_flow(harness):
    started = time.monotonic()
    with harness.session("large") as session:
        (result,) = session.transcribe(["a.wav"])
        assert len(result.data.text) == 4 * 2**20
        log = session.log_path
    assert log.stat().st_size > 8 * 2**20
    assert time.monotonic() - started < 30


# -- control, games, releasing -------------------------------------------------------------


def test_stop_ends_cleanly_with_what_is_done(harness, project):
    got = []
    with harness.session(delay=0.1) as session:
        with pytest.raises(StopRequested):
            for result in session.synthesize(takes(20)):
                got.append(result.item)
                if len(got) == 1:
                    write_control(project, "stop")
        assert session.stopped
    assert 1 <= len(got) < 20
    assert harness.lock_is_free()
    assert read_status(project).state == "stopped"


def test_stop_before_starting_launches_nothing(harness, project):
    write_control(project, "stop")
    with harness.session() as session:
        with pytest.raises(StopRequested):
            list(session.synthesize(takes(2)))
    assert harness.launches() == []


def test_pause_releases_the_gpu_and_resumes(harness, project):
    seen_free = []

    def resume_later():
        time.sleep(0.4)
        seen_free.append(harness.lock_is_free())
        write_control(project, "run")

    got = []
    with harness.session(delay=0.05) as session:
        for result in session.synthesize(takes(8)):
            got.append(result.item)
            if len(got) == 1:
                write_control(project, "pause")
                threading.Thread(target=resume_later).start()
    assert sorted(got) == sorted(f"t{i}" for i in range(8))
    assert seen_free == [True]
    assert len(harness.launches()) == 1  # the container stayed
    assert len(harness.requests()) == 2
    events = kinds(project)
    assert events.index("paused") < events.index("resumed")
    assert "gpu_released" in events


def test_the_session_adds_up_its_idle_time(harness, project):
    # a pause, and the GPU taken back after it, are idle time: not generation. Timed on the
    # session's own clock, which each poll of the pause moves on by an hour: a pause of three
    # polls is three hours, whatever the load of the machine (a wall clock and a thread that
    # resumed after 0.4 s failed one run in three on a loaded machine)
    hour = 3600.0
    shift = [0.0]
    polls = []

    def clock():
        return time.monotonic() + shift[0]

    def sleep(seconds):
        polls.append(seconds)
        shift[0] += hour
        if len(polls) == 3:
            write_control(project, "run")

    with harness.session(delay=0.05, clock=clock, sleep=sleep) as session:
        list(session.synthesize(takes(2)))
        before = session.idle_seconds
        assert not polls and before < hour  # the GPU was taken at once
        write_control(project, "pause")
        assert len(list(session.synthesize(takes(4)))) == 4
        assert len(polls) == 3
        assert 3 * hour <= session.idle_seconds - before < 4 * hour


def test_a_game_pauses_the_work_until_it_has_been_gone_a_while(harness, project):
    # an existing project with pause_for_games = true, the machine's switch never set
    project = harness.project = turn_on_the_project_key(project)
    probe = Readings(lambda n: 4 <= n <= 9)
    with harness.session(delay=0.05, guard=guard(project, probe, switch=None)) as session:
        got = [r.item for r in session.synthesize(takes(10))]
    assert sorted(got) == sorted(f"t{i}" for i in range(10))
    events = read_events(project)
    names = [e["kind"] for e in events]
    assert names.index("guard_paused") < names.index("guard_resumed")
    paused = next(e for e in events if e["kind"] == "guard_paused")
    assert paused["percent"] == 90.0 and paused["memory_gb"] == 3.0 and paused["pid"] == 600
    assert len(harness.launches()) == 1
    assert probe.reads > 9


def test_the_guard_waiting_time_counts_as_waiting(harness, project):
    # timed on the session's own clock, which each sleep of the guard moves on by an hour
    hour = 3600.0
    shift = [0.0]

    def clock():
        return time.monotonic() + shift[0]

    def sleep(seconds):
        shift[0] += hour

    rule = GuardRule(interval=0.02, clear_seconds=2 * hour)
    probe = Readings(lambda n: n <= 3)  # a game already running when the work starts
    monitor = guard(project, probe, rule=rule)
    with harness.session(delay=0.05, clock=clock, sleep=sleep, guard=monitor) as session:
        assert len(list(session.synthesize(takes(2)))) == 2
        # 2 readings to confirm the game, then 2 h without it (3 sleeps of an hour)
        assert 4 * hour <= session.idle_seconds < 6 * hour
    assert "guard_paused" in kinds(project)


def test_a_blind_guard_says_so_once_and_never_pauses(harness, project):
    monitor = guard(project, NoProbe("no counters here"))
    with harness.session(delay=0.05, guard=monitor) as session:
        assert len(list(session.synthesize(takes(6)))) == 6
        assert read_status(project).guard == "blind"
    events = read_events(project)
    blind = [e for e in events if e["kind"] == "guard_blind"]
    assert len(blind) == 1 and blind[0]["reason"] == "no_probe"
    assert "guard_paused" not in [e["kind"] for e in events]


def test_switching_the_guard_off_ends_a_pause_within_a_reading(harness, project, tmp_path):
    path = tmp_path / "switch.json"
    machine.set_guard(True, path)

    def on_read(reads, playing):
        if reads == 6:
            machine.set_guard(False, path)

    probe = Readings(lambda n: True, on_read)
    monitor = Monitor(
        project.gpu,
        probe=probe,
        settings=lambda: GuardSettings(machine.guard_enabled(path), GuardRule(interval=0.02)),
    )  # clear only after 120 s: the switch ends the pause, not the game
    started = time.monotonic()
    with harness.session(delay=0.05, guard=monitor) as session:
        assert len(list(session.synthesize(takes(2)))) == 2
    assert time.monotonic() - started < 60
    names = kinds(project)
    assert names.index("guard_paused") < names.index("guard_resumed")
    assert probe.reads == 6


def test_gpu_released_blocks_gpu_calls_and_takes_the_gpu_back_after(harness):
    with harness.session() as session:
        assert len(list(session.synthesize(takes(1)))) == 1
        with session.gpu_released():
            assert harness.lock_is_free()
            with pytest.raises(SessionMisuse):
                list(session.synthesize(takes(1)))
        assert len(list(session.synthesize(takes(2)))) == 2
        assert session.lock.held
    assert len(harness.launches()) == 1


def test_waits_for_the_gpu_and_can_be_stopped_while_waiting(harness, project):
    holder = harness.lock()
    holder_proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from fullcast.gpu import GpuLock;"
            "l = GpuLock(Path(sys.argv[1]), Path(sys.argv[2]), poll=0.02);"
            "l.acquire(); print('held', flush=True); sys.stdin.readline()",
            str(holder.lock_file),
            str(holder.queue_dir),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder_proc.stdout.readline().strip() == "held"
        threading.Timer(0.5, lambda: write_control(project, "stop")).start()
        with harness.session() as session:
            with pytest.raises(StopRequested):
                list(session.synthesize(takes(1)))
        assert "gpu_wait" in kinds(project)
        assert harness.launches() == []
    finally:
        holder_proc.stdin.close()
        holder_proc.wait(10)


def test_abandoning_a_generator_keeps_the_worker(harness):
    with harness.session(delay=0.05) as session:
        for _ in session.synthesize(takes(10)):
            break
        assert len(list(session.synthesize(takes(2)))) == 2
    assert len(harness.launches()) == 1


# -- paths ---------------------------------------------------------------------------------


def test_outside_folders_are_mounted_and_outputs_stay_inside(harness, project, tmp_path):
    outside = tmp_path / "voices-elsewhere"
    outside.mkdir()
    (outside / "ref.wav").write_bytes(b"x")
    with harness.session() as session:
        assert len(list(session.synthesize(takes(1)))) == 1
        take = Take("x", "Hi.", "build/x.wav", str(outside / "ref.wav"), None, (1,), 10, 2.0)
        assert len(list(session.synthesize([take]))) == 1
        with pytest.raises(SessionMisuse):
            bad = Take("y", "Hi.", str(tmp_path / "y.wav"), "voices/ref.wav", None, (1,), 10, 2.0)
            list(session.synthesize([bad]))
    second = harness.requests()[1]["params"]["takes"][0]
    assert second["reference"] == (outside / "ref.wav").as_posix()
    assert second["output"] == "build/x.wav"
    assert len(harness.launches()) == 2  # a new folder to mount: a new worker


# -- ending in every case ------------------------------------------------------------------


def test_keyboard_interrupt_leaves_no_worker(harness):
    with pytest.raises(KeyboardInterrupt):
        with harness.session(delay=0.05) as session:
            for _ in session.synthesize(takes(20)):
                raise KeyboardInterrupt
    assert wait_dead(harness.launches()[0]["pid"])
    assert harness.lock_is_free()


HOST = """
import sys
from pathlib import Path
from fullcast.container import ProcessLauncher
from fullcast import machine
from fullcast.gpu import GpuLock
from fullcast.gpu_activity import Monitor, NoProbe, ProcessUse, Reading
from fullcast.machine import GuardRule, GuardSettings
from fullcast.project import Project
from fullcast.session import Timings, WorkerSession
from fullcast.worker.protocol import Take

root, fake, state, lock = (Path(a) for a in sys.argv[1:5])
launcher = ProcessLauncher(
    [sys.executable, str(fake), "--state", str(state), "--delay", "0.2"], root
)
timings = Timings(heartbeat_interval=0.2, worker_heartbeat_timeout=3, tick=0.02)
lock = GpuLock(lock / "gpu.lock", lock / "queue", poll=0.02)
with WorkerSession(Project.load(root), "vol01", launcher=launcher, lock=lock, timings=timings) as s:
    for r in s.synthesize(
        [Take(f"t{i}", "x", f"build/t{i}.wav", "r.wav", None, (1,), 10, 2.0) for i in range(100)]
    ):
        print(r.item, flush=True)
"""


def test_killed_host_leaves_no_worker(harness, project):
    host = subprocess.Popen(
        [
            sys.executable,
            "-c",
            HOST,
            str(project.root),
            str(FAKE),
            str(harness.state),
            str(harness.lock_dir),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert host.stdout.readline().strip() == "t0"
        host.kill()
        host.wait(10)
        (launch,) = harness.launches()
        assert wait_dead(launch["pid"], 10)
        assert harness.lock_is_free()
    finally:
        if host.poll() is None:
            host.kill()


# -- spoiler boundary ----------------------------------------------------------------------


def test_worker_text_stays_private_for_a_restricted_volume(harness, project):
    session = harness.session(f"stderr-text={SECRET},crash-after=0", volume="vol05")
    with session:
        with pytest.raises(WorkerCrashed) as caught:
            list(session.synthesize(takes(1)))
    error = caught.value
    assert SECRET not in str(error)
    rendered = error.render()
    assert SECRET not in rendered and "build/private/" in rendered
    assert project.private_dir in session.log_path.parents
    visible = project.events_path.read_text(encoding="utf-8")
    visible += project.status_path.read_text(encoding="utf-8")
    assert SECRET not in visible


# -- misuse and slow callers ---------------------------------------------------------------


def test_a_request_inside_another_is_refused_at_once(harness):
    with harness.session(delay=0.05) as session:
        outer = session.synthesize(takes(4))
        next(outer)
        with pytest.raises(SessionMisuse):
            list(session.transcribe(["a.wav"]))
        with pytest.raises(SessionMisuse):
            with session.gpu_released():
                pass
        with pytest.raises(SessionMisuse):
            session.release_gpu()
        rest = list(outer)  # the outer request is intact
        assert len(rest) == 3
    assert len(harness.launches()) == 1


def test_a_slow_caller_is_not_a_stall(harness):
    got = []
    timings = Timings(**{**FAST.__dict__, "hang_timeout": 0.5})
    with harness.session(timings=timings) as session:
        for result in session.synthesize(takes(2)):
            got.append(result.item)
            time.sleep(0.8)  # longer than hang_timeout
    assert len(got) == 2
    assert len(harness.launches()) == 1


def test_interrupt_in_the_loop_body_does_not_wait_for_the_item_in_progress(harness):
    started = None
    timings = Timings(**{**FAST.__dict__, "hang_timeout": 60.0})
    with pytest.raises(KeyboardInterrupt):
        with harness.session("item-error=t9", delay=2.0, timings=timings) as session:
            for _ in session.synthesize(takes(3)):
                started = time.monotonic()
                raise KeyboardInterrupt
    assert time.monotonic() - started < 1.5  # the next item alone takes 2 s
    assert wait_dead(harness.launches()[0]["pid"])


def test_after_an_abandoned_request_the_next_one_works(harness):
    with harness.session(delay=0.3) as session:
        for _ in session.synthesize(takes(5)):
            break
        assert [r.item for r in session.synthesize(takes(1, steps=(16,)))] == ["t0"]
    assert len(harness.launches()) == 1


# -- fix round 1 ---------------------------------------------------------------------------


def test_a_stop_seen_right_after_sending_a_request_is_honoured(harness, project):
    """Stop written during start-up: the cancel follows the request at once and must hold."""
    got = []
    threading.Timer(0.5, lambda: write_control(project, "stop")).start()
    with harness.session("slow-start=1", delay=0.2) as session:
        with pytest.raises(StopRequested):
            for result in session.synthesize(takes(20)):
                got.append(result.item)
    assert len(got) <= 1


def test_a_game_frees_the_lock_and_releases_the_engines(harness, project, monkeypatch):
    from fullcast import container

    sent = []
    original = container.WorkerProcess.send
    monkeypatch.setattr(
        container.WorkerProcess,
        "send",
        lambda self, kind, **f: sent.append(kind) or original(self, kind, **f),
    )
    free_during_game = []

    def on_read(reads, playing):
        if playing and reads >= 8:
            free_during_game.append(harness.lock_is_free())

    probe = Readings(lambda n: 4 <= n <= 9, on_read)
    with harness.session(delay=0.05, guard=guard(project, probe)) as session:
        assert len(list(session.synthesize(takes(10)))) == 10
    assert free_during_game and all(free_during_game)
    assert "cancel" in sent and "release" in sent
    assert sent.index("cancel") < sent.index("release")


def test_a_worker_holding_cuda_after_release_is_removed(harness, project):
    with harness.session("cuda-leak") as session:
        assert len(list(session.synthesize(takes(1)))) == 1
        session.release_gpu()
        first = harness.launches()[0]["pid"]
        assert wait_dead(first)
        assert len(list(session.synthesize(takes(1)))) == 1
    assert len(harness.launches()) == 2
    assert "worker_cuda_leak" in kinds(project)


def test_an_interrupt_during_start_up_leaves_nothing(harness):
    import _thread

    timings = Timings(**{**FAST.__dict__, "start_timeout": 30})
    with pytest.raises(KeyboardInterrupt):
        with harness.session("slow-start=10", timings=timings) as session:
            threading.Timer(1.0, _thread.interrupt_main).start()
            list(session.synthesize(takes(1)))
    assert wait_dead(harness.launches()[0]["pid"])
    assert harness.lock_is_free()


def test_an_interrupt_during_the_lock_wait_leaves_nothing(harness):
    import _thread

    holder = harness.lock()
    holder_proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from fullcast.gpu import GpuLock;"
            "l = GpuLock(Path(sys.argv[1]), Path(sys.argv[2]), poll=0.02);"
            "l.acquire(); print('held', flush=True); sys.stdin.readline()",
            str(holder.lock_file),
            str(holder.queue_dir),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder_proc.stdout.readline().strip() == "held"
        with pytest.raises(KeyboardInterrupt):
            with harness.session() as session:
                threading.Timer(0.5, _thread.interrupt_main).start()
                list(session.synthesize(takes(1)))
        assert harness.launches() == []
        assert list(holder.queue_dir.iterdir()) == []  # our ticket is gone
    finally:
        holder_proc.stdin.close()
        holder_proc.wait(10)
    assert harness.lock_is_free()


def test_request_and_item_errors_stay_private_for_a_restricted_volume(harness, project):
    with harness.session(f"request-error,secret={SECRET}", volume="vol05") as session:
        with pytest.raises(WorkerRequestError) as caught:
            list(session.synthesize(takes(1)))
    assert SECRET not in str(caught.value)
    assert SECRET not in caught.value.render()
    assert "build/private/" in caught.value.render()
    with harness.session(f"item-error=t0,secret={SECRET}", volume="vol05") as session:
        results = {r.item: r for r in session.synthesize(takes(2))}
    assert SECRET in results["t0"].error  # given to the caller, never shown
    visible = project.events_path.read_text(encoding="utf-8")
    visible += project.status_path.read_text(encoding="utf-8")
    assert SECRET not in visible


def test_a_stall_always_restarts_with_fewer_sequences(harness, project):
    config = project.config_path
    config.write_text(
        config.read_text(encoding="utf-8").replace("# max_sequences = 6", "max_sequences = 4"),
        encoding="utf-8",
    )
    harness.project = Project.load(project.root)
    with harness.session("hang-after=1,once") as session:
        assert len(list(session.synthesize(takes(3)))) == 3
    first, second = harness.requests()
    assert first["params"]["engine"]["max_sequences"] == 4
    assert second["params"]["engine"]["max_sequences"] == 3


def test_the_voice_windows_setting_goes_with_each_synthesis(harness, project):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    assert "# batch_voice_windows = false" in text
    config.write_text(text.replace("# batch_voice_windows = false", "batch_voice_windows = true"),
                      encoding="utf-8")  # fmt: skip
    harness.project = Project.load(project.root)
    with harness.session() as session:
        assert len(list(session.synthesize(takes(2)))) == 2
    assert [r["params"]["engine"]["batch_voice_windows"] for r in harness.requests()] == [True]
    assert [r["params"]["engine"]["spoken_numbers"] for r in harness.requests()] == [False]


def test_the_numbers_setting_goes_with_each_synthesis(harness, project):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('# numbers = "spoken"', 'numbers = "spoken"'), "utf-8")
    harness.project = Project.load(project.root)
    with harness.session() as session:
        assert len(list(session.synthesize(takes(2)))) == 2
    assert [r["params"]["engine"]["spoken_numbers"] for r in harness.requests()] == [True]


def test_a_stop_is_seen_while_draining_an_abandoned_request(harness, project):
    timings = Timings(**{**FAST.__dict__, "hang_timeout": 60.0})
    with harness.session(delay=2.0, timings=timings) as session:
        for _ in session.synthesize(takes(5)):
            break
        write_control(project, "stop")
        started = time.monotonic()
        with pytest.raises(StopRequested):
            list(session.synthesize(takes(1)))
        assert time.monotonic() - started < 1.5  # the item in progress alone takes 2 s


def test_a_newer_protocol_is_reported_at_once(harness):
    timings = Timings(**{**FAST.__dict__, "start_timeout": 20})
    started = time.monotonic()
    with harness.session("bad-version", timings=timings) as session:
        with pytest.raises(WorkerStartError) as caught:
            list(session.synthesize(takes(1)))
    assert "protocol 2" in str(caught.value)
    assert time.monotonic() - started < 10


def test_outside_files_are_mounted_one_by_one(harness, project, tmp_path):
    voices = tmp_path / "voices-elsewhere"
    voices.mkdir()
    (voices / "ref.wav").write_bytes(b"x")
    (voices / "lora").mkdir()
    take = Take("x", "Hi.", "build/x.wav", str(voices / "ref.wav"), None, (1,), 10, 2.0,
                lora=str(voices / "lora"))  # fmt: skip
    with harness.session() as session:
        assert len(list(session.synthesize([take]))) == 1
        assert session._external == [voices / "ref.wav", voices / "lora"]
        missing = Take("y", "Hi.", "build/y.wav", str(voices / "nope.wav"), None, (1,), 10, 2.0)
        assert [r.error_code for r in session.synthesize([missing])] == ["missing_file"]
        assert session._external == [voices / "ref.wav", voices / "lora"]


def test_the_lock_is_freed_even_if_removing_the_worker_is_interrupted(harness, monkeypatch):
    session = harness.session()
    with session:
        assert len(list(session.synthesize(takes(1)))) == 1

        def interrupted():
            raise KeyboardInterrupt

        monkeypatch.setattr(session, "_shutdown_worker", interrupted)
        monkeypatch.setattr(session, "_kill_worker", interrupted)
        with pytest.raises(KeyboardInterrupt):
            session.close()
    assert harness.lock_is_free()
    monkeypatch.undo()
    session._kill_worker()  # the test kept it alive on purpose: remove it now


def test_an_interrupt_right_after_the_worker_process_starts_kills_it(harness, monkeypatch):
    from fullcast import container

    original = container.WorkerProcess.start
    pids = []

    def start_then_interrupt(self):
        original(self)
        pids.append(self._proc.pid)
        raise KeyboardInterrupt

    monkeypatch.setattr(container.WorkerProcess, "start", start_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        with harness.session("slow-start=5") as session:
            list(session.synthesize(takes(1)))
    assert not alive(pids[0])  # killed on the way out, not left to time out


def test_a_worker_on_another_wire_version_is_refused_even_if_it_claims_ours(harness):
    timings = Timings(**{**FAST.__dict__, "start_timeout": 20})
    started = time.monotonic()
    with harness.session("wire-version-only", timings=timings) as session:
        with pytest.raises(WorkerStartError) as caught:
            list(session.synthesize(takes(1)))
    assert "protocol 2" in str(caught.value)
    assert time.monotonic() - started < 10


def test_a_missing_outside_file_fails_its_item_only(harness, project, tmp_path):
    voices = tmp_path / "voices-elsewhere"
    voices.mkdir()
    (voices / "ref.wav").write_bytes(b"x")
    good = Take("x", "Hi.", "build/x.wav", str(voices / "ref.wav"), None, (1,), 10, 2.0)
    missing = Take("y", "Hi.", "build/y.wav", str(voices / "nope.wav"), None, (1,), 10, 2.0)
    no_lora = Take("z", "Hi.", "build/z.wav", "voices/ref.wav", None, (1,), 10, 2.0,
                   lora=str(voices / "no-lora"))  # fmt: skip
    with harness.session() as session:
        results = {r.item: r for r in session.synthesize([good, missing, no_lora])}
        assert results["x"].ok
        assert results["y"].error_code == "missing_file" and results["y"].source is missing
        assert results["z"].error_code == "missing_file"
        heard = {r.item: r for r in session.transcribe([voices / "ref.wav", voices / "gone.wav"])}
    assert [r.ok for r in heard.values()].count(True) == 1
    assert next(r for r in heard.values() if not r.ok).error_code == "missing_file"
    assert not (voices / "nope.wav").exists()  # never created by a mount


def test_outside_files_given_at_start_never_restart_the_worker(harness, project, tmp_path):
    voices = tmp_path / "voices-elsewhere"
    (voices / "lora").mkdir(parents=True)
    for name in ("a.wav", "b.wav"):
        (voices / name).write_bytes(b"x")
    outside = [voices / "a.wav", voices / "b.wav", voices / "lora", voices / "later.wav"]
    with harness.session(outside=outside) as session:
        first = Take("x", "Hi.", "build/x.wav", str(voices / "a.wav"), None, (1,), 10, 2.0)
        assert [r.ok for r in session.synthesize([first])] == [True]
        second = Take("y", "Hi.", "build/y.wav", str(voices / "b.wav"), None, (1,), 10, 2.0,
                      lora=str(voices / "lora"))  # fmt: skip
        assert [r.ok for r in session.synthesize([second])] == [True]
        assert [r.ok for r in session.transcribe([voices / "a.wav"])] == [True]
        (voices / "lora" / "inner.wav").write_bytes(b"x")  # inside a mounted folder: no new mount
        assert [r.ok for r in session.transcribe([voices / "lora" / "inner.wav"])] == [True]
        assert len(session._external) == 3
    assert len(harness.launches()) == 1
    assert harness.requests()[3]["params"]["files"] == [(voices / "lora" / "inner.wav").as_posix()]
    sent = harness.requests()[1]["params"]["takes"][0]
    assert sent["reference"] == (voices / "b.wav").as_posix()
    assert sent["lora"] == (voices / "lora").as_posix()


def test_files_inside_an_outside_folder_given_at_start_share_its_mount(harness, tmp_path):
    voices = tmp_path / "voices-elsewhere"
    (voices / "calm").mkdir(parents=True)
    (voices / "calm" / "a.wav").write_bytes(b"x")
    (voices / "b.wav").write_bytes(b"x")
    outside = [voices / "calm" / "a.wav", voices / "b.wav", voices]
    with harness.session(outside=outside) as session:
        assert session._external == [voices]
        take = Take("x", "Hi.", "build/x.wav", str(voices / "calm" / "a.wav"), None, (1,), 10, 2.0)
        assert [r.ok for r in session.synthesize([take])] == [True]
    assert harness.requests()[0]["params"]["takes"][0]["reference"].endswith("/calm/a.wav")


def test_transcribe_passes_its_options_to_the_worker(harness, project):
    (project.root / "a.wav").write_bytes(b"x")
    with harness.session() as session:
        assert [r.ok for r in session.transcribe(["a.wav"], "fr", False, detect_language=True)] == [
            True
        ]
    params = harness.requests()[0]["params"]
    assert params == {"files": ["a.wav"], "language": "fr", "word_timestamps": False,
                      "detect_language": True}  # fmt: skip


def test_cut_audio_mounts_an_outside_source_and_writes_inside(harness, project, tmp_path):
    from fullcast.worker.protocol import CutItem

    raw = tmp_path / "recordings" / "raw.mp3"
    raw.parent.mkdir()
    raw.write_bytes(b"x")
    items = [
        CutItem("w", str(raw), "build/tmp/w.wav", start=1.5, end=9.0),
        CutItem("gone", str(tmp_path / "gone.mp3"), "build/tmp/g.wav"),
    ]
    with harness.session(outside=[raw]) as session:
        results = {r.item: r for r in session.cut_audio(items)}
    assert results["gone"].error_code == "missing_file"
    assert results["w"].ok and results["w"].data.seconds == 1.0
    sent = harness.requests()[0]["params"]["items"][0]
    assert sent["output"] == "build/tmp/w.wav" and sent["source"].endswith("/raw.mp3")
    assert sent["start"] == 1.5 and sent["end"] == 9.0


def test_holding_the_gpu_starts_no_worker(harness):
    with harness.session() as session:
        session.hold_gpu()
        assert session.lock.held and harness.launches() == []
    assert harness.lock_is_free()


# -- ops that need no GPU ------------------------------------------------------------------


def cuts(project, n: int) -> list:
    from fullcast.worker.protocol import CutItem

    (project.root / "rec.wav").write_bytes(b"x")
    return [CutItem(f"c{i}", "rec.wav", f"build/tmp/c{i}.wav") for i in range(n)]


def test_a_no_gpu_op_never_takes_the_gpu_lock(harness, project):
    seen = []
    with harness.session() as session:
        for _ in session.cut_audio(cuts(project, 2)):
            seen.append((session.lock.held, harness.lock_is_free()))
    assert seen == [(False, True), (False, True)]
    assert len(harness.launches()) == 1
    assert not {"gpu_acquired", "gpu_wait"} & set(kinds(project))


def test_a_no_gpu_op_runs_inside_gpu_released(harness, project):
    with harness.session() as session:
        list(session.synthesize(takes(1)))
        with session.gpu_released():
            results = list(session.cut_audio(cuts(project, 1)))
            assert results[0].ok and harness.lock_is_free()
            with pytest.raises(SessionMisuse):
                list(session.synthesize(takes(1)))
    assert len(harness.launches()) == 1  # the same worker served both


def test_a_released_gpu_is_not_taken_back_by_a_no_gpu_op(harness, project):
    with harness.session() as session:
        list(session.synthesize(takes(1)))
        session.release_gpu()
        assert harness.lock_is_free()
        list(session.cut_audio(cuts(project, 1)))
        assert not session.lock.held and harness.lock_is_free()
        list(session.synthesize(takes(1)))  # a GPU op takes it again
        assert session.lock.held


def test_a_no_gpu_op_waits_for_no_model_loading(harness, project):
    # 1.5 s announced as "loading": over hang_timeout (1 s), under load_timeout (3 s). A
    # no-GPU op loads no model: the silence is a stall, as for any other silence.
    with harness.session("load-seconds=1.5") as session:
        with pytest.raises(WorkerHang):
            list(session.cut_audio(cuts(project, 1)))
    assert "worker_hang" in kinds(project)


def test_a_no_gpu_op_waits_for_no_gpu_held_by_another_job(harness, project):
    holder = harness.lock()
    assert holder.acquire()
    # should the session wait for the GPU after all, a stop ends the test instead of a hang
    timer = threading.Timer(5.0, lambda: write_control(project, "stop"))
    timer.start()
    try:
        with harness.session() as session:
            assert [r.ok for r in session.cut_audio(cuts(project, 1))] == [True]
    finally:
        timer.cancel()
        holder.release()
    assert "gpu_wait" not in kinds(project)


def test_stop_during_a_no_gpu_op_is_honoured(harness, project):
    got = []
    with harness.session(delay=0.1) as session:
        with pytest.raises(StopRequested):
            for result in session.cut_audio(cuts(project, 20)):
                got.append(result.item)
                if len(got) == 1:
                    write_control(project, "stop")
    assert 1 <= len(got) < 20
    assert read_status(project).state == "stopped"


def test_pause_during_a_no_gpu_op_waits_without_the_gpu(harness, project):
    seen_free = []

    def resume_later():
        time.sleep(0.4)
        seen_free.append(harness.lock_is_free())
        write_control(project, "run")

    got = []
    with harness.session(delay=0.05) as session:
        for result in session.cut_audio(cuts(project, 6)):
            got.append(result.item)
            if len(got) == 1:
                write_control(project, "pause")
                threading.Thread(target=resume_later).start()
        assert not session.lock.held
    assert sorted(got) == sorted(f"c{i}" for i in range(6))
    assert seen_free == [True]
    events = kinds(project)
    assert events.index("paused") < events.index("resumed")
    assert "gpu_acquired" not in events


def test_encode_m4b_sends_worker_paths_and_takes_no_gpu(harness, project):
    from fullcast.worker.protocol import ChapterMark, Encoded, EncodeItem

    (project.root / "covers").mkdir()
    (project.root / "covers" / "vol01.jpg").write_bytes(b"x")
    item = EncodeItem("vol01", (str(project.root / "build/chapters/vol01/01.wav"),),
                      "build/m4b/vol01.m4b.part", "build/private/tmp/m4b",
                      (ChapterMark("One", 0, 1000),), cover="covers/vol01.jpg")  # fmt: skip
    with harness.session() as session:
        (result,) = session.encode_m4b([item])
        assert not session.lock.held
    assert isinstance(result.data, Encoded)
    sent = harness.requests()[0]
    assert sent["op"] == "encode_m4b"
    assert sent["params"]["items"][0]["inputs"] == ["build/chapters/vol01/01.wav"]
    assert (project.root / "build/m4b/vol01.m4b.part").is_file()


def test_a_stage_set_by_the_caller_leads_the_step_in_the_status(harness, project):
    seen = []
    with harness.session() as session:
        session.stage = "produce.generate"
        for _ in session.synthesize(takes(2)):
            seen.append(read_status(project).step)
    assert seen and all(step == "produce.generate:synthesize" for step in seen)


def test_normal_shutdown_waits_for_worker_bound():
    from fullcast.worker.main import STOP_BOUND

    assert Timings().shutdown_timeout >= STOP_BOUND


@pytest.mark.parametrize("command", ["stop", "pause"])
def test_cancel_while_loading(harness, project, command):
    def control():
        while not (harness.state / "requests.jsonl").exists():
            time.sleep(0.02)
        write_control(project, command)
        if command == "pause":
            while not harness.lock_is_free():
                time.sleep(0.02)
            write_control(project, "run")

    thread = threading.Thread(target=control, daemon=True)
    thread.start()
    with harness.session("start-seconds=2") as session:
        if command == "stop":
            with pytest.raises(StopRequested):
                list(session.synthesize(takes(1)))
        else:
            assert len(list(session.synthesize(takes(1)))) == 1
    thread.join(5)
    assert len(harness.launches()) == (2 if command == "pause" else 1)
    assert "loading interrupted" in session.log_path.read_text(encoding="utf8")
    assert harness.lock_is_free()


# -- fix wave of lot 4 (area B) ------------------------------------------------------------


class Kinds:
    """A probe giving ``readings`` in turn (the last one for ever)."""

    def __init__(self, *readings):
        self.readings, self.reads = list(readings), 0

    def read(self):
        self.reads += 1
        return self.readings[min(self.reads, len(self.readings)) - 1]


def test_a_pause_for_a_graphics_and_compute_program_is_no_crash(harness, project):
    """B1: nvidia-smi pmon types such a program C+G, which is no event label as it is."""
    both = Reading(processes=(ProcessUse("Hybrid", 4321, "C+G", 90.0, 3_000_000_000),))
    probe = Kinds(IDLE, IDLE, both, both, both, both, both, IDLE)
    with harness.session(delay=0.05, guard=guard(project, probe)) as session:
        assert len(list(session.synthesize(takes(6)))) == 6
    paused = next(e for e in read_events(project) if e["kind"] == "guard_paused")
    assert paused["use"] == "c_g" and paused["pid"] == 4321


def test_a_game_started_during_the_lock_wait_is_confirmed_first(harness, project):
    """B4: after a long lock wait, a game that started meanwhile is confirmed before the
    engine is started, not found 6-9 s after loading it."""
    holder = harness.lock()
    holder_proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; from fullcast.gpu import GpuLock;"
            "l = GpuLock(Path(sys.argv[1]), Path(sys.argv[2]), poll=0.02);"
            "l.acquire(); print('held', flush=True); sys.stdin.readline()",
            str(holder.lock_file),
            str(holder.queue_dir),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    started = []
    probe = Readings(lambda n: bool(started) and n - started[0] <= 6)

    def game_starts_and_lock_frees():
        started.append(probe.reads)
        holder_proc.stdin.close()

    try:
        assert holder_proc.stdout.readline().strip() == "held"
        threading.Timer(0.5, game_starts_and_lock_frees).start()
        with harness.session(delay=0.05, guard=guard(project, probe)) as session:
            assert len(list(session.synthesize(takes(2)))) == 2
    finally:
        if holder_proc.stdin and not holder_proc.stdin.closed:
            holder_proc.stdin.close()
        holder_proc.wait(10)
    names = kinds(project)
    assert "gpu_wait" in names
    assert names.index("guard_paused") < names.index("worker_start")


def test_a_blindness_that_comes_back_after_a_recovery_is_said_again(harness, project):
    """B5: each blindness is said, not once per reason for the whole session."""
    blind = Reading.cannot_see("probe_failed", "the counters failed")
    probe = Kinds(blind, IDLE, IDLE, blind, blind, IDLE)
    with harness.session(delay=0.05, guard=guard(project, probe)) as session:
        for _ in session.synthesize(takes(12)):
            time.sleep(0.03)
    said = [e for e in read_events(project) if e["kind"] == "guard_blind"]
    assert len(said) == 2


def test_a_pause_while_a_request_only_reads_its_inputs_keeps_the_worker(harness, project):
    # "loading" without an engine start (the engine already runs): the worker honours the
    # pause itself within seconds; removing it would cost a container and an engine start
    def control():
        while not (harness.state / "requests.jsonl").exists():
            time.sleep(0.02)
        write_control(project, "pause")
        while not harness.lock_is_free():
            time.sleep(0.02)
        write_control(project, "run")

    thread = threading.Thread(target=control, daemon=True)
    thread.start()
    with harness.session("load-seconds=1") as session:
        assert len(list(session.synthesize(takes(1)))) == 1
    thread.join(5)
    assert len(harness.launches()) == 1
    assert "loading interrupted" not in session.log_path.read_text(encoding="utf8")


def test_a_run_says_once_that_the_machine_settings_cannot_be_read_and_stays_guarded(
    project, harness, capsys
):
    """Lot 4 corrective round (B2 a): an unreadable machine.json is not "never set": the run
    says it in one plain line and an event when it starts, and guards with the default rule
    until it is fixed."""
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"guard": {"enabled": false,}}', encoding="utf-8")  # a trailing comma
    with harness.session() as session:
        assert session.guard.poll(0.0).state != "off"  # guarded, as if the switch were on
    err = capsys.readouterr().err
    assert err.count("cannot be read") == 1 and str(path) in err
    assert "the guard is on with its default rule" in err
    assert "guard_settings_unreadable" in [e["kind"] for e in read_events(project)]


# -- the phonemes heard ---------------------------------------------------------------------


def test_phonemes_come_back_by_id_and_a_missing_file_fails_alone(harness, project, tmp_path):
    (project.root / "a.wav").write_bytes(b"RIFF")
    with harness.session() as session:
        items = [PhonemeItem("x", "a.wav"), PhonemeItem("y", str(tmp_path / "gone.wav"))]
        results = list(session.phonemes(items))
    by_id = {r.item: r for r in results}
    assert [p.symbol for p in by_id["x"].data.phonemes] == ["a", "b"]
    assert not by_id["y"].ok
    assert [r["op"] for r in harness.requests()] == ["phonemes"]


@pytest.mark.parametrize(
    "chosen, expected",
    [("k o", (["k", "o"], ["k", "o"])), ('{"x": "s a", "*": "z"}', (["s", "a"], ["z"]))],
)
def test_the_fake_gives_the_phonemes_a_test_chooses(
    harness, project, monkeypatch, chosen, expected
):
    monkeypatch.setenv("FULLCAST_FAKE_PHONEMES", chosen)
    (project.root / "a.wav").write_bytes(b"RIFF")
    with harness.session() as session:
        results = list(session.phonemes([PhonemeItem("x", "a.wav"), PhonemeItem("y", "a.wav")]))
    assert tuple([p.symbol for p in r.data.phonemes] for r in results) == expected


def test_the_fake_can_refuse_phonemes_as_an_old_image_does(harness, project):
    (project.root / "a.wav").write_bytes(b"RIFF")
    with harness.session("no-phonemes") as session:
        with pytest.raises(WorkerRequestError) as caught:
            list(session.phonemes([PhonemeItem("x", "a.wav")]))
    assert caught.value.code == "not_implemented"
