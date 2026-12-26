"""The worker op ``media_train_lora``: one LoRA training run of the official trainer, stopped
by a signal when the card is needed elsewhere, and resumed from a checked state.

One launch goes to the end. ``num_iters`` bounds the trainer's loop and also enters its loss
(``step / num_iters``), and a resume from ``latest/`` restores weights, optimizer, learning
rate schedule and step but not the order of the data: cutting a run into short launches would
change it. So the trainer is launched once with ``num_iters`` set to the run's steps, and only
interrupted when it must be (pause, stop, a game taking the card), by SIGTERM (on Windows,
``WindowsTraining``): it saves the step in progress and exits. The next request starts it again
from ``latest/``, same file.

A run's folders: ``<run>/work/`` is the trainer's ``save_path`` (``latest/``, ``step_NNNNNNN/``,
``train.log``) where this op also writes ``config.yaml``, ``train.jsonl`` and ``val.jsonl``;
``<run>/step-NNNNNNN/`` is a kept point (``lora_config.json`` and
``lora_weights.safetensors``: a LoRA folder as the host reads it); ``<run>/launches.json``
counts the launches (this op is its only writer); ``<run>/console.log`` gets the trainer's
output.

The trainer replaces ``latest/`` by a removal then a copy, and loads a partial ``latest/``
without a word: the state is checked (``complete``, ``resume_point``) before every launch, and
``latest/`` is rebuilt from the last whole ``step_`` folder when it must be. Nothing is ever
resumed from a partial state; a return to step 0 is written in ``launches.json``
(``restart``), never silent.

A point ``N`` is kept only when ``N`` is a non-zero multiple of ``save_every``, ``step_N`` is
whole, the log of the current launch shows a step past ``N`` (so the folder is the periodic
save of a finished step, not one written on a signal), and no stop was asked of this launch.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from fullcast.spoilers import atomic_write_text
from fullcast.worker import models
from fullcast.worker.main import OpError
from fullcast.worker.protocol import MediaTrainLoraParams, TrainMark, TrainProgress, TrainSettings

# The engine image's folder of the official training code.
TRAINER_ENV = "FULLCAST_LORA_TRAINER"
TRAINER_SCRIPT = "scripts/train_voxcpm_finetune.py"
TRAINER_CONFIG = "conf/voxcpm_v2/voxcpm_finetune_lora.yaml"
BASE_MODEL = "voxcpm2"
# A stop of the engine (release, worker exit) waits this long for the trainer to save, then
# kills it; held under ``main.STOP_BOUND`` with ``KILL_WAIT_SECONDS`` by a test.
ENGINE_STOP_SECONDS = 15.0
# After a kill, how long the process is waited for (the card is free only then).
KILL_WAIT_SECONDS = 5.0
# How often the log and the process are looked at.
POLL_SECONDS = 1.0
# Lines of ``console.log`` given in the message of a failed mark.
CONSOLE_TAIL = 20

STATE_FILES = (
    "lora_weights.safetensors",
    "lora_config.json",
    "optimizer.pth",
    "scheduler.pth",
    "training_state.json",
)
LORA_FILES = ("lora_config.json", "lora_weights.safetensors")
LAUNCHES_NAME = "launches.json"
CONSOLE_NAME = "console.log"
LOG_NAME = "train.log"

REBUILD = (
    "this engine image cannot train a LoRA with this version: rebuild the engine image "
    "(docs/developing/engine.md, section 4)"
)
BASE_CHANGED = (
    "this training run was started on another base model: its state cannot be resumed on "
    "this one; start a new run"
)
_PR_SET_PDEATHSIG = 1
_SIGKILL = getattr(signal, "SIGKILL", 9)
_KILLPG = getattr(os, "killpg", None)  # absent on Windows


# -- the kept state ---------------------------------------------------------------------------


def _step_folder(work: Path, step: int) -> Path:
    return work / f"step_{step:07d}"


def _point_folder(run: Path, step: int) -> Path:
    return run / f"step-{step:07d}"


def _safetensors_whole(path: Path) -> bool:
    """Whether the file is as long as its header says (its data past the header)."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(8)
        if len(head) < 8:
            return False
        length = int.from_bytes(head, "little")
        if 8 + length > size:
            return False
        try:
            header = json.loads(handle.read(length))
        except ValueError:
            return False
    if not isinstance(header, dict):
        return False
    end = 0
    for name, entry in header.items():
        if name == "__metadata__":
            continue
        offsets = entry.get("data_offsets") if isinstance(entry, dict) else None
        if not isinstance(offsets, list) or len(offsets) != 2:
            return False
        end = max(end, int(offsets[1]))
    return size == 8 + length + end


def _pth_whole(path: Path) -> bool:
    """A ``.pth`` that starts as a zip archive opens as one (a cut archive has no end table)."""
    with path.open("rb") as handle:
        if handle.read(2) != b"PK":
            return True
    try:
        with zipfile.ZipFile(path):
            return True
    except (zipfile.BadZipFile, OSError):
        return False


def complete(folder: Path) -> int | None:
    """The step of a whole official state folder, else None. Standard library only: no
    weight is loaded."""
    if not folder.is_dir():
        return None
    try:
        for name in STATE_FILES:
            file = folder / name
            if not file.is_file() or file.stat().st_size == 0:
                return None
        state = json.loads((folder / "training_state.json").read_text(encoding="utf-8"))
        step = state.get("step") if isinstance(state, dict) else None
        if not isinstance(step, int) or isinstance(step, bool) or step < 0:
            return None
        if folder.name.startswith("step_") and folder.name[5:] != f"{step:07d}":
            return None
        config = json.loads((folder / "lora_config.json").read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            return None
        if not _safetensors_whole(folder / "lora_weights.safetensors"):
            return None
        if not all(_pth_whole(folder / name) for name in ("optimizer.pth", "scheduler.pth")):
            return None
    except (OSError, ValueError):
        return None
    return step


def _whole_steps(work: Path) -> dict[int, Path]:
    found = {}
    if work.is_dir():
        for folder in work.glob("step_*"):
            step = complete(folder)
            if step is not None:
                found[step] = folder
    return found


def _sizes(folder: Path) -> list[int]:
    return [(folder / name).stat().st_size for name in STATE_FILES]


def resume_point(work: Path, launches: int) -> tuple[str, int]:
    """Where the next launch starts: ``start`` (never launched, nothing in ``work``),
    ``latest`` (a whole ``latest/`` no whole ``step_`` folder is ahead of), ``step`` (the
    whole ``step_`` folder of the highest step), or ``restart`` (no whole folder left)."""
    latest = work / "latest"
    leftovers = latest.exists() or (work.is_dir() and any(work.glob("step_*")))
    if launches == 0 and not leftovers:
        return ("start", 0)
    whole = _whole_steps(work)
    at = complete(latest)
    if at is not None and not any(step > at for step in whole):
        if at not in whole or _sizes(whole[at]) == _sizes(latest):
            return ("latest", at)
    if whole:
        return ("step", max(whole))
    return ("restart", 0)


def restore_latest(work: Path, step: int) -> None:
    """Rebuild ``latest/`` from ``step_NNNNNNN/``: a neighbour ``latest.tmp``, then a rename."""
    staging = work / "latest.tmp"
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(_step_folder(work, step), staging)
    latest = work / "latest"
    if latest.exists():
        shutil.rmtree(latest)
    os.replace(staging, latest)


# -- the training log -------------------------------------------------------------------------


@dataclass(frozen=True)
class LogMark:
    """A position in a log, and the file it was taken in (``(st_dev, st_ino)``; None when
    there was no file)."""

    offset: int
    identity: tuple[int, int] | None


@dataclass(frozen=True)
class LogLine:
    """``train`` (``loss/diff``) or ``val`` (``loss/total``), at ``step``."""

    kind: str
    step: int
    value: float


_LINE = re.compile(r"^\[(train|val)\] step (\d+): (.*)$")
_KEYS = {"train": "loss/diff", "val": "loss/total"}


def log_mark(path: Path) -> LogMark:
    """The end of the log as it is now."""
    try:
        found = path.stat()
    except OSError:
        return LogMark(0, None)
    return LogMark(found.st_size, (found.st_dev, found.st_ino))


def _parse(text: str) -> LogLine | None:
    match = _LINE.match(text.strip())
    if match is None:
        return None
    kind, step, rest = match.groups()
    for field in rest.split(","):
        key, _, value = field.strip().partition(":")
        if key.strip() == _KEYS[kind]:
            try:
                return LogLine(kind, int(step), float(value.strip()))
            except ValueError:
                return None
    return None


def read_log(path: Path, mark: LogMark) -> tuple[list[LogLine], LogMark]:
    """The whole lines added since ``mark``. A smaller file, or another file, is read from
    its start: the trainer may append to its log or make it anew at a resume."""
    try:
        found = path.stat()
    except OSError:
        return [], mark
    identity = (found.st_dev, found.st_ino)
    start = mark.offset if mark.identity == identity and found.st_size >= mark.offset else 0
    try:
        with path.open("rb") as handle:
            handle.seek(start)
            data = handle.read()
    except OSError:
        return [], mark
    end = data.rfind(b"\n")
    if end < 0:
        return [], LogMark(start, identity)
    lines = []
    for raw in data[: end + 1].decode("utf-8", errors="replace").splitlines():
        line = _parse(raw)
        if line is not None:
            lines.append(line)
    return lines, LogMark(start + end + 1, identity)


# -- the trainer --------------------------------------------------------------------------------


class Training(Protocol):
    """One launch of the trainer. ``stop_asked``: true from the first ``ask_to_stop``,
    whatever thread called it (the shared flag of a stop)."""

    stop_asked: bool

    def poll(self) -> int | None: ...

    def ask_to_stop(self) -> None: ...

    def kill(self) -> None: ...


class Trainer(Protocol):
    base_revision: str

    def start(self, work: Path, settings: TrainSettings) -> Training: ...


def _die_with_parent() -> None:  # pragma: no cover - runs in the child, on Linux
    """In the child before it runs: the kernel sends it SIGKILL when the worker dies."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)


class OfficialTraining:
    """A launch of the official script, in its own process group."""

    def __init__(self, process: Any, kill: Callable, killpg: Callable | None) -> None:
        self._process = process
        self._kill = kill
        self._killpg = killpg
        self._lock = threading.Lock()
        self._asked = False

    @property
    def stop_asked(self) -> bool:
        with self._lock:
            return self._asked

    def poll(self) -> int | None:
        return self._process.poll()

    def ask_to_stop(self) -> None:
        """SIGTERM to the script's process alone, once: a second signal would start a second
        save inside the first."""
        with self._lock:
            if self._asked:
                return
            self._asked = True
        if self._process.poll() is None:
            try:
                self._kill(self._process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def kill(self) -> None:
        """SIGKILL to the whole process group (the data loaders go with it)."""
        if self._process.poll() is None and self._killpg is not None:
            try:
                self._killpg(self._process.pid, _SIGKILL)
            except ProcessLookupError:
                pass


class WindowsTraining:
    """A launch of the official script on Windows, which has no SIGTERM to send: the script runs
    under ``train_child.py``, which raises that signal in it once its input is closed. The
    worker's death closes that input too: the state is saved then as well."""

    def __init__(self, process: Any) -> None:
        self._process = process
        self._lock = threading.Lock()
        self._asked = False

    @property
    def stop_asked(self) -> bool:
        with self._lock:
            return self._asked

    def poll(self) -> int | None:
        return self._process.poll()

    def ask_to_stop(self) -> None:
        with self._lock:
            if self._asked:
                return
            self._asked = True
            try:
                self._process.stdin.close()
            except OSError:
                pass

    def kill(self) -> None:
        """The process alone: on Windows the data is loaded in it (``start``)."""
        if self._process.poll() is None:
            self._process.kill()


def write_config(official: Path, base: str, work: Path, settings: TrainSettings) -> Path:
    """``work/config.yaml``: the official file with only the run's keys replaced."""
    import yaml

    config = yaml.safe_load(official.read_text(encoding="utf-8")) or {}
    config.update(
        pretrained_path=base,
        train_manifest=str(work / "train.jsonl"),
        val_manifest=str(work / "val.jsonl"),
        save_path=str(work),
        # the official value is a placeholder path; empty: the trainer's own ``work/logs``
        tensorboard="",
        num_iters=settings.steps,
        max_steps=settings.steps,
        save_interval=settings.save_every,
        valid_interval=settings.save_every,
        log_interval=1,
        learning_rate=settings.learning_rate,
        batch_size=settings.batch,
        grad_accum_steps=settings.accumulation,
        warmup_steps=settings.warmup,
        num_workers=settings.workers,
    )
    lora = dict(config.get("lora") or {})
    lora.update(r=settings.rank, alpha=settings.alpha)
    config["lora"] = lora
    path = work / "config.yaml"
    atomic_write_text(path, yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
    return path


class OfficialTrainer:
    """The official training script (``FULLCAST_LORA_TRAINER``) on the base model ``base``."""

    def __init__(
        self,
        code: Path,
        base: str,
        *,
        popen: Callable = subprocess.Popen,
        kill: Callable = os.kill,
        killpg: Callable | None = _KILLPG,
        platform: str = sys.platform,
    ) -> None:
        self.code = code
        self.base = base
        self.base_revision = PurePosixPath(base.replace("\\", "/").rstrip("/")).name
        self._popen = popen
        self._kill = kill
        self._killpg = killpg
        self._platform = platform

    def start(self, work: Path, settings: TrainSettings) -> Training:
        if self._platform == "win32":
            # A loader's process imports torch and the script again on Windows. The batches and
            # their order are the same without: the training process draws them.
            settings = replace(settings, workers=0)
        config = write_config(self.code / TRAINER_CONFIG, self.base, work, settings)
        env = dict(os.environ)
        env["HF_HUB_OFFLINE"] = "1"
        source = str(self.code / "src")
        env["PYTHONPATH"] = os.pathsep.join(p for p in (source, env.get("PYTHONPATH")) if p)
        if self._platform == "win32":
            child = str(Path(__file__).with_name("train_child.py"))
            with (work.parent / CONSOLE_NAME).open("ab") as console:
                process = self._popen(
                    [sys.executable, "-P", "-X", "utf8", child, TRAINER_SCRIPT,
                     "--config_path", str(config)],
                    cwd=str(self.code), env=env, stdin=subprocess.PIPE, stdout=console,
                    stderr=subprocess.STDOUT,
                )  # fmt: skip
            return WindowsTraining(process)
        with (work.parent / CONSOLE_NAME).open("ab") as console:
            process = self._popen(
                [sys.executable, TRAINER_SCRIPT, "--config_path", str(config)],
                cwd=str(self.code),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=console,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                preexec_fn=_die_with_parent,
            )
        return OfficialTraining(process, self._kill, self._killpg)


def official_trainer() -> OfficialTrainer:
    """The image's trainer, its base model asked of the registry: refusals for the whole
    request, before anything is written."""
    from fullcast.worker.media_separate import library_present

    folder = os.environ.get(TRAINER_ENV)
    code = Path(folder) if folder else None
    if (
        code is None
        or not (code / TRAINER_SCRIPT).is_file()
        or not (code / TRAINER_CONFIG).is_file()
        or not library_present("yaml")
        or not library_present("voxcpm", str(code / "src"))
    ):
        raise OpError("not_implemented", REBUILD)
    try:
        base = models.model_dir(BASE_MODEL)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    except models.ModelError as error:
        raise OpError("model_unavailable", str(error)) from None
    return OfficialTrainer(code, base)


# -- the engine stop ----------------------------------------------------------------------------


class _EngineStop:
    """The training as an engine of the worker: ``stop`` (release, worker exit) asks once,
    waits ``ENGINE_STOP_SECONDS``, then kills. It writes no file: the op is the only writer
    of the run, and sees the flag ``stop_asked``."""

    def __init__(self, training: Training, clock: Callable[[], float], sleep: Callable) -> None:
        self.training = training
        self._clock = clock
        self._sleep = sleep

    def stop(self) -> None:
        self.training.ask_to_stop()
        if _wait(self.training, ENGINE_STOP_SECONDS, self._clock, self._sleep):
            return
        self.training.kill()
        _wait(self.training, KILL_WAIT_SECONDS, self._clock, self._sleep)


def _wait(training: Training, seconds: float, clock: Callable[[], float], sleep: Callable) -> bool:
    deadline = clock() + seconds
    while training.poll() is None:
        if clock() >= deadline:
            return False
        sleep(POLL_SECONDS)
    return True


# -- the op ---------------------------------------------------------------------------------------


def _check_marks(marks: tuple[TrainMark, ...], settings: TrainSettings) -> None:
    first = marks[0]
    steps = [mark.step for mark in marks]
    if any(mark.run != first.run or mark.dataset != first.dataset for mark in marks):
        raise OpError("bad_request", "every mark must name the same run and training set")
    if any(b <= a for a, b in zip(steps, steps[1:], strict=False)):
        raise OpError("bad_request", "the marks' steps must grow")
    if steps[0] < 1 or steps[-1] > settings.steps:
        raise OpError("bad_request", "a mark's step is outside the run")


def _read_launches(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("launches"), list):
        return None
    return data


def _write_launches(path: Path, record: dict) -> None:
    atomic_write_text(path, json.dumps(record, indent=2) + "\n")


def _state_revision(folder: Path) -> str | None:
    """The base model's revision a state was made on: the last part of the path the trainer
    wrote as ``base_model`` in its ``lora_config.json``."""
    try:
        data = json.loads((folder / "lora_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    base = data.get("base_model") if isinstance(data, dict) else None
    if not isinstance(base, str) or not base.strip():
        return None
    return PurePosixPath(base.replace("\\", "/").rstrip("/")).name or None


def _manifest(source: Path, ctx: Any) -> str:
    """A manifest of the training set with each sound's path as this container sees it."""
    lines = []
    for raw in source.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        record = json.loads(raw)
        record["audio"] = str(ctx.resolve(record["audio"]))
        lines.append(json.dumps(record, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")


def _points(run: Path) -> list[int]:
    found = []
    for folder in run.glob("step-*"):
        name = folder.name[5:]
        if folder.is_dir() and name.isdigit():
            found.append(int(name))
    return sorted(found)


def _keep_point(work: Path, run: Path, step: int) -> None:
    """Copy the two files of a LoRA from ``step_N`` into ``run/step-N`` (``.tmp``, rename)."""
    target = _point_folder(run, step)
    staging = target.with_name(target.name + ".tmp")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for name in LORA_FILES:
        shutil.copy2(_step_folder(work, step) / name, staging / name)
    os.replace(staging, target)


def _prune(work: Path, run: Path, keep: int) -> None:
    """The last ``keep`` points, and the last two whole ``step_`` folders of ``work``."""
    points = _points(run)
    for step in points[: max(len(points) - keep, 0)]:
        shutil.rmtree(_point_folder(run, step), ignore_errors=True)
    whole = sorted(_whole_steps(work))
    if len(whole) > 2:
        for step in whole[:-2]:
            shutil.rmtree(_step_folder(work, step), ignore_errors=True)


def _console_tail(run: Path) -> str:
    try:
        text = (run / CONSOLE_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "the trainer failed"
    tail = text.splitlines()[-CONSOLE_TAIL:]
    return "the trainer failed: " + "\n".join(tail)


def media_train_lora(
    ctx: Any,
    params: MediaTrainLoraParams,
    *,
    trainer: Trainer | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    marks, settings = params.items, params.settings
    if not marks:
        return
    _check_marks(marks, settings)
    if trainer is None:
        trainer = official_trainer()
    run = ctx.resolve(marks[0].run)
    dataset = ctx.resolve(marks[0].dataset)
    work = run / "work"
    launches_path = run / LAUNCHES_NAME

    # 1. Departure: where from, on which base model; nothing written before these checks.
    record = _read_launches(launches_path)
    source, start = resume_point(work, len(record["launches"]) if record else 0)
    revision = trainer.base_revision
    if source in ("latest", "step"):
        if record is not None:
            theirs = record.get("base_revision")
        else:
            folder = work / "latest" if source == "latest" else _step_folder(work, start)
            theirs = _state_revision(folder)
        if not isinstance(theirs, str) or theirs != revision:
            raise OpError("base_changed", BASE_CHANGED)
    try:
        manifests = {name: _manifest(dataset / name, ctx) for name in ("train.jsonl", "val.jsonl")}
    except (OSError, ValueError, KeyError, TypeError):
        raise OpError("missing_file", "the training set cannot be read") from None

    for folder in run.glob("step-*.tmp"):
        shutil.rmtree(folder, ignore_errors=True)
    if (work / "latest.tmp").exists():
        shutil.rmtree(work / "latest.tmp")
    if source == "step":
        restore_latest(work, start)
    elif source == "restart" and work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    for name, text in manifests.items():
        atomic_write_text(work / name, text)
    if record is None or source in ("start", "restart"):
        record = {
            "format": 1,
            "base_revision": revision,
            "launches": record["launches"] if record else [],
        }
    record["launches"].append({"from": start, "source": source, "stopped_at": None})
    _write_launches(launches_path, record)
    log = work / LOG_NAME
    mark = log_mark(log)

    # 2. The trainer loads the base model, then runs.
    _stop_other_engines(ctx.worker)
    ctx.progress(0, settings.steps, "loading")
    training = trainer.start(work, settings)
    ctx.worker.add_engine(_EngineStop(training, clock, sleep))

    # 3-5. Progress, points, stop.
    pending = list(marks)
    points = set(_points(run))
    step: int | None = None
    loss: float | None = None
    validation: tuple[int | None, float | None] = (None, None)
    asked = False  # this op asked the stop
    noted = False  # stopped_at written
    deadline = kill_deadline = None

    def note_stop() -> None:
        record["launches"][-1]["stopped_at"] = step
        _write_launches(launches_path, record)

    def progress(finished: bool = False) -> TrainProgress:
        return TrainProgress(step if step is not None else 0, loss, tuple(sorted(_points(run))),
                             validation[0], validation[1], finished, revision)  # fmt: skip

    while True:
        lines, mark = read_log(log, mark)
        for line in lines:
            if line.kind == "train":
                step, loss = line.step, line.value
                ctx.progress(min(line.step, settings.steps), settings.steps)
            else:
                validation = (line.step, line.value)
        stopping = training.stop_asked
        if stopping and not noted:
            note_stop()  # asked by the engine stop: noted here, by the only writer
            noted = True
        if not stopping and ctx.cancelled:
            note_stop()
            noted = True
            training.ask_to_stop()
            asked, stopping = True, True
            deadline = clock() + settings.stop_seconds
        if not stopping and step is not None:
            for at, _ in sorted(_whole_steps(work).items()):
                if at > 0 and at % settings.save_every == 0 and at < step and at not in points:
                    _keep_point(work, run, at)
                    points.add(at)
            _prune(work, run, settings.keep)
            while pending and pending[0].step <= step:
                at = pending[0].step
                if at % settings.save_every == 0 and at not in points and at != settings.steps:
                    break
                if at == settings.steps:
                    break  # the end, point 6
                ctx.result(pending.pop(0).id, progress())
        code = training.poll()
        if code is not None:
            break
        now = clock()
        if asked and kill_deadline is None and now >= deadline:
            training.kill()
            kill_deadline = now + KILL_WAIT_SECONDS
        if kill_deadline is not None and now >= kill_deadline:
            return
        sleep(POLL_SECONDS)

    if training.stop_asked or ctx.cancelled:
        if not noted:
            note_stop()
        return  # the marks left get no answer: the session sends them again
    final = _step_folder(work, settings.steps)
    if code == 0 and complete(final) == settings.steps:
        if settings.steps not in points:
            _keep_point(work, run, settings.steps)
        _prune(work, run, settings.keep)
        for left in pending:
            ctx.result(left.id, progress(finished=True))
        return
    message = _console_tail(run)
    for left in pending:
        ctx.item_error(left.id, "failed", message)


def _stop_other_engines(worker: Any) -> None:
    """One model on the card at a time: the separators, the check models and the synthesis
    engine are stopped before the trainer loads."""
    if not hasattr(worker, "stop_engine"):
        return
    from fullcast.worker.media_separate import stop_other_engines

    stop_other_engines(worker, "")
