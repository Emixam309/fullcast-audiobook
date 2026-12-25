"""The Follow-up tab's routes: a volume's progress, pause / resume / stop, starting
``fullcast produce``.

A production is played by a fake worker (a thread holding the volume lock that writes the
status and the events as ``produce`` does and obeys the control file); a start runs a stand-in
script in place of ``python -m fullcast``. No GPU, no Docker, no real production.

The shared project reads up to vol02: vol01 is read, vol03 restricted.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from ui_client import TOKEN, call, post_json

from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.events import EventLog, Status, read_control, write_control
from fullcast.produce_state import VolumeLock
from fullcast.ui import facts, jobs, views

SECRET = "Zq the secret line of the volume"
TS = "2026-12-19T10:00:{:02d}.000+00:00"


def make_volume(project, volume):
    (project.text_dir / volume).mkdir(parents=True, exist_ok=True)


def wait_for(predicate, seconds=20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def detail(server, volume):
    answer = call(server, f"/api/volumes/{volume}")
    assert answer.status == 200, answer.body[:300]
    return answer.json()


def write_events(project, records):
    project.events_path.parent.mkdir(parents=True, exist_ok=True)
    with project.events_path.open("a", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


def write_state(project, volume, steps=None, chapters=None, text=None):
    path = project.root / "build" / "produce" / f"{volume}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        text = json.dumps({"format": 2, "steps": steps or {}, "chapters": chapters or {},
                           "auto_retaken": [], "audit_file": None})  # fmt: skip
    path.write_text(text, encoding="utf-8")


def write_annotation(project, volume, chapter, segments):
    folder = project.annotations_dir / volume
    folder.mkdir(parents=True, exist_ok=True)
    annotation = Annotation(volume, chapter, "en", "abc", tuple(segments))
    (folder / f"{chapter}.json").write_text(annotation_to_json(annotation), encoding="utf-8")


def write_plan(project, volume, keys):
    path = project.root / "build" / "produce" / f"{volume}.plan.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    takes = [[key, ["0001"], 0.0] for key in keys]
    path.write_text(json.dumps({"format": 2, "chapters": [{"chapter": "01", "takes": takes}]}),
                    encoding="utf-8")  # fmt: skip


class FakeProduction(threading.Thread):
    """A production of ``volume``: holds its lock, writes status and events as ``produce``
    does, honours the control file between takes, until it has made ``total`` takes or is
    told to stop."""

    def __init__(self, project, volume, total=10_000, pace=0.02):
        super().__init__(daemon=True)
        self.project, self.volume, self.total, self.pace = project, volume, total, pace
        self.locked = threading.Event()
        self.ended = threading.Event()

    def status(self, state, done):
        EventLog(self.project).write_status(Status(
            state=state, step="produce.generate:synthesize", volume=self.volume, done=done,
            total=self.total, guard="clear",
        ))  # fmt: skip

    def run(self):
        log = EventLog(self.project)
        try:
            with VolumeLock(self.project.root, self.volume).held(self.project):
                self.locked.set()
                log.emit("produce_start", volume=self.volume)
                log.emit("generate_start", volume=self.volume, takes=self.total)
                done = 0
                while done < self.total:
                    command = read_control(self.project)
                    if command == "pause":
                        log.emit("paused", volume=self.volume)
                        self.status("paused", done)
                        while (command := read_control(self.project)) == "pause":
                            time.sleep(self.pace)
                        log.emit("resumed", volume=self.volume)
                    if command == "stop":
                        self.status("stopped", done)
                        log.emit("produce_end", volume=self.volume, ok=False)
                        return
                    done += 1
                    log.emit("take_kept", volume=self.volume, attempts=2, score=0.9,
                             accepted=True)  # fmt: skip
                    self.status("running", done)
                    time.sleep(self.pace)
                self.status("finished", done)
                log.emit("produce_end", volume=self.volume, ok=True)
        finally:
            self.ended.set()


@pytest.fixture
def production(project):
    started = []

    def start(volume="vol01", **options):
        make_volume(project, volume)
        fake = FakeProduction(project, volume, **options)
        fake.start()
        assert fake.locked.wait(10)
        started.append(fake)
        return fake

    yield start
    write_control(project, "stop")
    for fake in started:
        fake.ended.wait(10)


STAND_IN = """
import sys, time, pathlib
args = sys.argv[1:]
root = pathlib.Path(args[args.index("--project") + 1])
(root / "argv.json").write_text(__import__("json").dumps(args), encoding="utf-8")
print("stand-in produce", flush=True)
wait = root / "stand-in-seconds.txt"
time.sleep(float(wait.read_text()) if wait.exists() else 0.1)
(root / "stand-in-done.txt").write_text("done", encoding="utf-8")
"""


@pytest.fixture
def stand_in(tmp_path, monkeypatch, project):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setattr(jobs, "launcher", lambda: [sys.executable, str(script)])

    def seconds(value):
        (project.root / "stand-in-seconds.txt").write_text(str(value), encoding="utf-8")

    return seconds


# -- a volume's progress ------------------------------------------------------------------


def below_threshold_setup(project, volume):
    make_volume(project, volume)
    write_annotation(project, volume, "01", [
        Segment("0001", 1, "narr", "Plain narration.", voice="narrator"),
        Segment("0002", 1, "dia", SECRET, voice="zqhero"),
    ])  # fmt: skip
    write_state(project, volume, steps={
        "check": {"fingerprint": "a", "seconds": 2.0, "waited_seconds": 0.0},
        "generate": {"fingerprint": "b", "seconds": 100.0, "waited_seconds": 30.0},
    }, chapters={"01": {"below": ["0002"]}})  # fmt: skip
    write_plan(project, volume, ["k1", "k2", "k3", "k4"])
    write_events(project, [
        {"ts": TS.format(0), "kind": "produce_start", "volume": volume},
        {"ts": TS.format(1), "kind": "generate_start", "volume": volume, "takes": 3},
        {"ts": TS.format(2), "kind": "take_refused", "volume": volume, "reason": "too_long",
         "value": 3.0},
        {"ts": TS.format(3), "kind": "take_kept", "volume": volume, "attempts": 2, "score": 0.5,
         "accepted": False},
        {"ts": TS.format(4), "kind": "take_kept", "volume": volume, "attempts": 1, "score": 0.9,
         "accepted": True},
    ])  # fmt: skip


def test_a_volume_read_shows_its_progress_and_its_takes_below_the_threshold(server, project):
    below_threshold_setup(project, "vol01")
    data = detail(server, "vol01")
    assert data["volume"] == "vol01" and data["restricted"] is False
    assert data["state_file"] == "ok"
    assert [s["step"] for s in data["steps"]] == ["check", "generate"]
    assert data["working_seconds"] == 102.0 and data["waiting_seconds"] == 30.0
    takes = data["takes"]
    assert takes["planned"] == 4 and takes["to_make"] == 3 and takes["made"] == 2
    assert takes["mean_attempts"] == 1.5 and takes["below_threshold"] == 1
    assert takes["refusals"] == {"too_long": 1}
    assert data["below"]["count"] == 1
    assert data["below"]["lines"] == [
        {"chapter": "01", "segment": "0002", "text": SECRET, "voice": "zqhero"}
    ]
    assert data["run"]["started_at"] == TS.format(0) and data["run"]["ok"] is None


def test_a_restricted_volume_shows_counts_and_fixed_words_only(server, project):
    below_threshold_setup(project, "vol03")
    answer = call(server, "/api/volumes/vol03")
    assert answer.status == 200
    data = answer.json()
    assert data["restricted"] is True
    assert data["below"] == {"count": 1}
    assert data["takes"]["made"] == 2 and data["takes"]["below_threshold"] == 1
    text = answer.body.decode("utf-8")
    assert "Zq" not in text and "zqhero" not in text and "narrator" not in text


def test_every_volume_comes_in_one_answer_without_its_lines(server, project, monkeypatch):
    monkeypatch.setattr(views, "RECENT", timedelta(days=36500))  # the events' date is fixed
    # the same facts in both answers, whenever their thread has ended (``test_facts``)
    monkeypatch.setattr(facts, "look", lambda *a: None)
    for volume in ("vol01", "vol03"):
        below_threshold_setup(project, volume)
    answer = call(server, "/api/volumes")
    assert answer.status == 200, answer.body[:300]
    cards = {card["volume"]: card for card in answer.json()["volumes"]}
    assert list(cards) == sorted(cards)
    # the same card as the volume's own route, but for the list
    for name in ("vol01", "vol03"):
        alone = detail(server, name)
        alone["below"].pop("lines", None)
        assert cards[name] == {**alone, "followed": True}
    assert cards["vol01"]["restricted"] is False and cards["vol03"]["restricted"] is True
    text = answer.body.decode("utf-8")  # vol01's lines are left out, vol03's never read out
    assert "Zq" not in text and "zqhero" not in text


def test_an_unknown_volume_is_not_found(server, project):
    for name in ("vol09", "notavolume", "vol"):
        answer = call(server, f"/api/volumes/{name}")
        assert answer.status == 404
        assert answer.json() == {"error": "unknown_volume"}


def test_a_state_file_that_cannot_be_read_is_said(server, project):
    make_volume(project, "vol01")
    assert detail(server, "vol01")["state_file"] == "none"
    write_state(project, "vol01", text="{ not json")
    assert detail(server, "vol01")["state_file"] == "unreadable"
    write_state(project, "vol01", text=json.dumps({"format": 2, "steps": [1, 2]}))
    assert detail(server, "vol01")["state_file"] == "unreadable"
    write_state(project, "vol01", text=json.dumps({"format": 1, "steps": {}}))
    assert detail(server, "vol01")["state_file"] == "unreadable"


def test_a_finished_volume_shows_its_report_and_where_its_book_is(server, project):
    for volume in ("vol01", "vol03"):
        make_volume(project, volume)
        write_state(project, volume, steps={
            name: {"fingerprint": "x", "seconds": 1.0, "waited_seconds": 0.5}
            for name in ("check", "plan", "generate", "m4b")
        })  # fmt: skip
        book = project.root / "build" / "m4b" / f"{volume}.m4b"
        book.parent.mkdir(parents=True, exist_ok=True)
        book.write_bytes(b"m4b")
        write_events(project, [
            {"ts": TS.format(0), "kind": "produce_start", "volume": volume},
            {"ts": TS.format(9), "kind": "produce_end", "volume": volume, "ok": True},
        ])  # fmt: skip
    read = detail(server, "vol01")
    assert read["standing"] == "book" and read["run"]["ok"] is True
    assert read["run"]["ended_at"] == TS.format(9)
    made = {"made": True, "library": None, "library_at": None, "stale": False,
            "seconds": None, "size": 3}  # fmt: skip
    dated = read["book"].pop("made_at")
    assert read["book"] == {**made, "path": "build/m4b/vol01.m4b", "library_path": None,
                            "copy_to": None}  # fmt: skip
    hidden = detail(server, "vol03")
    assert hidden["standing"] == "book"
    assert views._is_timestamp(hidden["book"].pop("made_at")) and views._is_timestamp(dated)
    assert hidden["book"] == made


def test_a_book_older_than_a_chapter_assembled_since_is_said(server, project):
    """C/I-1: a retake from the Takes tab assembles its chapter only; the book stays as it
    was, and the block says it is older than its chapters (rebuilding it is the owner's)."""
    import os

    for volume in ("vol01", "vol03"):
        make_volume(project, volume)
        book = project.root / "build" / "m4b" / f"{volume}.m4b"
        book.parent.mkdir(parents=True, exist_ok=True)
        book.write_bytes(b"m4b")
        chapter = project.root / "build" / "chapters" / volume / "01.wav"
        chapter.parent.mkdir(parents=True, exist_ok=True)
        chapter.write_bytes(b"wav")
        os.utime(chapter, ns=(book.stat().st_mtime_ns - 10**9,) * 2)
        assert detail(server, volume)["book"]["stale"] is False
        os.utime(chapter, ns=(book.stat().st_mtime_ns + 10**9,) * 2)  # a retake since
        assert detail(server, volume)["book"]["stale"] is True


def test_an_estimate_comes_from_the_pace_of_the_run(server, project):
    make_volume(project, "vol01")
    records = [{"ts": TS.format(0), "kind": "generate_start", "volume": "vol01", "takes": 30}]
    records += [{"ts": TS.format(1 + i * 2), "kind": "take_kept", "volume": "vol01",
                 "attempts": 1, "score": 0.9, "accepted": True} for i in range(10)]  # fmt: skip
    write_events(project, records)
    data = detail(server, "vol01")
    # 10 takes in 18 s: 9 intervals of 2 s, 20 takes left -> 40 s
    assert data["estimate_seconds"] == pytest.approx(40.0)
    write_events(project, [{"ts": TS.format(30), "kind": "generate_end", "volume": "vol01",
                            "made": 10}])  # fmt: skip
    assert detail(server, "vol01")["estimate_seconds"] is None


@pytest.mark.parametrize("wait", [("paused", "resumed"), ("guard_paused", "guard_resumed"),
                                  ("gpu_wait", "gpu_acquired")])  # fmt: skip
def test_the_estimate_counts_working_time_only(server, project, wait):
    """C/I-4: 10 takes at 2 s each, then a wait of an hour (a pause, the guard pausing for a
    game, the GPU lock held by another job), then 5 takes at 2 s: 15 left at 2 s each."""
    from datetime import UTC, datetime, timedelta

    make_volume(project, "vol01")
    zero = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)

    def at(seconds, kind, **fields):
        stamp = (zero + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")
        return {"ts": stamp, "kind": kind, "volume": "vol01", **fields}

    kept = {"attempts": 1, "score": 0.9, "accepted": True}
    records = [at(0, "generate_start", takes=30)]
    records += [at(1 + i * 2, "take_kept", **kept) for i in range(10)]
    records += [at(20, wait[0])]
    write_events(project, records)
    # during the wait: what was measured before it, nothing of the wait itself
    assert detail(server, "vol01")["estimate_seconds"] == pytest.approx(40.0)
    records = [at(3620, wait[1])]
    records += [at(3622 + i * 2, "take_kept", **kept) for i in range(5)]
    write_events(project, records)
    assert detail(server, "vol01")["estimate_seconds"] == pytest.approx(30.0)


# -- pause, resume, stop ------------------------------------------------------------------


def test_a_production_is_followed_paused_resumed_and_stopped_through_the_api(
    server, project, production
):
    fake = production("vol01")
    assert wait_for(lambda: (detail(server, "vol01")["activity"] or {}).get("state") == "running")
    data = detail(server, "vol01")
    assert data["activity"]["running"] is True and data["control"] == "run"

    answer = post_json(server, "/api/volumes/vol01/control", {"command": "pause"})
    assert answer.status == 200, answer.body
    assert answer.json()["command"] == "pause"
    assert read_control(project) == "pause"
    # the page shows what the production reports: paused once it said so, not before
    assert wait_for(lambda: detail(server, "vol01")["activity"]["state"] == "paused")
    made = detail(server, "vol01")["takes"]["made"]
    time.sleep(0.3)
    assert detail(server, "vol01")["takes"]["made"] == made  # nothing made while paused

    assert post_json(server, "/api/volumes/vol01/control", {"command": "run"}).status == 200
    assert wait_for(lambda: detail(server, "vol01")["takes"]["made"] > made)
    assert detail(server, "vol01")["activity"]["state"] == "running"

    assert post_json(server, "/api/volumes/vol01/control", {"command": "stop"}).status == 200
    assert fake.ended.wait(10)
    data = detail(server, "vol01")
    assert data["activity"]["state"] == "stopped"
    assert data["run"]["ok"] is False


def test_control_is_refused_for_a_volume_that_is_not_at_work(server, project, production):
    make_volume(project, "vol02")
    answer = post_json(server, "/api/volumes/vol02/control", {"command": "pause"})
    assert answer.status == 409 and answer.json() == {"error": "not_running"}
    production("vol01")
    assert wait_for(lambda: (detail(server, "vol01")["activity"] or {}).get("state") == "running")
    # the control file is the work's: a pause asked for vol02 would pause vol01
    answer = post_json(server, "/api/volumes/vol02/control", {"command": "pause"})
    assert answer.status == 409
    assert read_control(project) == "run"


@pytest.mark.parametrize("body", [
    {"command": "kill"}, {"command": "PAUSE"}, {"command": 3}, {"command": None}, {},
    {"command": "pause", "extra": 1}, ["pause"], "pause",
])  # fmt: skip
def test_a_control_command_outside_the_closed_set_is_refused(server, project, production, body):
    production("vol01")
    answer = post_json(server, "/api/volumes/vol01/control", body)
    assert answer.status == 400
    assert answer.json()["error"] in ("bad_command", "bad_body")
    assert read_control(project) == "run"


def test_a_restricted_volume_can_be_controlled_and_its_answer_has_no_text(
    server, project, production
):
    production("vol03")
    assert wait_for(lambda: (detail(server, "vol03")["activity"] or {}).get("state") == "running")
    answer = post_json(server, "/api/volumes/vol03/control", {"command": "pause"})
    assert answer.status == 200
    assert answer.json() == {"command": "pause", "volume": "vol03", "restricted": True}
    assert read_control(project) == "pause"


@pytest.mark.parametrize("path", ["/api/volumes/vol01/control", "/api/volumes/vol01/produce",
                                  "/api/guard"])  # fmt: skip
def test_the_actions_are_post_only_and_keep_the_servers_checks(server, project, path):
    make_volume(project, "vol01")
    assert call(server, path).status == 405
    body = {"command": "pause"}
    assert post_json(server, path, body, token=None).status == 401
    assert post_json(server, path, body, token="wrong").status == 401
    evil = {"Origin": "http://evil.example"}
    assert post_json(server, path, body, headers=evil).status == 403
    plain = call(server, path, "POST", body=b'{"command": "pause"}',
                 headers={"Content-Type": "text/plain"})  # fmt: skip
    assert plain.status == 415
    assert read_control(project) == "run"


# -- starting a production ----------------------------------------------------------------


def test_starting_a_production_runs_the_command_the_owner_would_type(server, project, stand_in):
    make_volume(project, "vol01")
    answer = post_json(server, "/api/volumes/vol01/produce", {})
    assert answer.status == 202, answer.body
    assert answer.json()["started"] is True
    argv = project.root / "argv.json"
    assert wait_for(argv.exists)
    assert json.loads(argv.read_text(encoding="utf-8")) == [
        "produce",
        "vol01",
        "--project",
        str(project.root),
    ]
    assert wait_for(lambda: (project.root / "stand-in-done.txt").exists())
    job = detail(server, "vol01")["job"]
    assert wait_for(lambda: detail(server, "vol01")["job"]["running"] is False)
    job = detail(server, "vol01")["job"]
    assert job["code"] == 0
    log = project.root / job["log"]
    assert log.parent == project.root / "build" / "jobs"
    assert "stand-in produce" in log.read_text(encoding="utf-8")


@pytest.mark.parametrize(("starts", "extra"), [
    (("retakes", "copy"), ["--no-auto-retakes"]), (("copy", "retakes"), []),
    (("copy", "copy"), ["--no-auto-retakes"]),
])  # fmt: skip
def test_the_copy_starts_the_chain_in_the_form_that_only_copies(
    server, project, stand_in, monkeypatch, starts, extra
):
    make_volume(project, "vol01")
    now = {}
    monkeypatch.setattr(facts, "starts_now", lambda project, volume: now["starts"])
    path = "/api/volumes/vol01/produce"
    argv = project.root / "argv.json"
    for changed in (("retakes", "retakes"), ("plan", "plan"), None):  # since the page read it
        now["starts"] = changed
        refused = post_json(server, path, {"copy": True})
        assert (refused.status, refused.json()) == (409, {"error": "not_only_copy"})
    assert post_json(server, path, {"copy": 1}).status == 400
    assert not argv.exists()
    now["starts"] = starts
    assert post_json(server, path, {"copy": True}).status == 202
    assert wait_for(argv.exists)
    assert json.loads(argv.read_text(encoding="utf-8")) == [
        "produce", "vol01", *extra, "--project", str(project.root)]  # fmt: skip


def test_the_copy_is_refused_beside_a_run_without_a_look(
    server, project, production, stand_in, monkeypatch
):
    looked = []
    monkeypatch.setattr(facts, "starts_now", lambda *a: looked.append(a))
    production("vol01")
    make_volume(project, "vol02")
    for volume, code in (("vol01", "already_running"), ("vol02", "another_running")):
        answer = post_json(server, f"/api/volumes/{volume}/produce", {"copy": True})
        assert (answer.status, answer.json()["error"]) == (409, code)
    assert looked == [] and not (project.root / "argv.json").exists()


def test_a_second_start_is_refused_while_the_first_runs(server, project, stand_in):
    make_volume(project, "vol01")
    stand_in(3.0)
    assert post_json(server, "/api/volumes/vol01/produce", {}).status == 202
    again = post_json(server, "/api/volumes/vol01/produce", {})
    assert again.status == 409
    # the page's own job runs (the stand-in takes no lock): no advice to remove a lock file
    assert again.json() == {"error": "already_running"}


def test_two_starts_at_once_give_one_production(server, project, stand_in):
    make_volume(project, "vol01")
    stand_in(3.0)
    answers = []

    def start():
        answers.append(post_json(server, "/api/volumes/vol01/produce", {}).status)

    threads = [threading.Thread(target=start) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [202, 409, 409, 409, 409, 409]


def test_a_start_is_refused_while_the_volume_lock_is_held(server, project, production, stand_in):
    production("vol01")
    answer = post_json(server, "/api/volumes/vol01/produce", {})
    assert answer.status == 409
    message = answer.json()["message"]
    assert "build/produce/vol01.lock" in message
    assert "another fullcast produce of this volume is running" in message
    assert not (project.root / "argv.json").exists()
    production("vol03")
    answer = post_json(server, "/api/volumes/vol03/produce", {})
    assert answer.status == 409
    assert answer.json() == {"error": "already_running"}  # no text for a restricted volume


def test_a_restricted_volume_can_be_started_and_its_answer_has_no_text(server, project, stand_in):
    make_volume(project, "vol03")
    answer = post_json(server, "/api/volumes/vol03/produce", {})
    assert answer.status == 202
    assert answer.json() == {"started": True, "volume": "vol03", "restricted": True}


@pytest.mark.parametrize("body", [{"chapters": "01"}, {"until": "m4b"}, [], "go", {"x": None}])
def test_produce_takes_no_free_argument(server, project, stand_in, body):
    make_volume(project, "vol01")
    answer = post_json(server, "/api/volumes/vol01/produce", body)
    assert answer.status == 400
    assert not (project.root / "argv.json").exists()


def test_a_volume_without_text_cannot_be_started(server, project, stand_in):
    write_state(project, "vol05", steps={})  # known by its state file only
    answer = post_json(server, "/api/volumes/vol05/produce", {})
    assert answer.status == 404 and answer.json() == {"error": "unknown_volume"}


HOST = """
import sys
sys.path[:0] = {paths!r}
from fullcast.project import Project
from fullcast.ui import jobs
from fullcast.ui.server import make_server
jobs.launcher = lambda: [sys.executable, {script!r}]
server = make_server(Project.load({root!r}), port=0, token={token!r})
print(server.port, flush=True)
server.serve_forever()
"""


def test_a_production_started_from_the_page_outlives_the_server(project, stand_in, tmp_path):
    make_volume(project, "vol01")
    stand_in(2.0)
    script = Path(jobs.launcher()[1])
    host = tmp_path / "host.py"
    host.write_text(textwrap.dedent(HOST).format(
        paths=sys.path, script=str(script), root=str(project.root), token=TOKEN,
    ), encoding="utf-8")  # fmt: skip
    process = subprocess.Popen([sys.executable, str(host)], stdout=subprocess.PIPE, text=True)
    try:
        port = int(process.stdout.readline())

        class Remote:
            pass

        remote = Remote()
        remote.port = port
        answer = post_json(remote, "/api/volumes/vol01/produce", {})
        assert answer.status == 202, answer.body
        assert wait_for((project.root / "argv.json").exists)
    finally:
        process.kill()  # the server's end, as hard as it gets
        process.wait(10)
        process.stdout.close()
    done = project.root / "stand-in-done.txt"
    assert not done.exists()
    assert wait_for(done.exists)


# -- fix round 1 ------------------------------------------------------------------------


def status_of(project, volume, state, *, updated=None, step="produce.generate"):
    EventLog(project).write_status(Status(state=state, step=step, volume=volume, done=1, total=9))
    if updated is not None:
        data = json.loads(project.status_path.read_text(encoding="utf-8"))
        data["updated_at"] = updated
        # written by a command of before lot 1's fix wave: no pid nor host, so its holder
        # cannot be told
        data.pop("pid", None)
        data.pop("host", None)
        project.status_path.write_text(json.dumps(data), encoding="utf-8")


def test_the_view_says_whether_the_volume_is_at_work(server, project, production):
    make_volume(project, "vol01")
    assert detail(server, "vol01")["at_work"] is False
    # an active status left by a produce that no longer holds its lock: not at work
    status_of(project, "vol01", "running")
    data = detail(server, "vol01")
    assert data["activity"]["running"] is False and data["at_work"] is False
    # a command whose holder cannot be told, its status not updated for an hour: not at work
    status_of(project, "vol01", "paused", step="generate", updated="2020-01-01T00:00:00+00:00")
    assert detail(server, "vol01")["at_work"] is False
    # a command that recorded its pid (lot 1): this process, alive, so at work; and the page
    # gives neither the pid nor the machine's hashed name
    EventLog(project).write_status(Status(state="paused", step="generate", volume="vol01"))
    data = detail(server, "vol01")
    assert data["at_work"] is True and data["activity"]["running"] is True
    assert not {"pid", "host", "pid_started"} & set(data["activity"])
    assert not {"pid", "host", "pid_started"} & set(call(server, "/api/overview").json()["status"])
    production("vol01")
    assert wait_for(lambda: detail(server, "vol01")["at_work"] is True)


def test_a_generation_running_is_told_from_one_that_ended(server, project):
    make_volume(project, "vol01")
    write_events(project, [
        {"ts": TS.format(0), "kind": "generate_start", "volume": "vol01", "takes": 3},
        {"ts": TS.format(1), "kind": "take_kept", "volume": "vol01", "attempts": 1,
         "accepted": True},
    ])  # fmt: skip
    assert detail(server, "vol01")["takes"]["generating"] is True
    write_events(project, [{"ts": TS.format(2), "kind": "generate_end", "volume": "vol01"}])
    assert detail(server, "vol01")["takes"]["generating"] is False


@pytest.mark.parametrize("left", ["pause", "stop"])
def test_a_control_left_behind_does_not_stall_the_next_start(server, project, stand_in, left):
    make_volume(project, "vol01")
    write_control(project, left)
    assert post_json(server, "/api/volumes/vol01/produce", {}).status == 202
    assert read_control(project) == "run"


def test_a_second_volume_is_refused_while_one_is_at_work(server, project, production, stand_in):
    """C/I-2: one control file and one status per work: while a volume is at work, starting
    another (production, retake, audition) is refused, naming what runs; nothing is written."""
    production("vol01")
    assert wait_for(lambda: detail(server, "vol01")["at_work"] is True)
    write_control(project, "pause")
    make_volume(project, "vol02")
    refused = {"error": "another_running", "volume": "vol01", "what": "production"}
    answer = post_json(server, "/api/volumes/vol02/produce", {})
    assert answer.status == 409 and answer.json() == refused
    answer = post_json(server, "/api/volumes/vol02/audition", {})
    assert answer.status == 409 and answer.json() == refused
    assert read_control(project) == "pause"  # kept for vol01, which it was meant for
    assert not (project.root / "argv.json").exists()
    # the volume's block says it before any click; the overview says what is at work
    assert detail(server, "vol02")["elsewhere"] == {"volume": "vol01", "what": "production"}
    assert detail(server, "vol01")["elsewhere"] is None
    assert call(server, "/api/overview").json()["at_work"] == {"volume": "vol01",
                                                              "what": "production"}  # fmt: skip


def test_a_job_of_the_page_counts_as_at_work_and_a_retake_says_so(server, project, stand_in):
    for volume in ("vol01", "vol02"):
        make_volume(project, volume)
    stand_in(3.0)
    from fullcast.ui.follow import retake_arguments

    assert jobs.start(project, ["produce", "vol01", *retake_arguments("01/0001")],
                      key="produce:vol01")  # fmt: skip
    answer = post_json(server, "/api/volumes/vol02/produce", {})
    assert answer.status == 409
    assert answer.json() == {"error": "another_running", "volume": "vol01", "what": "retake"}


def test_a_leftover_pause_of_a_command_that_cannot_be_told_is_not_cleared(
    server, project, stand_in
):
    """Ledger (Task 4): a status of a command whose holder cannot be told, not updated for a
    while, is no longer at work for the page; its pause is still never set back to run."""
    for volume in ("vol01", "vol02"):
        make_volume(project, volume)
    status_of(project, "vol01", "paused", step="generate", updated="2020-01-01T00:00:00+00:00")
    write_control(project, "pause")
    assert post_json(server, "/api/volumes/vol02/produce", {}).status == 202
    assert read_control(project) == "pause"


def test_a_leftover_stop_of_a_command_that_cannot_be_told_is_cleared(server, project, stand_in):
    """Corrective round (C N-1): a stop of such a command, once its status is old, is cleared
    as before: kept, it would make every start from the page end at once (lot 1 refuses to
    start under a stop meant for a command at work)."""
    for volume in ("vol01", "vol02"):
        make_volume(project, volume)
    status_of(project, "vol01", "running", step="generate", updated="2020-01-01T00:00:00+00:00")
    write_control(project, "stop")
    assert post_json(server, "/api/volumes/vol02/produce", {}).status == 202
    assert read_control(project) == "run"


def test_a_start_that_fails_is_reported_and_written_in_the_jobs_log(
    server, project, stand_in, monkeypatch, capsys
):
    make_volume(project, "vol01")

    def refuse(*args, **options):
        raise OSError("no such program")

    monkeypatch.setattr(jobs.subprocess, "Popen", refuse)
    answer = post_json(server, "/api/volumes/vol01/produce", {})
    assert answer.status == 500 and answer.json() == {"error": "start_failed"}
    (log,) = (project.root / "build" / "jobs").glob("*.log")
    text = log.read_text(encoding="utf-8")
    assert text.startswith("$ fullcast produce vol01")
    assert "could not be started: OSError: no such program" in text
    assert "internal error OSError" in capsys.readouterr().err  # the boundary's rule: no text


def test_a_chapter_key_that_is_not_lot_1s_digits_is_left_out(server, project):
    make_volume(project, "vol01")
    write_state(project, "vol01", chapters={"01": {"below": ["0001"]},
                                            "../../x": {"below": ["0002"]},
                                            "01/02": {"below": ["0003"]}})  # fmt: skip
    data = detail(server, "vol01")
    assert data["below"]["count"] == 1
    assert [line["chapter"] for line in data["below"]["lines"]] == ["01"]


def test_work_common_to_the_volumes_is_no_volume_but_holds_back_a_start(server, project, stand_in):
    make_volume(project, "vol01")
    log = EventLog(project)
    log.emit("music_analyzed", volume=views.COMMON_WORK, tracks=2)
    # written by this process, alive: at work
    log.write_status(Status(state="running", step="analyze", volume=views.COMMON_WORK))
    common = {"volume": views.COMMON_WORK, "what": "common"}
    assert views.known_volumes(project) == ["vol01"]
    overview = call(server, "/api/overview").json()
    assert [v["volume"] for v in overview["volumes"]] == ["vol01"]
    assert overview["at_work"] == common and overview["common_work"] == "running"
    cards = call(server, "/api/volumes").json()["volumes"]
    assert [(c["volume"], c["elsewhere"]) for c in cards] == [("vol01", common)]
    assert call(server, "/api/volumes/vol00").status == 404
    refused = post_json(server, "/api/volumes/vol01/produce", {})
    assert refused.status == 409 and refused.json() == {"error": "another_running", **common}
    # its line stays in the journal's events
    events = call(server, "/api/events").json()["events"]
    assert [e["volume"] for e in events] == [views.COMMON_WORK]


def test_work_common_to_the_volumes_is_paused_resumed_and_stopped(server, project):
    make_volume(project, "vol01")
    path = "/api/common/control"
    log = EventLog(project)
    # nothing at work, then a volume at work: refused, the control file left alone
    assert post_json(server, path, {"command": "pause"}).status == 409
    log.write_status(Status(state="running", step="audition", volume="vol01"))
    refused = post_json(server, path, {"command": "pause"})
    assert refused.status == 409 and refused.json() == {"error": "not_running"}
    assert call(server, "/api/overview").json()["common_work"] is None
    assert read_control(project) == "run"
    for state, command in (("running", "pause"), ("paused", "run"), ("running", "stop")):
        log.write_status(Status(state=state, step="analyze", volume=views.COMMON_WORK))
        assert call(server, "/api/overview").json()["common_work"] == state
        answer = post_json(server, path, {"command": command})
        assert answer.status == 200 and answer.json() == {"command": command}
        assert read_control(project) == command
