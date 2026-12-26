"""The ``music_instruments`` op: what a track sounds like, by the AudioSet model (with the GPU).

The model (Audio Spectrogram Transformer trained on AudioSet) runs in a child process, as the
beats model does (``music_beats``): the worker finds its pinned folder first, the other engines
are stopped (one model on the card at a time), and the child loads from that folder only,
offline. The worker itself reads the decoding (its samples must still have the item's
``pcm_sha256``, else ``stale_input``) and cuts it, at 16 kHz mono, in windows of ``WINDOW_S``
every ``STEP_S``; a window under ``SHORTEST_S`` or silent is left out, and a track shorter than
one window has one.

Each window gives a print, the mean over the tokens of the model's last hidden states, and the
probability of each AudioSet class. Written for each item: ``prints``, the windows' prints
(float32, one row per start), then ``output``: ``{"format": 1, "track", "pcm_sha256",
"model": {"name", "revision"}, "instruments": [[class, mean probability]...], "print": [...],
"starts": [s...]}``, ``print`` the mean of the windows' prints. A track without any usable
window has no instruments and a null print: a result, not an error.
"""

from __future__ import annotations

import json
import os
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.worker import models, music_io
from fullcast.worker.main import OpError
from fullcast.worker.models import ModelError
from fullcast.worker.music_beats import DEVICE, ChildEngine
from fullcast.worker.music_files import RATE, OutsideRoot, confined, pcm_sha256, write_atomic
from fullcast.worker.protocol import MusicInstrumented

INSTRUMENTS_MODEL = "instruments"
ENGINE_NAME = "music-instruments"
REBUILD = (
    "the instruments model is not in this engine image: rebuild the image "
    "(docs/developing/engine.md, section 4)"
)
MODEL_RATE = 16000  # the rate the model hears at
WINDOW_S = 10
STEP_S = 5
SHORTEST_S = 3
SILENT_PEAK = 1e-3
BATCH = 16
PRINT_SIZE = 768  # the model's hidden size
HEARD_MIN = 0.05  # an instrument under this mean probability is not heard
KEPT = 3
# AudioSet classes, as it names them; one the model does not have is left out.
INSTRUMENTS = (
    "Piano", "Organ", "Electronic organ", "Hammond organ", "Synthesizer", "Guitar",
    "Acoustic guitar", "Electric guitar", "Bass guitar", "Violin, fiddle", "Cello",
    "String section", "Harp", "Flute", "Clarinet", "Saxophone", "Trumpet", "French horn",
    "Brass instrument", "Choir", "Singing", "Bagpipes", "Accordion", "Harmonica", "Mandolin",
    "Banjo", "Ukulele", "Sitar", "Glockenspiel", "Marimba, xylophone", "Bell", "Drum",
    "Drum kit", "Timpani", "Percussion", "Orchestra", "Harpsichord",
    "Wind instrument, woodwind instrument", "Bowed string instrument",
    "Plucked string instrument", "Tabla", "Tambourine", "Whistle",
)  # fmt: skip


def windows(signal: np.ndarray) -> tuple[list[float], list[np.ndarray]]:
    """The usable windows of ``signal`` (mono, ``MODEL_RATE``): their starts in seconds, and
    their samples."""
    size, step, least = (s * MODEL_RATE for s in (WINDOW_S, STEP_S, SHORTEST_S))
    starts = [0] if len(signal) <= size else range(0, len(signal) - least + 1, step)
    found = [(a, signal[a : a + size]) for a in starts]
    kept = [(a, w) for a, w in found if len(w) >= least and np.abs(w).max() > SILENT_PEAK]
    return [a / MODEL_RATE for a, _ in kept], [w for _, w in kept]


def instruments(probabilities: np.ndarray, id2label: dict[int, str]) -> list[list]:
    """The ``KEPT`` instruments of highest mean probability over the windows (rows of
    ``probabilities``), from ``HEARD_MIN``."""
    mean = probabilities.mean(axis=0)
    column = {name: k for k, name in id2label.items()}
    heard = [(float(mean[column[n]]), n) for n in INSTRUMENTS if n in column]
    heard = sorted((x for x in heard if x[0] >= HEARD_MIN), key=lambda x: (-x[0], x[1]))
    return [[name, round(p, 3)] for p, name in heard[:KEPT]]


def pinned_revision() -> str:
    return models._pins().MODELS[INSTRUMENTS_MODEL].revision


def to_model_rate(mono: np.ndarray) -> np.ndarray:
    import librosa

    return librosa.resample(mono, orig_sr=RATE, target_sr=MODEL_RATE)


def serve_instruments(conn: Any, folder: str, device: str) -> None:
    """The child process: load the model from ``folder``, then answer one batch of windows at
    a time with their prints and class probabilities. Returns on ``stop`` or when the parent is
    gone."""
    try:
        os.environ["HF_HUB_OFFLINE"] = "1"  # every file is given: never the network
        import torch
        from transformers import ASTFeatureExtractor, ASTForAudioClassification

        extractor = ASTFeatureExtractor.from_pretrained(folder, local_files_only=True)
        model = ASTForAudioClassification.from_pretrained(folder, local_files_only=True)
        model = model.to(device).eval()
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
        try:
            inputs = extractor(message, sampling_rate=MODEL_RATE, return_tensors="pt")
            with torch.no_grad():
                out = model(**inputs.to(device), output_hidden_states=True)
            kind = "ok"
            value = (out.hidden_states[-1].mean(dim=1).float().cpu().numpy(),
                     torch.sigmoid(out.logits).float().cpu().numpy())  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - one failed call, the engine goes on
            kind, value = "error", f"{type(exc).__name__}: {exc}"
        try:
            conn.send((kind, value))
        except (EOFError, OSError):
            return


class InstrumentsEngine(ChildEngine):
    """The instruments model in a child process."""

    def __init__(
        self,
        folder: str,
        *,
        device: str = DEVICE,
        serve: Callable[..., None] = serve_instruments,
        cancel: threading.Event | None = None,
    ) -> None:
        super().__init__(serve, (folder, device), name=ENGINE_NAME, what="instruments model",
                         cancel=cancel)  # fmt: skip

    def measure(self, batch: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        """The prints and the class probabilities of the windows of ``batch``, a row each."""
        return self.call(batch)


def music_instruments(
    ctx: Any,
    params: Any,
    *,
    model_dir: Callable[[str], str] = models.model_dir,
    revision: Callable[[], str] = pinned_revision,
    engine: Callable[..., Any] = InstrumentsEngine,
    read: Callable[[Path], np.ndarray] = music_io.read_pcm16,
    resample: Callable[[np.ndarray], np.ndarray] = to_model_rate,
) -> None:
    try:
        folder = model_dir(INSTRUMENTS_MODEL)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    config = json.loads((Path(folder) / "config.json").read_text(encoding="utf-8"))
    id2label = {int(k): v for k, v in config["id2label"].items()}
    model = {"name": INSTRUMENTS_MODEL, "revision": revision()}

    def start() -> Any:
        return engine(folder, cancel=ctx.worker.start_cancel(ENGINE_NAME))

    total = len(params.items)
    current = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source, output, prints = (confined(ctx, p)
                                      for p in (item.source, item.output, item.prints))  # fmt: skip
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        try:
            samples = read(source)
            if pcm_sha256(samples) != item.pcm_sha256:
                ctx.item_error(item.id, "stale_input", f"{item.id}: the decoding changed")
                continue
            mono = samples.astype(np.float32).mean(axis=1) / 32768.0
            starts, cut = windows(resample(mono))
        except Exception as exc:  # noqa: BLE001 - one track that cannot be read
            ctx.item_error(item.id, "failed", f"{item.id}: {type(exc).__name__}: {exc}")
            continue
        rows, heard = np.zeros((0, PRINT_SIZE), dtype=np.float32), []
        if cut:
            if current is None or not current.alive:
                from fullcast.worker.media_separate import stop_other_engines

                stop_other_engines(ctx.worker, ENGINE_NAME)
                ctx.progress(done, total, "loading")
                current = ctx.worker.engine(ENGINE_NAME, start)
            try:
                found = [current.measure(cut[k : k + BATCH]) for k in range(0, len(cut), BATCH)]
            except ModelError as exc:  # this track only; a new engine for the next
                ctx.item_error(item.id, "failed", f"{item.id}: {exc}")
                ctx.worker.stop_engine(ENGINE_NAME)
                current = None
                continue
            rows = np.concatenate([p for p, _ in found]).astype(np.float32)
            heard = instruments(np.concatenate([p for _, p in found]), id2label)
        document = {
            "format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256, "model": model,
            "instruments": heard, "starts": starts,
            "print": [round(float(x), 6) for x in rows.mean(axis=0)] if starts else None,
        }  # fmt: skip
        write_atomic(prints, lambda file, rows=rows: np.save(file, rows))
        # the json last: it says the track is measured
        write_atomic(output, lambda file, d=document: file.write(json.dumps(d).encode("utf-8")))
        ctx.result(item.id, MusicInstrumented(len(starts)))
    ctx.progress(total, total)
