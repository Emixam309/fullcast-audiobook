"""Worker ops for the take checks: ``transcribe`` and ``embed`` files.

Both use the worker's shared model engine (``shared_models``), which synthesis also uses to
judge each take (``fullcast.quality.judge``). A missing file fails its own item
(``missing_file``); an unreadable one fails its own item too (``failed``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.models import LocalModels, ModelEngine, ModelError
from fullcast.worker.protocol import Embedding

ENGINE_NAME = "check-models"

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
