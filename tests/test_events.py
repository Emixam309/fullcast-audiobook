import json
import os
import threading

import pytest

from fullcast import cli
from fullcast.events import (
    EventLog,
    Status,
    read_control,
    read_events,
    read_status,
    write_control,
)
from fullcast.spoilers import Label

SECRET = "The hero opens the sealed door and finds the traitor"


def all_visible_text(project) -> str:
    parts = []
    for path in project.build_dir.rglob("*"):
        if path.is_file() and project.private_dir not in path.parents:
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def test_emit_appends_one_json_object_per_line(project):
    log = EventLog(project)
    log.emit("take_done", volume="vol01", done=3, total=10)
    log.emit("step_started", volume="vol01", step=Label("generate"))
    lines = project.events_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["kind"] == "take_done"
    assert first["volume"] == "vol01"
    assert (first["done"], first["total"]) == (3, 10)
    assert first["ts"].endswith("+00:00")


def test_emit_refuses_reserved_and_malformed_fields(project):
    log = EventLog(project)
    with pytest.raises(ValueError):
        log.emit("Bad Kind")
    with pytest.raises(ValueError):
        log.emit("x", ts=1)
    with pytest.raises(TypeError):
        log.emit("x", value=object())
    with pytest.raises(ValueError):
        log.emit("x", value=float("nan"))


def test_plain_text_is_refused_for_restricted_and_unscoped_events(project):
    log = EventLog(project)
    with pytest.raises(TypeError):
        log.emit("take_failed", volume="vol03", line=SECRET)
    with pytest.raises(TypeError):
        log.emit("take_failed", line=SECRET)
    assert not project.events_path.exists()


def test_plain_text_is_allowed_for_open_volumes(project):
    EventLog(project).emit("take_failed", volume="vol01", line="some text")
    assert read_events(project)[0]["line"] == "some text"


def test_restricted_details_go_to_the_private_folder(project):
    EventLog(project).emit("take_failed", volume="vol03", details={"line": SECRET}, take=7)
    assert SECRET not in all_visible_text(project)
    event = read_events(project)[0]
    assert event["take"] == 7
    assert event["details_file"].startswith("build/private/")
    assert SECRET in (project.root / event["details_file"]).read_text(encoding="utf-8")


def test_open_volume_details_stay_inline(project):
    EventLog(project).emit("take_failed", volume="vol01", details={"line": SECRET})
    assert read_events(project)[0]["details"] == {"line": SECRET}


def test_paths_are_stored_relative(project):
    EventLog(project).emit("wrote", volume="vol03", file=project.root / "build" / "x.wav")
    event = read_events(project)[0]
    assert event["file"] == "build/x.wav"
    assert str(project.root) not in project.events_path.read_text(encoding="utf-8")


def test_reader_tolerates_a_truncated_last_line(project):
    log = EventLog(project)
    log.emit("a_kind", done=1)
    log.emit("b_kind", done=2)
    with project.events_path.open("ab") as handle:
        handle.write(b'{"kind": "c_kind", "do')
    assert [e["kind"] for e in read_events(project)] == ["a_kind", "b_kind"]
    log.emit("d_kind")  # appending after a truncated line must not merge two events
    assert [e["kind"] for e in read_events(project)] == ["a_kind", "b_kind", "d_kind"]


def test_read_events_when_missing(project):
    assert read_events(project) == []


def test_status_roundtrip_and_atomic_file(project):
    log = EventLog(project)
    status = Status(state="running", step="generate", volume="vol03", done=12, total=40, retakes=2)
    log.write_status(status)
    loaded = read_status(project)
    assert loaded is not None
    assert (loaded.state, loaded.step, loaded.volume) == ("running", "generate", "vol03")
    assert (loaded.done, loaded.total, loaded.retakes, loaded.errors) == (12, 40, 2, 0)
    assert loaded.updated_at
    assert [p.name for p in project.build_dir.iterdir() if p.suffix == ".tmp"] == []


def test_status_rejects_free_text():
    with pytest.raises(ValueError):
        Status(state="running", step=SECRET)
    with pytest.raises(ValueError):
        Status(state=SECRET)
    with pytest.raises(ValueError):
        Status(state="running", done=-1)
    with pytest.raises(ValueError):
        Status(state="running", volume="../x")


def test_write_status_retries_on_sharing_violation(project, monkeypatch):
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("sharing violation")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    EventLog(project).write_status(Status(state="running"))
    assert calls["n"] == 3
    assert read_status(project).state == "running"


def test_status_writes_survive_a_concurrent_reader(project):
    log = EventLog(project)
    stop = threading.Event()
    failures = []

    def reader():
        while not stop.is_set():
            try:
                read_status(project)
            except Exception as exc:  # noqa: BLE001
                failures.append(exc)

    thread = threading.Thread(target=reader)
    thread.start()
    for i in range(100):
        log.write_status(Status(state="running", done=i, total=100))
    stop.set()
    thread.join()
    assert failures == []


def test_read_status_tolerates_garbage(project):
    project.build_dir.mkdir(parents=True)
    project.status_path.write_text('{"state": "runn', encoding="utf-8")
    assert read_status(project) is None
    project.status_path.write_text("[1, 2]", encoding="utf-8")
    assert read_status(project) is None


def test_no_story_text_reaches_visible_files_for_restricted_volumes(project):
    log = EventLog(project)
    log.emit("take_failed", volume="vol03", details={"line": SECRET}, take=1)
    log.write_status(Status(state="running", step="generate", volume="vol03", done=1, total=2))
    for attempt in (
        lambda: log.emit("take_failed", volume="vol03", line=SECRET),
        lambda: Status(state="running", step=SECRET, volume="vol03"),
    ):
        with pytest.raises((TypeError, ValueError)):
            attempt()
    assert SECRET not in all_visible_text(project)


@pytest.mark.parametrize("content", [None, "", "{", '{"command": "pause"', "[]", "null", '"pause"'])
def test_control_defaults_to_run_when_missing_or_unreadable(project, content):
    if content is not None:
        project.build_dir.mkdir(parents=True, exist_ok=True)
        project.control_path.write_text(content, encoding="utf-8")
    assert read_control(project) == "run"


def test_control_unknown_command_means_run(project):
    project.build_dir.mkdir(parents=True)
    project.control_path.write_text('{"command": "explode"}', encoding="utf-8")
    assert read_control(project) == "run"


def test_control_binary_garbage_means_run(project):
    project.build_dir.mkdir(parents=True)
    project.control_path.write_bytes(b"\xff\xfe\x00\x01")
    assert read_control(project) == "run"


@pytest.mark.parametrize("command", ["run", "pause", "stop"])
def test_control_roundtrip(project, command):
    write_control(project, command)
    assert read_control(project) == command


def test_write_control_rejects_unknown_command(project):
    with pytest.raises(ValueError):
        write_control(project, "explode")


def test_status_command_json(project, capsys):
    (project.text_dir / "vol03").mkdir(parents=True)
    EventLog(project).emit("take_done", volume="vol03", done=1)
    EventLog(project).write_status(
        Status(state="running", step="generate", volume="vol03", done=1, total=5)
    )
    code = cli.main(["status", "--project", str(project.root), "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["project"]["title"] == "Test Work"
    assert data["control"] == "run"
    assert data["status"]["done"] == 1
    assert data["volumes"] == [{"name": "vol03", "restricted": True}]


def test_status_command_text_for_a_volume(project, capsys):
    (project.text_dir / "vol03").mkdir(parents=True)
    EventLog(project).emit("take_done", volume="vol03", done=1)
    EventLog(project).emit("error", volume="vol03", details=SECRET)
    code = cli.main(["status", "vol03", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "vol03" in out
    assert "restricted" in out
    assert "2 events" in out
    assert "1 error" in out
    assert SECRET not in out


def test_status_command_finds_the_project_from_a_subfolder(project, capsys, monkeypatch):
    sub = project.text_dir
    sub.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(sub)
    assert cli.main(["status"]) == 0
    assert "Test Work" in capsys.readouterr().out


def test_status_command_outside_a_project(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["status"]) == 1
    assert "no project.toml" in capsys.readouterr().err


def test_status_command_ignores_volume_activity_of_other_volumes(project, capsys):
    EventLog(project).write_status(Status(state="running", volume="vol01", done=3, total=9))
    cli.main(["status", "vol02", "--project", str(project.root), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["status"] is None


# -- fix round 1 -----------------------------------------------------------------------------


def test_emit_without_volume_fails_closed_when_a_boundary_is_set(project):
    EventLog(project).emit("error", details={"line": SECRET})
    assert SECRET not in all_visible_text(project)
    assert read_events(project)[0]["details_file"].startswith("build/private/")


def test_emit_without_volume_is_inline_without_a_boundary(tmp_path):
    from fullcast.project import Project, write_new_project

    write_new_project(tmp_path / "p", title="T", language="en")
    open_project = Project.load(tmp_path / "p")
    EventLog(open_project).emit("error", details={"line": SECRET})
    assert read_events(open_project)[0]["details"] == {"line": SECRET}


def test_path_in_details_is_accepted_and_relative(project):
    inside = project.root / "text" / "vol01"
    EventLog(project).emit("x_kind", volume="vol01", details={"file": inside})
    assert read_events(project)[0]["details"] == {"file": "text/vol01"}
    EventLog(project).emit("x_kind", volume="vol03", details={"file": inside})
    private = project.root / read_events(project)[1]["details_file"]
    assert str(project.root) not in private.read_text(encoding="utf-8")


def test_hostile_values_read_back_from_disk_are_not_shown(project, capsys):
    project.build_dir.mkdir(parents=True)
    project.status_path.write_text(
        json.dumps({"state": "running", "updated_at": SECRET}), encoding="utf-8"
    )
    project.events_path.write_text(
        json.dumps({"kind": SECRET, "ts": SECRET}) + "\n", encoding="utf-8"
    )
    assert cli.main(["status", "--project", str(project.root)]) == 0
    assert SECRET not in capsys.readouterr().out
    cli.main(["status", "--project", str(project.root), "--json"])
    assert SECRET not in capsys.readouterr().out


def test_concurrent_status_writers_in_one_process_do_not_collide(project):
    log = EventLog(project)
    errors = []

    def writer():
        try:
            for i in range(50):
                log.write_status(Status(state="running", done=i))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert [p for p in project.build_dir.iterdir() if p.suffix == ".tmp"] == []


def test_failed_atomic_write_leaves_no_temp_file(project, monkeypatch):
    def always_denied(src, dst):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "replace", always_denied)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(PermissionError):
        EventLog(project).write_status(Status(state="running"))
    assert [p for p in project.build_dir.iterdir() if p.suffix == ".tmp"] == []


def test_an_event_holding_what_python_takes_for_a_line_break_is_read(project):
    from fullcast.events import EventLog, read_events

    log = EventLog(project)
    log.emit("tick", volume="vol01", note="a\u2028b\x85c\u2029d")
    log.emit("tick", volume="vol01", note="next")
    assert [e["note"] for e in read_events(project)] == ["a\u2028b\x85c\u2029d", "next"]


def test_a_writer_is_told_alive_by_its_pid_and_its_start_not_its_pid_alone(project):
    """Lot 4 corrective round (AB N-1): after a reboot the pid of a killed writer may belong
    to another program. The status records when its writer started, and both must match;
    a status with a pid alone (an older one) cannot be told alive."""
    import dataclasses

    from fullcast.events import _still_running

    EventLog(project).write_status(Status(state="running", step="generate", volume="vol01"))
    status = read_status(project)
    assert status.pid == os.getpid()
    if status.pid_started is None:  # neither Windows nor Linux: the live pid is enough
        assert _still_running(project, status) is True
        return
    assert _still_running(project, status) is True
    # the same pid, now another process (started at another time): not the writer
    other = dataclasses.replace(status, pid_started=status.pid_started + 1)
    assert _still_running(project, other) is False
    # micro-round (M-1): a start not recorded (an older status), or one that cannot be read
    # now (macOS, a refusal), with the pid alive: at work, as before; never "cannot tell"
    assert _still_running(project, dataclasses.replace(status, pid_started=None)) is True
    # fullcast status shows neither
    from fullcast.events import collect_status

    assert "pid_started" not in collect_status(project)["status"]


def test_a_live_writer_whose_start_cannot_be_read_is_at_work(project, monkeypatch):
    """Lot 4 micro-round (M-1): where a process's start cannot be read but its pid is alive,
    its status's writer is at work: a live run never stops holding back the page."""
    from fullcast import events
    from fullcast.events import _still_running

    EventLog(project).write_status(Status(state="paused", step="generate", volume="vol01"))
    status = read_status(project)
    monkeypatch.setattr(events, "_process_started", lambda pid: None)
    assert _still_running(project, status) is True
