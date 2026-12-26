"""The ``music_structure`` op (the structure model is never loaded in a test)."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fullcast.worker import models, music_structure
from fullcast.worker.main import Channel, OpError, RequestContext, Worker
from fullcast.worker.models import ModelError
from fullcast.worker.protocol import (
    OPS,
    MusicStructured,
    MusicStructureItem,
    MusicStructureParams,
    from_dict,
)

DOCKER = Path(__file__).resolve().parents[2] / "docker"
REVISION = "a" * 40


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def model_folders(tmp_path):
    structure = tmp_path / "models" / "snapshots" / REVISION
    separator = tmp_path / "models" / "htdemucs"
    structure.mkdir(parents=True)
    separator.mkdir(parents=True)
    (separator / music_structure.SEPARATOR_FILE).write_bytes(b"weights")
    return {"structure": str(structure), "separator": str(separator)}


class FakeEngine:
    started: list = []

    def __init__(self, folder, separator, *, cancel=None, fail=()):
        self.folder, self.separator, self.fail = folder, separator, set(fail)
        self.alive, self.calls = True, []
        FakeEngine.started.append(self)

    def measure(self, path):
        self.calls.append(path.name)
        if path.name in self.fail:
            raise ModelError("the structure model stopped")
        return {"bpm": 100.0, "beats": [0.0, 0.6, 1.2, 1.8, 2.4], "downbeats": [0.0, 2.4],
                "segments": [(0.0, 1.0, "intro"), (1.0, 2.5, "chorus")]}  # fmt: skip

    def stop(self):
        self.alive = False


def run(tmp_path, items, *, model_dir=None, **engine):
    FakeEngine.started = []
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    given = model_dir or model_folders(tmp_path).__getitem__
    music_structure.music_structure(
        RequestContext(worker, "r1"), MusicStructureParams(tuple(items)), model_dir=given,
        engine=lambda f, s, cancel=None: FakeEngine(f, s, cancel=cancel, **engine),
    )  # fmt: skip
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def decodings(tmp_path, *names):
    items = []
    for name in names:
        path = tmp_path / "build/music/decoded" / f"{name}.flac"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fLaC")
        source, output = f"build/music/decoded/{name}.flac", f"build/music/structure/{name}.json"
        items.append(MusicStructureItem(name, source, output, "b" * 64))
    return items


def test_the_structure_file_is_written_in_samples_with_the_model_and_its_revision(tmp_path):
    results = run(tmp_path, decodings(tmp_path, "t0001"))
    data = from_dict(MusicStructured, results["t0001"]["data"])
    assert data == MusicStructured("build/music/structure/t0001.json", 100.0, 5, 2, 2)
    written = json.loads((tmp_path / "build/music/structure/t0001.json").read_text("utf-8"))
    assert written == {
        "format": 1, "track": "t0001", "pcm_sha256": "b" * 64,
        "model": {"name": "harmonix-all", "revision": REVISION}, "bpm": 100.0,
        "beats": [0, 28800, 57600, 86400, 115200], "downbeats": [0, 115200],
        "segments": [{"start": 0, "end": 48000, "label": "intro"},
                     {"start": 48000, "end": 120000, "label": "chorus"}],
    }  # fmt: skip
    (engine,) = FakeEngine.started
    assert engine.separator.endswith("htdemucs")  # the image's own pinned HTDemucs


def test_a_failed_call_fails_its_item_and_the_next_gets_a_new_engine(tmp_path):
    results = run(tmp_path, decodings(tmp_path, "t0001", "t0002"), fail={"t0001.flac"})
    assert results["t0001"]["code"] == "failed" and results["t0002"]["type"] == "result"
    first, second = FakeEngine.started
    assert not first.alive and second.calls == ["t0002.flac"]


def test_an_image_without_the_layer_or_the_name_answers_not_implemented(tmp_path):
    def missing(name):
        raise models.OptionalLayerMissing("rebuild the image with --build-arg STRUCTURE_MODEL=1")

    def unknown(name):
        raise KeyError(name)

    for model_dir, said in ((missing, "STRUCTURE_MODEL=1"), (unknown, "section 4")):
        with pytest.raises(OpError) as caught:
            run(tmp_path, decodings(tmp_path, "t0001"), model_dir=model_dir)
        assert caught.value.code == "not_implemented" and said in caught.value.message
        assert FakeEngine.started == []


def test_another_model_error_goes_through_unchanged(tmp_path):
    error = ModelError("the structure model: a file is not the pinned one")

    def model_dir(name):
        raise error

    with pytest.raises(ModelError) as caught:
        run(tmp_path, decodings(tmp_path, "t0001"), model_dir=model_dir)
    assert caught.value is error


def test_the_op_needs_the_gpu():
    assert OPS["music_structure"].gpu is True


def test_model_dir_refuses_the_structure_model_without_its_layer(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "pinned_for_structure", DOCKER / "pinned_models.py"
    )
    pins = importlib.util.module_from_spec(spec)
    sys.modules["pinned_for_structure"] = pins
    spec.loader.exec_module(pins)
    if Path(pins.LAYERS["structure"].path).is_dir():
        pytest.skip("this machine has the optional layer")

    def refuse(*args, **kwargs):
        raise AssertionError("no download without the layer")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=refuse))
    monkeypatch.setattr(models, "_pins", lambda: pins)
    with pytest.raises(models.OptionalLayerMissing) as raised:
        models.model_dir("structure", tmp_path)
    said = str(raised.value)
    assert "--build-arg STRUCTURE_MODEL=1 (docs/developing/engine.md, section 4)" in said
    assert list(tmp_path.iterdir()) == []
    entry = pins.MODELS["structure"]
    assert entry.repo_id == "taejunkim/allinone" and len(entry.digests) == 8


def test_no_model_is_loaded_in_the_worker_process():
    code = ("import sys, fullcast.worker.music_structure; print(sorted(m for m in "
            "('torch', 'allin1_infer', 'demucs') if m in sys.modules))")  # fmt: skip
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          check=True)  # fmt: skip
    assert done.stdout.strip() == "[]"


# -- one separator per process ----------------------------------------------------------------

FAKES = {
    # the image's own demucs: the child must never import it (demucs_infer replaces it)
    "demucs/__init__.py": "note('image demucs')\n",
    "demucs/hf.py": "note('image demucs.hf')\n",
    "torch/__init__.py": "note('torch')\ndef set_float32_matmul_precision(value): pass\n",
    "demucs_infer/__init__.py": (
        "import sys\nnote('demucs_infer')\nsys.modules['demucs'] = sys.modules['demucs_infer']\n"
    ),
    "demucs_infer/safetensors.py": (
        "note('demucs_infer.safetensors')\n"
        "class Single:\n    sources = ['drums', 'bass', 'other', 'vocals']\n"
        "def load_safetensors_model(path):\n    note('load ' + path.replace(chr(92), '/'))\n"
        "    return Single()\n"
    ),
    "demucs_infer/apply.py": (
        "note('demucs_infer.apply')\n"
        "class BagOfModels:\n    def __init__(self, models):\n"
        "        note(f'bag of {len(models)}')\n        self.sources = models[0].sources\n"
        "    def to(self, device):\n        return self\n    def eval(self):\n        pass\n"
    ),
    "allin1_infer/__init__.py": "note('allin1_infer')\n",
    "allin1_infer/stems.py": "import demucs_infer\nnote('allin1_infer.stems')\n",
    "allin1_infer/helpers.py": "note('allin1_infer.helpers')\n",
    "allin1_infer/spectrogram.py": "note('allin1_infer.spectrogram')\n",
    "allin1_infer/models/__init__.py": "",
    "allin1_infer/models/loaders.py": (
        "note('allin1_infer.models.loaders')\n"
        "ENSEMBLE_MODELS = {'harmonix-all': [f'f{k}' for k in range(8)]}\n"
        "NAME_TO_FILE = {f'f{k}': f'fold{k}.pth' for k in range(8)}\n"
        "def _build_model_from_checkpoint(path, device):\n    return path\n"
    ),
    "allin1_infer/models/ensemble.py": (
        "note('allin1_infer.models.ensemble')\n"
        "class Ensemble:\n    def __init__(self, folds):\n        note(f'{len(folds)} folds')\n"
        "    def to(self, device):\n        return self\n    def eval(self):\n        pass\n"
    ),
}


def test_the_child_holds_demucs_infer_alone_and_loads_the_pinned_separator(tmp_path):
    layer = tmp_path / "layer"
    notes = tmp_path / "notes.txt"
    for name, body in FAKES.items():
        path = layer / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    code = (
        "import builtins, sys\n"
        f"builtins.note = lambda text: open({str(notes)!r}, 'a').write(text + '\\n')\n"
        "from fullcast.worker import music_structure as m\n"
        "m.load_models('/models/structure', '/models/htdemucs', sys.argv[1], 'cpu')\n"
    )
    subprocess.run([sys.executable, "-c", code, str(layer)], check=True)
    said = notes.read_text("utf-8").splitlines()
    assert not [line for line in said if line.startswith("image demucs")]
    loaded = [line for line in said if not line.startswith(("load", "bag", "8 folds"))]
    assert loaded == ["torch", "allin1_infer", "demucs_infer", "allin1_infer.stems",
                      "allin1_infer.helpers", "allin1_infer.spectrogram",
                      "allin1_infer.models.loaders", "allin1_infer.models.ensemble",
                      "demucs_infer.safetensors", "demucs_infer.apply"]  # fmt: skip
    assert "load /models/htdemucs/955717e8.safetensors" in said
    assert "bag of 1" in said and "8 folds" in said


def test_the_dockerfile_checks_the_child_s_imports_in_the_same_order():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    block = text[text.index('if [ "$STRUCTURE_MODEL" = "1" ]') :]
    block = block[: block.index("rm /tmp/requirements-structure.lock")]
    flat = block.replace("\\\n", "")
    names = flat[flat.index("names = (") + len("names = (") :]
    names = names[: names.index(")")]
    assert tuple(n.strip().strip("'") for n in names.split(",")) == music_structure.CHILD_IMPORTS
    assert "sys.modules['demucs'] is sys.modules['demucs_infer']" in flat
    assert "demucs.hf" not in flat and "import demucs" not in flat
