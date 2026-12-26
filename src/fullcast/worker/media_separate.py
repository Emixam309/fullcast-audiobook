"""The media op ``separate``: a voice and a rest for bounded windows of a recording.

Each item is one window (a slice of a media item, or any sound): it is read at
``SEPARATOR_RATE`` in two channels (decoded by ffmpeg, which alone resamples, so that both
separators get the same samples), split by the separator, and written as two FLAC files at
``SEPARATOR_RATE``: the voice in one channel (the two averaged), the rest in two. A window of
digital silence is not sent to the separator: its voice and rest are zeros. The result gives
the RMS levels of the window, the voice and the rest, and ``limited``: what went over full
scale (the window itself, given to the optional separator through a 16-bit file, or a track).

**One interface, two adapters.** A separator is an object with ``peak_limit`` (the peak it
brings a louder track down to, or None) and ``split(samples, rate) -> (voice, rest)``, for
``(frames, 2)`` float32 arrays at ``SEPARATOR_RATE``. ``HtdemucsSeparator`` is the default,
``RoformerSeparator`` the option the image may be built with; each runs its model in a child
process, started once the worker has its model folder (``fullcast.worker.models.model_dir``)
and before anything is written. Before any item is read, the request is refused:

- ``not_implemented``, saying to rebuild the image, when the registry does not know the model
  (``KeyError`` from ``model_dir``, and from it alone), when a library is not in the image
  (``library_present``, which looks without importing), when the option's folder is missing,
  or when the image's model is not the one this version expects;
- ``not_implemented`` with the registry's line when the image was built without the option
  (``OptionalLayerMissing``);
- ``model_unavailable`` with the registry's line for any other ``ModelError``.

Those texts are written here or come from the registry: they hold nothing of the work.

One model on the card at a time: before a separator starts, the other separator, the check
models and the synthesis engine are stopped (``stop_other_engines``). The separator then stays
for the next requests, until ``release``. A separator that dies on a window fails that window;
the next one starts it again, at most ``RESTARTS`` times in a request.

The optional separator runs in a process of its own, started with ``spawn``, whose first
instruction puts the option's folder first on its path: that folder holds library versions the
worker's own process must never see. It is given files: a 16-bit WAV of the window, and two
WAV files back. Its levelling is lifted (``normalization_threshold=1.0``) and it never
amplifies (``amplification_threshold=0.0``): its tracks come out at the level of the mix, like
the default separator's, unless one would go over full scale, which it brings to 1.0.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import multiprocessing
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker import models
from fullcast.worker.log import say
from fullcast.worker.main import OpError
from fullcast.worker.protocol import SEPARATOR_RATE, SEPARATORS, Separated

# A window read, or a track given back, may differ from its expected length by this many
# seconds (decoding and model padding): it is cut or completed with zeros. Past it, the item
# fails.
LENGTH_TOLERANCE = 0.01
CHANNELS = 2
HTDEMUCS_FILE = "955717e8.safetensors"
ROFORMER_FILE = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
ROFORMER_VARIABLE = "FULLCAST_SEPARATOR_ROFORMER"

REBUILD = (
    "this engine image cannot run the separator this version uses: rebuild the engine image "
    "(docs/developing/engine.md, section 4)"
)
WRONG_MODEL = (
    "the separator model of this engine image is not the one this version expects: rebuild "
    "the engine image (docs/developing/engine.md, section 4)"
)

START_FAILED = "the separator did not start (its error is in the worker log)"
STOPPED = "the separator's process has stopped"
RESTART_FAILED = "the separator did not start again (its error is in the worker log)"

# The engines of the worker's own ops this module stops before a separator starts, besides
# the other separator: one model on the card at a time. ``media_speech`` stops these two.
SEPARATOR_ENGINES = ("separator-htdemucs", "separator-roformer")
# A separator (or a transcription engine) that dies is started again for the next item, at
# most this many times in one request; past that, the remaining items fail.
RESTARTS = 2

# Starting and stopping a separator's process, in seconds (as for the check models).
START_TIMEOUT = 300.0
START_POLL = 0.05
STOP_CALL_WAIT = 2.0
STOP_JOIN = 15.0
KILL_JOIN = 5.0

Reader = Callable[[Path, float, float], Any]
Writer = Callable[[Path, Any, int], None]


class _NeverRaised(Exception):
    """Stands for ``OptionalLayerMissing`` in an image whose registry has no such class."""


# -- adapters of the files -------------------------------------------------------------------------


def read_window(path: Path, start: float, end: float) -> Any:
    """The window ``start``-``end`` of a recording as ``(frames, 2)`` float32 at
    ``SEPARATOR_RATE``, decoded by ffmpeg (which resamples and makes the two channels)."""
    import numpy as np

    from fullcast.worker import media_files

    argv = [media_files.FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-v", "error",
            "-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", "-i", str(path),
            "-map", "0:a:0", "-vn", "-sn", "-ac", str(CHANNELS), "-ar", str(SEPARATOR_RATE),
            "-f", "f32le", "-"]  # fmt: skip
    code, out, error = media_files.run_program(argv)
    if code != 0:
        raise RuntimeError(f"ffmpeg failed (exit code {code}): {media_files._tail(error)}")
    return np.frombuffer(out, dtype="<f4").reshape(-1, CHANNELS).copy()


def write_flac(path: Path, array: Any, rate: int) -> None:
    from fullcast.worker import media_files

    media_files.write_flac(path, array, rate)


# -- what the image has ----------------------------------------------------------------------------


def library_present(name: str, folder: str | None = None) -> bool:
    """Whether library ``name`` can be imported, found without importing it: in the image, or
    in ``folder`` alone (which never enters ``sys.path``)."""
    top = name.split(".")[0]
    if folder is None:
        return importlib.util.find_spec(top) is not None
    return importlib.machinery.PathFinder.find_spec(top, [folder]) is not None


def model_folder(name: str) -> str:
    """The folder of pinned model ``name``, asked of the registry; its refusals as the request's
    error (``not_implemented`` or ``model_unavailable``). Only this call's ``KeyError`` means
    an image to rebuild."""
    optional = getattr(models, "OptionalLayerMissing", None) or _NeverRaised
    try:
        return models.model_dir(name)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    except optional as missing:
        raise OpError("not_implemented", str(missing)) from None
    except models.ModelError as error:
        raise OpError("model_unavailable", str(error)) from None


# -- the separators' processes ---------------------------------------------------------------------


def _spawn(target: Callable[..., None], args: tuple, name: str) -> tuple[Any, Any]:
    """A child process running ``target(connection, *args)``; its end of a pipe and itself."""
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=target, args=(child, *args), name=name, daemon=True)
    process.start()
    child.close()
    return parent, process


def _serve(conn: Any, handle: Callable[..., Any]) -> None:
    """A child's loop: one call at a time, until ``stop`` or until the worker is gone."""
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message == "stop":
            return
        try:
            kind, value = "ok", handle(*message)
        except Exception as exc:  # noqa: BLE001 - one failed window, the process goes on
            say(traceback.format_exc().rstrip())
            kind, value = "error", f"{type(exc).__name__}: {exc}"
        try:
            conn.send((kind, value))
        except (EOFError, OSError):
            return


def _load_htdemucs(model_file: str) -> Any:
    from demucs.hf import load_safetensors_model

    model = load_safetensors_model(model_file)
    model.eval()
    return model


def _htdemucs_split(model: Any, samples: Any) -> tuple[Any, Any]:
    """Voice and rest of a ``(frames, 2)`` window, centred and scaled as the ``demucs``
    program does, then put back to the level of the window."""
    import numpy as np
    import torch
    from demucs.apply import apply_model

    wav = torch.from_numpy(np.ascontiguousarray(samples.T, dtype=np.float32))
    ref = wav.mean(0)
    mean = ref.mean()
    std = ref.std() + 1e-8
    with torch.no_grad():
        out = apply_model(model, ((wav - mean) / std)[None], shifts=0, split=True, overlap=0.25,
                          device="cuda")  # fmt: skip
    out = out[0].cpu() * std + mean
    sources = list(model.sources)
    vocals = sources.index("vocals")
    voice = out[vocals]
    rest = sum(out[i] for i in range(len(sources)) if i != vocals)
    return (voice.T.numpy().astype(np.float32), rest.T.numpy().astype(np.float32))


def _htdemucs_child(conn: Any, model_file: str) -> None:
    try:
        model = _load_htdemucs(model_file)
    except Exception:  # noqa: BLE001 - reported to the worker
        conn.send(("error", traceback.format_exc()))
        return
    if model.samplerate != SEPARATOR_RATE or model.audio_channels != CHANNELS:
        conn.send(("wrong_model", None))
        return
    conn.send(("ready", None))
    _serve(conn, lambda samples: _htdemucs_split(model, samples))


def _roformer_child(conn: Any, folder: str, work: str) -> None:
    sys.path.insert(0, os.environ["FULLCAST_SEPARATOR_ROFORMER"])
    # Only now, and in this process only: the option's folder holds library versions that the
    # worker's own process must never import.
    try:
        from audio_separator.separator import Separator

        separator = Separator(
            output_dir=work,
            model_file_dir=folder,
            normalization_threshold=1.0,
            amplification_threshold=0.0,
        )
        separator.load_model(model_filename=ROFORMER_FILE)
    except Exception:  # noqa: BLE001 - reported to the worker
        conn.send(("error", traceback.format_exc()))
        return
    conn.send(("ready", None))

    def split(source: str, names: dict) -> list[str]:
        return [str(name) for name in separator.separate(source, custom_output_names=names)]

    _serve(conn, split)


class _ChildSeparator:
    """A separator in a child process, which answers one window at a time."""

    peak_limit: float | None = None
    engine_name = ""

    def __init__(
        self, target: Callable[..., None], args: tuple, cancel: threading.Event | None = None
    ) -> None:
        """Start the child and wait for it to be ready. ``cancel`` set meanwhile (a stop or a
        pause of the worker, ``Worker.start_cancel``): the child is ended at once."""
        self._conn, self._process = _spawn(target, args, self.engine_name)
        self._lock = threading.Lock()  # one call at a time, from send to answer
        self._dead = False
        begun = time.monotonic()
        try:
            while not self._conn.poll(START_POLL):
                if cancel is not None and cancel.is_set():
                    self._kill()
                    raise OpError("failed", "the separator was stopped while it started")
                if not self._process.is_alive() and not self._conn.poll(0):
                    raise EOFError
                if time.monotonic() - begun > START_TIMEOUT:
                    self.stop()
                    raise OpError("failed", "the separator did not start in time")
            kind, detail = self._conn.recv()
        except OpError:
            raise
        except (EOFError, OSError):
            self.stop()
            raise OpError("failed", "the separator's process ended while starting") from None
        except Exception:  # noqa: BLE001 - a first answer that cannot be read
            say(traceback.format_exc().rstrip())
            self._kill()
            raise OpError("failed", START_FAILED) from None
        if kind == "wrong_model":
            self.stop()
            raise OpError("not_implemented", WRONG_MODEL)
        if kind != "ready":
            say(f"{self.engine_name}: did not start: {detail}")
            self.stop()
            raise OpError("failed", START_FAILED)

    @property
    def alive(self) -> bool:
        return not self._dead and self._process.is_alive()

    def _call(self, *message: Any) -> Any:
        with self._lock:
            if self._dead:
                raise RuntimeError(STOPPED)
            try:
                self._conn.send(message)
                kind, value = self._conn.recv()
            except (EOFError, OSError):
                self._dead = True
                raise RuntimeError(STOPPED) from None
            except Exception:  # noqa: BLE001 - an answer read whole but that cannot be
                # unpickled: the stream is still in step, but the child is stopped cleanly and
                # started again for the next window, to be safe
                say(traceback.format_exc().rstrip())
                self._dead = True
                raise RuntimeError("the separator's answer could not be read") from None
        if kind != "ok":
            raise RuntimeError(value)
        return value

    def stop(self) -> None:
        """End the child: a window in progress is given ``STOP_CALL_WAIT``, then the child is
        told to stop; one that does not end is killed. Stopping twice does nothing more."""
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
            say(f"{self.engine_name}: its process did not end once told to; killed")
            self._process.kill()
            self._process.join(KILL_JOIN)
        self._close()

    def _kill(self) -> None:
        """End the child at once (a start given up): the pipe first, so a child waiting on it
        ends too."""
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


class HtdemucsSeparator(_ChildSeparator):
    """The default separator: Demucs ``htdemucs``, from its weights file in the model folder.
    Same window, same separation (no random shift). A track over full scale is clipped when
    written."""

    peak_limit = None
    engine_name = SEPARATOR_ENGINES[0]

    def __init__(self, folder: str, cancel: threading.Event | None = None) -> None:
        super().__init__(_htdemucs_child, (os.path.join(folder, HTDEMUCS_FILE),), cancel)

    @staticmethod
    def check() -> str:
        """The model folder, once the image is known to have all it needs (or ``OpError``)."""
        if not library_present("demucs"):
            raise OpError("not_implemented", REBUILD)
        return model_folder("separator")

    def split(self, samples: Any, rate: int) -> tuple[Any, Any]:
        return tuple(self._call(samples))


class RoformerSeparator(_ChildSeparator):
    """The optional separator (BS-Roformer through ``audio_separator``), in its own process,
    given files. A track that would go over full scale is brought to 1.0 for the whole window."""

    peak_limit = 1.0
    engine_name = SEPARATOR_ENGINES[1]

    def __init__(self, folder: str, cancel: threading.Event | None = None) -> None:
        self._work = tempfile.mkdtemp(prefix="fullcast-separator-")
        try:
            super().__init__(_roformer_child, (folder, self._work), cancel)
        except BaseException:
            shutil.rmtree(self._work, ignore_errors=True)
            raise

    @staticmethod
    def check() -> str:
        folder = model_folder("separator_roformer")
        code = os.environ.get(ROFORMER_VARIABLE)
        if not code or not os.path.isdir(code):
            raise OpError("not_implemented", REBUILD)
        if not library_present("audio_separator", code):
            raise OpError("not_implemented", REBUILD)
        return folder

    def split(self, samples: Any, rate: int) -> tuple[Any, Any]:
        """The window as a 16-bit WAV in a new folder (removed afterwards, whatever happens),
        the two WAV files the child writes read back."""
        import numpy as np
        import soundfile

        item = Path(tempfile.mkdtemp(prefix="window-", dir=self._work))
        names = {"Vocals": f"{item.name}-voice", "Instrumental": f"{item.name}-rest"}
        produced: list[Path] = []
        try:
            source = item / "mix.wav"
            soundfile.write(str(source), np.clip(samples, -1.0, 1.0), rate, subtype="PCM_16")
            produced = [Path(self._work) / name for name in self._call(str(source), names)]
            tracks = {}
            for role, name in names.items():
                (path,) = [p for p in produced if p.stem == name]
                tracks[role], _ = soundfile.read(str(path), dtype="float32", always_2d=True)
            return tracks["Vocals"], tracks["Instrumental"]
        finally:
            shutil.rmtree(item, ignore_errors=True)
            for path in produced:
                path.unlink(missing_ok=True)

    def stop(self) -> None:
        super().stop()
        shutil.rmtree(self._work, ignore_errors=True)


ENGINES: dict[str, type[_ChildSeparator]] = {
    "htdemucs": HtdemucsSeparator,
    "roformer": RoformerSeparator,
}


def stop_other_engines(worker: Any, keep: str) -> None:
    """Stop every engine of the worker's model ops but ``keep``: the separators, the check
    models (transcription, embeddings), the synthesis engine, the emotion model and the
    instruments model. One model on the card at a time; the probe of ``main.probe`` has no
    name and stays until ``release``."""
    from fullcast.worker.checks import ENGINE_NAME as CHECKS
    from fullcast.worker.media_emotion import ENGINE_NAME as EMOTION
    from fullcast.worker.music_instruments import ENGINE_NAME as INSTRUMENTS
    from fullcast.worker.synthesis import ENGINE_NAME as SYNTHESIS

    for name in (*SEPARATOR_ENGINES, CHECKS, SYNTHESIS, EMOTION, INSTRUMENTS):
        if name != keep:
            worker.stop_engine(name)


def _launch(ctx: Any, adapter: type[_ChildSeparator], folder: str, done: int, total: int) -> Any:
    """The running separator, started (the other engines stopped first) if there is none or
    it died; a stop of the worker while it starts makes the start give up."""
    name = adapter.engine_name
    stop_other_engines(ctx.worker, name)
    ctx.progress(done, total, "loading")

    def start() -> Any:
        cancel = getattr(ctx.worker, "start_cancel", None)
        return adapter(folder, cancel=cancel(name) if cancel is not None else None)

    return ctx.worker.engine(name, start)


# -- the op ----------------------------------------------------------------------------------------


def _fit(track: Any, frames: int, what: str) -> Any:
    """``track`` cut or completed with zeros to ``frames``; a ``str`` (numbers only) when it
    is not a two-channel track within ``LENGTH_TOLERANCE`` of that length."""
    import numpy as np

    array = np.asarray(track, dtype=np.float32)
    if array.ndim != 2 or array.shape[1] != CHANNELS:
        return f"the {what} has shape {tuple(array.shape)}, ({frames}, {CHANNELS}) expected"
    if abs(len(array) - frames) > round(LENGTH_TOLERANCE * SEPARATOR_RATE):
        return f"the {what} has {len(array)} frames, {frames} expected"
    if len(array) >= frames:
        return array[:frames]
    return np.concatenate([array, np.zeros((frames - len(array), CHANNELS), np.float32)])


def _over(track: Any, peak_limit: float | None) -> bool:
    """Whether a track went over full scale: brought down to ``peak_limit`` by the separator,
    or, without one, past 1.0 (then clipped when written)."""
    import numpy as np

    from fullcast.worker.media_math import at_limit

    if peak_limit is not None:
        return at_limit(track, peak_limit)
    return bool(track.size) and float(np.max(np.abs(track))) > 1.0


def _temporary(output: Path) -> Path:
    return output.with_name(f"{output.stem}.part{output.suffix}")


def separate(
    ctx: Any,
    params: Any,
    *,
    engine: Any = None,
    read: Reader | None = None,
    write: Writer | None = None,
) -> None:
    import numpy as np

    from fullcast.worker.media_math import db

    if params.separator not in SEPARATORS:
        raise OpError("bad_request", f"unknown separator {params.separator!r}")
    read = read or read_window
    write = write or write_flac
    total = len(params.items)
    own = engine is None and total > 0  # the op starts its separator (and restarts it)
    if own:
        adapter = ENGINES[params.separator]
        folder = adapter.check()  # every refusal before any item and any process
        engine = _launch(ctx, adapter, folder, 0, total)
    restarts = 0
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        outputs = {"voice": ctx.resolve(item.voice), "rest": ctx.resolve(item.rest)}
        outside = [name for name, path in outputs.items() if not _inside(ctx, path)]
        if outside:
            ctx.item_error(item.id, "bad_request", f"the {outside[0]} file is outside the project")
            continue
        frames = int(round((item.end - item.start) * SEPARATOR_RATE))
        if frames <= 0:
            ctx.item_error(item.id, "bad_request", f"an empty window: {item.start}-{item.end} s")
            continue
        if own and not engine.alive:  # it died on an earlier window: a new one for this one
            if restarts >= RESTARTS:
                ctx.item_error(item.id, "failed", "the separator stopped too often in this request")
                continue
            restarts += 1
            try:
                engine = _launch(ctx, adapter, folder, done, total)
            except OpError as exc:
                ctx.item_error(item.id, "failed", exc.message)
                continue
            except Exception:  # noqa: BLE001 - a process that cannot start (OSError...)
                say(traceback.format_exc().rstrip())
                ctx.item_error(item.id, "failed", RESTART_FAILED)
                continue
        try:
            mix = _fit(read(source, item.start, item.end), frames, "window read")
            if isinstance(mix, str):
                ctx.item_error(item.id, "failed", mix)
                continue
            if float(np.std(mix)) == 0.0:
                voice = rest = np.zeros((frames, CHANNELS), np.float32)
            else:
                voice, rest = engine.split(mix, SEPARATOR_RATE)
                voice, rest = _fit(voice, frames, "voice"), _fit(rest, frames, "rest")
                bad = [track for track in (voice, rest) if isinstance(track, str)]
                if bad:
                    ctx.item_error(item.id, "failed", bad[0])
                    continue
        except Exception as exc:  # noqa: BLE001 - one window that cannot be read or split
            ctx.item_error(item.id, "failed", f"cannot separate: {type(exc).__name__}: {exc}")
            continue
        limited = []
        if engine.peak_limit is not None and float(np.max(np.abs(mix))) > 1.0:
            limited.append("mix")  # clipped in the 16-bit file the separator was given
        limited += [name for name, track in (("voice", voice), ("rest", rest))
                    if _over(track, engine.peak_limit)]  # fmt: skip
        mono = np.clip(voice.mean(axis=1), -1.0, 1.0)
        stereo = np.clip(rest, -1.0, 1.0)
        outcome = _write_both(outputs, {"voice": mono, "rest": stereo}, write)
        if outcome:
            ctx.item_error(item.id, "failed", outcome)
            continue
        ctx.result(
            item.id,
            Separated(
                voice=item.voice,
                rest=item.rest,
                seconds=round(frames / SEPARATOR_RATE, 3),
                rate=SEPARATOR_RATE,
                mix_db=round(db(mix), 2),
                voice_db=round(db(mono), 2),
                rest_db=round(db(stereo), 2),
                limited=tuple(limited),
            ),
        )
    ctx.progress(total, total)


def _inside(ctx: Any, path: Path) -> bool:
    return path.resolve().is_relative_to(Path(ctx.worker.root).resolve())


def _write_both(outputs: dict[str, Path], tracks: dict[str, Any], write: Writer) -> str:
    """Both tracks written under temporary names, then renamed; "" or the error message. After
    a failure neither final name exists (not even from an earlier pass: the item failed, the
    next pass makes the pair again); a file that cannot be removed is only said in the log."""
    temporaries = {name: _temporary(path) for name, path in outputs.items()}
    try:
        for name, path in outputs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            write(temporaries[name], tracks[name], SEPARATOR_RATE)
        for name, path in outputs.items():
            os.replace(temporaries[name], path)
    except Exception as exc:  # noqa: BLE001 - a track that cannot be written
        _remove(outputs.values())
        return f"cannot write the tracks: {type(exc).__name__}: {exc}"
    finally:
        _remove(temporaries.values())
    return ""


def _remove(paths: Any) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            say(f"separate: cannot remove a file: {type(exc).__name__}")
