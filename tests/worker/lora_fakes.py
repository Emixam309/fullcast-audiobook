"""Stand-ins for the LoRA trainer: state folders made of small well-formed files, a fake
trainer whose launches write a log and state folders, a fake request context and clock."""

from __future__ import annotations

import io
import json
import os
import threading
import zipfile
from pathlib import Path

from fullcast.worker.protocol import TrainMark, TrainSettings


def safetensors_bytes(payload: bytes = b"\x01\x02\x03\x04") -> bytes:
    header = json.dumps({"w": {"dtype": "U8", "shape": [len(payload)],
                               "data_offsets": [0, len(payload)]}}).encode()  # fmt: skip
    return len(header).to_bytes(8, "little") + header + payload


def zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("data.pkl", b"x" * 64)
    return buffer.getvalue()


def state_files(step: int, weights: bytes = b"\x01\x02\x03\x04", base: str = "/m/rev1") -> dict:
    return {
        "lora_weights.safetensors": safetensors_bytes(weights),
        "lora_config.json": json.dumps({"base_model": base, "lora_config": {"r": 32}}).encode(),
        "optimizer.pth": zip_bytes(),
        "scheduler.pth": zip_bytes(),
        "training_state.json": json.dumps({"step": step}).encode(),
    }


def write_state(folder: Path, step: int, weights: bytes = b"\x01\x02\x03\x04",
                base: str = "/m/rev1", only: int | None = None) -> None:  # fmt: skip
    """A state folder; ``only``: just the first ``only`` files, in the trainer's order."""
    folder.mkdir(parents=True, exist_ok=True)
    for index, (name, data) in enumerate(state_files(step, weights, base).items()):
        if only is not None and index >= only:
            break
        (folder / name).write_bytes(data)


def settings(steps: int = 10, save_every: int = 5, keep: int = 3, stop_seconds: float = 90.0):
    return TrainSettings(32, 32, 1e-4, steps, 1, 16, save_every, keep, stop_seconds, 30, 2)


def marks(*steps: int, run: str = "run", dataset: str = "set") -> tuple[TrainMark, ...]:
    return tuple(TrainMark(f"m{s}", run, dataset, s) for s in steps)


def write_dataset(root: Path) -> None:
    folder = root / "set"
    folder.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"audio": "voices/a/clips/1.wav", "text": "hello", "duration": 2.5})
    (folder / "train.jsonl").write_text(line + "\n", encoding="utf-8")
    (folder / "val.jsonl").write_text(line + "\n", encoding="utf-8")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeWorker:
    def __init__(self) -> None:
        self.engines = []

    def add_engine(self, engine) -> None:
        self.engines.append(engine)


class FakeContext:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.cancel = threading.Event()
        self.worker = FakeWorker()
        self.progressed: list[tuple[int, int, str]] = []
        self.results: dict = {}
        self.errors: dict = {}

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def progress(self, done, total, phase="working") -> None:
        self.progressed.append((done, total, phase))

    def result(self, item, data) -> None:
        self.results[item] = data

    def item_error(self, item, code, message) -> None:
        self.errors[item] = (code, message)

    def resolve(self, path: str) -> Path:
        return self.root / path


class FakeTraining:
    """One launch: each ``poll`` runs one step (its log line, then its periodic save), as the
    official script does; on a stop asked, it saves the step in progress and exits 0."""

    def __init__(self, trainer: FakeTrainer, work: Path, settings: TrainSettings) -> None:
        self.trainer = trainer
        self.work = work
        self.settings = settings
        self.stop_asked = False
        self.sigterms = 0
        self.kills = 0
        self.code: int | None = None
        state = work / "latest" / "training_state.json"
        self.next = json.loads(state.read_text())["step"] if state.exists() else 0
        log = work / "train.log"
        if trainer.recreate_log and log.exists():
            fresh = work / "train.log.new"
            fresh.write_text("", encoding="utf-8")
            os.replace(fresh, log)

    def save(self, step: int) -> None:
        weights = self.trainer.weights
        write_state(self.work / f"step_{step:07d}", step, weights, self.trainer.base_path)
        write_state(self.work / "latest", step, weights, self.trainer.base_path)

    def poll(self) -> int | None:
        if self.code is not None:
            return self.code
        if self.kills:
            self.code = -9
            return self.code
        if self.stop_asked and self.trainer.obey:
            self.save(self.next)
            self.code = 0
            return 0
        if self.next == self.settings.steps:
            self.save(self.settings.steps)
            self.code = 0
            return 0
        if self.next == self.trainer.fail_at:
            (self.work.parent / "console.log").write_text("Traceback\nRuntimeError: boom\n")
            self.code = 1
            return 1
        step = self.next
        with (self.work / "train.log").open("a", encoding="utf-8") as log:
            log.write(f"[train] step {step}: loss/diff: {1 / (step + 1):.6f}, loss/stop: 0.1\n")
            if step and step % self.settings.save_every == 0:
                log.write(f"[val] step {step}: loss/total: 0.500000\n")
        if step % self.settings.save_every == 0:
            self.save(step)
        self.next += 1
        if self.trainer.on_step is not None:
            self.trainer.on_step(step, self)
        return None

    def ask_to_stop(self) -> None:
        if self.stop_asked:
            return
        self.stop_asked = True
        self.sigterms += 1

    def kill(self) -> None:
        self.kills += 1


class FakeTrainer:
    def __init__(self, revision: str = "rev1", *, obey: bool = True, fail_at: int | None = None,
                 on_step=None, recreate_log: bool = False) -> None:  # fmt: skip
        self.base_revision = revision
        self.base_path = f"/m/{revision}"
        self.obey = obey
        self.fail_at = fail_at
        self.on_step = on_step
        self.recreate_log = recreate_log
        self.weights = b"\x01\x02\x03\x04"
        self.launches: list[FakeTraining] = []
        self.configs: list[dict] = []

    def start(self, work: Path, settings: TrainSettings) -> FakeTraining:
        self.configs.append({"num_iters": settings.steps})
        training = FakeTraining(self, work, settings)
        self.launches.append(training)
        return training
