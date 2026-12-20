"""The media op on speech: ``media_transcribe``, timed words of bounded slices of a voice track.

Each slice is one item: its window of the track goes through the worker's shared model engine
(``checks.shared_models``, the one Whisper of the worker), word times are put back on the
track's clock (the slice's ``start`` added), and the words are written as JSON to the item's
``output``:

    {"format": 1, "start": <s>, "end": <s>, "words": [{"text", "start", "end", "probability"}]}

The words are text of the work: they go to that file only (the host puts it under
``build/private/``), never into the result, which carries counts. A track that does not exist
fails its item (``missing_file``); an engine that fails or dies on a slice fails that slice,
and the next one starts a new engine (at most ``RESTARTS`` times in a request); a slice
that fails while the engine lives on costs no restart. A first start that fails fails the
whole request; a restart that fails is only the failure of its item. The
separators are stopped before the models load: one model on the card at a time. The op stops
between two items when it is cancelled.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker import checks
from fullcast.worker.log import say
from fullcast.worker.media_separate import RESTARTS, SEPARATOR_ENGINES
from fullcast.worker.models import LocalModels, ModelError
from fullcast.worker.protocol import TranscribedSlice

TRANSCRIPT_FORMAT = 1
TOO_OFTEN = "the transcription engine stopped too often in this request"
RESTART_FAILED = "the transcription engine did not start again (its error is in the worker log)"
_PLACES = 3  # decimal places of a word time

Reader = Callable[[Path], Any]


def _inside(ctx: Any, path: Path) -> bool:
    return path.resolve().is_relative_to(Path(ctx.worker.root).resolve())


def _window(sound: Any, start: float, end: float) -> Any:
    from fullcast.quality.signal import Sound

    first = max(0, int(round(start * sound.rate)))
    last = min(len(sound.samples), int(round(end * sound.rate)))
    return Sound(sound.samples[first:last], sound.rate)


def _write(output: Path, record: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    try:
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def media_transcribe(
    ctx: Any,
    params: Any,
    *,
    reader: Reader | None = None,
    factory: Callable[[], Any] | None = None,
) -> None:
    reader = reader or checks.read_sound
    factory = factory or LocalModels
    total = len(params.items)
    engine: Any = None
    restarts = 0  # starts after an engine died, at most RESTARTS
    track: tuple[Path, Any] | None = None  # the last track read: its slices come in a row
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        path = ctx.resolve(item.audio)
        if not path.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.audio} does not exist")
            continue
        output = ctx.resolve(item.output)
        if not _inside(ctx, output):
            ctx.item_error(item.id, "bad_request", f"{item.output} is outside the project")
            continue
        if not item.end > item.start:
            ctx.item_error(item.id, "bad_request", f"an empty slice: {item.start}-{item.end} s")
            continue
        if engine is None or not engine.alive:
            first = engine is None
            # a start counts only when the worker really has to start one: an engine alive
            # (from an earlier request, or after a slice that failed alone) is used as it is
            if ctx.worker.must_start(checks.ENGINE_NAME):
                if not first:
                    if restarts >= RESTARTS:
                        ctx.item_error(item.id, "failed", TOO_OFTEN)
                        continue
                    restarts += 1
                for name in SEPARATOR_ENGINES:  # one model on the card at a time
                    ctx.worker.stop_engine(name)
                ctx.progress(done, total, "loading")
            try:
                engine = checks.shared_models(ctx.worker, factory)
            except ModelError as exc:
                if first:
                    raise  # the first start: the whole request fails, as for ``transcribe``
                say(f"media_transcribe: the transcription engine did not start again: {exc}")
                ctx.item_error(item.id, "failed", RESTART_FAILED)
                continue
        ctx.progress(done, total, "loading" if engine.calls == 0 else "working")
        try:
            if track is None or track[0] != path:
                track = (path, reader(path))
            window = _window(track[1], item.start, item.end)
        except Exception as exc:  # noqa: BLE001 - one unreadable track
            track = None
            ctx.item_error(item.id, "failed", f"cannot read {item.audio}: {type(exc).__name__}")
            continue
        if not len(window.samples):
            ctx.item_error(item.id, "failed", f"no audio from {item.start} s to {item.end} s")
            continue
        try:
            transcript = engine.transcribe(
                window,
                params.language,
                word_timestamps=True,
                detect_language=params.detect_language,
            )
        except ModelError as exc:  # this slice only; a dead engine is replaced for the next
            ctx.item_error(item.id, "failed", f"transcription failed: {exc}")
            continue
        words = [
            {
                "text": word.text,
                "start": round(word.start + item.start, _PLACES),
                "end": round(word.end + item.start, _PLACES),
                "probability": word.probability,
            }
            for word in transcript.words
        ]
        record = {"format": TRANSCRIPT_FORMAT, "start": item.start, "end": item.end,
                  "words": words}  # fmt: skip
        try:
            _write(output, record)
        except OSError as exc:
            ctx.item_error(item.id, "failed", f"cannot write {item.output}: {exc}")
            continue
        probability = transcript.probability_of(params.language) if params.detect_language else None
        ctx.result(item.id, TranscribedSlice(item.output, len(words), probability))
    ctx.progress(total, total)
