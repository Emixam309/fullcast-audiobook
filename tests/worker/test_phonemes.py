"""The ``phonemes`` op with a stand-in engine in a real child process, and ``LocalModels``'
decoding of a sound against stand-ins for torch and transformers."""

import contextlib
import io
import json
import sys
from types import ModuleType, SimpleNamespace

import fake_models
import numpy as np
import pytest
from test_checks import read_wav, write_wav

from fullcast.quality.phonemes import Phoneme
from fullcast.quality.signal import Sound
from fullcast.worker import checks, models
from fullcast.worker.main import Channel, OpError, RequestContext, Worker, default_handlers
from fullcast.worker.models import LocalModels
from fullcast.worker.protocol import (
    OPS,
    PhonemeItem,
    PhonemeParams,
    PhonemesHeard,
    from_dict,
)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    w = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    yield w, sink
    w.stop_engines()


@pytest.fixture
def cached(monkeypatch, tmp_path):
    asked = []

    def model_dir(name, cache=None):
        asked.append(name)
        return str(tmp_path / name)

    monkeypatch.setattr(models, "model_dir", model_dir)
    return asked


def items(*names):
    return PhonemeParams(tuple(PhonemeItem(f"i{n}", name) for n, name in enumerate(names)))


def run(worker, params, factory=fake_models.make):
    w, sink = worker
    checks.phonemes(RequestContext(w, "r1"), params, reader=read_wav, factory=factory)
    return sink.messages()


def by_item(messages):
    return {m["item"]: m for m in messages if m["type"] in ("result", "item_error")}


def test_the_op_needs_the_card_and_has_a_handler():
    assert OPS["phonemes"].gpu and "phonemes" in default_handlers()


def test_results_by_id_and_a_missing_file_fails_alone(worker, cached, tmp_path):
    write_wav(tmp_path / "a.wav", 0.5)
    write_wav(tmp_path / "b.wav", 0.25)
    results = by_item(run(worker, items("a.wav", "gone.wav", "b.wav")))
    assert from_dict(PhonemesHeard, results["i0"]["data"]) == PhonemesHeard(
        (Phoneme("8000", 0.0, 0.02),)
    )
    assert results["i1"]["code"] == "missing_file"
    assert results["i2"]["data"]["phonemes"][0]["symbol"] == "4000"
    assert cached == ["phonemes"]


def test_an_unreadable_file_fails_alone(worker, cached, tmp_path):
    (tmp_path / "bad.wav").write_bytes(b"not audio")
    write_wav(tmp_path / "a.wav", 0.5)
    results = by_item(run(worker, items("bad.wav", "a.wav")))
    assert (results["i0"]["type"], results["i1"]["type"]) == ("item_error", "result")


def test_an_engine_that_dies_on_one_item_serves_the_next(worker, cached, tmp_path):
    write_wav(tmp_path / "empty.wav", 0.0)  # the stand-in dies on empty audio
    write_wav(tmp_path / "a.wav", 0.5)
    results = by_item(run(worker, items("empty.wav", "a.wav"), fake_models.dying_phonemes))
    assert (results["i0"]["code"], results["i1"]["type"]) == ("failed", "result")


@pytest.mark.parametrize(
    "failure, code, part",
    [
        (KeyError("phonemes"), "not_implemented", "rebuild"),
        (models.ModelError("the phonemes model is not there"), "model_unavailable", "not there"),
    ],
)
def test_a_model_the_registry_cannot_give_refuses_the_request(
    worker, monkeypatch, tmp_path, failure, code, part
):
    def model_dir(name, cache=None):
        raise failure

    monkeypatch.setattr(models, "model_dir", model_dir)
    write_wav(tmp_path / "a.wav", 0.5)
    with pytest.raises(OpError) as caught:
        run(worker, items("a.wav", "gone.wav"))
    assert caught.value.code == code and part in caught.value.message
    w, sink = worker
    assert w._named == {}  # no engine was started
    assert not [m for m in sink.messages() if m["type"] in ("result", "item_error")]


def test_loading_is_said_before_the_model_is_asked_for(worker, monkeypatch, tmp_path):
    w, sink = worker
    seen = []

    def model_dir(name, cache=None):
        seen.extend(m["phase"] for m in sink.messages() if m["type"] == "progress")
        return str(tmp_path / name)

    monkeypatch.setattr(models, "model_dir", model_dir)
    write_wav(tmp_path / "a.wav", 0.5)
    run(worker, items("a.wav"))
    assert seen == ["loading"]


# -- LocalModels, against stand-ins for torch and transformers --------------------------------


class Values:
    """What the decoding uses of a torch tensor."""

    def __init__(self, array):
        self.a = np.asarray(array)

    def cuda(self):
        return self

    def argmax(self, axis):
        return Values(self.a.argmax(axis))

    def __getitem__(self, index):
        return Values(self.a[index])

    def tolist(self):
        return self.a.tolist()


class Extractor:
    sampling_rate = 16000
    calls: list = []

    @classmethod
    def from_pretrained(cls, folder, **kwargs):
        cls.calls.append(("extractor", folder, kwargs))
        return cls()

    def __call__(self, audio, sampling_rate, return_tensors):
        self.calls.append(("audio", len(audio), sampling_rate, return_tensors))
        return SimpleNamespace(input_values=Values(audio[None]))


class Ctc:
    config = SimpleNamespace(conv_stride=(5, 2, 2, 2, 2, 2, 2))
    calls = Extractor.calls

    @classmethod
    def from_pretrained(cls, folder, **kwargs):
        cls.calls.append(("model", folder, kwargs))
        return cls()

    def cuda(self):
        return self

    def eval(self):
        self.calls.append(("eval",))
        return self

    def __call__(self, values):
        frames = np.eye(3)[[0, 1, 1, 0, 2]]
        return SimpleNamespace(logits=Values(frames[None]))


@pytest.fixture
def wav2vec(monkeypatch, tmp_path):
    (tmp_path / "vocab.json").write_text(
        json.dumps({"<pad>": 0, "ʃ": 1, "a": 2}, ensure_ascii=False), encoding="utf-8"
    )
    torch = ModuleType("torch")
    torch.no_grad = contextlib.nullcontext
    transformers = ModuleType("transformers")  # no tokenizer: asking for one fails
    transformers.Wav2Vec2FeatureExtractor = Extractor
    transformers.Wav2Vec2ForCTC = Ctc
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setattr(models, "model_dir", lambda name, cache=None: str(tmp_path))
    Extractor.calls.clear()
    return str(tmp_path)


def test_a_sound_is_decoded_to_phonemes_with_the_stride_of_the_model(wav2vec):
    local = LocalModels()
    sound = Sound(np.zeros(16000, np.float32), 16000)
    assert local.phonemes(sound) == (Phoneme("ʃ", 0.02, 0.06), Phoneme("a", 0.08, 0.1))
    local.phonemes(sound)
    calls = Extractor.calls
    assert [c for c in calls if c[0] in ("extractor", "model")] == [
        ("extractor", wav2vec, {"local_files_only": True}),
        ("model", wav2vec, {"local_files_only": True, "use_safetensors": True}),
    ]  # loaded once
    assert ("eval",) in calls and ("audio", 16000, 16000, "pt") in calls


def test_preload_does_not_load_the_phoneme_model(wav2vec, monkeypatch):
    local = LocalModels()
    monkeypatch.setattr(local, "_ecapa_model", lambda: None)
    monkeypatch.setattr(local, "_whisper_model", lambda: None)
    local.preload()
    assert Extractor.calls == []
