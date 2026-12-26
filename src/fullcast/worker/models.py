"""Whisper and ECAPA for the take checks, and the phoneme model, in a child process of the worker
(an "engine").

The worker's own process never touches the GPU, so that ``release`` frees all its memory:
``ModelEngine`` starts a child process holding the models and answers the same calls as
``LocalModels`` (``quality.judge.Models``), with numpy arrays sent through a pipe. Each model
loads on its first use, or earlier with ``preload`` (while the synthesis engine makes its
first takes).

The child answers **one model call at a time**, in its main thread, in the order the calls
come. Running Whisper and ECAPA side by side was tried and measured on a real chapter: next
to the synthesis engine each call became much slower (transcription 1.54 s per try instead
of 0.71-0.77, embedding 0.89 s instead of 0.13-0.16) and generation slower as a whole; two
Whisper workers were slower still, and one transcript of 169 differed. See
``docs/developing/performance.md`` before trying either again.

Models come from the model cache (``/models``) at the revisions pinned by the image
(``/opt/fullcast/pinned_models.py``). A snapshot already in the cache at the pinned revision is
used as it is, under the repository's current name or a former one (a repository that moved
keeps its revisions); otherwise it is downloaded once.
"""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import ssl
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.quality.phonemes import Phoneme, decode
from fullcast.quality.transcript import LanguageProbability, Transcript, Word
from fullcast.worker.log import say

# In the engine image, or where the Windows engine says (``fullcast.worker.native``).
MODELS_DIR = Path(os.environ.get("FULLCAST_MODELS_DIR") or "/models")
IMAGE_DIR = Path(os.environ.get("FULLCAST_ENGINE_FILES") or "/opt/fullcast")
NATIVE = "FULLCAST_NATIVE" in os.environ
# model that needs an optional layer -> (the variable naming its folder, the option of
# ``fullcast engine install`` that adds it)
LAYERS = {
    "separator_roformer": ("FULLCAST_SEPARATOR_ROFORMER", "--separator-roformer"),
    "structure": ("FULLCAST_STRUCTURE_MODEL", "--structure-model"),
}
# Whisper as the old control used it: large-v3-turbo, float16 on the GPU, beam search of 5
# (faster-whisper's default), the language given.
WHISPER_DEVICE = "cuda"
WHISPER_COMPUTE_TYPE = "float16"
# Clips longer than this (references) give their GPU working memory back after embedding.
LONG_CLIP_SECONDS = 10.0
# Language probabilities kept per transcript: the most likely ones, plus the expected language.
LANGUAGES_KEPT = 5
# Seconds between looks at a start being cancelled.
START_POLL = 0.05
# Stopping the check models: a call still running is given this long to end (one verdict's
# call takes 0.3-1 s beside the engine); then the child is told to end and given STOP_JOIN to
# do so; a child still running after either is killed and given KILL_JOIN to go. A killed
# child never releases what it registered (the resource tracker then reports "leaked
# semaphore objects"): only a child stuck in a call is killed.
STOP_CALL_WAIT = 2.0
STOP_JOIN = 15.0
KILL_JOIN = 5.0


# Runtime files at the revisions in pinned_models. A snapshot directory appears
# as soon as the first blob is linked, even when the download is interrupted.
_REQUIRED = {
    "voxcpm2": (
        "audiovae.pth",
        "config.json",
        "model.safetensors",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
    ),
    "whisper": (
        "config.json",
        "model.bin",
        "preprocessor_config.json",
        "tokenizer.json",
        "vocabulary.json",
    ),
    "ecapa": (
        "hyperparams.yaml",
        "classifier.ckpt",
        "embedding_model.ckpt",
        "mean_var_norm_emb.ckpt",
        "label_encoder.txt",
    ),
    "separator": ("htdemucs.yaml", "955717e8.safetensors"),
    "emotion": (
        "hyperparams.yaml",
        "custom_interface.py",
        "label_encoder.txt",
        "model.ckpt",
        "wav2vec2.ckpt",
    ),
    "emotion_encoder": ("config.json", "preprocessor_config.json", "pytorch_model.bin"),
    "phonemes": ("config.json", "preprocessor_config.json", "vocab.json", "model.safetensors"),
    "beats": ("final0.ckpt",),
    "instruments": ("config.json", "preprocessor_config.json", "model.safetensors"),
    "structure": (
        "harmonix-fold0-0vra4ys2.pth",
        "harmonix-fold1-3ozjhtsj.pth",
        "harmonix-fold2-gmgo0nsy.pth",
        "harmonix-fold3-i92b7m8p.pth",
        "harmonix-fold4-1bql5qo0.pth",
        "harmonix-fold5-x4z5zeef.pth",
        "harmonix-fold6-x7t226rq.pth",
        "harmonix-fold7-qwwskhg6.pth",
    ),
    "separator_roformer": (
        "download_checks.json",
        "model_bs_roformer_ep_317_sdr_12.9755.yaml",
        "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
    ),
}


def find_snapshot(
    cache: Path, repo_id: str, revision: str, required: tuple[str, ...] = ()
) -> Path | None:
    """A cached snapshot of ``repo_id``'s repository name at ``revision``, whatever its owner."""
    name = repo_id.split("/", 1)[-1]
    for folder in sorted(cache.glob(f"models--*--{name}")):
        snapshot = folder / "snapshots" / revision
        if snapshot.is_dir() and all((snapshot / file).is_file() for file in required):
            return snapshot
    return None


def _pins() -> Any:
    if str(IMAGE_DIR) not in sys.path:
        sys.path.append(str(IMAGE_DIR))
    import pinned_models

    return pinned_models


def model_dir(name: str, cache: Path = MODELS_DIR) -> str:
    """Local folder of pinned entry ``name`` (``voxcpm2``, ``whisper``, ``ecapa``,
    ``separator``, ``emotion``, ``emotion_encoder``, ``phonemes``, ``beats``,
    ``separator_roformer``, ``structure``, ``instruments``), each of
    its files pinned by a checksum checked against it before the folder is returned, at each call
    (a small file is read again, a large one when its witness no longer matches).

    It loads no model and imports neither torch nor any library of the card: call it in the
    worker's own process, before any child process starts, and give the child the folder.

    A name absent from the registry raises ``KeyError``: the registry lives in the engine image
    (``/opt/fullcast/pinned_models.py``), so a new name is there only once the image is rebuilt;
    so does a name of the registry that this code does not know. A model that needs an optional
    layer the image was built without raises ``OptionalLayerMissing``, which names the build
    argument, before anything is read, checked or downloaded. Every other failure is a one-line
    ``ModelError`` that says what to do and holds no address (it may name the file of the model
    cache that is not the pinned one): a file that is not the pinned one gives the registry's own
    advice; a wrong registry entry asks to rebuild the image; a model cache that cannot be read or
    written asks to check its permissions and free space; only a network failure asks to connect
    to the network.
    """
    pins = _pins()
    model = pins.MODELS[name]
    required = _REQUIRED[name]
    layer = getattr(pins, "LAYERS", {}).get(name)
    variable, option = LAYERS.get(name, ("", ""))
    if layer is not None and not Path(os.environ.get(variable) or layer.path).is_dir():
        if NATIVE:
            raise OptionalLayerMissing(
                f"the {name} model needs an optional part of the engine that is not installed: "
                f"run fullcast engine install {option} (docs/developing/engine.md, section 4)"
            )
        raise OptionalLayerMissing(
            f"the {name} model needs an optional part of the engine image that this image was "
            f"built without: rebuild the image with --build-arg {layer.build_arg} "
            "(docs/developing/engine.md, section 4)"
        )
    try:
        # a pinned file or a pinned bundle: always through the registry, never by size
        if hasattr(model, "url") or hasattr(model, "files"):
            return str(pins.resolve(name, cache))
        return _checked_snapshot(pins, name, model, cache, required)
    except Exception as error:  # noqa: BLE001 - each failure becomes one line
        raise _model_error(name, error) from None


def _checked_snapshot(
    pins: Any, name: str, model: Any, cache: Path, required: tuple[str, ...]
) -> str:
    """The snapshot of pinned model ``name``, found or completed, then checked."""
    folder = find_snapshot(cache, model.repo_id, model.revision, required)
    failure: Exception | None = None
    verify = getattr(pins, "verify_model", None)  # absent from a registry before this one
    if folder is None:
        try:
            downloaded = Path(pins.resolve(name, cache))
            if all((downloaded / file).is_file() for file in required):
                folder = downloaded
        except Exception as error:  # noqa: BLE001 - hub errors may include a multi-line response
            failure = error
            # the type only, on one line: the diagnosis of a disk full or a denied write
            say(f"model cache: {name}: completing the download failed: {type(error).__name__}")
            if verify is not None:
                # a whole snapshot now: the download ended and its check failed; the check is
                # made again below, so that its failure is said as on the cache path
                folder = find_snapshot(cache, model.repo_id, model.revision, required)
    if folder is None:
        # one plain line: a first download was cut (a stop, the network) and could not be
        # finished; the failure stays its cause, a file that is not the pinned one included
        if find_snapshot(cache, model.repo_id, model.revision) is not None:
            raise ModelError(
                f"the {name} model in the model cache is incomplete (its first download was "
                "interrupted) and could not be completed now: connect to the network and run "
                "again"
            ) from failure
        raise ModelError(
            f"the {name} model is not in the model cache and could not be downloaded: connect "
            "to the network and run again"
        ) from failure
    if verify is not None:
        verify(name, folder, cache)
    return str(folder)


def _model_error(name: str, error: Exception) -> ModelError:
    """The one-line ``ModelError`` that ``model_dir`` raises for ``error``."""
    cause = error.__cause__ if isinstance(error, ModelError) else error
    # the registry's own error, known by its name wherever its module was loaded from
    if any(kind.__name__ == "PinMismatch" for kind in type(cause).__mro__):
        return ModelError(f"the {name} model: {' '.join(str(cause).split())}")
    if isinstance(error, ModelError):
        return error
    if isinstance(error, (ValueError, TypeError)):
        return ModelError(
            f"the {name} model has a wrong entry in the registry of the engine image (an "
            "address that is not https, or an unsupported checksum): rebuild the image from "
            "a corrected registry (docs/developing/engine.md, section 4)"
        )
    # the type, and the HTTP status or error number: never a message, which may hold an address
    detail = type(error).__name__
    if isinstance(error, urllib.error.HTTPError):
        detail += f" (HTTP {error.code})"
    elif isinstance(error, OSError) and error.errno is not None:
        detail += f" (errno {error.errno})"
    say(f"model cache: {name}: {detail}")
    if isinstance(error, OSError) and not isinstance(
        error, (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError)
    ):
        return ModelError(
            f"the {name} model in the model cache could not be read or written: check the "
            "permissions and the free space of the model cache (docs/developing/engine.md, "
            "section 5)"
        )
    return ModelError(
        f"the {name} model is not in the model cache and could not be downloaded: connect to "
        "the network and run again"
    )


_WHISPER_CLASSES: dict[type, type] = {}  # by the library's class


def _whisper_class() -> type:
    """faster-whisper's ``WhisperModel``, which also gives the language probabilities of the
    first window it encodes, from that very encoder output.

    The checks give the language and ask Whisper how likely it is (``wrong_language``).
    ``WhisperModel.detect_language`` would compute the features and run the encoder a second
    time on the same 30 s window (a quarter of a verdict's model time); instead, while
    ``detect_first_window`` is set, the first encoder output of the transcription is handed
    to the CTranslate2 model's ``detect_language``, which accepts an encoder output
    (``ctranslate2.models.Whisper.detect_language``, public). This relies on the transcription
    encoding its windows through ``WhisperModel.encode`` (faster-whisper 1.2.1, pinned by the
    image: ``generate_segments``); the detector then sees the transcription's window, whose
    features end one frame earlier than its own (measured: the expected language's probability
    moved by at most 0.014 on 169 real tries, no verdict changed). When no window was encoded,
    ``transcribe`` asks the library's own detection, as before."""
    from faster_whisper import WhisperModel

    if WhisperModel not in _WHISPER_CLASSES:

        class Whisper(WhisperModel):  # type: ignore[misc, valid-type]
            # State of the call in progress, on the one shared model: safe only because the
            # check-model process serves one call at a time, in one thread (``_serve``).
            detect_first_window = False
            first_window_languages: Any = None

            def encode(self, features: Any) -> Any:
                output = super().encode(features)
                if self.detect_first_window and self.first_window_languages is None:
                    self.first_window_languages = self.model.detect_language(output)[0]
                return output

        _WHISPER_CLASSES[WhisperModel] = Whisper
    return _WHISPER_CLASSES[WhisperModel]


class LocalModels:
    """The models themselves, in the process that calls them."""

    def __init__(self, cache: Path = MODELS_DIR) -> None:
        self.cache = cache
        self._whisper: Any = None
        self._ecapa: Any = None
        self._phonemes: Any = None

    @staticmethod
    def _to_16k(samples: Any, rate: int) -> Any:
        if rate == 16000:
            return samples
        import librosa

        return librosa.resample(samples, orig_sr=rate, target_sr=16000)

    def _whisper_model(self) -> Any:
        if self._whisper is None:
            self._whisper = _whisper_class()(
                model_dir("whisper", self.cache),
                device=WHISPER_DEVICE,
                compute_type=WHISPER_COMPUTE_TYPE,
            )
        return self._whisper

    def _ecapa_model(self) -> Any:
        if self._ecapa is None:
            from speechbrain.inference.speaker import EncoderClassifier

            folder = model_dir("ecapa", self.cache)
            self._ecapa = EncoderClassifier.from_hparams(
                source=folder,
                savedir=tempfile.mkdtemp(prefix="ecapa-"),
                run_opts={"device": "cuda"},
                # hyperparams.yaml points its checkpoints at the Hub repository: use the copy
                overrides={"pretrained_path": folder},
            )
        return self._ecapa

    def _phoneme_model(self) -> tuple[Any, Any, dict[int, str], float]:
        """The feature extractor, the model, its symbols by index and the seconds of a frame."""
        if self._phonemes is None:
            # never the tokenizer of this model: it needs espeak, which the image does not have
            from transformers import Wav2Vec2FeatureExtractor, Wav2Vec2ForCTC

            folder = model_dir("phonemes", self.cache)
            vocabulary = json.loads((Path(folder) / "vocab.json").read_text(encoding="utf-8"))
            extractor = Wav2Vec2FeatureExtractor.from_pretrained(folder, local_files_only=True)
            model = Wav2Vec2ForCTC.from_pretrained(
                folder,
                local_files_only=True,
                use_safetensors=True,  # never a pickle
            )
            model = model.cuda().eval()
            # samples of the sound between two frames of the model: 320 at 16 kHz (0.02 s)
            stride = math.prod(model.config.conv_stride)
            symbols = {index: symbol for symbol, index in vocabulary.items()}
            self._phonemes = (extractor, model, symbols, stride / extractor.sampling_rate)
        return self._phonemes

    def phonemes(self, sound: Any) -> tuple[Phoneme, ...]:
        """The phonemes heard in ``sound``, with their times (``quality.phonemes``)."""
        import torch

        extractor, model, symbols, frame_seconds = self._phoneme_model()
        audio = self._to_16k(sound.samples, sound.rate)
        values = extractor(audio, sampling_rate=16000, return_tensors="pt").input_values.cuda()
        with torch.no_grad():
            best = model(values).logits.argmax(-1)[0].tolist()
        return decode(best, symbols, frame_seconds)

    def preload(self) -> None:
        """Load both models now (ECAPA first: a voice's first verdict embeds its references
        before anything is transcribed). Loading only: no call is made, nothing is warmed."""
        self._ecapa_model()
        self._whisper_model()

    def transcribe(
        self,
        sound: Any,
        language: str | None,
        *,
        word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript:
        whisper = self._whisper_model()
        audio = self._to_16k(sound.samples, sound.rate)
        whisper.first_window_languages = None
        whisper.detect_first_window = detect_language
        try:
            segments, info = whisper.transcribe(
                audio, language=language, word_timestamps=word_timestamps
            )
            segments = list(segments)
        finally:
            whisper.detect_first_window = False
        words = tuple(
            Word(w.word.strip(), float(w.start), float(w.end), float(w.probability))
            for s in segments
            for w in (s.words or [])
        )
        probs: tuple[LanguageProbability, ...] = ()
        if detect_language:
            found = whisper.first_window_languages
            if found is not None:
                ranked = [(token[2:-2], p) for token, p in found]
            else:  # no window was encoded (under one frame): the library's own detection
                _, _, ranked = whisper.detect_language(audio)
            ranked = sorted(ranked or [], key=lambda item: -item[1])
            kept = ranked[:LANGUAGES_KEPT] + [x for x in ranked if x[0] == language][:1]
            seen: set[str] = set()
            probs = tuple(
                LanguageProbability(code, round(float(p), 4))
                for code, p in kept
                if not (code in seen or seen.add(code))
            )
        text = " ".join(s.text for s in segments)
        return Transcript(text, language or info.language, words, probs)

    def force(
        self, sound: Any, language: str, texts: Sequence[str]
    ) -> list[list[tuple[str, float]]]:
        """For each of ``texts`` imposed on ``sound``: Whisper's words with the probability of
        each given the sound, the lowest of its tokens (forced alignment, one decoder pass per
        text over one encoding; ``quality.forced``). Typographic apostrophes become straight
        ones first (Whisper's own: else every elided word falls to 0). A sound longer than one
        Whisper window gives no words."""
        from faster_whisper.audio import pad_or_trim
        from faster_whisper.tokenizer import Tokenizer

        whisper = self._whisper_model()
        audio = self._to_16k(sound.samples, sound.rate)
        tokenizer = Tokenizer(whisper.hf_tokenizer, whisper.model.is_multilingual,
                              task="transcribe", language=language)  # fmt: skip
        features = whisper.feature_extractor(audio)
        frames = features.shape[-1] - 1
        most = whisper.feature_extractor.nb_max_frames
        if frames > most:
            return [[] for _ in texts]
        encoded = whisper.encode(pad_or_trim(features[:, :most]))
        out: list[list[tuple[str, float]]] = []
        for text in texts:
            text = text.replace("\u2019", "'")
            tokens = [t for t in tokenizer.encode(" " + text.strip()) if t < tokenizer.eot]
            if not tokens:
                out.append([])
                continue
            result = whisper.model.align(encoded, tokenizer.sot_sequence, [tokens], frames)[0]
            probabilities = list(result.text_token_probs)
            words, groups = tokenizer.split_to_word_tokens(tokens + [tokenizer.eot])
            found: list[tuple[str, float]] = []
            at = 0
            for word, group in zip(words, groups, strict=False):
                part = probabilities[at : at + len(group)]
                at += len(group)
                if part and word.strip():
                    found.append((word, round(float(min(part)), 4)))
            out.append(found)
        return out

    def embed(self, clips: Sequence[Any], rate: int, *, batched: bool = False) -> list[Any]:
        """One vector per clip. ``batched`` (``[engine] batch_voice_windows``): the clips
        after the first (the windows of a take, all of one length) go through ECAPA in one
        forward, the first (the whole take) alone. Measured on 169 real tries: 0.007 s saved
        per try, distances moved by up to 3.5e-4, no refusal changed; off by default because
        the numbers move."""
        import torch

        ecapa = self._ecapa_model()
        vectors = []
        windows = list(clips[1:])
        with torch.no_grad():
            if batched and len(windows) > 1 and len({len(w) for w in windows}) == 1:
                import numpy as np

                x = torch.tensor(self._to_16k(clips[0], rate))[None].cuda()
                vectors.append(ecapa.encode_batch(x).squeeze().float().cpu().numpy())
                stacked = torch.tensor(np.stack([self._to_16k(w, rate) for w in windows])).cuda()
                vectors += [row.squeeze().float().cpu().numpy()
                            for row in ecapa.encode_batch(stacked)]  # fmt: skip
            else:
                for clip in clips:
                    x = torch.tensor(self._to_16k(clip, rate))[None].cuda()
                    vectors.append(ecapa.encode_batch(x).squeeze().float().cpu().numpy())
        if max((len(c) for c in clips), default=0) > LONG_CLIP_SECONDS * rate:
            # torch keeps the working memory of a long clip: 1.1 GB after a 60 s reference,
            # next to the synthesis engine, which then stalled with the card full
            torch.cuda.empty_cache()
        return vectors


def _serve(conn: Any, factory: Callable[[], Any]) -> None:
    """The child process: one call at a time, in this thread, each answered with the
    seconds it took in the model. Returns (the process ends on its own) on ``stop`` or when
    the parent is gone."""
    try:
        models = factory()
    except Exception:  # noqa: BLE001 - reported to the parent
        conn.send(("error", traceback.format_exc()))
        return
    conn.send(("ready", None))
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message == "stop":
            return
        method, args, kwargs = message
        started = time.perf_counter()
        try:
            kind, value = "ok", getattr(models, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - one failed call, the engine goes on
            say(traceback.format_exc().rstrip())  # in the child: its own stderr, one write
            kind, value = "error", f"{type(exc).__name__}: {exc}"
        seconds = time.perf_counter() - started
        try:
            conn.send((kind, value, seconds))
        except (EOFError, OSError):
            return  # the parent is gone
        except Exception as exc:  # noqa: BLE001 - a result that cannot be sent
            conn.send(("error", f"cannot send the result: {type(exc).__name__}: {exc}", seconds))


class ModelError(RuntimeError):
    """A call to the models failed, or their process stopped."""


class OptionalLayerMissing(ModelError):
    """The model needs an optional layer of the engine image that this image does not have."""


@dataclass(frozen=True)
class ModelUsage:
    """What the check models did so far: calls answered, seconds with a call in flight
    (``busy_s``), and seconds spent in the models by method (measured in the child). The
    loading (``preload``) is not counted: it is no verdict's work."""

    calls: int = 0
    busy_s: float = 0.0
    model_s: tuple[tuple[str, float], ...] = ()
    engine: int = 0  # which check-model process (its pid): another one counts from zero

    def seconds(self, method: str) -> float:
        return dict(self.model_s).get(method, 0.0)


class ModelEngine:
    """The models in a child process. Same calls as ``LocalModels``, from any thread, one at a
    time (module docstring); ``stop`` frees the GPU."""

    def __init__(
        self,
        factory: Callable[[], Any] = LocalModels,
        start_timeout: float = 300.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        cancel: threading.Event | None = None,
    ) -> None:
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(
            target=_serve, args=(child, factory), name="check-models", daemon=True
        )
        self._process.start()
        child.close()
        self._clock = clock
        self._lock = threading.Lock()  # one call at a time, from send to answer
        self._dead = False
        self._closing = False  # stopping: no new call
        self._local = threading.local()
        self.calls = 0
        self._busy_since: float | None = None
        self._busy_s = 0.0
        self._model_s: dict[str, float] = {}
        # ``cancel`` set while it starts: the child is killed at once, never waited for
        begun = time.monotonic()
        while not self._conn.poll(START_POLL):
            if cancel is not None and cancel.is_set():
                self._process.kill()
                self._process.join(5)
                self._dead = True
                self._conn.close()
                raise ModelError("the model engine was stopped while it started")
            if time.monotonic() - begun > start_timeout:
                self.stop()
                raise ModelError("the model engine did not start")
        try:
            kind, detail = self._conn.recv()
        except EOFError:
            self.stop()
            raise ModelError("the model engine exited while starting") from None
        if kind != "ready":
            self.stop()
            raise ModelError(f"the model engine failed to start: {detail}")

    @property
    def alive(self) -> bool:
        # a call that lost the engine marks it dead at once: the process may not be reaped yet
        return not self._dead and self._process.is_alive()

    @property
    def last_seconds(self) -> float | None:
        """Seconds the last call of this thread took in the model (None before any)."""
        return getattr(self._local, "seconds", None)

    def usage(self) -> ModelUsage:
        busy = self._busy_s
        since = self._busy_since
        if since is not None:
            busy += self._clock() - since
        return ModelUsage(self.calls, busy, tuple(sorted(self._model_s.items())),
                          self._process.pid or 0)  # fmt: skip

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        counted = method != "preload"
        self._local.seconds = None
        with self._lock:
            if self._dead or self._closing:  # never write to a pipe whose other end is gone
                raise ModelError("the model engine stopped")
            if counted:
                self._busy_since = self._clock()
            try:
                self._conn.send((method, args, kwargs))
                kind, value, seconds = self._conn.recv()
            except (EOFError, OSError):
                self._dead = True
                raise ModelError("the model engine stopped") from None
            finally:
                if counted:
                    since, self._busy_since = self._busy_since, None
                    self._busy_s += self._clock() - (since if since is not None else 0.0)
            if counted:
                self.calls += 1
                self._model_s[method] = self._model_s.get(method, 0.0) + seconds
        self._local.seconds = seconds
        if kind != "ok":
            raise ModelError(value)
        return value

    def preload(self) -> None:
        """Load the models now, before the first call needs them (not counted as use)."""
        self._call("preload")

    def transcribe(
        self,
        sound: Any,
        language: str | None,
        *,
        word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript:
        return self._call(
            "transcribe",
            sound,
            language,
            word_timestamps=word_timestamps,
            detect_language=detect_language,
        )

    def force(
        self, sound: Any, language: str, texts: Sequence[str]
    ) -> list[list[tuple[str, float]]]:
        return self._call("force", sound, language, list(texts))

    def phonemes(self, sound: Any) -> tuple[Phoneme, ...]:
        return self._call("phonemes", sound)

    def embed(self, clips: Sequence[Any], rate: int, *, batched: bool = False) -> list[Any]:
        # off: the call exactly as before the option existed
        return self._call("embed", list(clips), rate, **({"batched": True} if batched else {}))

    def stop(self) -> None:
        """End the child: no new call is taken; a call still running is given
        ``STOP_CALL_WAIT`` to end; then the child is told to stop, returns and ends on its own.
        A call that does not end in time (a load that never ends, a call that hangs) is not
        waited for longer: the child is ended at once and the call fails with
        ``ModelError``. Each kill is said in the worker log, with why."""
        self._closing = True
        if self._lock.acquire(timeout=STOP_CALL_WAIT):
            try:
                self._conn.send("stop")
            except OSError:
                pass
            finally:
                self._lock.release()
            self._process.join(STOP_JOIN)
            if self._process.is_alive():
                say("check models: their process did not end by itself once told to; killed")
                self._kill()
        elif self._process.is_alive():
            say("check models: ended at once: a call was still running when they were stopped")
            self._kill()
        self._dead = True
        self._conn.close()

    def _kill(self) -> None:
        self._process.kill()
        self._process.join(KILL_JOIN)
