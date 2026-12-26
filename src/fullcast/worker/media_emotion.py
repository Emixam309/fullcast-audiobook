"""The media op ``media_emotion``: the probabilities of four emotions for each clip.

Each item is one clip (a file the worker reads in place); its result is ``EmotionScores``:
``LABELS`` and the four probabilities, in that order (the order of the model's indices). The
scores only sort clips on the host side (skills/reference/media.md, "Emotion scores"): they never
filter nor decide.

**One interface, one adapter.** An engine is an object with ``score(path) -> tuple[float, ...]``.
``EmotionModel`` runs the speechbrain classifier ``emotion`` (with its encoder
``emotion_encoder``) in a child process. At the start of each request, in the worker's own
process and before the child starts or is used again, both folders are asked of the model
registry (``model_dir``, which checks their checksums again at each call): this model runs a
Python file that comes with its weights (``custom_interface.py``) and builds the classes its
``hyperparams.yaml`` names, both pinned by the registry; nothing is loaded from anywhere else
(no path from a request, a setting or a variable, no repository name). Before any item is read,
the request is refused, and a child still alive is stopped:

- ``not_implemented``, saying to rebuild the image, when the registry does not know one of the
  two models (``KeyError`` from ``model_dir``, and from it alone), or when ``speechbrain`` is
  not in the image (``library_present``, which looks without importing);
- ``model_unavailable`` with the registry's line for a ``ModelError``.

A missing clip fails its item alone (``missing_file``). The child stays for the next requests,
until ``release``; one that dies is started again for the next clip, at most ``RESTARTS`` times
in a request.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from fullcast.worker import media_separate, models
from fullcast.worker.log import say
from fullcast.worker.main import OpError
from fullcast.worker.media_separate import (
    KILL_JOIN,
    RESTARTS,
    START_POLL,
    START_TIMEOUT,
    STOP_CALL_WAIT,
    STOP_JOIN,
    stop_other_engines,
)
from fullcast.worker.protocol import EmotionScores

# The order of the model's output indices: 0 neutral, 1 anger, 2 happiness, 3 sadness.
LABELS = ("neu", "ang", "hap", "sad")
ENGINE_NAME = "emotion"
LIBRARY = "speechbrain"
MODEL = "emotion"
ENCODER = "emotion_encoder"
INTERFACE_FILE = "custom_interface.py"
INTERFACE_CLASS = "CustomEncoderWav2vec2Classifier"

REBUILD = (
    "this engine image cannot run the emotion model this version uses: rebuild the engine "
    "image (docs/developing/engine.md, section 4)"
)
START_FAILED = "the emotion model did not start (its error is in the worker log)"
STOPPED = "the emotion model's process has stopped"
TOO_OFTEN = "the emotion model stopped too often in this request"
RESTART_FAILED = "the emotion model did not start again (its error is in the worker log)"


def scores_of(out_prob: Any, index: Any, text_lab: Any) -> tuple[float, ...]:
    """The first row of ``out_prob`` as it is, once the label the model gave is the label of
    ``LABELS`` at the index it gave: a model whose order changed never fills the wrong
    columns in silence (``ValueError``)."""
    rows = out_prob.tolist() if hasattr(out_prob, "tolist") else out_prob
    row = [float(value) for value in rows[0]]
    position = int(_first(index))
    label = str(_first(text_lab))
    if len(row) != len(LABELS) or not 0 <= position < len(LABELS) or LABELS[position] != label:
        raise ValueError(
            f"the emotion model gave label {label!r} at index {position} of {len(row)} scores; "
            f"{', '.join(LABELS)} expected in that order"
        )
    return tuple(row)


def classify_clip(model: Any, path: str) -> tuple[float, ...]:
    """The four scores of the clip at ``path``: ``classify_file`` of the model gives four
    values, the second (the best score) unused."""
    out_prob, _score, index, text_lab = model.classify_file(path)
    return scores_of(out_prob, index, text_lab)


def _first(value: Any) -> Any:
    if hasattr(value, "tolist"):
        value = value.tolist()
    while isinstance(value, (list, tuple)):
        value = value[0]
    return value


# -- the folders -----------------------------------------------------------------------------------


def _folder(name: str) -> str:
    """The folder of pinned model ``name``; the registry's refusals as the request's error.
    Only this call's ``KeyError`` means an image to rebuild."""
    try:
        return models.model_dir(name)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    except models.ModelError as error:
        raise OpError("model_unavailable", str(error)) from None


def folders() -> tuple[str, str]:
    """The classifier's folder and the encoder's, asked now (or ``OpError``)."""
    if not media_separate.library_present(LIBRARY):
        raise OpError("not_implemented", REBUILD)
    return _folder(MODEL), _folder(ENCODER)


# -- the child process -----------------------------------------------------------------------------


def _emotion_child(conn: Any, folder: str, encoder: str) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    # Only the two folders the registry has just checked: a source read in place
    # (``savedir=None``), the two repositories its hyperparams.yaml names replaced by them,
    # and the encoder's relative ``save_path`` sent to a new folder, removed at the end.
    work = tempfile.mkdtemp(prefix="fullcast-emotion-")
    try:
        try:
            from speechbrain.inference.interfaces import foreign_class

            model = foreign_class(
                source=folder,
                pymodule_file=INTERFACE_FILE,
                classname=INTERFACE_CLASS,
                savedir=None,
                run_opts={"device": "cuda"},
                overrides={
                    "wav2vec2_hub": encoder,
                    "pretrained_path": folder,
                    "wav2vec2": {"save_path": work},
                },
            )
        except Exception:  # noqa: BLE001 - reported to the worker
            conn.send(("error", traceback.format_exc()))
            return
        conn.send(("ready", None))
        media_separate._serve(conn, lambda path: classify_clip(model, path))
    finally:
        shutil.rmtree(work, ignore_errors=True)


class EmotionModel:
    """The classifier in a child process, one clip at a time; ``folders`` are the two folders
    it was started from (a request whose folders differ starts a new one)."""

    def __init__(self, folders: tuple[str, str], cancel: threading.Event | None = None) -> None:
        self.folders = folders
        self._conn, self._process = media_separate._spawn(_emotion_child, folders, ENGINE_NAME)
        self._lock = threading.Lock()
        self._dead = False
        begun = time.monotonic()
        try:
            while not self._conn.poll(START_POLL):
                if cancel is not None and cancel.is_set():
                    self._kill()
                    raise OpError("failed", "the emotion model was stopped while it started")
                if not self._process.is_alive() and not self._conn.poll(0):
                    raise EOFError
                if time.monotonic() - begun > START_TIMEOUT:
                    self.stop()
                    raise OpError("failed", "the emotion model did not start in time")
            kind, detail = self._conn.recv()
        except OpError:
            raise
        except (EOFError, OSError):
            self.stop()
            raise OpError("failed", "the emotion model's process ended while starting") from None
        if kind != "ready":
            say(f"{ENGINE_NAME}: did not start: {detail}")
            self.stop()
            raise OpError("failed", START_FAILED)

    @property
    def alive(self) -> bool:
        return not self._dead and self._process.is_alive()

    def score(self, path: Path) -> tuple[float, ...]:
        with self._lock:
            if self._dead:
                raise RuntimeError(STOPPED)
            try:
                self._conn.send((str(path),))
                kind, value = self._conn.recv()
            except (EOFError, OSError):
                self._dead = True
                raise RuntimeError(STOPPED) from None
        if kind != "ok":
            raise RuntimeError(value)
        return tuple(value)

    def stop(self) -> None:
        if self._dead and not self._process.is_alive():
            self._close()
            return
        self._dead = True
        if self._lock.acquire(timeout=STOP_CALL_WAIT):
            try:
                self._conn.send("stop")
            except OSError:
                pass
            finally:
                self._lock.release()
            self._process.join(STOP_JOIN)
        if self._process.is_alive():
            say(f"{ENGINE_NAME}: its process did not end once told to; killed")
            self._process.kill()
            self._process.join(KILL_JOIN)
        self._close()

    def _kill(self) -> None:
        self._dead = True
        self._close()
        if self._process.is_alive():
            self._process.kill()
            self._process.join(KILL_JOIN)

    def _close(self) -> None:
        try:
            self._conn.close()
        except OSError:
            pass


def _launch(ctx: Any, found: tuple[str, str], done: int, total: int) -> Any:
    """The running classifier if it was started from ``found``; else one started now, the
    other engines stopped first (one model on the card at a time)."""
    stop_other_engines(ctx.worker, ENGINE_NAME)

    def start() -> Any:
        ctx.progress(done, total, "loading")
        cancel = getattr(ctx.worker, "start_cancel", None)
        return EmotionModel(found, cancel=cancel(ENGINE_NAME) if cancel is not None else None)

    return ctx.worker.engine(ENGINE_NAME, start, lambda running: running.folders == found)


def _checked_folders(ctx: Any) -> tuple[str, str]:
    """Both folders, asked at the start of the request; a refusal stops a child still alive."""
    try:
        return folders()
    except OpError:
        ctx.worker.stop_engine(ENGINE_NAME)
        raise


# -- the op ----------------------------------------------------------------------------------------


def media_emotion(ctx: Any, params: Any, *, engine: Any = None) -> None:
    total = len(params.items)
    own = engine is None and total > 0  # the op starts its classifier (and restarts it)
    if own:
        found = _checked_folders(ctx)  # every refusal before any item
        engine = _launch(ctx, found, 0, total)
    restarts = 0
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        path = ctx.resolve(item.audio)
        if not path.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.audio} does not exist")
            continue
        if own and not engine.alive:  # it died on an earlier clip: a new one for this one
            if restarts >= RESTARTS:
                ctx.item_error(item.id, "failed", TOO_OFTEN)
                continue
            restarts += 1
            try:
                engine = _launch(ctx, found, done, total)
            except OpError as exc:
                ctx.item_error(item.id, "failed", exc.message)
                continue
            except Exception:  # noqa: BLE001 - a process that cannot start (OSError...)
                say(traceback.format_exc().rstrip())
                ctx.item_error(item.id, "failed", RESTART_FAILED)
                continue
        try:
            scores = tuple(float(value) for value in engine.score(path))
        except Exception as exc:  # noqa: BLE001 - one clip that cannot be scored
            ctx.item_error(item.id, "failed", f"cannot score: {type(exc).__name__}: {exc}")
            continue
        if len(scores) != len(LABELS):
            ctx.item_error(item.id, "failed", f"{len(scores)} scores, {len(LABELS)} expected")
            continue
        ctx.result(item.id, EmotionScores(LABELS, scores))
    ctx.progress(total, total)
