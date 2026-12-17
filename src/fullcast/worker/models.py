"""Whisper and ECAPA for the take checks, in a child process of the worker (an "engine").

The worker's own process never touches the GPU, so that ``release`` frees all its memory:
``ModelEngine`` starts a child process holding the models and answers the same calls as
``LocalModels`` (``quality.judge.Models``), with numpy arrays sent through a pipe. Each model
loads on its first use.

Models come from the model cache (``/models``) at the revisions pinned by the image
(``/opt/fullcast/pinned_models.py``). A snapshot already in the cache at the pinned revision is
used as it is, under the repository's current name or a former one (a repository that moved
keeps its revisions); otherwise it is downloaded once.
"""

from __future__ import annotations

import multiprocessing
import sys
import tempfile
import threading
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.quality.transcript import LanguageProbability, Transcript, Word

MODELS_DIR = Path("/models")
IMAGE_DIR = Path("/opt/fullcast")
# Whisper as the old control used it: large-v3-turbo, float16 on the GPU, beam search of 5
# (faster-whisper's default), the language given.
WHISPER_DEVICE = "cuda"
WHISPER_COMPUTE_TYPE = "float16"
# Clips longer than this (references) give their GPU working memory back after embedding.
LONG_CLIP_SECONDS = 10.0
# Language probabilities kept per transcript: the most likely ones, plus the expected language.
LANGUAGES_KEPT = 5


def find_snapshot(cache: Path, repo_id: str, revision: str) -> Path | None:
    """A cached snapshot of ``repo_id``'s repository name at ``revision``, whatever its owner."""
    name = repo_id.split("/", 1)[-1]
    for folder in sorted(cache.glob(f"models--*--{name}")):
        snapshot = folder / "snapshots" / revision
        if snapshot.is_dir():
            return snapshot
    return None


def _pins() -> Any:
    if str(IMAGE_DIR) not in sys.path:
        sys.path.append(str(IMAGE_DIR))
    import pinned_models

    return pinned_models


def model_dir(name: str, cache: Path = MODELS_DIR) -> str:
    """Local folder of pinned model ``name`` (``whisper``, ``ecapa``)."""
    pins = _pins()
    model = pins.MODELS[name]
    found = find_snapshot(cache, model.repo_id, model.revision)
    return str(found) if found else pins.resolve(name, cache)


class LocalModels:
    """The models themselves, in the process that calls them."""

    def __init__(self, cache: Path = MODELS_DIR) -> None:
        self.cache = cache
        self._whisper: Any = None
        self._ecapa: Any = None
        self._tracker: Any = None
        self._centres: dict[str, Any] = {}
        self._pitches: dict[str, Any] = {}

    @staticmethod
    def _to_16k(samples: Any, rate: int) -> Any:
        import librosa

        return (
            samples if rate == 16000 else librosa.resample(samples, orig_sr=rate, target_sr=16000)
        )

    def transcribe(
        self,
        sound: Any,
        language: str | None,
        *,
        word_timestamps: bool = True,
        detect_language: bool = False,
    ) -> Transcript:
        if self._whisper is None:
            from faster_whisper import WhisperModel

            self._whisper = WhisperModel(
                model_dir("whisper", self.cache),
                device=WHISPER_DEVICE,
                compute_type=WHISPER_COMPUTE_TYPE,
            )
        audio = self._to_16k(sound.samples, sound.rate)
        segments, info = self._whisper.transcribe(
            audio, language=language, word_timestamps=word_timestamps
        )
        segments = list(segments)
        words = tuple(
            Word(w.word.strip(), float(w.start), float(w.end), float(w.probability))
            for s in segments
            for w in (s.words or [])
        )
        probs: tuple[LanguageProbability, ...] = ()
        if detect_language:
            _, _, ranked = self._whisper.detect_language(audio)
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

    def judge(self, samples: Any, rate: int, info: dict) -> tuple[Any, int, Any, Any]:
        """Judge one raw take (``quality.judge``) for the synthesis op; ``info`` as made by
        ``worker.synthesis.Line.info``. Returns the samples to keep, their rate, their
        transcript and the verdict. Voice profiles are computed once per voice and
        reference: the ECAPA centre of the voice's references, the pitch of the reference."""
        from types import SimpleNamespace

        from fullcast.languages import get_language
        from fullcast.quality import signal, voice_drift
        from fullcast.quality.judge import judge
        from fullcast.quality.signal import Sound
        from fullcast.quality.take_check import VoiceProfile
        from fullcast.worker.checks import read_sound

        if self._tracker is None:
            self._tracker = signal.LibrosaPitch()
        voice, reference = info["voice"], info["reference"]
        if voice not in self._centres:
            sounds = [read_sound(Path(p)) for p in info["references"]]
            vectors = [self.embed([s.samples], s.rate)[0] for s in sounds]
            self._centres[voice] = voice_drift.centre(vectors) if vectors else None
        if reference not in self._pitches:
            self._pitches[reference] = signal.reference_pitch(
                read_sound(Path(reference)), self._tracker
            )
        profile = VoiceProfile(
            pitch=self._pitches[reference],
            centre=self._centres[voice],
            peaks=bool(info["peaks"]),
            pace=info["pace"],
        )
        take = SimpleNamespace(
            text=info["text"],
            original=info["original"],
            carrier=info["carrier"],
            tag_text=info["tag_text"],
            is_shout=info["is_shout"],
        )
        judged = judge(
            Sound(samples, rate), take, get_language(info["language"]), self, profile,
            self._tracker,
        )  # fmt: skip
        return judged.audio.samples, judged.audio.rate, judged.transcript, judged.verdict

    def embed(self, clips: Sequence[Any], rate: int) -> list[Any]:
        import torch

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
        vectors = []
        with torch.no_grad():
            for clip in clips:
                x = torch.tensor(self._to_16k(clip, rate))[None].cuda()
                vectors.append(self._ecapa.encode_batch(x).squeeze().float().cpu().numpy())
        if max((len(c) for c in clips), default=0) > LONG_CLIP_SECONDS * rate:
            # torch keeps the working memory of a long clip: 1.1 GB after a 60 s reference,
            # next to the synthesis engine, which then stalled with the card full
            torch.cuda.empty_cache()
        return vectors


def _serve(conn: Any, factory: Callable[[], Any]) -> None:
    try:
        models = factory()
    except Exception:  # noqa: BLE001 - reported to the parent
        conn.send(("error", traceback.format_exc()))
        return
    conn.send(("ready", None))
    while True:
        try:
            message = conn.recv()
        except EOFError:
            return
        if message == "stop":
            return
        method, args, kwargs = message
        try:
            conn.send(("ok", getattr(models, method)(*args, **kwargs)))
        except Exception as exc:  # noqa: BLE001 - one failed call, the engine goes on
            traceback.print_exc()
            conn.send(("error", f"{type(exc).__name__}: {exc}"))


class ModelError(RuntimeError):
    """A call to the models failed, or their process stopped."""


class ModelEngine:
    """The models in a child process. Same calls as ``LocalModels``; ``stop`` frees the GPU."""

    def __init__(
        self, factory: Callable[[], Any] = LocalModels, start_timeout: float = 300.0
    ) -> None:
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(
            target=_serve, args=(child, factory), name="check-models", daemon=True
        )
        self._process.start()
        child.close()
        self._lock = threading.Lock()
        self._dead = False
        self.calls = 0
        if not self._conn.poll(start_timeout):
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

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            try:
                self._conn.send((method, args, kwargs))
                kind, value = self._conn.recv()
            except (EOFError, OSError):
                self._dead = True
                raise ModelError("the model engine stopped") from None
            self.calls += 1
        if kind != "ok":
            raise ModelError(value)
        return value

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

    def embed(self, clips: Sequence[Any], rate: int) -> list[Any]:
        return self._call("embed", list(clips), rate)

    def judge(self, samples: Any, rate: int, info: dict) -> tuple[Any, int, Any, Any]:
        return self._call("judge", samples, rate, info)

    def stop(self) -> None:
        try:
            self._conn.send("stop")
        except OSError:
            pass
        self._process.join(15)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(5)
        self._conn.close()
