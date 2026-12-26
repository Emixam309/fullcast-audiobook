"""The ``music_beats`` op and its child process (the model is never loaded in a test)."""

from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import music_beats_child
import pytest

from fullcast.worker import music_beats
from fullcast.worker.main import Channel, OpError, RequestContext, Worker
from fullcast.worker.models import ModelError, OptionalLayerMissing
from fullcast.worker.protocol import OPS, MusicBeats, MusicBeatsItem, MusicBeatsParams, from_dict


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def weights(tmp_path: Path) -> Path:
    folder = tmp_path / "models" / "beats"
    folder.mkdir(parents=True)
    (folder / "final0.ckpt").write_bytes(b"weights")
    return folder


# -- checkpoint -------------------------------------------------------------------------------


def test_checkpoint_is_the_weights_file_of_the_folder_model_dir_gives(tmp_path):
    folder = weights(tmp_path)
    asked = []
    found = music_beats.checkpoint(lambda name: asked.append(name) or str(folder))
    assert found == folder / "final0.ckpt" and asked == ["beats"]


def test_a_name_absent_from_the_image_registry_asks_to_rebuild_the_image():
    def model_dir(name):
        raise KeyError(name)

    with pytest.raises(OpError) as caught:
        music_beats.checkpoint(model_dir)
    assert caught.value.code == "not_implemented"
    assert "rebuild the image" in caught.value.message
    assert caught.value.message.endswith("(docs/developing/engine.md, section 4)")


@pytest.mark.parametrize("kind", [ModelError, OptionalLayerMissing])
def test_a_model_error_goes_through_unchanged(kind):
    error = kind("the beats model: the file is not the pinned one")

    def model_dir(name):
        raise error

    with pytest.raises(kind) as caught:
        music_beats.checkpoint(model_dir)
    assert caught.value is error


def test_a_folder_without_the_weights_file_is_a_model_error(tmp_path):
    with pytest.raises(ModelError):
        music_beats.checkpoint(lambda name: str(tmp_path))


# -- the op with a fake engine ----------------------------------------------------------------


class FakeEngine:
    """Started by the op through the worker's engine registry; ``fail`` names files whose
    call raises ``ModelError``."""

    started: list[FakeEngine] = []

    def __init__(self, checkpoint, *, cancel=None, fail=(), beats=(0.0, 0.5, 1.0, 1.5, 2.0)):
        self.checkpoint, self.fail, self.beats = checkpoint, set(fail), list(beats)
        self.alive, self.calls = True, []
        FakeEngine.started.append(self)

    def track(self, path):
        self.calls.append(path.name)
        if path.name in self.fail:
            raise ModelError("the beats model stopped")
        return self.beats, self.beats[::4]

    def stop(self):
        self.alive = False


def run(tmp_path, items, *, model_dir=None, **engine):
    FakeEngine.started = []
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    folder = weights(tmp_path) if model_dir is None else None
    calls = []

    def given(name):
        calls.append(name)
        return str(folder) if model_dir is None else model_dir(name)

    music_beats.music_beats(
        RequestContext(worker, "r1"),
        MusicBeatsParams(tuple(items)),
        model_dir=given,
        engine=lambda c, cancel=None: FakeEngine(c, cancel=cancel, **engine),
    )
    results = {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}
    return results, calls


def decodings(tmp_path, *names):
    for name in names:
        path = tmp_path / "build/music/decoded" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fLaC")
    return [
        MusicBeatsItem(
            n.split(".")[0],
            f"build/music/decoded/{n}",
            f"build/music/beats/{n.split('.')[0]}.json",
            "a" * 64,
        )
        for n in names
    ]


def test_the_beats_file_is_written_and_model_dir_is_asked_once(tmp_path):
    items = decodings(tmp_path, "t0001.flac", "t0002.flac")
    results, calls = run(tmp_path, items)
    assert calls == ["beats"]
    assert len(FakeEngine.started) == 1
    assert FakeEngine.started[0].checkpoint.name == "final0.ckpt"
    data = from_dict(MusicBeats, results["t0001"]["data"])
    assert data == MusicBeats("build/music/beats/t0001.json", 5, 2, 120.0)
    written = json.loads((tmp_path / "build/music/beats/t0001.json").read_text("utf-8"))
    assert written == {"format": 1, "pcm_sha256": "a" * 64, "beats": [0.0, 0.5, 1.0, 1.5, 2.0],
                       "downbeats": [0.0, 2.0], "bpm": 120.0}  # fmt: skip


def test_no_beat_found_writes_empty_lists_and_no_tempo(tmp_path):
    items = decodings(tmp_path, "t0001.flac")
    run(tmp_path, items, beats=())
    written = json.loads((tmp_path / "build/music/beats/t0001.json").read_text("utf-8"))
    assert written == {"format": 1, "pcm_sha256": "a" * 64, "beats": [], "downbeats": [],
                       "bpm": 0.0}  # fmt: skip


def test_without_the_name_in_the_registry_no_engine_starts(tmp_path):
    items = decodings(tmp_path, "t0001.flac")

    def model_dir(name):
        raise KeyError(name)

    with pytest.raises(OpError) as caught:
        run(tmp_path, items, model_dir=model_dir)
    assert caught.value.code == "not_implemented"
    assert FakeEngine.started == []


def test_a_failed_call_fails_its_item_and_the_next_gets_a_new_engine(tmp_path):
    items = decodings(tmp_path, "t0001.flac", "t0002.flac")
    results, _ = run(tmp_path, items, fail={"t0001.flac"})
    assert results["t0001"]["type"] == "item_error" and results["t0001"]["code"] == "failed"
    assert results["t0002"]["type"] == "result"
    first, second = FakeEngine.started
    assert first.calls == ["t0001.flac"] and not first.alive
    assert second.calls == ["t0002.flac"]


def test_the_op_needs_the_gpu_and_the_analysis_does_not():
    assert OPS["music_beats"].gpu is True
    assert OPS["music_analyze"].gpu is False


# -- the child process ------------------------------------------------------------------------


def test_the_engine_starts_its_child_gives_it_the_weights_path_and_stops(tmp_path):
    path = weights(tmp_path) / "final0.ckpt"
    engine = music_beats.BeatsEngine(path, device="cpu", serve=music_beats_child.serve)
    try:
        assert engine.alive
        assert engine.track(tmp_path / "t0001.flac") == ([0.0, 0.5, 1.0, 1.5], [0.0])
    finally:
        engine.stop()
    assert not engine.alive
    loaded = json.loads(Path(f"{path}.loaded").read_text("utf-8"))
    assert loaded["checkpoint"] == str(path) and loaded["device"] == "cpu"
    assert loaded["pid"] != os.getpid()  # loaded in the child, never in this process


def test_a_child_that_dies_gives_a_model_error(tmp_path):
    path = weights(tmp_path) / "final0.ckpt"
    engine = music_beats.BeatsEngine(path, serve=music_beats_child.dying)
    with pytest.raises(ModelError):
        engine.track(tmp_path / "t0001.flac")
    assert not engine.alive
    engine.stop()


def test_a_start_cancelled_kills_the_child(tmp_path):
    path = weights(tmp_path) / "final0.ckpt"
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    with pytest.raises(ModelError, match="stopped while it started"):
        music_beats.BeatsEngine(path, serve=music_beats_child.slow, cancel=cancel)


def test_no_model_is_loaded_in_the_worker_process():
    code = ("import sys, fullcast.worker.music_beats, fullcast.worker.music_analyze; "
            "print(sorted(m for m in ('torch', 'beat_this') if m in sys.modules))")  # fmt: skip
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          check=True)  # fmt: skip
    assert done.stdout.strip() == "[]"
    tree = ast.parse(Path(music_beats.__file__).read_text("utf-8"))
    importing = []
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef):
            for node in ast.walk(function):
                if isinstance(node, ast.Import | ast.ImportFrom):
                    names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    if any(n.startswith("beat_this") for n in names):
                        importing.append(function.name)
    top = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    assert not any("beat_this" in ast.dump(n) for n in top)
    assert importing == ["serve_beats"]
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", getattr(n.func, "id", "")) == "Audio2Beats"]  # fmt: skip
    (call,) = calls
    given = {k.arg: k.value for k in call.keywords}
    assert isinstance(given["checkpoint_path"], ast.Name)
    assert given["float16"].value is False and given["dbn"].value is False
