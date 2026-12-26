"""The media_emotion op: four scores per clip, with a fake engine; the answers of model_dir
before any child starts; the call the child makes, read from the module's text."""

import ast
import inspect
import io
import json
import sys
from pathlib import Path

import pytest

from fullcast.worker import media_emotion, media_separate, models
from fullcast.worker.main import Channel, RequestContext, Worker, default_handlers
from fullcast.worker.media_emotion import LABELS, classify_clip, scores_of
from fullcast.worker.protocol import (
    OPS,
    EmotionItem,
    EmotionScores,
    MediaEmotionParams,
    from_dict,
)

REBUILD = ("rebuild", "(docs/developing/engine.md, section 4)")


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def context(root: Path):
    sink = Sink()
    return RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1"), sink


def of(sink: Sink, kind: str) -> list[dict]:
    return [m for m in sink.messages() if m["type"] == kind]


class Engine:
    def __init__(self):
        self.paths = []

    def score(self, path):
        self.paths.append(path.name)
        return (0.1, 0.6, 0.2, 0.1)


def clips(root: Path, *names: str) -> MediaEmotionParams:
    for name in names:
        (root / name).write_bytes(b"x")
    return MediaEmotionParams(tuple(EmotionItem(f"c{n}", name) for n, name in enumerate(names)))


def test_the_op_needs_the_card_and_has_a_handler():
    assert OPS["media_emotion"].gpu and "media_emotion" in default_handlers()


def test_one_result_per_clip_in_the_order_of_the_labels_and_a_missing_clip_fails_alone(tmp_path):
    ctx, sink = context(tmp_path)
    params = clips(tmp_path, "a.wav", "b.wav")
    params = MediaEmotionParams((*params.items, EmotionItem("gone", "gone.wav")))
    engine = Engine()
    media_emotion.media_emotion(ctx, params, engine=engine)
    results = {m["item"]: from_dict(EmotionScores, m["data"]) for m in of(sink, "result")}
    assert results == {k: EmotionScores(LABELS, (0.1, 0.6, 0.2, 0.1)) for k in ("c0", "c1")}
    assert LABELS == ("neu", "ang", "hap", "sad") and engine.paths == ["a.wav", "b.wav"]
    (error,) = of(sink, "item_error")
    assert (error["item"], error["code"]) == ("gone", "missing_file")


def test_scores_of_gives_the_row_and_refuses_a_label_out_of_place():
    assert scores_of([[0.1, 0.2, 0.3, 0.4]], [2], ["hap"]) == (0.1, 0.2, 0.3, 0.4)
    with pytest.raises(ValueError):
        scores_of([[0.1, 0.2, 0.3, 0.4]], [2], ["sad"])


class Classifier:
    """``classify_file`` of the model, which answers ``answer``."""

    def __init__(self, *answer):
        self.answer = answer

    def classify_file(self, path):
        return self.answer


def test_a_clip_gives_the_row_of_out_prob_from_the_four_values_of_the_model():
    out_prob, score, index, text_lab = [[0.1, 0.2, 0.3, 0.4]], [0.4], [3], ["sad"]
    model = Classifier(out_prob, score, index, text_lab)
    assert classify_clip(model, "a.wav") == (0.1, 0.2, 0.3, 0.4)


def test_a_model_that_gives_three_values_fails():
    model = Classifier([[0.1, 0.2, 0.3, 0.4]], [3], ["sad"])
    with pytest.raises(ValueError):
        classify_clip(model, "a.wav")


# -- the answers of model_dir, without an engine ---------------------------------------------------


@pytest.fixture
def no_child(monkeypatch):
    """Any child start fails the test; every library is there."""

    def spawn(*args, **kwargs):
        raise AssertionError("a process was started")

    monkeypatch.setattr(media_separate, "_spawn", spawn)
    monkeypatch.setattr(media_separate, "library_present", lambda name, folder=None: True)


def refused(tmp_path, monkeypatch, model_dir):
    monkeypatch.setattr(models, "model_dir", model_dir)
    ctx, sink = context(tmp_path)
    with pytest.raises(media_emotion.OpError) as caught:
        media_emotion.media_emotion(ctx, clips(tmp_path, "a.wav"))
    assert not of(sink, "result") and not of(sink, "item_error")
    return caught.value


@pytest.mark.parametrize("unknown", ["emotion", "emotion_encoder"])
def test_a_model_the_registry_does_not_know_asks_to_rebuild(
    tmp_path, monkeypatch, no_child, unknown
):
    def model_dir(name):
        if name == unknown:
            raise KeyError(name)
        return str(tmp_path / name)

    error = refused(tmp_path, monkeypatch, model_dir)
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)


def test_a_missing_library_asks_to_rebuild(tmp_path, monkeypatch, no_child):
    monkeypatch.setattr(media_separate, "library_present", lambda name, folder=None: False)
    error = refused(tmp_path, monkeypatch, lambda name: str(tmp_path / name))
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)


@pytest.mark.parametrize("failing", ["emotion", "emotion_encoder"])
def test_a_model_error_gives_the_registry_line(tmp_path, monkeypatch, no_child, failing):
    line = f"the {failing} model: file model.ckpt is not the pinned one"

    def model_dir(name):
        if name == failing:
            raise models.ModelError(line)
        return str(tmp_path / name)

    error = refused(tmp_path, monkeypatch, model_dir)
    assert (error.code, error.message) == ("model_unavailable", line)


class FakeChild:
    made: list = []

    def __init__(self, folders, cancel=None):
        self.folders, self.stopped = folders, False
        FakeChild.made.append(self)

    @property
    def alive(self):
        return not self.stopped

    def score(self, path):
        return (0.25, 0.25, 0.25, 0.25)

    def stop(self):
        self.stopped = True


def test_model_dir_is_asked_at_each_request_and_a_refusal_stops_the_child(tmp_path, monkeypatch):
    asked = []
    failing = []

    def model_dir(name):
        asked.append(name)
        if failing:
            raise models.ModelError("the emotion model: not the pinned one")
        return str(tmp_path / name)

    FakeChild.made = []
    monkeypatch.setattr(models, "model_dir", model_dir)
    monkeypatch.setattr(media_separate, "library_present", lambda name, folder=None: True)
    monkeypatch.setattr(media_emotion, "EmotionModel", FakeChild)
    ctx, sink = context(tmp_path)
    params = clips(tmp_path, "a.wav")
    media_emotion.media_emotion(ctx, params)
    media_emotion.media_emotion(ctx, params)
    assert asked == ["emotion", "emotion_encoder"] * 2
    assert len(FakeChild.made) == 1 and len(of(sink, "result")) == 2  # kept alive and used again
    failing.append(True)
    with pytest.raises(media_emotion.OpError):
        media_emotion.media_emotion(ctx, params)
    assert FakeChild.made[0].stopped


# -- the call the child makes, read from the module's text ----------------------------------------


def test_the_child_loads_only_the_two_folders_offline():
    tree = ast.parse(inspect.getsource(media_emotion))
    (call,) = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
               and getattr(n.func, "id", "") == "foreign_class"]  # fmt: skip
    keywords = {k.arg: k.value for k in call.keywords}
    assert isinstance(keywords["savedir"], ast.Constant) and keywords["savedir"].value is None
    assert {k.value for k in keywords["overrides"].keys} == {
        "wav2vec2_hub",
        "pretrained_path",
        "wav2vec2",
    }
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
               and isinstance(n.value, str)]  # fmt: skip
    assert not [s for s in strings if s.startswith(("speechbrain/", "facebook/"))]
    (child,) = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                and n.name == "_emotion_child"]  # fmt: skip
    offline = next(n.lineno for n in ast.walk(child) if isinstance(n, ast.Constant)
                   and n.value == "HF_HUB_OFFLINE")  # fmt: skip
    imports = [n.lineno for n in ast.walk(child) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert imports and offline < min(imports)


# -- the method of WorkerSession, against the fake worker ------------------------------------------


def test_the_session_round_trip(project, tmp_path):
    from fullcast.container import ProcessLauncher
    from fullcast.gpu import GpuLock
    from fullcast.session import WorkerSession
    from session_builder import FAST

    fake = Path(__file__).resolve().parent.parent / "fake_worker.py"
    (project.root / "build").mkdir(exist_ok=True)
    (project.root / "build" / "a.wav").write_bytes(b"x")
    command = [sys.executable, str(fake), "--state", str(tmp_path / "state")]
    lock = GpuLock(tmp_path / "lock" / "gpu.lock", tmp_path / "lock" / "queue", poll=0.02,
                   ticket_ttl=5.0, touch_interval=0.05)  # fmt: skip
    with WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                       lock=lock, timings=FAST) as session:  # fmt: skip
        (found,) = session.media_emotion([EmotionItem("c0", "build/a.wav")])
    assert found.ok and found.data.labels == LABELS and len(found.data.scores) == 4
