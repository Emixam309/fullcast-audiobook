"""Judging takes in the worker, several at once (``quality.judge``).

Whisper and ECAPA live in the check-model process (``worker.models.ModelEngine``), which
answers one call at a time; the rest of a verdict (pitch tracking, signal checks, tag cuts)
runs here, in the scheduler's judging threads, one take per thread.

Voice profiles are computed once and kept by content: the pitch of a reference by the hash
of its file, the drift centre of a voice by the hashes of all its references. A reference
replaced under the same name gets a new profile, never the old one.

Each verdict also counts its seconds in the models (``last_timing``, read by the scheduler
for the worker log): transcription and embedding as the check-model process measured them,
and the time spent waiting for that process. The models are called exactly as without the
count.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fullcast.engine.keys import FileHashes
from fullcast.quality.voice_bounds import DRIFT_MAX
from fullcast.quality.voice_centre import centre_print
from fullcast.worker.log import say


class TakeJudge:
    """``judge(samples, rate, info)`` for the scheduler; ``info`` as ``Line.info`` makes it.
    With ``info["defer"]``, a plain take refused on its sound or voice comes back untranscribed
    (``worker.lines.Unheard``, transcribed by its ``finish``).

    ``models()`` gives the check models (called for each take, so a model engine that died
    is replaced). ``read``, ``pitch_of`` and ``centre_of`` are the quality functions; tests
    give others.
    """

    def __init__(self, models: Callable[[], Any], *, read: Callable[[Path], Any] | None = None,
                 pitch_of: Callable[[Any, Any], Any] | None = None,
                 centre_of: Callable[[list], Any] | None = None,
                 tracker: Callable[[], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self._models = models
        self._clock = clock
        self._last_models: Any = None
        self._read = read
        self._pitch_of = pitch_of
        self._centre_of = centre_of
        self._tracker = tracker
        self._hashes = FileHashes(None)  # by path and stat: a changed file is read again
        self._lock = threading.Lock()
        self._pitches: dict[str, Any] = {}
        self._centres: dict[tuple[str, ...], Any] = {}
        self._local = threading.local()

    def _functions(self) -> tuple[Any, Any, Any]:
        if self._read is None:
            from fullcast.quality import signal, voice_drift
            from fullcast.worker.checks import read_sound

            self._read = read_sound
            self._pitch_of = self._pitch_of or signal.reference_pitch
            self._centre_of = self._centre_of or voice_drift.centre
        return self._read, self._pitch_of, self._centre_of

    def tracker(self) -> Any:
        """One pitch tracker per judging thread."""
        if not hasattr(self._local, "tracker"):
            if self._tracker is None:
                from fullcast.quality import signal

                self._tracker = signal.LibrosaPitch
            self._local.tracker = self._tracker()
        return self._local.tracker

    def warm_up(self) -> threading.Thread:
        """Start the check models and load them in a thread (the first verdict then does not
        wait for them); a failure is left for the first verdict to report. The thread's
        ``abort`` event, set before it starts them, keeps it from starting them."""
        abort = threading.Event()

        def load() -> None:
            try:
                if abort.is_set():
                    return
                models = self._models()
                preload = getattr(models, "preload", None)
                if preload is not None and not abort.is_set():
                    preload()
            except Exception as exc:  # noqa: BLE001 - the first verdict says it again
                say(f"check models: preload failed: {type(exc).__name__}: {exc}")

        thread = threading.Thread(target=load, name="check-models-preload", daemon=True)
        thread.abort = abort  # type: ignore[attr-defined]
        thread.start()
        return thread

    def last_timing(self) -> dict[str, float] | None:
        """Seconds of this thread's last verdict in the models: ``transcribe``, ``embed``
        (in the models) and ``model_wait`` (waiting for the check-model process)."""
        return getattr(self._local, "timing", None)

    def usage(self) -> Any:
        """The check models' usage (``ModelUsage``), None before the first verdict."""
        usage = getattr(self._last_models, "usage", None)
        return usage() if usage is not None else None

    def profile(self, info: dict, models: Any = None) -> Any:
        """The take's voice profile; pitch and centre kept by content hash. The voice's own
        drift bound holds only against the centre it was computed for."""
        from fullcast.quality.take_check import VoiceProfile

        read, pitch_of, _ = self._functions()
        reference = Path(info["reference"])
        with self._lock:  # one computation of a profile, not one per thread
            sha = self._hashes.file(reference)
            if sha not in self._pitches:
                self._pitches[sha] = pitch_of(read(reference), self.tracker())
            centre, found = self._centre(info["references"], models)
            pitch = self._pitches[sha]
        bound = info.get("drift_max")
        if bound is None or info.get("drift_centre") != found:
            bound = DRIFT_MAX  # none, or computed for other references than these
        return VoiceProfile(pitch=pitch, centre=centre, peaks=bool(info["peaks"]),
                            pace=info["pace"], centre_print=found, drift_max=bound)  # fmt: skip

    def centre(self, references: Sequence[str], models: Any = None) -> tuple[Any, str]:
        """The centre of a voice's ``references`` (None without any), kept by content hash,
        and its print (``quality.voice_centre``)."""
        with self._lock:
            return self._centre(references, models)

    def _centre(self, references: Sequence[str], models: Any) -> tuple[Any, str]:
        read, _, centre_of = self._functions()
        paths = [Path(p) for p in references]
        shas = tuple(sorted(self._hashes.file(p) for p in paths))
        if shas not in self._centres:
            models = models if models is not None else self._models()
            vectors = []
            for path in paths:
                sound = read(path)
                vectors.append(models.embed([sound.samples], sound.rate)[0])
            self._centres[shas] = centre_of(vectors) if vectors else None
        return self._centres[shas], centre_print(shas)

    def __call__(self, samples: Any, rate: int, info: dict) -> Any:
        """A ``worker.lines.JudgeResult``, or an ``Unheard``."""
        from fullcast.languages import get_language
        from fullcast.quality.judge import judge
        from fullcast.quality.signal import Sound

        timing = {"transcribe": 0.0, "embed": 0.0, "model_wait": 0.0}
        self._local.timing = timing
        engine = self._models()
        self._last_models = engine
        models = _TimedModels(engine, self._clock, timing)
        profile = self.profile(info, models)
        take = SimpleNamespace(
            text=info["text"],
            original=info["original"],
            carrier=info["carrier"],
            tag_text=info["tag_text"],
            is_shout=info["is_shout"],
        )
        language = get_language(info["language"],
                                spoken_numbers=bool(info.get("spoken_numbers")))  # fmt: skip
        judged = judge(Sound(samples, rate), take, language,
                       models, profile, self.tracker(), defer=bool(info.get("defer")),
                       batch_windows=bool(info.get("batch_voice_windows")),
                       **_plausible(info))  # fmt: skip
        if judged.later is None:
            return _result(judged)
        from fullcast.worker.lines import Unheard

        later = judged.later
        return Unheard(judged.audio.samples, judged.audio.rate, judged.verdict, judged.low,
                       judged.high, lambda: self._transcribe_later(later))  # fmt: skip

    def _transcribe_later(self, later: Callable[[Any], Any]) -> tuple[Any, int, Any, Any, Any]:
        """A try judged without its words (``Unheard.finish``), transcribed now with the check
        models in use, timed as a verdict (``last_timing``)."""
        timing = {"transcribe": 0.0, "embed": 0.0, "model_wait": 0.0}
        self._local.timing = timing
        engine = self._models()
        self._last_models = engine
        return _result(later(_TimedModels(engine, self._clock, timing)))


def _result(judged: Any) -> tuple[Any, int, Any, Any, Any]:
    return (judged.audio.samples, judged.audio.rate, judged.transcript, judged.verdict,
            judged.voice_distances)  # fmt: skip


def _plausible(info: dict) -> dict:
    """``plausible`` for ``judge``, from ``[engine] plausible_word`` when the host sent it."""
    value = info.get("plausible_word")
    return {} if value is None else {"plausible": float(value)}


class _TimedModels:
    """The check models as one verdict calls them, the seconds of each call counted in
    ``timing``: the model's own seconds when the engine says them (``last_seconds``), the
    rest of the call as ``model_wait``. Arguments and results pass through untouched."""

    def __init__(self, models: Any, clock: Callable[[], float], timing: dict) -> None:
        self._models = models
        self._clock = clock
        self._timing = timing

    def _timed(self, name: str, call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        started = self._clock()
        try:
            return call(*args, **kwargs)
        finally:
            wall = self._clock() - started
            model = getattr(self._models, "last_seconds", None)
            model = wall if model is None else min(model, wall)
            self._timing[name] += model
            self._timing["model_wait"] += wall - model

    def transcribe(self, *args: Any, **kwargs: Any) -> Any:
        return self._timed("transcribe", self._models.transcribe, *args, **kwargs)

    def embed(self, *args: Any, **kwargs: Any) -> Any:
        return self._timed("embed", self._models.embed, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        if name != "force":
            raise AttributeError(name)
        force = getattr(self._models, "force", None)
        if force is None:
            raise AttributeError(name)
        return lambda *args, **kwargs: self._timed("transcribe", force, *args, **kwargs)
