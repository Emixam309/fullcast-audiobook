"""``LocalModels``, the check models in their process, against stand-ins for the libraries.

The stand-in for faster-whisper has the shape of its installed version (1.2.1, read in the
engine image): ``WhisperModel.transcribe`` encodes each 30 s window with its own
``WhisperModel.encode`` while the segments are read; ``WhisperModel.detect_language(audio)``
computes features and encodes them again; the CTranslate2 model (``WhisperModel.model``)
gives language probabilities from an encoder output (``detect_language``).
"""

import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from fullcast.quality.signal import Sound
from fullcast.quality.transcript import LanguageProbability
from fullcast.worker import models
from fullcast.worker.models import LocalModels

RANKED = [("<|fr|>", 0.97123), ("<|en|>", 0.01), ("<|de|>", 0.005), ("<|it|>", 0.004),
          ("<|es|>", 0.003), ("<|nl|>", 0.002), ("<|ja|>", 0.001)]  # fmt: skip


class Ct2Whisper:
    """CTranslate2's Whisper: what it encoded and what it detected on."""

    def __init__(self, log):
        self.log = log

    def encode(self, features, to_cpu=False):
        self.log.append(("encode", features))
        return ("encoded", features)

    def detect_language(self, encoder_output):
        self.log.append(("detect_language", encoder_output))
        return [list(RANKED)]


class WhisperModel:
    """faster-whisper 1.2.1's WhisperModel as far as the checks use it."""

    log: list = []

    def __init__(self, path, device, compute_type):
        self.model = Ct2Whisper(self.log)

    def encode(self, features):
        return self.model.encode(features)

    def transcribe(self, audio, **kwargs):
        self.log.append(("transcribe", kwargs))

        def segments():
            for start in range(0, len(audio), 480000):  # one window per 30 s at 16 kHz
                self.encode(("window", start))
                words = [SimpleNamespace(word=" Bonjour.", start=0.0, end=0.4, probability=0.9)]
                yield SimpleNamespace(text=" Bonjour.", words=words)

        return segments(), SimpleNamespace(language=kwargs.get("language"))

    def detect_language(self, audio):
        """Its own feature and encoder pass, as the library does."""
        self.log.append(("separate_detection", len(audio)))
        output = self.encode(("detection window", 0))
        ranked = [(token[2:-2], p) for token, p in self.model.detect_language(output)[0]]
        return ranked[0][0], ranked[0][1], ranked


@pytest.fixture
def whisper(monkeypatch):
    module = ModuleType("faster_whisper")
    module.WhisperModel = WhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    monkeypatch.setattr(models, "model_dir", lambda name, cache=None: f"/models/{name}")
    WhisperModel.log = []
    return WhisperModel.log


def sound(seconds):
    return Sound(np.zeros(int(16000 * seconds), np.float32), 16000)


def test_the_language_comes_from_the_encoder_pass_of_the_transcription(whisper):
    transcript = LocalModels().transcribe(sound(2.0), "fr", detect_language=True)
    encoded = [entry for entry in whisper if entry[0] == "encode"]
    assert encoded == [("encode", ("window", 0))]  # one encoder pass, the transcription's
    assert ("detect_language", ("encoded", ("window", 0))) in whisper
    assert not [entry for entry in whisper if entry[0] == "separate_detection"]
    assert transcript.language_probs == (
        LanguageProbability("fr", 0.9712), LanguageProbability("en", 0.01),
        LanguageProbability("de", 0.005), LanguageProbability("it", 0.004),
        LanguageProbability("es", 0.003),
    )  # fmt: skip
    assert transcript.text == " Bonjour."
    assert transcript.words[0].text == "Bonjour."


def test_the_transcription_itself_is_asked_as_before(whisper):
    LocalModels().transcribe(sound(2.0), "fr", word_timestamps=True, detect_language=True)
    LocalModels().transcribe(sound(2.0), "fr", word_timestamps=False)
    asked = [entry[1] for entry in whisper if entry[0] == "transcribe"]
    assert asked == [{"language": "fr", "word_timestamps": True},
                     {"language": "fr", "word_timestamps": False}]  # fmt: skip


def test_without_detection_nothing_is_detected_and_one_pass_is_made(whisper):
    transcript = LocalModels().transcribe(sound(2.0), "fr")
    assert [entry[0] for entry in whisper] == ["transcribe", "encode"]
    assert transcript.language_probs == ()


def test_a_long_take_is_detected_on_its_first_window_only(whisper):
    LocalModels().transcribe(sound(45.0), "fr", detect_language=True)
    assert [entry for entry in whisper if entry[0] == "encode"] == [
        ("encode", ("window", 0)), ("encode", ("window", 480000))]  # fmt: skip
    assert [entry for entry in whisper if entry[0] == "detect_language"] == [
        ("detect_language", ("encoded", ("window", 0)))]  # fmt: skip


def test_audio_too_short_for_a_window_is_detected_by_the_library_as_before(whisper):
    transcript = LocalModels().transcribe(sound(0.0), "fr", detect_language=True)
    assert ("separate_detection", 0) in whisper
    assert transcript.probability_of("fr") == 0.9712


# -- the speaker embeddings ---------------------------------------------------------------------


class Tensor:
    """What the checks use of a torch tensor."""

    def __init__(self, array):
        self.a = np.asarray(array, dtype=np.float32)

    def __getitem__(self, index):
        return Tensor(self.a[index])

    def __iter__(self):
        return (Tensor(row) for row in self.a)

    def cuda(self):
        return self

    def float(self):
        return self

    def cpu(self):
        return self

    def squeeze(self):
        return Tensor(self.a.squeeze())

    def numpy(self):
        return self.a


class Ecapa:
    """SpeechBrain's encoder: (batch, samples) in, (batch, 1, size) out; forwards recorded."""

    def __init__(self):
        self.forwards = []

    def encode_batch(self, x):
        self.forwards.append(x.a.shape)
        return Tensor(np.stack([[[row.sum(), row[0], row[-1]]] for row in x.a]))


@pytest.fixture
def ecapa(monkeypatch):
    import contextlib

    torch = ModuleType("torch")
    torch.tensor = Tensor
    torch.no_grad = contextlib.nullcontext
    torch.cuda = SimpleNamespace(empty_cache=lambda: None)
    monkeypatch.setitem(sys.modules, "torch", torch)
    models = LocalModels()
    models._ecapa = Ecapa()
    return models


def clips():
    rng = np.random.default_rng(5)
    take = rng.standard_normal(16000 * 3).astype(np.float32)
    size, hop = int(1.2 * 16000), int(0.6 * 16000)
    return [take] + [take[i : i + size] for i in range(0, len(take) - size + 1, hop)]


def test_each_clip_has_its_own_forward_by_default(ecapa):
    vectors = ecapa.embed(clips(), 16000)
    assert ecapa._ecapa.forwards == [(1, len(c)) for c in clips()]
    assert len(vectors) == len(clips())


def test_the_windows_of_a_take_go_in_one_forward_when_asked(ecapa):
    alone = ecapa.embed(clips(), 16000)
    ecapa._ecapa.forwards.clear()
    batched = ecapa.embed(clips(), 16000, batched=True)
    windows = clips()[1:]
    assert ecapa._ecapa.forwards == [(1, 48000), (len(windows), len(windows[0]))]
    assert [v.tolist() for v in batched] == [v.tolist() for v in alone]  # same order


def test_windows_of_different_lengths_are_never_batched(ecapa):
    uneven = [np.ones(16000, np.float32), np.ones(8000, np.float32), np.ones(9000, np.float32)]
    ecapa.embed(uneven, 16000, batched=True)
    assert ecapa._ecapa.forwards == [(1, 16000), (1, 8000), (1, 9000)]
