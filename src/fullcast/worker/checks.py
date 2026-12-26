"""Worker ops for the take checks: ``transcribe`` and ``embed`` files; ``force_words``,
``phonemes`` and ``voice_distances``.

Both use the worker's shared model engine (``shared_models``), which synthesis also uses to
judge each take (``fullcast.quality.judge``). A missing file fails its own item
(``missing_file``); an unreadable one fails its own item too (``failed``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker import models
from fullcast.worker.main import OpError
from fullcast.worker.models import LocalModels, ModelEngine, ModelError
from fullcast.worker.protocol import Embedding, PhonemesHeard

ENGINE_NAME = "check-models"
PHONEMES_REBUILD = (
    "this engine image cannot hear phonemes: rebuild the engine image "
    "(docs/developing/engine.md, section 4)"
)

Reader = Callable[[Path], Any]


def read_sound(path: Path) -> Any:
    """A file as a mono float32 ``quality.signal.Sound``."""
    import numpy as np
    import soundfile

    from fullcast.quality.signal import Sound

    samples, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return Sound(np.ascontiguousarray(samples.mean(axis=1), dtype=np.float32), int(rate))


def shared_models(
    worker: Any, factory: Callable[[], Any] = LocalModels, *, over: Any = None
) -> ModelEngine:
    """The worker's model engine, started on first use and stopped by ``release``; a stop
    asked while it starts makes its start give up."""

    def start() -> ModelEngine:
        # Under the worker start lock, including after a wait behind another start.
        if over is not None and over.is_set():
            from fullcast.worker.models import ModelError

            raise ModelError("the judging request has ended")
        cancel = getattr(worker, "start_cancel", None)
        return ModelEngine(factory, cancel=cancel(ENGINE_NAME) if cancel is not None else None)

    return worker.engine(ENGINE_NAME, start)


def _each_file(ctx: Any, files: tuple[str, ...], reader: Reader, factory: Callable[[], Any],
               work: Callable[[ModelEngine, Any], Any]) -> None:  # fmt: skip
    total = len(files)
    engine: ModelEngine | None = None
    for done, name in enumerate(files):
        if ctx.cancelled:
            return
        path = ctx.resolve(name)
        if not path.is_file():
            ctx.item_error(name, "missing_file", f"{name} does not exist")
            continue
        if engine is None or not engine.alive:
            ctx.progress(done, total, "loading")
            engine = shared_models(ctx.worker, factory)
        ctx.progress(done, total, "loading" if engine.calls == 0 else "working")
        try:
            sound = reader(path)
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            ctx.item_error(name, "failed", f"cannot read {name}: {type(exc).__name__}: {exc}")
            continue
        try:
            data = work(engine, sound)
        except ModelError as exc:  # this file only; a dead engine is replaced for the next
            ctx.item_error(name, "failed", f"{name}: {exc}")
            engine = None
            continue
        ctx.result(name, data)
    ctx.progress(total, total)


def transcribe(
    ctx: Any, params: Any, *, reader: Reader = read_sound, factory: Callable[[], Any] = LocalModels
) -> None:
    def work(engine: ModelEngine, sound: Any) -> Any:
        return engine.transcribe(
            sound,
            params.language,
            word_timestamps=params.word_timestamps,
            detect_language=params.detect_language,
        )

    _each_file(ctx, params.files, reader, factory, work)


def embed(
    ctx: Any, params: Any, *, reader: Reader = read_sound, factory: Callable[[], Any] = LocalModels
) -> None:
    def work(engine: ModelEngine, sound: Any) -> Embedding:
        (vector,) = engine.embed([sound.samples], sound.rate)
        return Embedding(tuple(float(v) for v in vector))

    _each_file(ctx, params.files, reader, factory, work)


def force_words(
    ctx: Any, params: Any, *, reader: Reader = read_sound, factory: Callable[[], Any] = LocalModels
) -> None:
    """Whisper's probability of each word of each reading imposed on each kept take
    (``ForceParams`` -> ``ForcedWords``), item by item as ``_each_file``."""
    from fullcast.worker.protocol import ForcedText, ForcedToken, ForcedWords

    total = len(params.items)
    engine: ModelEngine | None = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        path = ctx.resolve(item.audio)
        if not path.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.audio} does not exist")
            continue
        if engine is None or not engine.alive:
            ctx.progress(done, total, "loading")
            engine = shared_models(ctx.worker, factory)
        ctx.progress(done, total, "loading" if engine.calls == 0 else "working")
        try:
            sound = reader(path)
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            ctx.item_error(item.id, "failed", f"cannot read {item.audio}: {type(exc).__name__}")
            continue
        try:
            found = engine.force(sound, params.language, list(item.readings))
        except ModelError as exc:
            ctx.item_error(item.id, "failed", f"{item.audio}: {exc}")
            engine = None
            continue
        ctx.result(item.id, ForcedWords(tuple(
            ForcedText(text, tuple(ForcedToken(w, float(p)) for w, p in words))
            for text, words in zip(item.readings, found, strict=True))))  # fmt: skip
    ctx.progress(total, total)


def _phoneme_model_cached() -> None:
    """The phoneme model in the model cache, downloaded now if it is not; the registry's
    refusals as the request's error."""
    try:
        models.model_dir("phonemes")
    except KeyError:
        raise OpError("not_implemented", PHONEMES_REBUILD) from None
    except models.ModelError as error:
        raise OpError("model_unavailable", str(error)) from None


def phonemes(
    ctx: Any, params: Any, *, reader: Reader = read_sound, factory: Callable[[], Any] = LocalModels
) -> None:
    """The phonemes heard in each sound (``PhonemeParams`` -> ``PhonemesHeard``), item by item
    as ``_each_file``."""
    total = len(params.items)
    if total:
        ctx.progress(0, total, "loading")  # the first run downloads the model here
        _phoneme_model_cached()
    engine: ModelEngine | None = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        path = ctx.resolve(item.audio)
        if not path.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.audio} does not exist")
            continue
        if engine is None or not engine.alive:
            ctx.progress(done, total, "loading")
            engine = shared_models(ctx.worker, factory)
        # the child loads this model on its first call, whatever else it has already loaded
        loaded = engine.usage().seconds("phonemes") > 0
        ctx.progress(done, total, "working" if loaded else "loading")
        try:
            sound = reader(path)
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            ctx.item_error(item.id, "failed", f"cannot read {item.audio}: {type(exc).__name__}")
            continue
        try:
            found = engine.phonemes(sound)
        except ModelError as exc:  # this file only; a dead engine is replaced for the next
            ctx.item_error(item.id, "failed", f"{item.audio}: {exc}")
            engine = None
            continue
        ctx.result(item.id, PhonemesHeard(tuple(found)))
    ctx.progress(total, total)


def voice_distances(
    ctx: Any, params: Any, *, reader: Reader = read_sound, factory: Callable[[], Any] = LocalModels
) -> None:
    """The distances of each kept take to the centre of its voice's references
    (``DistanceParams`` -> ``VoiceMeasured``), measured as the judge measures a new take, item
    by item as ``_each_file``; each voice's centre is made once."""
    from fullcast.quality import judge, voice_drift
    from fullcast.worker.judging import TakeJudge
    from fullcast.worker.protocol import VoiceMeasured

    references = {v.name: [str(ctx.resolve(r)) for r in v.references] for v in params.voices}
    centres: dict[str, tuple[Any, str]] = {}
    maker = TakeJudge(lambda: engine, read=reader, centre_of=voice_drift.centre)
    total = len(params.items)
    engine: ModelEngine | None = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        path = ctx.resolve(item.audio)
        if not path.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.audio} does not exist")
            continue
        if not references.get(item.voice):
            ctx.item_error(item.id, "missing_file", "no reference of the voice is present")
            continue
        if engine is None or not engine.alive:
            ctx.progress(done, total, "loading")
            engine = shared_models(ctx.worker, factory)
        ctx.progress(done, total, "loading" if engine.calls == 0 else "working")
        try:
            if item.voice not in centres:
                centres[item.voice] = maker.centre(references[item.voice], engine)
            centre, found = centres[item.voice]
            drift = judge.measure_voice(reader(path), centre, engine, params.batch_voice_windows)
        except ModelError as exc:  # this take only; a dead engine is replaced for the next
            ctx.item_error(item.id, "failed", f"{item.audio}: {exc}")
            engine = None
            continue
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            ctx.item_error(item.id, "failed", f"cannot read {item.audio}: {type(exc).__name__}")
            continue
        ctx.result(item.id, VoiceMeasured(judge.voice_distances(drift, found)))
    ctx.progress(total, total)
