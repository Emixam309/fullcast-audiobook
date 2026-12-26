"""The ``music_structure`` op: beats, downbeats and labelled segments of a track by the structure
model (All-In-One, ``harmonix-all``), with the GPU.

The model needs an optional layer of the engine image (``STRUCTURE_MODEL=1``, its packages in
the folder ``$FULLCAST_STRUCTURE_MODEL``) and runs in a child process started with ``spawn``:
only that process puts the layer's folder on its search path and loads models. The worker
finds both model folders first (``models.model_dir``): the eight folds of ``harmonix-all``
(``structure``) and the image's own pinned HTDemucs (``separator``), which separates the track
into the four stems the model reads; nothing is downloaded by the model's package, and the
child runs without the network.

In the child, the analysis is the package's own default path (``allin1_infer.analyze``):
HTDemucs at its defaults on the decoding as it is (the package's ``_run_demucs_separation``,
overlap 0.25), each stem quantised to the mono 16-bit samples the package reads, the
spectrogram, the eight folds averaged, and the package's post-processing (beats, downbeats,
tempo, segments). The child holds one separator only, demucs_infer's (``CHILD_IMPORTS``).

``model_dir`` answers as for ``music_beats``: ``KeyError`` (an image from before this model)
and ``OptionalLayerMissing`` (an image built without the layer) both become
``not_implemented``, the second with the registry's line, which says how to build the image;
any other ``ModelError`` fails the request with its own line, unchanged.

Each item writes ``{"format": 1, "track", "pcm_sha256", "model": {"name", "revision"}, "bpm",
"beats", "downbeats", "segments": [{"start", "end", "label"}]}``, every instant in samples of
the decoding (48 kHz), segments in the order of the track. A call that fails fails its item
alone; the next item gets a new engine.
"""

from __future__ import annotations

import json
import os
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.music.analysis import to_samples
from fullcast.worker import models
from fullcast.worker.main import OpError
from fullcast.worker.models import ModelError
from fullcast.worker.music_beats import DEVICE, ChildEngine
from fullcast.worker.music_files import RATE, OutsideRoot, confined
from fullcast.worker.protocol import MusicStructured

STRUCTURE_MODEL = "structure"
SEPARATOR_MODEL = "separator"
SEPARATOR_FILE = "955717e8.safetensors"
MODEL_NAME = "harmonix-all"
ENGINE_NAME = "music-structure"
LAYER_VARIABLE = "FULLCAST_STRUCTURE_MODEL"
LAYER_DEFAULT = "/opt/fullcast/structure-model"
REBUILD = (
    "the structure model is not in this engine image: rebuild the image "
    "(docs/developing/engine.md, "
    "section 4)"
)
DEMUCS_OVERLAP = 0.25  # the package's default


def folders(model_dir: Callable[[str], str] = models.model_dir) -> tuple[str, str]:
    """The folders of the structure model and of the pinned HTDemucs."""
    optional = getattr(models, "OptionalLayerMissing", None)
    try:
        structure = model_dir(STRUCTURE_MODEL)
        separator = model_dir(SEPARATOR_MODEL)
    except KeyError:
        raise OpError("not_implemented", REBUILD) from None
    except ModelError as error:
        if optional is not None and isinstance(error, optional):
            raise OpError("not_implemented", str(error)) from None
        raise
    if not (Path(separator) / SEPARATOR_FILE).is_file():
        raise ModelError(f"the {SEPARATOR_MODEL} model folder has no {SEPARATOR_FILE}")
    return structure, separator


# The modules the child imports, in this order, all from the layer. Never the image's own
# demucs: demucs_infer, imported by allin1_infer, puts itself in its place in sys.modules as soon
# as it is imported (its compat.py), so that one process can hold only one of the two. The
# separator is therefore loaded and run by demucs_infer alone, from the image's pinned file.
# The Dockerfile's check of the layer imports the same modules in the same order.
CHILD_IMPORTS = (
    "torch",
    "allin1_infer.stems",
    "allin1_infer.helpers",
    "allin1_infer.spectrogram",
    "allin1_infer.models.loaders",
    "allin1_infer.models.ensemble",
    "demucs_infer.safetensors",
    "demucs_infer.apply",
)


def load_models(folder: str, separator: str, layer: str, device: str) -> tuple[Any, Any]:
    """In the child: the layer's folder first on the search path, then the pinned HTDemucs as
    the bag of one model the package's ``get_model("htdemucs")`` builds (its ``htdemucs.yaml``
    names that model alone, with no weights nor segment), and the eight folds, each loaded from
    its file. Nothing is downloaded."""
    import importlib
    import sys

    os.environ["HF_HUB_OFFLINE"] = "1"  # every file is given: never the network
    sys.path.insert(0, layer)
    found = {name: importlib.import_module(name) for name in CHILD_IMPORTS}
    if "cuda" in device:
        found["torch"].set_float32_matmul_precision("high")  # as the package's analyze does
    single = found["demucs_infer.safetensors"].load_safetensors_model(
        os.path.join(separator, SEPARATOR_FILE)
    )
    bag = found["demucs_infer.apply"].BagOfModels([single]).to(device)
    bag.eval()
    loaders = found["allin1_infer.models.loaders"]
    folds = [loaders._build_model_from_checkpoint(os.path.join(folder, loaders.NAME_TO_FILE[name]),
                                                  device)
             for name in loaders.ENSEMBLE_MODELS[MODEL_NAME]]  # fmt: skip
    ensemble = found["allin1_infer.models.ensemble"].Ensemble(folds).to(device)
    ensemble.eval()
    return bag, ensemble


def _measure(path: str, separator: Any, ensemble: Any, device: str) -> dict:
    """One track: the package's default analysis (``_run_demucs_separation``, the stems
    quantised as it reads them, the spectrogram, the folds, its post-processing)."""
    import tempfile

    import torch
    from allin1_infer.helpers import run_inference
    from allin1_infer.spectrogram import extract_spectrograms_from_arrays
    from allin1_infer.stems import _run_demucs_separation, quantize_stem_to_madmom_mono_int16

    sources, rate = _run_demucs_separation(separator, path, device, DEMUCS_OVERLAP, False)
    stems = {name: quantize_stem_to_madmom_mono_int16(sources[i])
             for i, name in enumerate(separator.sources)}  # fmt: skip
    key = Path(path)
    with tempfile.TemporaryDirectory(prefix="fullcast-structure-") as spec_dir:
        spec = extract_spectrograms_from_arrays({key: stems}, Path(spec_dir), {key: rate})
        with torch.no_grad():
            result = run_inference(path=key, spec_path=spec[key], model=ensemble, device=device,
                                   include_activations=False, include_embeddings=False)  # fmt: skip
    return {
        "bpm": float(result.bpm or 0),
        "beats": [float(t) for t in result.beats],
        "downbeats": [float(t) for t in result.downbeats],
        "segments": [(float(x.start), float(x.end), str(x.label)) for x in result.segments],
    }


def serve_structure(conn: Any, folder: str, separator: str, layer: str, device: str) -> None:
    """The child process: ``load_models``, then one decoding path at a time. Returns on
    ``stop`` or when the parent is gone."""
    try:
        model, ensemble = load_models(folder, separator, layer, device)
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
            kind, value = "ok", _measure(message, model, ensemble, device)
        except Exception as exc:  # noqa: BLE001 - one failed call, the engine goes on
            kind, value = "error", f"{type(exc).__name__}: {exc}"
        try:
            conn.send((kind, value))
        except (EOFError, OSError):
            return


class StructureEngine(ChildEngine):
    """The structure model in a child process."""

    def __init__(
        self,
        folder: str,
        separator: str,
        *,
        layer: str | None = None,
        device: str = DEVICE,
        serve: Callable[..., None] = serve_structure,
        start_timeout: float = 600.0,
        cancel: threading.Event | None = None,
    ) -> None:
        layer = layer or os.environ.get(LAYER_VARIABLE, LAYER_DEFAULT)
        super().__init__(serve, (folder, separator, layer, device), name=ENGINE_NAME,
                         what="structure model", start_timeout=start_timeout,
                         cancel=cancel)  # fmt: skip

    def measure(self, path: Path) -> dict:
        """``{bpm, beats, downbeats, segments: [(start, end, label)]}`` in seconds."""
        return self.call(str(path))


def document(item: Any, revision: str, found: dict) -> dict:
    """The structure file of ``item``, every instant in samples of the decoding."""
    segments = []
    for start, end, label in found["segments"]:
        a, b = round(start * RATE), round(end * RATE)
        if b > a >= 0:
            segments.append({"start": a, "end": b, "label": label})
    return {
        "format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256,
        "model": {"name": MODEL_NAME, "revision": revision}, "bpm": float(found["bpm"]),
        "beats": to_samples(found["beats"], RATE),
        "downbeats": to_samples(found["downbeats"], RATE), "segments": segments,
    }  # fmt: skip


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    partial.write_text(json.dumps(data), encoding="utf-8")
    os.replace(partial, path)


def music_structure(
    ctx: Any,
    params: Any,
    *,
    model_dir: Callable[[str], str] = models.model_dir,
    engine: Callable[..., Any] = StructureEngine,
) -> None:
    folder, separator = folders(model_dir)  # once per request, before any child starts
    revision = Path(folder).name  # the snapshot folder is named by its revision

    def start() -> Any:
        return engine(folder, separator, cancel=ctx.worker.start_cancel(ENGINE_NAME))

    total = len(params.items)
    current = None
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            source, output = confined(ctx, item.source), confined(ctx, item.output)
        except OutsideRoot:
            ctx.item_error(item.id, "bad_request", "path_outside")
            continue
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        if current is None or not current.alive:
            ctx.progress(done, total, "loading")
            current = ctx.worker.engine(ENGINE_NAME, start)
        try:
            found = current.measure(source)
        except ModelError as exc:  # this track only; a new engine for the next
            ctx.item_error(item.id, "failed", f"{item.id}: {exc}")
            ctx.worker.stop_engine(ENGINE_NAME)
            current = None
            continue
        data = document(item, revision, found)
        _write_json(output, data)
        ctx.result(item.id, MusicStructured(item.output, data["bpm"], len(data["beats"]),
                                            len(data["downbeats"]),
                                            len(data["segments"])))  # fmt: skip
    ctx.progress(total, total)
