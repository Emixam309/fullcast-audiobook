"""fullcast produce on several volumes: the next one starts once the card is free."""

import argparse
import json
import signal
import sys
import time
from pathlib import Path

import pytest

from check_builder import clean_chapter, french_project
from fullcast import cli, produce_queue
from fullcast.assembly import m4b
from fullcast.events import write_control
from fullcast.ui import jobs
from test_session import wait_dead

CHILD = Path(__file__).resolve().parent / "queue_child.py"
THREE = ("vol01", "vol02", "vol03")
# each volume has a sentence of its own, so that each has a take of its own to make
OWN = {"vol01": "Le vent tomba.", "vol02": "La nuit vint.", "vol03": "Le feu mourut."}


@pytest.fixture
def work(tmp_path):
    project = french_project(tmp_path)
    for volume, sentence in OWN.items():
        clean_chapter(sentence).write(project, volume, "01")
    return project


class Queue:
    """The command in this process, its children on the fake engine (``queue_child``).
    ``watch`` is called at each poll of the queue."""

    def __init__(self, work, folder, monkeypatch):
        self.work, self.folder = work, folder
        self.marks = folder / "marks"
        self.marks.mkdir()
        self.started: list[str] = []
        self.watch = lambda: None
        real = produce_queue.child_command

        def command(project, args, volume):
            self.started.append(volume)
            own = real(project, args, volume)[len(jobs.launcher()) :]
            return [sys.executable, "-u", str(CHILD), str(folder), *own]

        def sleep(seconds):
            self.watch()
            time.sleep(seconds)

        monkeypatch.setattr(produce_queue, "child_command", command)
        monkeypatch.setattr(produce_queue, "POLL", 0.05)
        monkeypatch.setattr(produce_queue, "_sleep", sleep)

    def hold(self, *steps):
        (self.folder / "holds.json").write_text(json.dumps(steps), encoding="utf-8")

    def seen(self, mark):
        return (self.marks / mark).exists()

    def let_go(self, step):
        (self.marks / f"{step}.go").touch()

    def run(self, *args):
        return cli.main(["produce", *args, "--project", str(self.work.root)])

    def children(self):
        return list((self.folder / "children").glob("*"))

    def launches(self, among):
        return {p.name.split("-")[0] for p in among if (p / "state" / "launches.jsonl").exists()}


@pytest.fixture
def queue(work, tmp_path, monkeypatch):
    return Queue(work, tmp_path, monkeypatch)


def recap(out):
    return [line for line in out.splitlines() if line.split(": ")[-1] in
            ("finished", "failed", "stopped", "not started")]  # fmt: skip


def made(work, *volumes):
    return [m4b.book_path(work, v).is_file() for v in volumes]


def test_the_next_volume_starts_once_the_card_is_free_never_more_than_two(work, queue, capsys):
    queue.hold("vol01.audit", "vol01.assemble", "vol01.m4b", "vol02.assemble")
    polls = {"audit": 0, "m4b": 0}

    def watch():
        if queue.seen("vol01.audit.in") and polls["audit"] < 5:
            # vol01 has made its takes and holds the card
            polls["audit"] += 1
            assert queue.started == ["vol01"]
            if polls["audit"] == 5:
                queue.let_go("vol01.audit")
        if queue.seen("vol02.generate.done"):  # while vol01 is in its assembly
            queue.let_go("vol01.assemble")
        if queue.seen("vol01.m4b.in") and queue.seen("vol02.assemble.in") and polls["m4b"] < 5:
            # both have given the card back: two in flight, the third waits
            polls["m4b"] += 1
            assert queue.started == ["vol01", "vol02"]
            if polls["m4b"] == 5:
                queue.let_go("vol01.m4b")
        if queue.seen("vol03.check.in"):  # vol02 still in flight
            queue.let_go("vol02.assemble")

    queue.watch = watch
    assert queue.run(*THREE) == 0
    assert polls == {"audit": 5, "m4b": 5} and queue.started == list(THREE)
    assert made(work, *THREE) == [True, True, True]
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert all(line.startswith(THREE) for line in lines)
    assert not any(line.startswith(f"{v}: {v}: ") for v in THREE for line in lines)
    for volume in THREE:
        assert f"{volume}: child é≠: input ''" in lines  # UTF-8, and no input
        assert f"{volume}: report" in lines
    assert recap(out) == [f"{v}: finished" for v in THREE]
    assert "resume" not in out


def test_a_failed_volume_is_said_and_the_queue_goes_on_then_resumes(work, queue, capsys):
    clean_chapter(OWN["vol02"]).line("Inconnu", "Qui va là ?", None).write(work, "vol02", "01")
    assert queue.run(*THREE) == 1
    captured = capsys.readouterr()
    assert "vol02: failed (exit code 1)" in captured.out
    assert recap(captured.out)[-3:] == ["vol01: finished", "vol02: failed", "vol03: finished"]
    again = f"fullcast produce vol01 vol02 vol03 --project {work.root}"
    assert again in captured.err
    assert made(work, *THREE) == [True, False, True]

    clean_chapter(OWN["vol02"]).write(work, "vol02", "01")
    first = set(queue.children())
    assert queue.run(*THREE) == 0
    out = capsys.readouterr().out
    assert made(work, *THREE) == [True, True, True]
    second = [p for p in queue.children() if p not in first]
    assert len(second) == 3 and queue.launches(second) == {"vol02"}
    for volume in ("vol01", "vol03"):
        assert sum(line.startswith(f"{volume}:   ") and "skipped (inputs unchanged)" in line
                   for line in out.splitlines()) == 10  # fmt: skip


def test_a_stop_starts_no_other_volume_and_the_next_run_finishes(work, queue, capsys):
    queue.hold("vol01.audit")

    def watch():
        if queue.seen("vol01.audit.in") and not queue.seen("vol01.audit.go"):
            write_control(work, "stop")
            queue.let_go("vol01.audit")

    queue.watch = watch
    assert queue.run("vol01", "vol02") == 1
    captured = capsys.readouterr()
    assert queue.started == ["vol01"]
    assert recap(captured.out)[-2:] == ["vol01: stopped", "vol02: not started"]
    assert f"fullcast produce vol01 vol02 --project {work.root}" in captured.err
    queue.watch = lambda: None
    assert queue.run("vol01", "vol02") == 0
    assert made(work, "vol01", "vol02") == [True, True]


@pytest.mark.parametrize("cause", [KeyboardInterrupt, RuntimeError])
def test_an_interrupted_or_broken_queue_leaves_no_child_alive(work, queue, monkeypatch, capsys,
                                                              cause):  # fmt: skip
    monkeypatch.setattr(produce_queue, "GRACE", 1.0)
    queue.hold("vol01.audit")  # never let go
    pids = []

    def watch():
        if queue.seen("vol01.audit.in") and not pids:
            pids.append(int((queue.marks / "vol01.audit.in").read_text(encoding="utf-8")))
            if cause is KeyboardInterrupt:
                signal.raise_signal(signal.SIGINT)
            else:
                raise RuntimeError("the queue itself")

    queue.watch = watch
    handler = signal.getsignal(signal.SIGINT)
    if cause is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            queue.run("vol01", "vol02")
        captured = capsys.readouterr()
        assert recap(captured.out) == ["vol01: stopped", "vol02: not started"]
        assert f"fullcast produce vol01 vol02 --project {work.root}" in captured.err
    else:
        assert queue.run("vol01", "vol02") == 1  # the command line's last resort
    assert queue.started == ["vol01"] and wait_dead(pids[0])
    assert signal.getsignal(signal.SIGINT) is handler


@pytest.mark.parametrize(
    "args, said",
    [
        (("vol01", "vol02", "--chapters", "1"), "--chapters names a part of one volume"),
        (("vol01", "vol02", "--voices", "Odile"), "--voices names a part of one volume"),
        (("vol01", "vol02", "--retake", "01/0001"), "--retake names a part of one volume"),
        (("vol01", "vol02", "vol01"), "vol01: named twice"),
        (("vol01", "tome2"), "invalid volume name"),
        (("vol01", "vol02", "--no-music", "--until", "music"), "cannot be --until"),
    ],
)
def test_what_is_refused_starts_nothing(work, queue, capsys, args, said):
    assert queue.run(*args) == 1
    err = capsys.readouterr().err
    assert said in err and len(err.strip().splitlines()) == 1
    assert queue.started == []
    assert not (work.root / "build").exists()


def test_a_dry_run_says_each_volume_here_and_writes_nothing(work, queue, capsys):
    (work.annotations_dir / "vol02" / "01.json").write_text("not json", encoding="utf-8")
    assert queue.run("vol02", "vol01", "--dry-run") == 1
    captured = capsys.readouterr()
    assert "vol02: error: " in captured.err
    assert "vol01: dry run" in captured.out and "takes to make" in captured.out
    assert queue.started == []
    assert not (work.root / "build" / "produce").exists()


def test_the_command_of_a_child(work):
    args = argparse.Namespace(volume=["vol01", "vol02"], chapters=None, voices=None, retake=None,
                              no_auto_retakes=True, no_music=True, until="audit",
                              dry_run=False, project=None)  # fmt: skip
    assert produce_queue.child_command(work, args, "vol02") == [
        *jobs.launcher(), "produce", "vol02", "--no-auto-retakes", "--no-music", "--until",
        "audit", "--project", str(work.root),
    ]  # fmt: skip
