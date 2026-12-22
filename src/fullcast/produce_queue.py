"""``fullcast produce <vol> <vol> ...``: several volumes in a row, the card never idle.

Each volume is a child ``fullcast produce <vol>``, started in the order given: a worker
session handles signals, so it needs a main thread of its own. The next one starts when every
volume in flight has given the card back for good and fewer than ``IN_FLIGHT`` are in flight,
so that it generates while the one before is assembled, mixed, encoded and copied. A volume
has given the card back once ``build/events.jsonl`` holds, written since its child started, a
``produce_step`` of it for ``retakes`` or any later step (any later one: an event missed only
delays), or once its child has ended. This is only the trigger: the GPU lock (``gpu``) is
what keeps two jobs off the card.

The children's lines are printed as they come, each behind its volume. A volume that fails is
said, and the queue goes on. A stop in ``build/control.json`` is read by the volumes in
flight themselves; the queue only reads it, and once it has seen it starts no other volume.
Ctrl+C, Ctrl+Break and SIGTERM start nothing more either: the children get ``GRACE`` seconds
to end, then they are killed. Nothing about the queue is kept on disk: the same command run
again resumes, each child skipping what is done.

The queue itself prints volume names, step results and the command only; the children filter
their own lines (``fullcast.spoilers``).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO

from fullcast import produce
from fullcast.events import read_control
from fullcast.project import Project
from fullcast.spoilers import FullcastError
from fullcast.ui.jobs import launcher

IN_FLIGHT = 2
POLL = 1.0
GRACE = 90.0  # how long the children have to end after an interruption
# then, on POSIX, the SIGINT for those still alive: not at once, a child that the terminal's
# Ctrl+C already reached would be interrupted a second time in its clean-up
NUDGE = 5.0
# from these steps on, produce never takes the GPU for takes again
CARD_FREE = frozenset(produce.STEPS[produce.STEPS.index("retakes") :])

_sleep = time.sleep
_print_lock = threading.Lock()


def _say(line: str) -> None:
    with _print_lock:
        print(line, flush=True)


def child_command(project: Project, args: argparse.Namespace, volume: str) -> list[str]:
    """The child that produces ``volume``, with the options the queue keeps."""
    command = [*launcher(), "produce", volume]
    if args.no_auto_retakes:
        command.append("--no-auto-retakes")
    if args.no_music:
        command.append("--no-music")
    if args.until:
        command += ["--until", args.until]
    return [*command, "--project", str(project.root)]


def _relay(volume: str, pipe: IO[bytes]) -> None:
    prefix = f"{volume}: "
    for raw in iter(pipe.readline, b""):
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        # a screen that is gone must not leave the child blocked on a full pipe
        with contextlib.suppress(OSError, ValueError):
            _say(line if line.startswith(prefix) else prefix + line)


class _Child:
    def __init__(self, project: Project, args: argparse.Namespace, volume: str) -> None:
        self.volume = volume
        self.events = Path(project.events_path)
        try:
            self.offset = self.events.stat().st_size  # only what is written from now on
        except OSError:
            self.offset = 0
        self.partial = b""
        self.released = False
        self.process = subprocess.Popen(  # noqa: S603 - a list; the names are checked
            child_command(project, args, volume),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8:replace"},
        )
        self.reader = threading.Thread(
            target=_relay, args=(volume, self.process.stdout), daemon=True
        )
        self.reader.start()

    def card_given_back(self) -> bool:
        if self.released:
            return True
        try:
            with self.events.open("rb") as handle:
                handle.seek(self.offset)
                new = handle.read()
        except OSError:
            return False
        self.offset += len(new)
        *lines, self.partial = (self.partial + new).split(b"\n")
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(event, dict)
                and event.get("kind") == "produce_step"
                and event.get("volume") == self.volume
                and event.get("step") in CARD_FREE
            ):
                self.released = True
        return self.released


class _Queue:
    def __init__(self, project: Project, args: argparse.Namespace) -> None:
        self.project = project
        self.args = args
        self.waiting: list[str] = list(args.volume)
        self.flight: list[_Child] = []
        self.results = dict.fromkeys(args.volume, "not started")
        self.stopped = False
        self.interrupted = False

    def interrupt(self, *_: object) -> None:
        """The signal handler: a flag only, so that no child is lost half started."""
        self.interrupted = True

    def look_at_control(self) -> None:
        if read_control(self.project) == "stop":
            self.stopped = True

    def reap(self) -> None:
        for child in list(self.flight):
            code = child.process.poll()
            if code is None:
                continue
            # a program the child left behind may keep the pipe open: do not wait for it
            child.reader.join(timeout=5)
            self.flight.remove(child)
            self.look_at_control()
            if code == 0:
                self.results[child.volume] = "finished"
            elif self.stopped or self.interrupted:
                self.results[child.volume] = "stopped"
            else:
                self.results[child.volume] = "failed"
                _say(f"{child.volume}: failed (exit code {code})")

    def run(self) -> None:
        while True:
            self.reap()
            if self.interrupted:
                return
            free = [child.card_given_back() for child in self.flight]
            if self.waiting and len(self.flight) < IN_FLIGHT and all(free):
                if len(self.waiting) < len(self.results):  # after the first
                    self.look_at_control()
                if not self.stopped:
                    volume = self.waiting.pop(0)
                    self.flight.append(_Child(self.project, self.args, volume))
            if not self.flight and (self.stopped or not self.waiting):
                return
            _sleep(POLL)

    def end_children(self) -> None:
        """After an interruption: the time to end cleanly, then killed."""
        deadline = time.monotonic() + GRACE
        nudge = time.monotonic() + NUDGE if os.name == "posix" else None
        while self.flight and time.monotonic() < deadline:
            if nudge is not None and time.monotonic() >= nudge:
                nudge = None
                for child in self.flight:
                    child.process.send_signal(signal.SIGINT)
            _sleep(min(POLL, 0.2))
            self.reap()
        self.kill_children()
        self.reap()

    def kill_children(self) -> None:
        for child in self.flight:
            if child.process.poll() is None:
                child.process.kill()
                child.process.wait()


@contextlib.contextmanager
def _signals(queue: _Queue) -> Iterator[None]:
    old = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
            number = getattr(signal, name, None)
            if number is not None:
                old[number] = signal.signal(number, queue.interrupt)
    try:
        yield
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)


def _refuse(project: Project, volumes: list[str], options: produce.Options) -> None:
    """Everything refused before anything starts."""
    for volume in volumes:
        project.volume_settings(volume)  # checks the name
        if volumes.count(volume) > 1:
            raise produce.ProduceError("{where}: named twice", where=Path(volume))
    for name, given in (
        ("--chapters", options.chapters),
        ("--voices", options.voices),
        ("--retake", options.retakes),
    ):
        if given:
            raise produce.ProduceError(
                f"{name} names a part of one volume: give that volume alone to use it"
            )
    produce.check_options(options)


def _dry_run(project: Project, volumes: list[str], options: produce.Options) -> int:
    code = 0
    for volume in volumes:
        try:
            produce.produce(project, volume, options)
        except FullcastError as error:
            print(f"{volume}: error: {error.render()}", file=sys.stderr, flush=True)
            code = 1
    return code


def run(project: Project, args: argparse.Namespace, options: produce.Options) -> int:
    """The command with several volumes (module docstring)."""
    _refuse(project, args.volume, options)
    if options.dry_run:
        return _dry_run(project, args.volume, options)
    queue = _Queue(project, args)
    with _signals(queue):
        try:
            queue.run()
            if queue.interrupted:
                queue.end_children()
        finally:
            queue.kill_children()  # none left, unless the queue itself failed
    for volume, result in queue.results.items():
        _say(f"{volume}: {result}")
    unfinished = any(result != "finished" for result in queue.results.values())
    if unfinished:
        print(f"resume the queue with: {produce.resume_command(args)}", file=sys.stderr)
    if queue.interrupted:
        raise KeyboardInterrupt
    return 1 if unfinished else 0
