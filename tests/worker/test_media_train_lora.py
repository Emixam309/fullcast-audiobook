"""The op media_train_lora, with a fake trainer and a fake clock: one launch to the end,
kept points, a stop asked or forced, a resume, the base model, the engine stop."""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from lora_fakes import (
    Clock,
    FakeContext,
    FakeTrainer,
    marks,
    settings,
    write_dataset,
    write_state,
)

from fullcast.worker import media_lora, models
from fullcast.worker.main import STOP_BOUND, OpError, default_handlers
from fullcast.worker.media_lora import (
    ENGINE_STOP_SECONDS,
    KILL_WAIT_SECONDS,
    OfficialTraining,
    complete,
    media_train_lora,
    write_config,
)
from fullcast.worker.protocol import (
    ERROR_CODES,
    OPS,
    MediaTrainLoraParams,
    TrainProgress,
    from_dict,
    to_dict,
)


@pytest.fixture
def root(tmp_path):
    write_dataset(tmp_path)
    return tmp_path


def run(root, trainer, *steps, cfg=None, ctx=None):
    ctx = ctx or FakeContext(root)
    clock = Clock()
    params = MediaTrainLoraParams(marks(*steps), cfg or settings())
    media_train_lora(ctx, params, trainer=trainer, clock=clock, sleep=clock.sleep)
    return ctx


def launches(root):
    return json.loads((root / "run" / "launches.json").read_text())


def points(root):
    return sorted(p.name for p in (root / "run").glob("step-*"))


def snapshot(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in sorted(folder.rglob("*")) if p.is_file()}  # fmt: skip


def test_the_op_is_carried_with_the_gpu():
    params = MediaTrainLoraParams(marks(5, 10), settings())
    assert from_dict(MediaTrainLoraParams, json.loads(json.dumps(to_dict(params)))) == params
    assert OPS["media_train_lora"].gpu and "media_train_lora" in default_handlers()
    assert "base_changed" in ERROR_CODES
    done = TrainProgress(5, 0.25, (5,), 5, 0.5, False, "rev1")
    assert from_dict(TrainProgress, to_dict(done)) == done


def test_one_launch_to_the_end_answers_every_mark(root):
    trainer = FakeTrainer()

    def check(step, training):
        if step == 6:  # step_5 whole and the log at 5 when read: not kept yet
            assert not (root / "run" / "step-0000005").exists()
        if step == 7:  # the log read past 5: kept
            assert (root / "run" / "step-0000005").is_dir()

    trainer.on_step = check
    ctx = run(root, trainer, 3, 5, 10)
    assert len(trainer.launches) == 1
    assert ctx.results["m3"].step == 3 and ctx.results["m3"].loss == pytest.approx(0.25)
    assert ctx.results["m5"].step == 6 and 5 in ctx.results["m5"].saved
    assert ctx.results["m5"].validation_step == 5
    final = ctx.results["m10"]
    assert final.finished and final.base_revision == "rev1" and final.saved == (5, 10)
    assert points(root) == ["step-0000005", "step-0000010"]  # never step 0
    for point in points(root):
        names = sorted(p.name for p in (root / "run" / point).iterdir())
        assert names == ["lora_config.json", "lora_weights.safetensors"]
    assert ctx.progressed[0] == (0, 10, "loading")
    assert launches(root)["launches"] == [{"from": 0, "source": "start", "stopped_at": None}]
    manifest = (root / "run" / "work" / "train.jsonl").read_text().splitlines()
    assert json.loads(manifest[0])["audio"] == str(root / "voices/a/clips/1.wav")


def test_only_the_last_points_stay(root):
    run(root, FakeTrainer(), 20, cfg=settings(steps=20, keep=2))
    assert points(root) == ["step-0000015", "step-0000020"]
    work = sorted(p.name for p in (root / "run" / "work").glob("step_*"))
    assert work == ["step_0000015", "step_0000020"]


def test_the_config_keeps_the_official_keys_but_the_run_s(tmp_path):
    official = tmp_path / "official.yaml"
    official.write_text("num_iters: 1000\nwarmup_steps: 100\nnum_workers: 8\n"
                        "max_batch_tokens: 8192\n"
                        "log_interval: 10\nlora:\n  enable_lm: true\n  r: 32\n  alpha: 32\n"
                        "  dropout: 0.0\n", encoding="utf-8")  # fmt: skip
    import yaml

    work = tmp_path / "work"
    work.mkdir()
    cfg = settings(steps=300, save_every=100)
    config = yaml.safe_load(write_config(official, "/models/rev1", work, cfg).read_text())
    assert config["num_iters"] == config["max_steps"] == 300
    assert config["save_interval"] == config["valid_interval"] == 100
    assert (config["log_interval"], config["batch_size"], config["grad_accum_steps"]) == (1, 1, 16)
    assert (config["warmup_steps"], config["num_workers"]) == (30, 2)
    assert config["max_batch_tokens"] == 8192
    assert config["lora"] == {"enable_lm": True, "r": 32, "alpha": 32, "dropout": 0.0}
    assert config["pretrained_path"] == "/models/rev1" and config["save_path"] == str(work)


def test_a_signal_on_a_save_step_keeps_no_point_until_the_next_launch_passes_it(root):
    trainer = FakeTrainer()
    ctx = FakeContext(root)
    trainer.on_step = lambda step, t: ctx.cancel.set() if step == 4 else None
    run(root, trainer, 10, ctx=ctx)
    assert complete(root / "run" / "work" / "step_0000005") == 5  # written on the signal
    assert points(root) == [] and ctx.results == {} and ctx.errors == {}
    assert trainer.launches[0].sigterms == 1 and trainer.launches[0].kills == 0
    assert launches(root)["launches"][0]["stopped_at"] == 4

    trainer.weights = b"\x07\x07\x07"
    trainer.on_step = lambda step, t: assert_no_point_5(root) if step == 5 else None
    ctx = run(root, trainer, 10)
    assert len(trainer.launches) == 2
    assert launches(root)["launches"][1] == {"from": 5, "source": "latest", "stopped_at": None}
    kept = root / "run" / "step-0000005" / "lora_weights.safetensors"
    assert kept.read_bytes().endswith(b"\x07\x07\x07")
    assert ctx.results["m10"].finished


def assert_no_point_5(root):
    assert not (root / "run" / "step-0000005").exists()


def test_a_stop_forced_after_stop_seconds_then_resumed_from_a_checked_state(root):
    trainer = FakeTrainer(obey=False)
    ctx = FakeContext(root)
    trainer.on_step = lambda step, t: ctx.cancel.set() if step == 3 else None
    run(root, trainer, 10, cfg=settings(stop_seconds=3.0), ctx=ctx)
    first = trainer.launches[0]
    assert (first.sigterms, first.kills, first.code) == (1, 1, -9)
    assert first.next > 6 and points(root) == []  # step_5 whole after the stop: not kept
    work = root / "run" / "work"
    (work / "latest" / "scheduler.pth").unlink()  # left partial by the kill

    trainer.obey, trainer.on_step = True, None
    ctx = run(root, trainer, 10)
    assert launches(root)["launches"][1]["source"] == "step"
    assert trainer.launches[1].next == 10 and ctx.results["m10"].finished

    for folder in work.glob("step_*"):
        (folder / "optimizer.pth").unlink()
    (work / "latest" / "optimizer.pth").unlink()
    run(root, trainer, 10)
    assert launches(root)["launches"][2] == {"from": 0, "source": "restart", "stopped_at": None}


def test_the_trainer_failing_fails_every_mark_left(root):
    ctx = run(root, FakeTrainer(fail_at=4), 2, 8, 10)
    assert "m2" in ctx.results
    assert set(ctx.errors) == {"m8", "m10"}
    code, message = ctx.errors["m8"]
    assert code == "failed" and "RuntimeError: boom" in message


def test_marks_of_two_runs_are_a_bad_request(root):
    params = MediaTrainLoraParams(marks(5) + marks(10, run="other"), settings())
    with pytest.raises(OpError) as error:
        media_train_lora(FakeContext(root), params, trainer=FakeTrainer())
    assert error.value.code == "bad_request"


def test_a_log_made_anew_at_the_resume_is_read(root):
    trainer = FakeTrainer()
    ctx = FakeContext(root)
    trainer.on_step = lambda step, t: ctx.cancel.set() if step == 7 else None
    run(root, trainer, 10, ctx=ctx)
    trainer.recreate_log, trainer.on_step = True, None
    ctx = run(root, trainer, 9, 10)
    assert [done for done, _, phase in ctx.progressed if phase == "working"] == [8, 9]
    assert ctx.results["m9"].step == 9 and ctx.results["m10"].finished
    assert points(root) == ["step-0000005", "step-0000010"]


def _stopped_run(root, base="/m/rev1"):
    work = root / "run" / "work"
    write_state(work / "step_0000005", 5, base=base)
    write_state(work / "latest", 5, base=base)
    record = {"format": 1, "base_revision": "rev1",
              "launches": [{"from": 0, "source": "start", "stopped_at": 4}]}  # fmt: skip
    (root / "run" / "launches.json").write_text(json.dumps(record))


def test_another_base_model_is_refused_with_nothing_touched(root):
    _stopped_run(root)
    (root / "run" / "step-0000003.tmp").mkdir()
    before = snapshot(root / "run")
    trainer = FakeTrainer("rev2")
    for step in ("as is", "no launches file", "unreadable"):
        if step == "no launches file":
            (root / "run" / "launches.json").unlink()
            before = snapshot(root / "run")
        if step == "unreadable":
            for name in ("latest", "step_0000005"):
                path = root / "run" / "work" / name / "lora_config.json"
                path.write_text('{"lora_config": {}}')
            before = snapshot(root / "run")
        with pytest.raises(OpError) as error:
            run(root, trainer, 10)
        assert error.value.code == "base_changed" and trainer.launches == []
        assert snapshot(root / "run") == before


def test_the_same_base_resumes_and_a_restart_writes_the_new_one(root):
    _stopped_run(root)
    (root / "run" / "step-0000003.tmp").mkdir()  # left by a cut
    trainer = FakeTrainer("rev1")
    run(root, trainer, 10)
    assert launches(root)["launches"][1]["source"] == "latest"
    assert not (root / "run" / "step-0000003.tmp").exists()

    work = root / "run" / "work"
    for folder in (*work.glob("step_*"), work / "latest"):
        (folder / "training_state.json").unlink()
    run(root, FakeTrainer("rev2"), 10)
    record = launches(root)
    assert record["base_revision"] == "rev2" and record["launches"][-1]["source"] == "restart"


def test_the_engine_stop_raised_during_the_op_keeps_no_point(root):
    trainer = FakeTrainer(obey=False)

    def engine_stop(step, training):
        if step == 4:
            training.ask_to_stop()  # what the engine stop does from its own thread

    trainer.on_step = engine_stop
    ctx = run(root, trainer, 10)
    only = trainer.launches[0]
    assert only.sigterms == 1  # the op asked nothing more
    assert launches(root)["launches"][0]["stopped_at"] == 4
    assert points(root) == [] and ctx.results == {}


class Stub:
    """A launch that writes nothing and never exits by itself."""

    def __init__(self, obey=False):
        self.stop_asked, self.sigterms, self.kills, self.obey = False, 0, 0, obey

    def poll(self):
        return -9 if self.kills else (0 if self.stop_asked and self.obey else None)

    def ask_to_stop(self):
        if not self.stop_asked:
            self.stop_asked, self.sigterms = True, self.sigterms + 1

    def kill(self):
        self.kills += 1


def test_the_engine_stop_asks_once_then_kills_and_writes_nothing(root):
    _stopped_run(root)
    before = snapshot(root / "run")
    clock = Clock()
    stub = Stub()
    media_lora._EngineStop(stub, clock, clock.sleep).stop()
    assert (stub.stop_asked, stub.sigterms, stub.kills) == (True, 1, 1)
    assert clock.now >= ENGINE_STOP_SECONDS
    assert snapshot(root / "run") == before

    asked = Stub()
    asked.ask_to_stop()  # asked already by the op
    media_lora._EngineStop(asked, clock, clock.sleep).stop()
    assert (asked.sigterms, asked.kills) == (1, 1)
    assert ENGINE_STOP_SECONDS + KILL_WAIT_SECONDS < STOP_BOUND


class FakeProcess:
    pid = 4242

    def poll(self):
        return None


def test_the_official_trainer_launches_in_its_own_group(tmp_path):
    code = tmp_path / "trainer"
    (code / "conf" / "voxcpm_v2").mkdir(parents=True)
    (code / media_lora.TRAINER_CONFIG).write_text("num_iters: 1000\nlora:\n  r: 32\n")
    work = tmp_path / "run" / "work"
    work.mkdir(parents=True)
    calls, kills, groups = [], [], []
    environ, path = dict(os.environ), list(sys.path)

    def popen(args, **kwargs):
        calls.append((args, kwargs))
        return FakeProcess()

    trainer = media_lora.OfficialTrainer(code, "/models/voxcpm2/abc123", popen=popen,
                                         kill=lambda *a: kills.append(a),
                                         killpg=lambda *a: groups.append(a),
                                         platform="linux")  # fmt: skip
    assert trainer.base_revision == "abc123"
    training = trainer.start(work, settings())
    args, kwargs = calls[0]
    assert args[1:] == [media_lora.TRAINER_SCRIPT, "--config_path", str(work / "config.yaml")]
    assert kwargs["start_new_session"] is True and kwargs["cwd"] == str(code)
    assert callable(kwargs["preexec_fn"])
    assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
    assert kwargs["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(code / "src")
    assert dict(os.environ) == environ and sys.path == path
    training.ask_to_stop()
    training.ask_to_stop()
    assert kills == [(4242, signal.SIGTERM)] and groups == [] and training.stop_asked
    training.kill()
    assert groups == [(4242, getattr(signal, "SIGKILL", 9))]


def test_on_windows_the_trainer_is_stopped_by_closing_its_input(tmp_path):
    code = tmp_path / "trainer"
    (code / "conf" / "voxcpm_v2").mkdir(parents=True)
    (code / media_lora.TRAINER_CONFIG).write_text("num_workers: 2\nlora:\n  r: 32\n")
    work = tmp_path / "run" / "work"
    work.mkdir(parents=True)
    calls, closed, killed = [], [], []

    class Process(FakeProcess):
        stdin = SimpleNamespace(close=lambda: closed.append(True))

        def kill(self):
            killed.append(True)

    def popen(args, **kwargs):
        calls.append((args, kwargs))
        return Process()

    trainer = media_lora.OfficialTrainer(code, "/models/abc123", popen=popen, platform="win32")
    training = trainer.start(work, settings())
    args, kwargs = calls[0]
    assert Path(args[-4]).name == "train_child.py" and Path(args[-4]).is_file()
    assert args[-3:] == [media_lora.TRAINER_SCRIPT, "--config_path", str(work / "config.yaml")]
    assert "preexec_fn" not in kwargs
    assert "num_workers: 0\n" in (work / "config.yaml").read_text(encoding="utf-8")
    training.ask_to_stop()
    training.ask_to_stop()
    assert closed == [True] and training.stop_asked and killed == []
    training.kill()
    assert killed == [True]


def test_closing_the_input_raises_the_signal_the_training_script_handles(tmp_path):
    script = tmp_path / "script.py"
    script.write_text(
        "import signal, sys, time\n"
        "def save(signum, frame):\n"
        "    open(sys.argv[1], 'w').write('saved')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, save)\n"
        "print(__name__, flush=True)\n"
        "while True:\n"
        "    time.sleep(0.05)\n"
    )
    child = Path(media_lora.__file__).with_name("train_child.py")
    saved = tmp_path / "saved.txt"
    process = subprocess.Popen(
        [sys.executable, "-P", str(child), str(script), str(saved)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert process.stdout.readline().strip() == "__main__"
        assert process.poll() is None
        process.stdin.close()
        assert process.wait(20) == 0
        assert saved.read_text() == "saved"
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_the_child_dies_with_the_worker():
    tree = ast.parse(Path(media_lora.__file__).read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "prctl"]  # fmt: skip
    assert calls
    text = ast.unparse(calls[0])
    assert "PR_SET_PDEATHSIG" in text and "SIGKILL" in text
    assert isinstance(OfficialTraining(FakeProcess(), None, None).stop_asked, bool)


@pytest.mark.parametrize("case", ["no variable", "no folder", "no library", "unknown model"])
def test_an_image_that_cannot_train_says_to_rebuild(root, monkeypatch, case):
    from fullcast.worker import media_separate

    code = root / "trainer"
    for name in (media_lora.TRAINER_SCRIPT, media_lora.TRAINER_CONFIG):
        (code / name).parent.mkdir(parents=True, exist_ok=True)
        (code / name).write_text("x")
    if case != "no variable":
        monkeypatch.setenv(media_lora.TRAINER_ENV, str(code if case != "no folder" else root / "x"))
    else:
        monkeypatch.delenv(media_lora.TRAINER_ENV, raising=False)
    monkeypatch.setattr(media_separate, "library_present",
                        lambda name, folder=None: case != "no library")  # fmt: skip

    def model_dir(name):
        raise KeyError(name)

    monkeypatch.setattr(models, "model_dir", model_dir)
    with pytest.raises(OpError) as error:
        media_train_lora(FakeContext(root), MediaTrainLoraParams(marks(10), settings()))
    assert error.value.code == "not_implemented"
    assert "rebuild" in error.value.message
    assert "(docs/developing/engine.md, section 4)" in error.value.message
    assert not (root / "run").exists()


def test_a_model_the_registry_cannot_give_is_unavailable(root, monkeypatch):
    from fullcast.worker import media_separate

    code = root / "trainer"
    for name in (media_lora.TRAINER_SCRIPT, media_lora.TRAINER_CONFIG):
        (code / name).parent.mkdir(parents=True, exist_ok=True)
        (code / name).write_text("x")
    monkeypatch.setenv(media_lora.TRAINER_ENV, str(code))
    monkeypatch.setattr(media_separate, "library_present", lambda name, folder=None: True)

    def model_dir(name):
        raise models.ModelError("the registry's line")

    monkeypatch.setattr(models, "model_dir", model_dir)
    with pytest.raises(OpError) as error:
        media_train_lora(FakeContext(root), MediaTrainLoraParams(marks(10), settings()))
    assert (error.value.code, error.value.message) == ("model_unavailable", "the registry's line")
    assert not (root / "run").exists()
