"""``fullcast cast train <voice>``: one LoRA training run of a voice on its training set
(skills/reference/casting.md, "Training a LoRA").

A run lives in ``run-NNN/`` next to the set's ``dataset/`` folder. ``run.json`` is the host's
(``format``, the voice and volume, the set's digest, the base model's revision, the training
settings, the last step seen, the kept points, the state); ``launches.json`` is the worker's,
one entry per launch of the trainer, read here to count the resumes.

A run is known by its set's digest and its training settings (``IDENTITY``): ``keep`` and
``stop_seconds`` are read again at each launch and change no run. The training is one launch
of the official code that goes to its end; it is only interrupted when it must be, and resumed
from its state. Only numbers, setting names and paths are said: a run for a volume past
``read_up_to`` says no more, and the text of a failed mark stays in the error's details.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting.errors import CastingError
from fullcast.events import EventLog
from fullcast.scout.dataset import DATASET_DIR, INFO_NAME, lora_dir, read_dataset, verify_dataset
from fullcast.session import WorkerRequestError
from fullcast.spoilers import atomic_write_text, is_label

if TYPE_CHECKING:
    from fullcast.media.config import LoraSettings
    from fullcast.project import Project

FORMAT = 1
RUN_NAME = "run.json"
LAUNCHES_NAME = "launches.json"  # written by the worker (fullcast.worker.media_lora)
RUN_PREFIX = "run-"
STATES = ("running", "paused", "done", "failed", "stale")
UNFINISHED = ("running", "paused", "failed")
# the settings that make a run: changing one opens a new run
IDENTITY = ("rank", "alpha", "learning_rate", "steps", "batch", "accumulation", "save_every",
            "warmup")  # fmt: skip


@dataclass(frozen=True)
class Point:
    step: int
    folder: str
    validation_loss: float | None


@dataclass(frozen=True)
class Launch:
    start: int
    source: str  # start, latest, step (state rebuilt from a kept point), restart (step 0)


@dataclass(frozen=True)
class Run:
    path: Path
    voice: str
    volume: str | None
    dataset_digest: str
    base_revision: str
    settings: dict[str, float]
    done_steps: int
    points: tuple[Point, ...]
    state: str
    launches: tuple[Launch, ...] = field(default=())

    @property
    def resumes(self) -> int:
        return max(len(self.launches) - 1, 0)

    @property
    def rebuilt(self) -> int:
        return sum(launch.source == "step" for launch in self.launches)

    @property
    def restarts(self) -> int:
        return sum(launch.source == "restart" for launch in self.launches)


def _launches(path: Path) -> tuple[Launch, ...]:
    try:
        data = json.loads((path / LAUNCHES_NAME).read_text(encoding="utf-8"))
        return tuple(Launch(int(e["from"]), str(e["source"])) for e in data["launches"])
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def read_run(path: Path) -> Run:
    data = json.loads((path / RUN_NAME).read_text(encoding="utf-8"))
    return Run(
        path=path,
        voice=data["voice"],
        volume=data.get("volume"),
        dataset_digest=data["dataset"],
        base_revision=data.get("base_revision", ""),
        settings=dict(data["settings"]),
        done_steps=data["done_steps"],
        points=tuple(
            Point(p["step"], p["folder"], p.get("validation_loss")) for p in data["points"]
        ),  # fmt: skip
        state=data["state"],
        launches=_launches(path),
    )


def write_run(run: Run) -> None:
    """``run.json`` only (``launches.json`` is the worker's)."""
    record = {
        "format": FORMAT,
        "voice": run.voice,
        **({"volume": run.volume} if run.volume is not None else {}),
        "dataset": run.dataset_digest,
        "base_revision": run.base_revision,
        "settings": run.settings,
        "done_steps": run.done_steps,
        "points": [
            {"step": p.step, "folder": p.folder, "validation_loss": p.validation_loss}
            for p in run.points
        ],
        "state": run.state,
    }
    atomic_write_text(run.path / RUN_NAME, json.dumps(record, ensure_ascii=False, indent=1) + "\n")


def _number(path: Path) -> int | None:
    rest = path.name[len(RUN_PREFIX) :]
    return int(rest) if path.name.startswith(RUN_PREFIX) and rest.isdigit() else None


def runs(folder: Path) -> list[Run]:
    """The runs ``run-NNN`` of a ``lora/`` folder, by number."""
    found = [p for p in folder.glob(f"{RUN_PREFIX}*") if _number(p) is not None]
    return [read_run(p) for p in sorted(found, key=_number) if (p / RUN_NAME).is_file()]


def latest_run(folder: Path, *, finished: bool = False) -> Run | None:
    chosen = [r for r in runs(folder) if not finished or r.state == "done"]
    return chosen[-1] if chosen else None


def targets(done: int, total: int, slice_steps: int, save_every: int) -> list[int]:
    """The steps of the marks above ``done``: multiples of ``slice_steps`` and of
    ``save_every``, and ``total``, in order and once each."""
    steps = {s for s in range(slice_steps, total, slice_steps)}
    steps |= {s for s in range(save_every, total, save_every)}
    steps.add(total)
    return sorted(s for s in steps if s > done)


def estimate_seconds(steps: int, seconds_per_step: float) -> float:
    return max(steps, 0) * seconds_per_step


def run_steps(lora: LoraSettings, train: int) -> int:
    """The steps of a run on ``train`` training clips (the old project's rule): ``passes``
    passes in steps of ``batch * accumulation`` clips, rounded to ``steps_rounding``, held
    between ``min_steps`` and ``max_steps``."""
    raw = lora.passes * train / (lora.batch * lora.accumulation)
    rounded = round(raw / lora.steps_rounding) * lora.steps_rounding
    return int(min(lora.max_steps, max(lora.min_steps, rounded)))


def _rel(project: Project, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return path.as_posix()


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"


def summary(project: Project, run: Run) -> list[str]:
    """What the command says at the end, at a stop as at a failure: numbers and a path."""
    total = int(run.settings["steps"])
    lines = [
        f"{_rel(project, run.path)}: step {run.done_steps} of {total}, {run.state}; "
        f"{len(run.points)} point(s) kept; {run.resumes} resume(s)"
    ]
    if run.rebuilt:
        lines.append(f"{run.rebuilt} launch(es) rebuilt the state from a kept point "
                     "(at most save_every steps done again)")  # fmt: skip
    if run.restarts:
        lines.append(f"{run.restarts} launch(es) went back to step 0 (no whole state left)")
    return lines


def _differences(old: Run, digest: str, settings: dict[str, float]) -> list[str]:
    said = [] if old.dataset_digest == digest else ["dataset changed"]
    for key in IDENTITY:
        if old.settings.get(key) != settings[key]:
            said.append(f"{key} {old.settings.get(key)} -> {settings[key]}")
    return said


def _next_path(folder: Path) -> Path:
    numbers = [n for p in folder.glob(f"{RUN_PREFIX}*") if (n := _number(p)) is not None]
    return folder / f"{RUN_PREFIX}{max(numbers, default=0) + 1:03d}"


def train(
    project: Project,
    voice: str,
    *,
    dataset: Path | None = None,
    session: Any = None,
    say: Callable[[str], None] | None = None,
) -> Run:
    """Train (or resume) the run of ``voice`` on its training set (``dataset``: a set's
    ``dataset/`` folder; default ``voices/<voice>/lora/dataset``). ``session``: a factory."""
    from fullcast.casting import prepare
    from fullcast.media import guard
    from fullcast.media.config import load_config
    from fullcast.worker.protocol import TrainMark, TrainSettings

    say = say or print
    folder = dataset or lora_dir(project, voice, None) / DATASET_DIR
    if not folder.is_absolute():
        folder = project.root / folder
    if not (folder / INFO_NAME).is_file():
        raise CastingError(
            "no training set in {folder}: make it with fullcast scout dataset",
            folder=folder,
            project=project,
        )
    info = read_dataset(folder)
    changed = verify_dataset(project, folder)
    if changed:
        raise CastingError(
            "{count} clip(s) of the training set are missing or changed since it was made: "
            "make it again with fullcast scout dataset",
            {"clips": changed},
            volume=info.volume,
            project=project,
            count=len(changed),
        )
    lora = load_config(project).lora
    steps = run_steps(lora, info.train)
    settings: dict[str, float] = {
        key: (steps if key == "steps" else getattr(lora, key)) for key in IDENTITY
    }
    home = folder.parent
    unfinished = [r for r in runs(home) if r.state in UNFINISHED]
    same = [r for r in unfinished
            if r.dataset_digest == info.digest and r.settings == settings]  # fmt: skip

    def open_new(reason: str | None) -> Run:
        run = Run(_next_path(home), voice, info.volume, info.digest, "", settings, 0, (),
                  "running")  # fmt: skip
        run.path.mkdir(parents=True)
        write_run(run)
        if reason:
            say(f"new run {_rel(project, run.path)}: {reason}")
        return run

    if same:
        run, new = same[-1], False
    else:
        reason = None
        if unfinished:
            old = unfinished[-1]
            reason = f"{_rel(project, old.path)} is not finished but differs: " + ", ".join(
                _differences(old, info.digest, settings)
            )
        run, new = open_new(reason), True

    factory = session or prepare.default_session()
    log = EventLog(project)
    base_retried = False
    with factory(project, info.volume or prepare.NO_VOLUME) as worker:
        while True:
            left = targets(run.done_steps, steps, lora.slice_steps, lora.save_every)
            remaining = max(steps - run.done_steps, 0)
            seconds = estimate_seconds(remaining, lora.seconds_per_step)
            say(f"estimated time: {_duration(seconds)} for {remaining} step(s) left "
                f"({lora.seconds_per_step:g} s a step, [lora] seconds_per_step)")  # fmt: skip
            marks = [TrainMark(f"step-{s:07d}", str(run.path), str(folder), s) for s in left]
            request = TrainSettings(
                lora.rank, lora.alpha, lora.learning_rate, steps, lora.batch, lora.accumulation,
                lora.save_every, lora.keep, lora.stop_seconds, lora.warmup, lora.workers,
            )  # fmt: skip
            run = replace(run, state="running")
            write_run(run)
            try:
                for result in worker.media_train_lora(marks, request):
                    if not result.ok:
                        run = replace(run, state="failed")
                        write_run(run)
                        code = result.error_code if is_label(result.error_code or "") else None
                        raise CastingError(
                            f"the training failed ({code or 'failed'}); its text is in the details",
                            result.error,
                            volume=info.volume,
                            project=project,
                        )
                    run = _progress(run, result.data)
                    write_run(run)
                    extra = {} if result.data.loss is None else {"value": result.data.loss}
                    log.emit("lora_train", volume=info.volume, reached=result.data.step,
                             left=max(steps - result.data.step, 0), **extra)  # fmt: skip
            except WorkerRequestError as exc:
                if exc.code == "base_changed" and not new and not base_retried:
                    run = replace(run, state="stale")
                    write_run(run)
                    revision = f" ({run.base_revision})" if run.base_revision else ""
                    run = open_new(
                        f"{_rel(project, run.path)} set aside (stale): the engine image's base "
                        f"model is not the one it was started on{revision}"
                    )
                    new = base_retried = True
                    continue
                if exc.code in guard.ENGINE_REFUSALS:
                    if new:
                        shutil.rmtree(run.path, ignore_errors=True)
                    raise guard.engine_refusal(project, exc) from None
                for line in summary(project, _stop(run)):
                    say(line)
                raise
            except BaseException:
                for line in summary(project, _stop(run)):
                    say(line)
                raise
            finally:
                if run.path.is_dir():
                    run = replace(run, launches=_launches(run.path))
            if run.state != "done":
                # the worker answered every mark without a finished one: noted as paused
                run = replace(run, state="paused")
                write_run(run)
            return run


def _stop(run: Run) -> Run:
    """A stop, a cut or an error of the session: a running run is left paused."""
    current = read_run(run.path) if (run.path / RUN_NAME).is_file() else run
    if current.state == "running":
        current = replace(current, state="paused")
        write_run(current)
    return current


def _progress(run: Run, progress: Any) -> Run:
    """``run`` after one mark: the last step seen, the points kept (each with the validation
    loss of its step, once known), done when the training went to its end."""
    known = {p.step: p for p in run.points}
    points = []
    for step in progress.saved:
        loss = known[step].validation_loss if step in known else None
        if progress.validation_step == step and progress.validation_loss is not None:
            loss = progress.validation_loss
        points.append(Point(step, f"step-{step:07d}", loss))
    return replace(
        run,
        done_steps=progress.step,
        points=tuple(points),
        base_revision=progress.base_revision or run.base_revision,
        state="done" if progress.finished else run.state,
    )
