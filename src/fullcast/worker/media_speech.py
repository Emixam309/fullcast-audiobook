"""The media ops on speech: ``media_transcribe``, timed words of bounded slices of a voice track,
and ``media_clips`` (at the end of this module), the clips of a speaker's lines.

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

import difflib
import json
import os
import re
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


class _Engine:
    """The shared engine of one request: started on first use, started again after it died
    (at most ``RESTARTS`` times in the request)."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self.factory = factory
        self.engine: Any = None
        self.restarts = 0

    def ready(self, ctx: Any, item: str, done: int, total: int) -> Any:
        """The engine for ``item``; ``None`` when ``item`` fails with it (its error sent). A
        first start that fails raises ``ModelError``: the whole request fails."""
        if self.engine is not None and self.engine.alive:
            return self.engine
        first = self.engine is None
        # a start counts only when the worker really has to start one: an engine alive
        # (from an earlier request, or after a slice that failed alone) is used as it is
        if ctx.worker.must_start(checks.ENGINE_NAME):
            if not first:
                if self.restarts >= RESTARTS:
                    ctx.item_error(item, "failed", TOO_OFTEN)
                    return None
                self.restarts += 1
            for name in SEPARATOR_ENGINES:  # one model on the card at a time
                ctx.worker.stop_engine(name)
            ctx.progress(done, total, "loading")
        try:
            self.engine = checks.shared_models(ctx.worker, self.factory)
        except ModelError as exc:
            if first:
                raise  # the first start: the whole request fails, as for ``transcribe``
            say(f"media ops: the transcription engine did not start again: {exc}")
            ctx.item_error(item, "failed", RESTART_FAILED)
            return None
        return self.engine


def media_transcribe(
    ctx: Any,
    params: Any,
    *,
    reader: Reader | None = None,
    factory: Callable[[], Any] | None = None,
) -> None:
    reader = reader or checks.read_sound
    total = len(params.items)
    engines = _Engine(factory or LocalModels)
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
        engine = engines.ready(ctx, item.id, done, total)
        if engine is None:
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


# -- media_clips -----------------------------------------------------------------------------

# Pitch range and frame of a clip's pitch, at 16 kHz (as the earlier per-line register measured).
CLIP_FMIN = 80
CLIP_FMAX = 900
CLIP_PITCH_FRAME = 1024
_BRACKETS = re.compile(r"\[[^\]]*\]")  # noise tags of a dub text track ("[laughs]")

Writer = Callable[[Path, Any, int], None]


def token_agreement(a: list[str], b: list[str]) -> float:
    """2 x the tokens the two lists share in order, over the sum of their lengths (1.0 for two
    empty lists)."""
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def write_wav(path: Path, samples: Any, rate: int) -> None:
    """One channel, 16-bit PCM, written to a ``.part`` file renamed at the end."""
    import wave

    import numpy as np

    pcm = (np.clip(np.asarray(samples, dtype=np.float64), -1.0, 1.0) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        with wave.open(str(temporary), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(pcm.tobytes())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _add_embeddings(path: Path, vectors: dict[str, Any]) -> None:
    """``vectors`` added to the ``.npz`` file at ``path`` (read, completed, written again)."""
    import numpy as np

    kept: dict[str, Any] = {}
    if path.is_file():
        with np.load(path) as old:
            kept = {key: old[key] for key in old.files}
    kept.update(vectors)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        with open(temporary, "wb") as out:
            np.savez(out, **kept)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _spoken(words: Any, language: Any) -> list[Any]:
    """The words that hold a token (a lone punctuation mark is no word)."""
    return [w for w in words if language.tokens(w.text)]


def _clip_pitch(samples: Any, rate: int, tracker: Any) -> tuple[float, float, float]:
    """Median and 90th percentile of the voiced pitch (0 when nothing is voiced), and the voiced
    share of the frames."""
    import numpy as np

    f0, voiced = tracker.pyin(tracker.to_16k(samples, rate), fmin=CLIP_FMIN, fmax=CLIP_FMAX,
                              frame_length=CLIP_PITCH_FRAME)  # fmt: skip
    f0, voiced = np.asarray(f0, dtype=np.float64), np.asarray(voiced, dtype=bool)
    heard = f0[voiced & np.isfinite(f0)]
    share = float(voiced.mean()) if voiced.size else 0.0
    if not heard.size:
        return 0.0, 0.0, share
    return float(np.median(heard)), float(np.percentile(heard, 90)), share


def clip_measures(samples: Any, rate: int, tracker: Any) -> dict[str, float]:
    """``media_math.acoustics`` of a clip brought to 16 kHz (as its pitch is: the spectrum
    stops at 8 kHz, as the earlier per-line register measured it); ``clipping`` on the samples
    as they are."""
    from fullcast.worker import media_math

    measures = media_math.acoustics(tracker.to_16k(samples, rate), 16000)
    measures["clipping"] = media_math.acoustics(samples, rate)["clipping"]
    return measures


def _one_clip(ctx: Any, engine: Any, params: Any, batch: Any, window: Any, sound: Any,
              language: Any, tracker: Any, write: Writer,
              vectors: dict[str, Any]) -> Any:  # fmt: skip
    """The clip of one window, or ``None`` when no word is heard in it."""
    import hashlib

    import numpy as np

    from fullcast.quality.signal import Sound
    from fullcast.quality.text_check import text_verdict
    from fullcast.worker import media_math
    from fullcast.worker.protocol import ClipMade

    cut = _window(sound, window.start, window.end)
    length = len(cut.samples) / cut.rate
    if not length:
        return None
    first = engine.transcribe(cut, params.language, word_timestamps=True, detect_language=True)
    words = _spoken(first.words, language)
    # a word stuck to the cut, or unsure, is likely cut short or from a neighbouring line
    while words and (words[0].start < params.edge_word or words[0].probability < params.edge_prob):
        words.pop(0)
    while words and (
        words[-1].end > length - params.edge_word or words[-1].probability < params.edge_prob
    ):
        words.pop()
    if not words:
        return None
    begin = max(words[0].start - params.lead, 0.0)
    end = min(words[-1].end + params.tail, length)
    clip = Sound(cut.samples[int(round(begin * cut.rate)) : int(round(end * cut.rate))], cut.rate)
    start = window.start + begin
    centi = int(round(start * 100))
    clip_id = f"{batch.prefix}_{centi:07d}"
    name = f"{batch.clips_dir.rstrip('/')}/{centi:07d}.wav"
    path = ctx.resolve(name)
    write(path, clip.samples, clip.rate)
    body = path.read_bytes()
    second = engine.transcribe(clip, params.language, word_timestamps=True)
    heard_first = "".join(w.text if w.text.startswith(" ") else f" {w.text}" for w in words)
    heard = second.text.strip()
    agreement = token_agreement(language.tokens(heard_first), language.tokens(heard))
    text, source = heard, "heard"
    given = _BRACKETS.sub("", window.text).strip()
    if given and text_verdict([given], second, language).accepted:
        text, source = given, "dub_text"
    spans = [(w.start - begin, w.end - begin) for w in words]
    pieces = [clip.samples] + [
        clip.samples[int(round(a * clip.rate)) : int(round(b * clip.rate))]
        for a, b in media_math.sliding_windows(
            clip.seconds, params.window_seconds, params.window_hop
        )  # fmt: skip
    ]
    found = engine.embed(pieces, clip.rate)
    vectors[clip_id] = np.asarray(found[0], dtype=np.float32)
    rest = [np.asarray(v, dtype=np.float32) for v in found[1:]]
    vectors[f"{clip_id}#w"] = (
        np.stack(rest) if rest else np.zeros((0, len(vectors[clip_id])), dtype=np.float32)
    )
    measures = clip_measures(clip.samples, clip.rate, tracker)
    f0, f0_high, voiced = _clip_pitch(clip.samples, clip.rate, tracker)
    return ClipMade(
        id=clip_id,
        unit=window.id,
        file=name,
        bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
        start=round(start, 3),
        seconds=round(clip.seconds, 3),
        lead=round(words[0].start - begin, 3),
        tail=round(end - words[-1].end, 3),
        edge_db=round(media_math.edge_level(clip.samples, clip.rate), 1),
        db=round(measures["db"], 1),
        f0=round(f0),
        f0_high=round(f0_high),
        voiced=round(voiced, 2),
        centroid=round(measures["centroid"]),
        flatness=round(measures["flatness"], 4),
        clipping=round(measures["clipping"], 4),
        floor_db=round(media_math.floor_level(clip.samples, clip.rate, spans), 1),
        word_prob_min=round(min(w.probability for w in words), 2),
        agreement=round(agreement, 2),
        lang_prob=round(first.probability_of(params.language), 3),
        text_source=source,
        text=text,
        heard=heard,
    )


def media_clips(
    ctx: Any,
    params: Any,
    *,
    reader: Reader | None = None,
    factory: Callable[[], Any] | None = None,
    tracker: Any = None,
    write: Writer | None = None,
) -> None:
    """Each window of each batch: read from ``audio``, transcribed, its edge words dropped, cut
    again around the words left, written, transcribed again, embedded and measured. One
    ``ClipsMade`` per batch; a window where no word is heard is listed in ``empty``."""
    from fullcast.languages import get_language
    from fullcast.quality.signal import LibrosaPitch
    from fullcast.worker.protocol import ClipsMade

    reader = reader or checks.read_sound
    tracker = tracker or LibrosaPitch()
    write = write or write_wav
    language = get_language(params.language)
    engines = _Engine(factory or LocalModels)
    total = sum(len(batch.windows) for batch in params.items)
    done = 0
    for batch in params.items:
        if ctx.cancelled:
            return
        path = ctx.resolve(batch.audio)
        if not path.is_file():
            ctx.item_error(batch.id, "missing_file", f"{batch.audio} does not exist")
            done += len(batch.windows)
            continue
        if not (_inside(ctx, ctx.resolve(batch.clips_dir))
                and _inside(ctx, ctx.resolve(batch.embeddings))):  # fmt: skip
            ctx.item_error(batch.id, "bad_request", "clips to be written outside the project")
            done += len(batch.windows)
            continue
        engine = engines.ready(ctx, batch.id, done, total)
        if engine is None:
            done += len(batch.windows)
            continue
        try:
            sound = reader(path)
        except Exception as exc:  # noqa: BLE001 - one unreadable track
            ctx.item_error(batch.id, "failed", f"cannot read {batch.audio}: {type(exc).__name__}")
            done += len(batch.windows)
            continue
        made, empty, vectors = [], [], {}
        failed, base = False, done
        for window in batch.windows:
            if ctx.cancelled:
                return
            ctx.progress(done, total, "loading" if engine.calls == 0 else "working")
            done += 1
            try:
                clip = _one_clip(ctx, engine, params, batch, window, sound, language, tracker,
                                 write, vectors)  # fmt: skip
            except ModelError as exc:  # this batch only; a dead engine is replaced for the next
                ctx.item_error(batch.id, "failed", f"transcription failed: {exc}")
                failed = True
                break
            if clip is None:
                empty.append(window.id)
            else:
                made.append(clip)
        if failed:
            done = base + len(batch.windows)
            continue
        try:
            _add_embeddings(ctx.resolve(batch.embeddings), vectors)
        except OSError as exc:
            ctx.item_error(batch.id, "failed", f"cannot write {batch.embeddings}: {exc}")
            continue
        ctx.result(batch.id, ClipsMade(tuple(made), tuple(empty)))
    ctx.progress(total, total)
