"""The Guard tab's routes: the machine's switch (written through ``machine``, redirected to
the test's folder by the root conftest), the thresholds in force, the GPU lock and its
queue, the live reading, the history of pauses.

No real probe and no real GPU lock: the probe is a stand-in and the lock files are the
test's own (``conftest``).
"""

from __future__ import annotations

import json
import os
import threading
import time

import pytest
from ui_client import TOKEN, call, post_json

from fullcast import gpu, gpu_activity, machine
from fullcast.events import EventLog, Status
from fullcast.gpu_activity import ProcessUse, Reading
from fullcast.produce_state import VolumeLock
from fullcast.project import Project
from fullcast.spoilers import Label
from fullcast.ui.server import make_server

GB = 1_000_000_000


class CountingProbe:
    def __init__(self, reading):
        self.reading = reading
        self.reads = 0

    def read(self):
        self.reads += 1
        return self.reading


@pytest.fixture
def probe(monkeypatch):
    def install(reading):
        found = CountingProbe(reading)
        monkeypatch.setattr(gpu_activity, "default_probe", lambda: found)
        return found

    return install


def gpu_state(server, live=True):
    answer = call(server, "/api/gpu?live=1" if live else "/api/gpu")
    assert answer.status == 200, answer.body[:300]
    return answer.json()


def test_the_switch_has_three_states_and_is_written_through_the_machine_settings(server, project):
    data = gpu_state(server)
    assert data["switch"] is None
    assert data["project_guarded"] is False  # never set, and no pause_for_games here
    answer = post_json(server, "/api/guard", {"enabled": True})
    assert answer.status == 200 and answer.json() == {"switch": True}
    assert machine.guard_enabled() is True
    assert machine.settings_path().is_file()
    data = gpu_state(server)
    assert data["switch"] is True and data["project_guarded"] is True
    assert post_json(server, "/api/guard", {"enabled": False}).status == 200
    assert machine.guard_enabled() is False
    assert gpu_state(server)["switch"] is False


def test_never_set_follows_the_projects_old_key(project):
    config = project.root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("[gpu]\n", "[gpu]\npause_for_games = true\n", 1), "utf-8")
    with make_server(Project.load(project.root), port=0, token=TOKEN) as server:
        data = gpu_state(server)
    assert data["switch"] is None
    assert data["project_guarded"] is True and data["legacy_keys"] is True


@pytest.mark.parametrize("body", [
    {"enabled": "on"}, {"enabled": 1}, {"enabled": None}, {}, {"enabled": True, "x": 1}, [True],
])  # fmt: skip
def test_a_switch_value_outside_on_and_off_is_refused(server, body):
    answer = post_json(server, "/api/guard", body)
    assert answer.status == 400
    assert machine.guard_enabled() is None
    assert not machine.settings_path().exists()


def test_the_thresholds_in_force_are_shown(server):
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"guard": {"busy_percent": 30, "ignore": ["Tool.exe"]}}), "utf-8")
    rule = gpu_state(server)["rule"]
    assert rule["busy_percent"] == 30.0
    assert rule["busy_memory_gb"] == machine.BUSY_MEMORY_GB
    assert rule["busy_readings"] == machine.BUSY_READINGS
    assert rule["clear_seconds"] == machine.CLEAR_SECONDS
    assert rule["interval_seconds"] == machine.INTERVAL_SECONDS
    assert rule["ignore"] == ["tool.exe"] and rule["always_busy"] == []


def test_a_blind_guard_says_why(server):
    reading = gpu_state(server)["reading"]
    assert reading["source"] == "server"
    assert reading["blind"] == "no_probe"  # the tests' probe sees nothing
    assert reading["processes"] == []


def test_the_live_reading_names_each_process_and_its_use(server, probe):
    probe(Reading(
        processes=(ProcessUse("<b>Game</b>.exe", 4242, "3D", 61.5, 3 * GB),
                   ProcessUse("dwm.exe", 900, "3D", 3.0, GB),
                   ProcessUse("browser.exe", 77, "3D", 2.0, GB // 10)),
        own=(ProcessUse("vmwp.exe", 12, "3D", 97.0, 9 * GB),),
    ))  # fmt: skip
    reading = gpu_state(server)["reading"]
    assert reading["blind"] is None
    first = reading["processes"][0]
    assert first == {"name": "<b>Game</b>.exe", "pid": 4242, "kind": "3D", "percent": 61.5,
                     "memory_gb": 3.0, "counted": True}  # fmt: skip
    assert reading["processes"][1]["name"] == "dwm.exe"
    assert reading["processes"][1]["counted"] is False
    assert reading["busy_process"] == "<b>Game</b>.exe"
    assert reading["engine"] == {"percent": 97.0, "memory_gb": 9.0}


def test_no_probe_runs_unless_the_guard_tab_asks(server, probe):
    found = probe(Reading())
    data = gpu_state(server, live=False)
    assert found.reads == 0
    assert data["reading"] is None and data["lock"] is None


def test_the_probe_is_read_at_most_once_per_interval(server, probe):
    found = probe(Reading())
    for _ in range(3):
        gpu_state(server)
    assert found.reads == 1


def test_no_second_probe_while_a_production_runs(server, project, probe):
    found = probe(Reading())
    (project.text_dir / "vol01").mkdir(parents=True, exist_ok=True)
    log = EventLog(project)
    held = threading.Event()
    done = threading.Event()

    def run():
        with VolumeLock(project.root, "vol01").held(project):
            log.write_status(Status(state="paused_game", step="produce.generate:synthesize",
                                    volume="vol01", done=3, total=9, guard="busy"))  # fmt: skip
            log.emit("guard_paused", volume="vol01", pid=4242, percent=61.5, memory_gb=3.0,
                     use=Label("3d"),
                     details={"program": "zqgame.exe"})  # fmt: skip
            held.set()
            done.wait(10)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert held.wait(10)
        reading = gpu_state(server)["reading"]
        assert found.reads == 0
        assert reading["source"] == "production"
        assert reading["state"] == "busy" and reading["volume"] == "vol01"
        assert reading["pause"]["pid"] == 4242 and reading["pause"]["percent"] == 61.5
        assert reading["pause"]["name"] == "zqgame.exe"  # vol01 is read: its details show
        machine.set_guard(True)
        assert call(server, "/api/overview").json()["guard"] == "paused"  # said on every view
    finally:
        done.set()
        thread.join(10)


def test_the_gpu_lock_and_its_queue(server, project):
    lock_file, queue = gpu.default_lock_paths()
    data = gpu_state(server)
    assert data["lock"] == {"held": False, "queue": []}
    holder = gpu.GpuLock(lock_file, queue)
    assert holder.acquire()
    try:
        queue.mkdir(parents=True, exist_ok=True)
        now = time.time_ns()
        (queue / f"{now - 30 * 10**9}_123").touch()  # waiting for 30 s
        stale = queue / f"{now - 900 * 10**9}_124"
        stale.touch()
        os.utime(stale, (time.time() - 900, time.time() - 900))  # dead: not refreshed
        (queue / "notes.txt").touch()  # not a ticket
        data = gpu_state(server)
        assert data["lock"]["held"] is True
        waits = [t["waiting_seconds"] for t in data["lock"]["queue"]]
        assert len(waits) == 1 and 25 <= waits[0] <= 60
    finally:
        holder.release()
    assert gpu_state(server)["lock"]["held"] is False


def test_the_history_of_pauses_comes_from_the_guard_events(server, project):
    log = EventLog(project)
    for volume in ("vol01", "vol03"):
        log.emit("guard_paused", volume=volume, pid=4242, percent=61.5, memory_gb=3.0,
                 details={"program": f"zq{volume}game.exe"})  # fmt: skip
        log.emit("guard_resumed", volume=volume, seconds=125.0, switched_off=False)
    log.emit("take_kept", volume="vol01", attempts=1, score=0.9, accepted=True)
    answer = call(server, "/api/gpu")
    history = answer.json()["history"]
    assert [(e["kind"], e["volume"]) for e in history] == [
        ("guard_paused", "vol01"), ("guard_resumed", "vol01"),
        ("guard_paused", "vol03"), ("guard_resumed", "vol03"),
    ]  # fmt: skip
    assert history[0]["fields"]["percent"] == 61.5
    assert history[0]["details"] == {"program": "zqvol01game.exe"}
    assert "zqvol03game" not in answer.body.decode("utf-8")


def test_no_server_reading_while_another_job_holds_the_gpu(server, probe):
    found = probe(Reading())
    lock_file, queue = gpu.default_lock_paths()
    holder = gpu.GpuLock(lock_file, queue)
    assert holder.acquire()
    try:
        data = gpu_state(server)
        assert found.reads == 0
        assert data["reading"] == {"source": "skipped", "reason": "lock_held"}
        assert data["lock"]["held"] is True
    finally:
        holder.release()
    assert gpu_state(server)["reading"]["source"] == "server" and found.reads == 1


# -- fix wave of lot 4 (area B) ------------------------------------------------------------


def test_an_unreadable_settings_file_is_said_and_the_switch_refuses_to_write_over_it(server):
    """B2: the tab says the defaults are in force; the switch answers 409, file untouched."""
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    broken = '{"guard": {"busy_percent": 40,}}'
    path.write_text(broken, encoding="utf-8")
    assert gpu_state(server)["settings_unreadable"] is True
    answer = post_json(server, "/api/guard", {"enabled": True})
    assert answer.status == 409 and answer.json()["error"] == "settings_unreadable"
    assert str(path) not in answer.body.decode("utf-8", "replace")
    assert path.read_text(encoding="utf-8") == broken


def test_a_settings_file_that_cannot_be_written_is_refused_plainly(server, monkeypatch):
    """Corrective round (B2 b): a read-only machine.json: 409, not a 500."""
    path = machine.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"guard": {"enabled": false}}', encoding="utf-8")

    def refused(target, text):
        raise PermissionError(13, "Access is denied", str(target))

    monkeypatch.setattr(machine, "atomic_write_text", refused)
    answer = post_json(server, "/api/guard", {"enabled": True})
    assert (answer.status, answer.json()) == (409, {"error": "settings_unwritable"})


def test_the_tab_shows_the_rule_a_run_of_this_work_applies(project):
    """B7: the old [gpu] games list of the project is in the rule shown and named apart."""
    config = project.root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("[gpu]\n", '[gpu]\ngames = ["Old.exe"]\n', 1), "utf-8")
    with make_server(Project.load(project.root), port=0, token=TOKEN) as server:
        data = gpu_state(server)
    assert data["rule"]["always_busy"] == ["old.exe"]
    assert data["legacy_games"] == ["Old.exe"] and data["legacy_keys"] is True


def test_one_reading_over_the_thresholds_is_not_busy_on_the_tab(server, probe, monkeypatch):
    """B6: the guard needs readings in a row; one sample over the thresholds is said as such,
    and the state stays clear until the rule would say busy."""
    found = probe(Reading(processes=(ProcessUse("Game.exe", 4242, "3D", 90.0, 3 * GB),)))
    clock = [1000.0]
    monkeypatch.setattr("fullcast.ui.guard_view.time.monotonic", lambda: clock[0])
    states = []
    for _ in range(3):
        reading = gpu_state(server)["reading"]
        states.append(reading["state"])
        assert reading["busy_process"] == "Game.exe"
        clock[0] += machine.INTERVAL_SECONDS
    assert states == ["clear", "clear", "busy"] and found.reads == 3


def test_the_overview_says_where_the_guard_stands_without_reading_the_gpu(server, probe):
    found = probe(None)
    for value, word in ((False, "off"), (True, "on")):
        machine.set_guard(value)
        assert call(server, "/api/overview").json()["guard"] == word
    assert found.reads == 0
