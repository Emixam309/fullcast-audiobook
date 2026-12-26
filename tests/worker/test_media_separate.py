"""The separate op: a voice and a rest for one bounded window of a recording, with fake
separators, a fake reader and a fake writer (no separator library runs here)."""

import ast
import io
import json
import multiprocessing
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from fullcast.worker import media_separate, models
from fullcast.worker.main import Channel, OpError, RequestContext, Worker, default_handlers
from fullcast.worker.media_math import db
from fullcast.worker.protocol import (
    ERROR_CODES,
    OPS,
    SEPARATOR_RATE,
    SEPARATORS,
    Separated,
    SeparateItem,
    SeparateParams,
    from_dict,
    to_dict,
)

RATE = SEPARATOR_RATE
SECRET = "zz-hidden-title"
REBUILD = ("rebuild", "(docs/developing/engine.md, section 4)")


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def context(root: Path, cancel_after: int | None = None):
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    if cancel_after is not None:
        sent = ctx.result

        def result(item, data):
            sent(item, data)
            if ctx.count >= cancel_after:
                ctx.cancel.set()

        ctx.result = result
    return ctx, sink


def of(sink: Sink, kind: str) -> list[dict]:
    return [m for m in sink.messages() if m["type"] == kind]


def stereo(seconds: float, left: float = 0.5, right: float = 0.25) -> np.ndarray:
    """Two tones of peaks ``left`` and ``right``."""
    t = np.arange(round(seconds * RATE)) / RATE
    return np.stack(
        [left * np.sin(2 * np.pi * 220 * t), right * np.sin(2 * np.pi * 330 * t + 0.3)], 1
    ).astype(np.float32)


class Reader:
    """A recording per file name; gives the window asked, records each read."""

    def __init__(self, root: Path, recordings: dict[str, np.ndarray]):
        self.recordings, self.calls = recordings, []
        for name in recordings:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"x")

    def __call__(self, path, start, end):
        self.calls.append((path.name, start, end))
        whole = self.recordings[path.name]
        return whole[round(start * RATE) : round(end * RATE)]


class Writer:
    def __init__(self):
        self.written = {}

    def __call__(self, path, array, rate):
        path.write_bytes(b"fLaC")
        self.written[path.name] = (np.array(array), rate)


class LeftRight:
    """A separator: the voice is the left channel, the rest the right one (each on both
    channels); ``short`` frames fewer than it was given; ``scale`` multiplies its tracks."""

    def __init__(self, peak_limit=None, short=0, scale=1.0):
        self.peak_limit, self.short, self.scale, self.calls = peak_limit, short, scale, 0

    def split(self, samples, rate):
        assert samples.dtype == np.float32 and samples.shape[1] == 2 and rate == RATE
        self.calls += 1
        n = len(samples) - self.short
        voice = np.repeat(samples[:n, :1], 2, axis=1) * self.scale
        rest = np.repeat(samples[:n, 1:], 2, axis=1) * self.scale
        return voice, rest


def item(n: int = 0, source: str = "mix.flac", start: float = 2.0, end: float = 5.0):
    return SeparateItem(f"s{n}", source, start, end, f"build/voice-{n}.flac",
                        f"build/rest-{n}.flac")  # fmt: skip


def run(tmp_path, items, engine, recordings=None, separator="htdemucs", cancel_after=None):
    ctx, sink = context(tmp_path, cancel_after)
    reader = Reader(tmp_path, recordings if recordings is not None else {"mix.flac": stereo(8)})
    writer = Writer()
    params = SeparateParams(tuple(items), separator)
    media_separate.separate(ctx, params, engine=engine, read=reader, write=writer)
    return sink, reader, writer


def result_of(sink) -> Separated:
    (result,) = of(sink, "result")
    return from_dict(Separated, result["data"])


# -- protocol -------------------------------------------------------------------------------------


def test_the_two_ops_need_the_gpu_and_have_handlers():
    assert SEPARATORS == ("htdemucs", "roformer") and SEPARATOR_RATE == 44100
    assert "model_unavailable" in ERROR_CODES and "not_implemented" in ERROR_CODES
    for name in ("separate", "media_transcribe"):
        assert OPS[name].gpu and name in default_handlers()
    params = SeparateParams((item(0), item(1)), "roformer")
    assert [OPS["separate"].key(i) for i in OPS["separate"].items(params)] == ["s0", "s1"]
    assert from_dict(SeparateParams, json.loads(json.dumps(to_dict(params)))) == params
    done = Separated("v", "r", 3.0, RATE, -20.0, -22.0, -30.0, ("voice",))
    assert from_dict(Separated, json.loads(json.dumps(to_dict(done)))) == done
    assert OpError("model_unavailable", "x").code == "model_unavailable"


# -- one window ---------------------------------------------------------------------------------


def test_only_the_window_is_read_and_the_voice_is_mono_and_the_rest_stereo(tmp_path):
    whole = stereo(8)
    sink, reader, writer = run(tmp_path, [item()], LeftRight(), {"mix.flac": whole})
    assert reader.calls == [("mix.flac", 2.0, 5.0)]
    voice, rate = writer.written["voice-0.part.flac"]
    rest, _ = writer.written["rest-0.part.flac"]
    window = whole[2 * RATE : 5 * RATE]
    assert rate == RATE and voice.shape == (3 * RATE,) and rest.shape == (3 * RATE, 2)
    assert np.allclose(voice, window[:, 0]) and np.allclose(rest[:, 1], window[:, 1])
    data = result_of(sink)
    assert (data.voice, data.rest, data.seconds, data.rate) == (
        "build/voice-0.flac", "build/rest-0.flac", 3.0, RATE)  # fmt: skip
    assert data.mix_db == pytest.approx(db(window), abs=0.01)
    assert data.voice_db == pytest.approx(db(window[:, 0]), abs=0.01)
    assert data.rest_db == pytest.approx(db(np.repeat(window[:, 1:], 2, 1)), abs=0.01)
    assert data.limited == ()
    assert (tmp_path / "build/voice-0.flac").is_file()
    assert (tmp_path / "build/rest-0.flac").is_file()
    assert not list((tmp_path / "build").glob("*.part*"))


def test_a_missing_source_fails_its_item_alone_with_one_progress_per_item(tmp_path):
    items = [item(0, source="gone.flac"), item(1)]
    sink, _, writer = run(tmp_path, items, LeftRight())
    (error,) = of(sink, "item_error")
    assert error["item"] == "s0" and error["code"] == "missing_file"
    assert [m["item"] for m in of(sink, "result")] == ["s1"]
    working = [m for m in of(sink, "progress") if m["phase"] == "working"]
    assert [m["done"] for m in working] == [0, 1, 2]
    assert set(writer.written) == {"voice-1.part.flac", "rest-1.part.flac"}


def test_it_stops_between_two_items_when_cancelled(tmp_path):
    sink, reader, _ = run(tmp_path, [item(0), item(1)], LeftRight(), cancel_after=1)
    assert len(of(sink, "result")) == 1 and len(reader.calls) == 1


def test_a_window_of_digital_silence_never_reaches_the_separator(tmp_path):
    engine = LeftRight()
    silence = {"mix.flac": np.zeros((8 * RATE, 2), np.float32)}
    sink, _, writer = run(tmp_path, [item()], engine, silence)
    assert engine.calls == 0
    assert not writer.written["voice-0.part.flac"][0].any()
    data = result_of(sink)
    assert data.mix_db == data.voice_db == data.rest_db == -100.0


def test_a_track_two_seconds_short_fails_the_item_and_one_frame_short_is_completed(tmp_path):
    sink, _, writer = run(tmp_path, [item(0, source=f"{SECRET}.flac")], LeftRight(short=2 * RATE),
                          {f"{SECRET}.flac": stereo(8)})  # fmt: skip
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed" and SECRET not in error["message"]
    assert str(3 * RATE) in error["message"] and str(RATE) in error["message"]
    assert writer.written == {} and not (tmp_path / "build").exists()
    sink, _, writer = run(tmp_path, [item()], LeftRight(short=1))
    voice, _ = writer.written["voice-0.part.flac"]
    assert len(voice) == 3 * RATE and voice[-1] == 0.0
    assert result_of(sink).seconds == 3.0


def test_a_window_read_too_short_fails_with_numbers_only(tmp_path):
    sink, _, writer = run(tmp_path, [item(0, source=f"{SECRET}.flac", end=12.0)], LeftRight(),
                          {f"{SECRET}.flac": stereo(8)})  # fmt: skip
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed" and SECRET not in error["message"]
    assert any(ch.isdigit() for ch in error["message"]) and writer.written == {}


def test_with_a_peak_limit_a_track_at_full_scale_is_limited_and_one_at_half_is_not(tmp_path):
    recording = {"mix.flac": stereo(8, left=1.0, right=0.5)}
    sink, _, _ = run(tmp_path, [item()], LeftRight(peak_limit=1.0), recording)
    assert result_of(sink).limited == ("voice",)


def test_without_a_peak_limit_a_track_over_full_scale_is_clipped_and_limited(tmp_path):
    recording = {"mix.flac": stereo(8, left=1.2, right=0.99)}
    sink, _, writer = run(tmp_path, [item()], LeftRight(), recording)
    assert result_of(sink).limited == ("voice",)
    voice, _ = writer.written["voice-0.part.flac"]
    assert voice.max() == pytest.approx(1.0) and voice.min() >= -1.0


def test_with_a_peak_limit_a_window_read_over_full_scale_names_the_mix(tmp_path):
    recording = {"mix.flac": stereo(8, left=1.2, right=0.3)}
    sink, _, _ = run(tmp_path, [item()], LeftRight(peak_limit=1.0, scale=0.5), recording)
    assert result_of(sink).limited == ("mix",)


def test_an_unknown_separator_is_a_bad_request(tmp_path):
    with pytest.raises(OpError) as caught:
        run(tmp_path, [item()], LeftRight(), separator="other")
    assert caught.value.code == "bad_request"


# -- the four answers of model_dir, without an engine ---------------------------------------------


class Spawns:
    """Stands for the child process: runs its entry in a thread, records each start."""

    def __init__(self):
        self.started, self.threads = [], []

    def __call__(self, target, args, name):
        self.started.append(name)
        parent, child = multiprocessing.Pipe()

        def run():  # as a process: its end of the pipe closes when it ends, however it ends
            try:
                target(child, *args)
            except BaseException:  # noqa: BLE001 - a child that dies
                pass
            finally:
                child.close()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.threads.append(thread)
        return parent, SimpleNamespace(is_alive=thread.is_alive, join=thread.join,
                                       kill=lambda: None, pid=0)  # fmt: skip


@pytest.fixture
def engine_room(monkeypatch, tmp_path):
    """model_dir gives a folder, every library is there, the option's folder exists, and the
    child runs in a thread with a fake model."""
    spawns = Spawns()
    looked = []
    code = tmp_path / "option"
    code.mkdir()
    monkeypatch.setattr(models, "model_dir", lambda name: str(tmp_path / "models" / name))

    def present(name, folder=None):
        looked.append((name, folder))
        return True

    monkeypatch.setattr(media_separate, "library_present", present)
    monkeypatch.setattr(media_separate, "_spawn", spawns)
    model = SimpleNamespace(samplerate=RATE, audio_channels=2)
    monkeypatch.setattr(media_separate, "_load_htdemucs", lambda path: model)
    monkeypatch.setenv("FULLCAST_SEPARATOR_ROFORMER", str(code))
    return SimpleNamespace(spawns=spawns, looked=looked, code=code)


def refused(tmp_path, separator) -> tuple[OpError, Reader, Writer]:
    ctx, _ = context(tmp_path)
    reader, writer = Reader(tmp_path, {"mix.flac": stereo(8)}), Writer()
    with pytest.raises(OpError) as caught:
        media_separate.separate(ctx, SeparateParams((item(),), separator), read=reader,
                                write=writer)  # fmt: skip
    return caught.value, reader, writer


def nothing_done(engine_room, reader, writer, tmp_path):
    assert engine_room.spawns.started == [] and reader.calls == [] and writer.written == {}
    assert not (tmp_path / "build").exists()


@pytest.mark.parametrize("separator", SEPARATORS)
def test_a_name_the_registry_does_not_know_asks_to_rebuild_the_image(
    engine_room, monkeypatch, tmp_path, separator
):
    def unknown(name):
        raise KeyError(name)

    monkeypatch.setattr(models, "model_dir", unknown)
    error, reader, writer = refused(tmp_path, separator)
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)
    nothing_done(engine_room, reader, writer, tmp_path)


@pytest.mark.parametrize("separator", SEPARATORS)
def test_a_library_the_image_lacks_asks_to_rebuild_the_image(
    engine_room, monkeypatch, tmp_path, separator
):
    monkeypatch.setattr(media_separate, "library_present", lambda name, folder=None: False)
    error, reader, writer = refused(tmp_path, separator)
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)
    nothing_done(engine_room, reader, writer, tmp_path)


@pytest.mark.parametrize("separator", SEPARATORS)
def test_an_optional_layer_missing_gives_the_registry_line(
    engine_room, monkeypatch, tmp_path, separator
):
    class OptionalLayerMissing(models.ModelError):
        pass

    line = "the separator_roformer model needs an optional part: rebuild with --build-arg X=1"

    def missing(name):
        raise OptionalLayerMissing(line)

    monkeypatch.setattr(models, "OptionalLayerMissing", OptionalLayerMissing, raising=False)
    monkeypatch.setattr(models, "model_dir", missing)
    error, reader, writer = refused(tmp_path, separator)
    assert (error.code, error.message) == ("not_implemented", line)
    nothing_done(engine_room, reader, writer, tmp_path)


@pytest.mark.parametrize("separator", SEPARATORS)
@pytest.mark.parametrize("with_class", [True, False])
def test_any_other_model_error_is_model_unavailable_with_its_line(
    engine_room, monkeypatch, tmp_path, separator, with_class
):
    class OptionalLayerMissing(models.ModelError):
        pass

    if with_class:
        monkeypatch.setattr(models, "OptionalLayerMissing", OptionalLayerMissing, raising=False)
    else:
        monkeypatch.delattr(models, "OptionalLayerMissing", raising=False)
    line = "the separator model is not in the model cache and could not be downloaded"

    def unavailable(name):
        raise models.ModelError(line)

    monkeypatch.setattr(models, "model_dir", unavailable)
    error, reader, writer = refused(tmp_path, separator)
    assert (error.code, error.message) == ("model_unavailable", line)
    nothing_done(engine_room, reader, writer, tmp_path)


def test_without_the_option_folder_or_its_variable_roformer_asks_to_rebuild(
    engine_room, monkeypatch, tmp_path
):
    engine_room.code.rmdir()
    error, reader, writer = refused(tmp_path, "roformer")
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)
    monkeypatch.delenv("FULLCAST_SEPARATOR_ROFORMER")
    error, reader, writer = refused(tmp_path, "roformer")
    assert error.code == "not_implemented" and all(part in error.message for part in REBUILD)
    nothing_done(engine_room, reader, writer, tmp_path)


def test_the_option_library_is_looked_for_in_the_option_folder_only(engine_room, tmp_path):
    folder = media_separate.RoformerSeparator.check()
    assert folder == str(tmp_path / "models" / "separator_roformer")
    assert engine_room.looked == [("audio_separator", str(engine_room.code))]
    assert engine_room.spawns.started == []


@pytest.mark.parametrize(("rate", "channels"), [(48000, 2), (RATE, 1)])
def test_an_htdemucs_model_of_another_rate_or_channel_count_is_refused_before_any_item(
    engine_room, monkeypatch, tmp_path, rate, channels
):
    model = SimpleNamespace(samplerate=rate, audio_channels=channels)
    monkeypatch.setattr(media_separate, "_load_htdemucs", lambda path: model)
    error, reader, writer = refused(tmp_path, "htdemucs")
    assert error.code == "not_implemented"
    assert engine_room.spawns.started == ["separator-htdemucs"]
    assert reader.calls == [] and writer.written == {}


def test_a_key_error_raised_elsewhere_is_no_image_to_rebuild(engine_room, tmp_path):
    ctx, sink = context(tmp_path)
    (tmp_path / "mix.flac").write_bytes(b"x")

    def reader(path, start, end):
        raise KeyError("left")

    try:
        media_separate.separate(ctx, SeparateParams((item(),), "htdemucs"), read=reader,
                                write=Writer())  # fmt: skip
    finally:
        ctx.worker.stop_engines()
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed" and "rebuild" not in error["message"]
    assert engine_room.spawns.started == ["separator-htdemucs"]


# -- library_present looks, never imports ----------------------------------------------------------


def test_library_present_looks_without_importing(tmp_path):
    package = tmp_path / "zz_fake_separator_lib"
    package.mkdir()
    (package / "__init__.py").write_text("raise RuntimeError('imported')\n", encoding="utf-8")
    path, modules = list(sys.path), set(sys.modules)
    assert media_separate.library_present("json")
    assert not media_separate.library_present("zz_no_such_library_here")
    assert media_separate.library_present("zz_fake_separator_lib", str(tmp_path))
    assert sys.path == path and set(sys.modules) == modules
    assert "zz_fake_separator_lib" not in sys.modules


# -- the module's text ----------------------------------------------------------------------------

TREE = ast.parse(Path(media_separate.__file__).read_text(encoding="utf-8"))
OPTION_LIBRARIES = {"audio_separator", "rotary_embedding_torch", "beat_this"}


def calls_named(name: str) -> list[ast.Call]:
    def called(node: ast.Call) -> str:
        func = node.func
        return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")

    return [n for n in ast.walk(TREE) if isinstance(n, ast.Call) and called(n) == name]


def keywords(call: ast.Call) -> dict:
    return {k.arg: ast.literal_eval(k.value) for k in call.keywords
            if isinstance(k.value, ast.Constant)}  # fmt: skip


def child_entry() -> ast.FunctionDef:
    (entry,) = [n for n in ast.walk(TREE)
                if isinstance(n, ast.FunctionDef) and n.name == "_roformer_child"]  # fmt: skip
    return entry


def test_the_option_libraries_are_imported_only_in_the_option_child_after_its_path():
    entry = child_entry()
    inside = {id(n) for n in ast.walk(entry)}
    for node in ast.walk(TREE):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        if any(n.split(".")[0] in OPTION_LIBRARIES for n in names):
            assert id(node) in inside
    first = ast.unparse(entry.body[0])
    assert first == "sys.path.insert(0, os.environ['FULLCAST_SEPARATOR_ROFORMER'])"


def test_the_option_is_called_with_its_levelling_lifted_and_never_with_a_pitch_shift():
    (separator,) = calls_named("Separator")
    assert keywords(separator) == {"normalization_threshold": 1.0, "amplification_threshold": 0.0}
    for node in ast.walk(TREE):
        if isinstance(node, ast.keyword):
            assert node.arg not in ("pitch_shift", "mdxc_params")
    contexts = calls_named("get_context")
    assert contexts and all(ast.literal_eval(c.args[0]) == "spawn" for c in contexts)


def test_htdemucs_loads_its_weights_from_the_file_and_separates_without_random_shifts():
    assert not calls_named("get_model") and not calls_named("get_hf_model")
    assert calls_named("load_safetensors_model")
    (apply,) = calls_named("apply_model")
    assert keywords(apply)["shifts"] == 0 and keywords(apply)["device"] == "cuda"


def test_a_refusal_shows_only_a_written_text_or_the_registry_error():
    constants = {
        target.id
        for node in TREE.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    caught = {n.name for n in ast.walk(TREE) if isinstance(n, ast.ExceptHandler) and n.name}
    codes = ("not_implemented", "model_unavailable")
    refusals = [c for c in calls_named("OpError") if ast.literal_eval(c.args[0]) in codes]
    assert len(refusals) >= 4
    for call in refusals:
        text = call.args[1]
        if isinstance(text, ast.Constant):
            assert isinstance(text.value, str)
        elif isinstance(text, ast.Name):
            assert text.id in constants
        else:
            assert isinstance(text, ast.Call) and ast.unparse(text.func) == "str"
            (argument,) = text.args
            assert isinstance(argument, ast.Name) and argument.id in caught


# -- WorkerSession.separate, against the fake worker -----------------------------------------------

FAKE = Path(__file__).resolve().parent.parent / "fake_worker.py"


def open_session(project, tmp_path, scenario="", **kwargs):
    from fullcast.container import ProcessLauncher
    from fullcast.gpu import GpuLock
    from fullcast.session import Timings, WorkerSession

    timings = Timings(start_timeout=10, hang_timeout=5.0, load_timeout=5.0,
                      heartbeat_interval=0.2, worker_heartbeat_timeout=5, tick=0.02,
                      control_poll=0.02, release_timeout=5, shutdown_timeout=5,
                      status_interval=0)  # fmt: skip
    command = [sys.executable, str(FAKE), "--state", str(tmp_path / "state")]
    if scenario:
        command += ["--scenario", scenario]
    lock = GpuLock(tmp_path / "lock" / "gpu.lock", tmp_path / "lock" / "queue", poll=0.02,
                   ticket_ttl=5.0, touch_interval=0.05)  # fmt: skip
    return WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                         lock=lock, timings=timings, **kwargs)  # fmt: skip


def outside_private(project) -> str:
    private = project.build_dir / "private"
    return "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not path.is_relative_to(private)
    )


def test_the_session_sends_the_separator_and_takes_the_gpu(project, tmp_path):
    from fullcast.events import read_events

    media_items = tmp_path / "media_items"
    media_items.mkdir()
    (media_items / "mix.flac").write_bytes(b"x")
    items = [SeparateItem("s0", str(media_items / "mix.flac"), 0.0, 60.0, "build/media/v.flac",
                          "build/media/r.flac"),
             SeparateItem("s1", str(media_items / "gone.flac"), 0.0, 60.0, "build/media/v1.flac",
                          "build/media/r1.flac")]  # fmt: skip
    with open_session(project, tmp_path, outside=[media_items]) as session:
        results = {r.item: r for r in session.separate(items, separator="roformer")}
        assert session.lock.held
    assert isinstance(results["s0"].data, Separated) and results["s0"].data.rate == RATE
    assert results["s1"].error_code == "missing_file"
    assert (project.root / "build/media/v.flac").is_file()
    path = tmp_path / "state" / "requests.jsonl"
    (request,) = [json.loads(line) for line in path.read_text().splitlines()]
    assert request["op"] == "separate" and request["params"]["separator"] == "roformer"
    assert request["params"]["items"][0]["voice"] == "build/media/v.flac"
    assert "gpu_acquired" in {e["kind"] for e in read_events(project)}


def test_an_item_error_of_the_session_stays_out_of_every_output(project, tmp_path, capsys):
    media_items = tmp_path / "media_items"
    media_items.mkdir()
    (media_items / f"{SECRET}.flac").write_bytes(b"x")
    items = [SeparateItem("s0", str(media_items / f"{SECRET}.flac"), 0.0, 60.0,
                          "build/media/v.flac", "build/media/r.flac")]  # fmt: skip
    with open_session(project, tmp_path, f"item-error=s0,secret={SECRET}",
                      outside=[media_items]) as session:  # fmt: skip
        (result,) = session.separate(items, separator="htdemucs")
    assert SECRET in result.error  # given to the caller, never shown
    shown = capsys.readouterr()
    assert SECRET not in shown.out + shown.err
    assert SECRET not in outside_private(project)


# -- the separator's child, end to end (its entry in a thread) -------------------------------------


class Die(BaseException):
    """Ends the child's thread as a crash ends a process."""


def unreadable():
    raise ValueError("an answer that cannot be read back")


class Garbage:
    def __reduce__(self):
        return (unreadable, ())


class Plan:
    """A numpy stand-in for the htdemucs split: the voice is the left channel, the rest the
    right one; each window does what the next word says (``ok``, ``die``, ``garbage``)."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def __call__(self, model, samples):
        step = self.steps.pop(0) if self.steps else "ok"
        if step == "die":
            raise Die
        if step == "garbage":
            return Garbage()
        return np.repeat(samples[:, :1], 2, axis=1), np.repeat(samples[:, 1:], 2, axis=1)


def shared(tmp_path):
    sink = Sink()
    return Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


def through_child(worker, tmp_path, items, separator="htdemucs"):
    reader, writer = Reader(tmp_path, {"mix.flac": stereo(8)}), Writer()
    params = SeparateParams(tuple(items), separator)
    media_separate.separate(RequestContext(worker, "r1"), params, read=reader, write=writer)
    return writer


def outcomes(sink) -> dict:
    return {m["item"]: (m["type"], m.get("message", "")) for m in sink.messages()
            if m["type"] in ("result", "item_error")}  # fmt: skip


def test_a_window_goes_through_the_child_and_one_child_serves_two_requests(
    engine_room, monkeypatch, tmp_path
):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan())
    worker, sink = shared(tmp_path)
    try:
        writer = through_child(worker, tmp_path, [item(0)])
        through_child(worker, tmp_path, [item(1)])
    finally:
        worker.stop_engines()
    window = stereo(8)[2 * RATE : 5 * RATE]
    assert np.allclose(writer.written["voice-0.part.flac"][0], window[:, 0])
    assert [m["item"] for m in of(sink, "result")] == ["s0", "s1"]
    assert engine_room.spawns.started == ["separator-htdemucs"]


def test_release_stops_a_live_child(engine_room, monkeypatch, tmp_path):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan())
    worker, _ = shared(tmp_path)
    through_child(worker, tmp_path, [item(0)])
    (thread,) = engine_room.spawns.threads
    assert thread.is_alive()
    worker.stop_engines()
    thread.join(5)
    assert not thread.is_alive()


def test_a_child_that_dies_fails_its_window_and_the_next_one_starts_it_again(
    engine_room, monkeypatch, tmp_path
):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan("ok", "die", "ok"))
    worker, sink = shared(tmp_path)
    try:
        through_child(worker, tmp_path, [item(0), item(1), item(2)])
    finally:
        worker.stop_engines()
    done = outcomes(sink)
    assert done["s0"][0] == done["s2"][0] == "result"
    assert done["s1"] == ("item_error", "cannot separate: RuntimeError: " + media_separate.STOPPED)
    assert engine_room.spawns.started == ["separator-htdemucs"] * 2


def test_a_child_that_keeps_dying_is_started_again_twice_at_most(
    engine_room, monkeypatch, tmp_path
):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan(*["die"] * 9))
    worker, sink = shared(tmp_path)
    try:
        through_child(worker, tmp_path, [item(n) for n in range(4)])
    finally:
        worker.stop_engines()
    done = outcomes(sink)
    assert all(done[f"s{n}"][0] == "item_error" for n in range(4))
    assert "too often" in done["s3"][1] and "too often" not in done["s2"][1]
    assert len(engine_room.spawns.started) == 1 + media_separate.RESTARTS


def test_an_answer_that_cannot_be_read_fails_the_window_and_a_new_child_follows(
    engine_room, monkeypatch, tmp_path
):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan("garbage", "ok"))
    worker, sink = shared(tmp_path)
    try:
        through_child(worker, tmp_path, [item(0), item(1)])
    finally:
        worker.stop_engines()
    done = outcomes(sink)
    assert done["s0"][0] == "item_error" and "could not be read" in done["s0"][1]
    assert done["s1"][0] == "result"
    assert len(engine_room.spawns.started) == 2


def test_a_start_that_fails_gives_a_short_fixed_error(engine_room, monkeypatch, tmp_path):
    def broken(path):
        raise RuntimeError(f"{SECRET} a long trace")

    monkeypatch.setattr(media_separate, "_load_htdemucs", broken)
    error, reader, _ = refused(tmp_path, "htdemucs")
    assert (error.code, error.message) == ("failed", media_separate.START_FAILED)
    assert reader.calls == []


def test_a_stop_while_the_child_starts_makes_the_start_give_up(engine_room, monkeypatch, tmp_path):
    import time

    def slow(path):
        time.sleep(0.8)
        return SimpleNamespace(samplerate=RATE, audio_channels=2)

    monkeypatch.setattr(media_separate, "_load_htdemucs", slow)
    worker, _ = shared(tmp_path)
    timer = threading.Timer(0.15, worker.stop_engine, args=("separator-htdemucs",))
    timer.start()
    with pytest.raises(OpError) as caught:
        through_child(worker, tmp_path, [item(0)])
    timer.join()
    assert caught.value.code == "failed" and "while it started" in caught.value.message


def test_a_failed_pair_leaves_nothing_under_a_final_name(tmp_path):
    (tmp_path / "build/rest-0.flac").mkdir(parents=True)
    (tmp_path / "build/rest-0.flac/inside").write_bytes(b"x")  # the rest cannot be renamed
    sink, _, _ = run(tmp_path, [item()], LeftRight())
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed"
    assert not (tmp_path / "build/voice-0.flac").exists()
    assert not list((tmp_path / "build").glob("*.part*"))


# -- one model on the card at a time ---------------------------------------------------------------


class FakeModelEngine:
    """Stands for the check models' process (``checks.ModelEngine``)."""

    def __init__(self, factory=None, cancel=None):
        self.alive, self.calls = True, 0

    def transcribe(self, sound, language, **kwargs):
        from fullcast.quality.transcript import Transcript

        self.calls += 1
        return Transcript("", language)

    def stop(self):
        self.alive = False


def watch(worker) -> list:
    """For each engine started: its name and the engines alive at that moment."""
    seen = []
    original = worker.engine

    def engine(name, start, reuse=None):
        def watched():
            alive = sorted(n for n, e in worker._named.items() if getattr(e, "alive", True))
            seen.append((name, alive))
            return start()

        return original(name, watched, reuse)

    worker.engine = engine
    return seen


def transcribe_once(worker, tmp_path):
    from fullcast.quality.signal import Sound
    from fullcast.worker import media_speech
    from fullcast.worker.protocol import MediaTranscribeParams, TranscribeSlice

    (tmp_path / "voice.flac").write_bytes(b"x")
    params = MediaTranscribeParams((TranscribeSlice("t", "voice.flac", 0.0, 1.0, "t.json"),), "fr")

    def reader(path):
        return Sound(np.ones(16000, np.float32), 16000)

    media_speech.media_transcribe(RequestContext(worker, "rt"), params, reader=reader)


@pytest.fixture
def one_card(engine_room, monkeypatch):
    from fullcast.worker import checks

    monkeypatch.setattr(checks, "ModelEngine", FakeModelEngine)
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan())

    def fake_roformer(conn, folder, work):
        conn.send(("ready", None))
        media_separate._serve(conn, lambda *message: [])

    monkeypatch.setattr(media_separate, "_roformer_child", fake_roformer)
    return engine_room


def test_separation_then_transcription_never_share_the_card(one_card, tmp_path):
    worker, _ = shared(tmp_path)
    seen = watch(worker)
    try:
        through_child(worker, tmp_path, [item(0)])
        transcribe_once(worker, tmp_path)
    finally:
        worker.stop_engines()
    assert seen == [("separator-htdemucs", []), ("check-models", [])]


def test_transcription_then_separation_never_share_the_card(one_card, tmp_path):
    worker, _ = shared(tmp_path)
    seen = watch(worker)
    try:
        transcribe_once(worker, tmp_path)
        through_child(worker, tmp_path, [item(0)])
    finally:
        worker.stop_engines()
    assert seen == [("check-models", []), ("separator-htdemucs", [])]


def test_a_separator_never_starts_beside_the_synthesis_engine(one_card, tmp_path):
    worker, _ = shared(tmp_path)
    worker.engine("synthesis", lambda: FakeModelEngine())
    seen = watch(worker)
    try:
        through_child(worker, tmp_path, [item(0)])
    finally:
        worker.stop_engines()
    assert seen == [("separator-htdemucs", [])]


def test_changing_the_separator_stops_the_other_first(one_card, tmp_path):
    worker, _ = shared(tmp_path)
    seen = watch(worker)
    try:
        through_child(worker, tmp_path, [item(0)], "htdemucs")
        through_child(worker, tmp_path, [item(1)], "roformer")  # its window fails: no files
    finally:
        worker.stop_engines()
    assert seen == [("separator-htdemucs", []), ("separator-roformer", [])]


def test_windows_that_fail_on_a_live_child_cost_no_restart(engine_room, monkeypatch, tmp_path):
    steps = ["ok", "error"] * 4 + ["ok", "ok"]

    class Failing(Plan):
        def __call__(self, model, samples):
            if self.steps and self.steps[0] == "error":
                self.steps.pop(0)
                raise ValueError("this window only")
            return super().__call__(model, samples)

    monkeypatch.setattr(media_separate, "_htdemucs_split", Failing(*steps))
    worker, sink = shared(tmp_path)
    try:
        through_child(worker, tmp_path, [item(n) for n in range(10)])
    finally:
        worker.stop_engines()
    done = outcomes(sink)
    assert [k for k, v in done.items() if v[0] == "item_error"] == ["s1", "s3", "s5", "s7"]
    assert engine_room.spawns.started == ["separator-htdemucs"]


def test_a_restart_that_cannot_spawn_fails_its_item_and_counts(engine_room, monkeypatch, tmp_path):
    monkeypatch.setattr(media_separate, "_htdemucs_split", Plan("die", "ok"))
    spawns = engine_room.spawns
    calls = []

    def flaky(target, args, name):
        calls.append(name)
        if len(calls) == 2:
            raise OSError(f"{SECRET} cannot start a process")
        return spawns(target, args, name)

    monkeypatch.setattr(media_separate, "_spawn", flaky)
    worker, sink = shared(tmp_path)
    try:
        through_child(worker, tmp_path, [item(0), item(1), item(2)])
    finally:
        worker.stop_engines()
    done = outcomes(sink)
    assert done["s1"] == ("item_error", media_separate.RESTART_FAILED)
    assert done["s2"][0] == "result" and SECRET not in json.dumps(sink.messages())
    assert len(calls) == 3


def test_a_failed_pair_over_an_earlier_pair_leaves_neither_file(monkeypatch, tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    (build / "voice-0.flac").write_bytes(b"old")
    (build / "rest-0.flac").write_bytes(b"old")
    replace = media_separate.os.replace

    def failing(source, target):
        if Path(target).name == "rest-0.flac":
            raise OSError("cannot rename")
        replace(source, target)

    monkeypatch.setattr(media_separate.os, "replace", failing)
    sink, _, _ = run(tmp_path, [item()], LeftRight())
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed"
    assert not (build / "voice-0.flac").exists() and not (build / "rest-0.flac").exists()
    assert not list(build.glob("*.part*"))
