"""model_dir serves each pinned entry only once its files are checked against their checksums."""

import errno
import fnmatch
import hashlib
import importlib.util
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from fullcast.worker import models
from fullcast.worker.models import ModelError

DOCKER = Path(__file__).resolve().parents[2] / "docker"
CHECKED = ("separator", "emotion", "emotion_encoder", "phonemes", "instruments")


@pytest.fixture(scope="module")
def real_pins():
    spec = importlib.util.spec_from_file_location(
        "pinned_models_for_model_dir", DOCKER / "pinned_models.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["pinned_models_for_model_dir"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


class NetworkReached(BaseException):
    """Raised by the network blocker: no ``except Exception`` of model_dir can swallow it."""


@pytest.fixture(autouse=True)
def no_network(real_pins, monkeypatch):
    """No test can reach a server: the registry loaded here opens nothing, the Hugging Face hub
    is a fake that refuses, and ``model_dir`` sees this registry unless a test gives its own."""

    def refuse(*args, **kwargs):
        raise NetworkReached(f"a test tried to reach a server: {args}")

    monkeypatch.setattr(real_pins, "OPEN", refuse)
    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=refuse, hf_hub_download=refuse),
    )
    monkeypatch.setattr(models, "_pins", lambda: real_pins)


class PinMismatch(Exception):
    """Named as the registry's own: model_dir knows it by its name."""


def snapshot_of(cache: Path, files) -> Path:
    snapshot = cache / "models--owner--weights" / "snapshots" / "rev"
    snapshot.mkdir(parents=True)
    for file in files:
        (snapshot / file).write_bytes(b"x")
    return snapshot


def fake_registry(monkeypatch, name, entry, **functions):
    pins = SimpleNamespace(MODELS={name: entry}, **functions)
    monkeypatch.setattr(models, "_pins", lambda: pins)
    return pins


def model_entry():
    return SimpleNamespace(repo_id="owner/weights", revision="rev")


# -- pinned models ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", CHECKED)
def test_a_snapshot_missing_a_file_is_incomplete(tmp_path, monkeypatch, name):
    snapshot_of(tmp_path, models._REQUIRED[name][:-1])
    checked = []

    def resolve(key, cache):
        raise OSError("no network")

    fake_registry(
        monkeypatch,
        name,
        model_entry(),
        resolve=resolve,
        verify_model=lambda *args: checked.append(args),
    )
    with pytest.raises(ModelError, match="incomplete"):
        models.model_dir(name, tmp_path)
    assert checked == []


@pytest.mark.parametrize("name", CHECKED)
def test_a_whole_snapshot_is_checked_before_it_is_served(tmp_path, monkeypatch, name):
    snapshot = snapshot_of(tmp_path, models._REQUIRED[name])
    checked = []

    def resolve(key, cache):
        raise AssertionError("a whole snapshot needs no download")

    fake_registry(
        monkeypatch,
        name,
        model_entry(),
        resolve=resolve,
        verify_model=lambda *args: checked.append(args),
    )
    assert models.model_dir(name, tmp_path) == str(snapshot)
    assert checked == [(name, snapshot, tmp_path)]


@pytest.mark.parametrize("name", CHECKED)
def test_a_snapshot_that_is_not_the_pinned_one_is_refused_in_one_line(tmp_path, monkeypatch, name):
    snapshot_of(tmp_path, models._REQUIRED[name])

    def verify_model(key, folder, cache):
        raise PinMismatch(f"{folder}/x is not the pinned file\nremove this model's folder")

    fake_registry(monkeypatch, name, model_entry(), resolve=None, verify_model=verify_model)
    with pytest.raises(ModelError) as raised:
        models.model_dir(name, tmp_path)
    message = str(raised.value)
    assert message.startswith(f"the {name} model: ")
    assert "is not the pinned file remove this model's folder" in message
    assert "\n" not in message and "network" not in message


def test_a_download_that_is_not_the_pinned_one_is_refused_in_one_line(tmp_path, monkeypatch):
    def resolve(key, cache):
        raise PinMismatch("the download is not the pinned file:\nnothing was kept")

    fake_registry(monkeypatch, "emotion", model_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion", tmp_path)
    message = str(raised.value)
    assert message.startswith("the emotion model: ") and "nothing was kept" in message
    assert "\n" not in message and "network" not in message


def test_a_registry_without_verify_model_still_serves_the_snapshot(tmp_path, monkeypatch):
    snapshot = snapshot_of(tmp_path, models._REQUIRED["separator"])
    fake_registry(monkeypatch, "separator", model_entry(), resolve=None)
    assert models.model_dir("separator", tmp_path) == str(snapshot)


def test_a_name_absent_from_the_registry_is_a_key_error(tmp_path, monkeypatch):
    fake_registry(monkeypatch, "separator", model_entry(), resolve=None)
    with pytest.raises(KeyError):
        models.model_dir("beats", tmp_path)


# -- pinned files ----------------------------------------------------------------------------


def file_entry(filename="final0.ckpt", size=8):
    return SimpleNamespace(
        url="https://example.invalid/final0.ckpt", filename=filename, size=size, digest="sha1:00"
    )


def test_a_pinned_file_always_goes_through_resolve(tmp_path, monkeypatch):
    folder = tmp_path / "files--beats" / "00"
    folder.mkdir(parents=True)
    (folder / "final0.ckpt").write_bytes(b"12345678")  # already there, at the pinned size
    calls = []

    def resolve(key, cache):
        calls.append((key, cache))
        return str(folder)

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    assert models.model_dir("beats", tmp_path) == str(folder)
    assert calls == [("beats", tmp_path)]


def test_a_pinned_file_that_is_not_the_pinned_one_is_refused_in_one_line(tmp_path, monkeypatch):
    def resolve(key, cache):
        raise PinMismatch("final0.ckpt is not the pinned file\ndelete it")

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert message.startswith("the beats model: ")
    assert "final0.ckpt is not the pinned file delete it" in message
    assert "\n" not in message and "network" not in message


def test_a_pinned_file_that_cannot_be_downloaded_is_said_in_one_line(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(models, "say", said.append)

    def resolve(key, cache):
        raise urllib.error.URLError("no network\nresponse: 503")

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert "not in the model cache" in message and "\n" not in message
    assert said and all("URLError" in line and "503" not in line for line in said)


# -- with the registry of the engine image ---------------------------------------------------


def trial_file(real_pins, monkeypatch, url: str, content: bytes):
    entry = real_pins.PinnedFile(
        url, "trial.bin", len(content), "sha256:" + hashlib.sha256(content).hexdigest(), "MIT"
    )
    monkeypatch.setattr(real_pins, "MODELS", {**real_pins.MODELS, "trial": entry})
    monkeypatch.setitem(models._REQUIRED, "trial", ("trial.bin",))
    return entry


def test_a_wrong_file_in_place_is_refused_with_its_advice(real_pins, tmp_path, monkeypatch):
    trial_file(real_pins, monkeypatch, "https://example.invalid/trial.bin", b"pinned")
    folder = real_pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    (folder / "trial.bin").write_bytes(b"other!")
    with pytest.raises(ModelError) as raised:
        models.model_dir("trial", tmp_path)
    message = str(raised.value)
    assert message.startswith("the trial model: ") and "delete it" in message
    assert "\n" not in message and "network" not in message
    assert (folder / "trial.bin").read_bytes() == b"other!"


def test_a_good_file_in_place_is_served_without_download(real_pins, tmp_path, monkeypatch):
    trial_file(real_pins, monkeypatch, "https://example.invalid/trial.bin", b"pinned")
    folder = real_pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    (folder / "trial.bin").write_bytes(b"pinned")
    assert models.model_dir("trial", tmp_path) == str(folder)


def test_an_address_that_is_not_https_is_a_registry_error(real_pins, tmp_path, monkeypatch):
    trial_file(real_pins, monkeypatch, "http://example.invalid/trial.bin", b"pinned")
    with pytest.raises(ModelError) as raised:
        models.model_dir("trial", tmp_path)
    message = str(raised.value)
    assert "registry" in message and "(docs/developing/engine.md, section 4)" in message
    assert "\n" not in message and "network" not in message
    assert "example.invalid" not in message and "http://" not in message


def test_a_snapshot_with_a_wrong_file_is_refused(real_pins, tmp_path):
    entry = real_pins.MODELS["emotion_encoder"]
    snapshot = tmp_path / "models--facebook--wav2vec2-base" / "snapshots" / entry.revision
    snapshot.mkdir(parents=True)
    for file in models._REQUIRED["emotion_encoder"]:
        (snapshot / file).write_bytes(b"not the pinned bytes")
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion_encoder", tmp_path)
    message = str(raised.value)
    assert message.startswith("the emotion_encoder model: ")
    assert "is not the pinned file" in message and "section 5" in message
    assert "\n" not in message and "network" not in message


def test_the_required_files_agree_with_the_registry(real_pins):
    assert set(models._REQUIRED) == set(real_pins.MODELS)
    for name, entry in real_pins.MODELS.items():
        required = models._REQUIRED[name]
        if isinstance(entry, real_pins.PinnedFile):
            assert required == (entry.filename,), name
            continue
        if isinstance(entry, real_pins.PinnedBundle):
            assert required == tuple(file.filename for file in entry.files), name
            continue
        if entry.digests:
            assert required == tuple(filename for filename, _ in entry.digests), name
        if entry.allow_patterns is not None:
            for file in required:
                assert any(fnmatch.fnmatch(file, p) for p in entry.allow_patterns), (name, file)


# -- fix round 1 ----------------------------------------------------------------------------

REGISTRY_ERROR = "has a wrong entry in the registry of the engine image"
LOCAL_FAULT = "check the permissions and the free space of the model cache"


def said_lines(monkeypatch) -> list:
    said = []
    monkeypatch.setattr(models, "say", said.append)
    return said


def assert_one_line(message: str, *, network: bool = False) -> None:
    assert "\n" not in message and ("network" in message) is network
    assert "/models" not in message and "example.invalid" not in message


@pytest.mark.parametrize("kind", [ValueError, TypeError])
def test_a_registry_fault_found_by_the_check_is_a_registry_error(tmp_path, monkeypatch, kind):
    snapshot_of(tmp_path, models._REQUIRED["emotion"])

    def verify_model(key, folder, cache):
        raise kind("unsupported checksum: md5:00")

    fake_registry(monkeypatch, "emotion", model_entry(), resolve=None, verify_model=verify_model)
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion", tmp_path)
    message = str(raised.value)
    assert REGISTRY_ERROR in message and "(docs/developing/engine.md, section 4)" in message
    assert_one_line(message)


@pytest.mark.parametrize(
    "error",
    [
        PermissionError(errno.EACCES, "Permission denied", "/models/models--x/config.json"),
        FileNotFoundError(errno.ENOENT, "No such file", "/models/models--x/config.json"),
    ],
)
def test_a_cache_that_cannot_be_read_during_the_check_is_a_local_fault(
    tmp_path, monkeypatch, error
):
    said = said_lines(monkeypatch)
    snapshot_of(tmp_path, models._REQUIRED["emotion"])

    def verify_model(key, folder, cache):
        raise error

    fake_registry(monkeypatch, "emotion", model_entry(), resolve=None, verify_model=verify_model)
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion", tmp_path)
    message = str(raised.value)
    assert LOCAL_FAULT in message and "(docs/developing/engine.md, section 5)" in message
    assert_one_line(message)
    assert said == [f"model cache: emotion: {type(error).__name__} (errno {error.errno})"]


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (urllib.error.URLError("refused by example.invalid"), "URLError"),
        (
            urllib.error.HTTPError("https://example.invalid/x", 503, "Unavailable", {}, None),
            "HTTPError (HTTP 503)",
        ),
        (TimeoutError("timed out"), "TimeoutError"),
        (
            ConnectionResetError(errno.ECONNRESET, "reset"),
            f"ConnectionResetError (errno {errno.ECONNRESET})",
        ),
    ],
)
def test_a_network_fault_on_a_pinned_file_gets_the_network_advice(
    tmp_path, monkeypatch, error, logged
):
    said = said_lines(monkeypatch)

    def resolve(key, cache):
        raise error

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert "not in the model cache" in message
    assert_one_line(message, network=True)
    assert said == [f"model cache: beats: {logged}"]


@pytest.mark.parametrize(
    "error",
    [
        PermissionError(errno.EACCES, "Permission denied", "/models/files--beats"),
        OSError(errno.ENOSPC, "No space left on device", "/models/files--beats"),
    ],
)
def test_a_local_fault_on_a_pinned_file_is_not_blamed_on_the_network(tmp_path, monkeypatch, error):
    said = said_lines(monkeypatch)

    def resolve(key, cache):
        raise error

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert LOCAL_FAULT in message and "(docs/developing/engine.md, section 5)" in message
    assert_one_line(message)
    assert said == [f"model cache: beats: {type(error).__name__} (errno {error.errno})"]


def test_a_subclass_of_pin_mismatch_is_known_by_its_ancestry(tmp_path, monkeypatch):
    class WrongBytes(PinMismatch):
        pass

    def resolve(key, cache):
        raise WrongBytes("final0.ckpt is not the pinned file: delete it")

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert message == "the beats model: final0.ckpt is not the pinned file: delete it"


def test_a_folder_given_by_resolve_is_checked_too(tmp_path, monkeypatch):
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    for file in models._REQUIRED["separator"]:
        (folder / file).write_bytes(b"x")
    checked = []
    fake_registry(
        monkeypatch,
        "separator",
        model_entry(),
        resolve=lambda key, cache: str(folder),
        verify_model=lambda *args: checked.append(args),
    )
    assert models.model_dir("separator", tmp_path) == str(folder)
    assert checked == [("separator", folder, tmp_path)]


def test_the_network_blocker_cannot_be_swallowed(real_pins, tmp_path, monkeypatch):
    trial_file(real_pins, monkeypatch, "https://example.invalid/trial.bin", b"pinned")
    with pytest.raises(NetworkReached):
        models.model_dir("trial", tmp_path)
    with pytest.raises(NetworkReached):
        models.model_dir("separator", tmp_path)  # absent from the cache: the hub is asked


# -- pinned bundles and optional layers ------------------------------------------------------

LAYER_MESSAGE = "the separator_roformer model needs an optional part of the engine image that this image was built without: rebuild the image with --build-arg SEPARATOR_ROFORMER=1 (docs/developing/engine.md, section 4)"  # noqa: E501


def test_an_optional_layer_missing_is_a_model_error():
    assert issubclass(models.OptionalLayerMissing, ModelError)


def bundle_entry():
    return SimpleNamespace(files=(file_entry("a.json"), file_entry("b.ckpt")), license="none")


def layered_registry(monkeypatch, layer: Path, resolve, name="separator_roformer"):
    pins = fake_registry(monkeypatch, "separator_roformer", bundle_entry(), resolve=resolve)
    pins.LAYERS = {name: SimpleNamespace(path=str(layer), build_arg="SEPARATOR_ROFORMER=1")}
    return pins


def test_a_model_of_a_missing_optional_layer_is_refused_in_one_line(tmp_path, monkeypatch):
    calls = []
    layered_registry(monkeypatch, tmp_path / "layer", lambda *args: calls.append(args))
    with pytest.raises(models.OptionalLayerMissing) as raised:
        models.model_dir("separator_roformer", tmp_path)
    assert str(raised.value) == LAYER_MESSAGE
    assert calls == []
    assert list(tmp_path.iterdir()) == []


def test_the_windows_engine_names_its_layers_folder_and_its_own_command(tmp_path, monkeypatch):
    layered_registry(monkeypatch, tmp_path / "in-the-image", lambda key, cache: str(cache))
    monkeypatch.setattr(models, "NATIVE", True)
    monkeypatch.setenv("FULLCAST_SEPARATOR_ROFORMER", str(tmp_path / "layer"))
    with pytest.raises(models.OptionalLayerMissing) as raised:
        models.model_dir("separator_roformer", tmp_path)
    assert "fullcast engine install --separator-roformer" in str(raised.value)
    (tmp_path / "layer").mkdir()
    assert models.model_dir("separator_roformer", tmp_path) == str(tmp_path)


def test_a_model_of_a_built_optional_layer_goes_through_resolve(tmp_path, monkeypatch):
    (tmp_path / "layer").mkdir()
    folder = tmp_path / "files--separator_roformer" / "00"
    calls = []

    def resolve(key, cache):
        calls.append((key, cache))
        return str(folder)

    layered_registry(monkeypatch, tmp_path / "layer", resolve)
    assert models.model_dir("separator_roformer", tmp_path) == str(folder)
    assert calls == [("separator_roformer", tmp_path)]


def test_a_wrong_file_of_a_bundle_is_a_model_error_not_a_missing_layer(tmp_path, monkeypatch):
    (tmp_path / "layer").mkdir()

    def resolve(key, cache):
        raise PinMismatch("b.ckpt is not the pinned file\ndelete it")

    layered_registry(monkeypatch, tmp_path / "layer", resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("separator_roformer", tmp_path)
    assert not isinstance(raised.value, models.OptionalLayerMissing)
    message = str(raised.value)
    assert message == "the separator_roformer model: b.ckpt is not the pinned file delete it"


def test_an_optional_layer_naming_no_model_is_a_key_error(tmp_path, monkeypatch):
    layered_registry(monkeypatch, tmp_path / "layer", None, name="ghost")
    with pytest.raises(KeyError):
        models.model_dir("ghost", tmp_path)


def test_the_image_without_the_optional_layer_refuses_the_bundle(real_pins, tmp_path):
    if Path(real_pins.LAYERS["separator_roformer"].path).is_dir():
        pytest.skip("this machine has the optional layer")
    with pytest.raises(models.OptionalLayerMissing) as raised:
        models.model_dir("separator_roformer", tmp_path)
    assert str(raised.value) == LAYER_MESSAGE
    assert list(tmp_path.iterdir()) == []


class CountingOpener:
    """Serves each address its own bytes; an address it does not serve fails as a network does."""

    def __init__(self, served: dict, killed_at: str | None = None):
        self.served = served
        self.killed_at = killed_at
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if url not in self.served:
            raise urllib.error.URLError(f"cannot reach {url}")
        return Response(self.served[url], url == self.killed_at)


class Killed(BaseException):
    """The process ends in the middle of a download."""


class Response:
    def __init__(self, data: bytes, killed: bool):
        self.data, self.killed, self.offset = data, killed, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size: int) -> bytes:
        if self.killed and self.offset:
            raise Killed
        chunk = self.data[self.offset : self.offset + min(size, 4)]
        self.offset += len(chunk)
        return chunk


@pytest.fixture
def layer_built(real_pins, tmp_path, monkeypatch):
    layer = tmp_path / "layer"
    layer.mkdir()
    monkeypatch.setattr(
        real_pins,
        "LAYERS",
        {"separator_roformer": real_pins.OptionalLayer(str(layer), "SEPARATOR_ROFORMER=1")},
    )
    return tmp_path / "cache"


@pytest.mark.parametrize("served", ["wrong bytes", "nothing"])
def test_no_address_of_the_bundle_is_ever_said(real_pins, monkeypatch, layer_built, served):
    said = said_lines(monkeypatch)
    files = real_pins.MODELS["separator_roformer"].files
    opener = CountingOpener({f.url: b"not it" for f in files} if served == "wrong bytes" else {})
    monkeypatch.setattr(real_pins, "OPEN", opener)
    with pytest.raises(ModelError) as raised:
        models.model_dir("separator_roformer", layer_built)
    message = str(raised.value)
    assert message.startswith("the separator_roformer model")
    assert opener.urls == [files[0].url]  # the small files first: a wrong pin fails early
    for text in [message, *said]:
        assert "\n" not in text
        assert "github" not in text and "TRvlvr" not in text
        assert not any(f.url in text for f in files)


FIRST = b"a small list of models"
SECOND = b"the weights of a trial bundle"


@pytest.fixture
def trial_bundle(real_pins, monkeypatch):
    def pinned(url, filename, data):
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        return real_pins.PinnedFile(url, filename, len(data), digest, "none stated")

    entry = real_pins.PinnedBundle(
        (
            pinned("https://example.invalid/a/list.json", "list.json", FIRST),
            pinned("https://example.invalid/b/weights.ckpt", "weights.ckpt", SECOND),
        ),
        "none stated",
    )
    monkeypatch.setattr(real_pins, "MODELS", {**real_pins.MODELS, "trial_bundle": entry})
    monkeypatch.setitem(models._REQUIRED, "trial_bundle", ("list.json", "weights.ckpt"))
    return entry


def test_a_bundle_is_served_only_whole_and_checked(real_pins, tmp_path, monkeypatch, trial_bundle):
    first, second = (f.url for f in trial_bundle.files)
    folder = real_pins.file_dir("trial_bundle", tmp_path)
    # the first file written, the second refused: no folder is given
    monkeypatch.setattr(real_pins, "OPEN", CountingOpener({first: FIRST, second: b"wrong"}))
    with pytest.raises(ModelError, match="nothing was kept"):
        models.model_dir("trial_bundle", tmp_path)
    assert (folder / "list.json").read_bytes() == FIRST and not (folder / "weights.ckpt").exists()
    # the process ends in the middle of the second file: no folder is given, no part is left
    cut = CountingOpener({second: SECOND}, killed_at=second)
    monkeypatch.setattr(real_pins, "OPEN", cut)
    with pytest.raises(Killed):
        models.model_dir("trial_bundle", tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == ["list.json"]
    # then only the missing file is downloaded, and the whole folder is given
    opener = CountingOpener({second: SECOND})
    monkeypatch.setattr(real_pins, "OPEN", opener)
    assert models.model_dir("trial_bundle", tmp_path) == str(folder)
    assert opener.urls == [second]
    assert (folder / "weights.ckpt").read_bytes() == SECOND


# -- fix of the earlier tasks ----------------------------------------------------------------


def test_a_name_unknown_to_this_code_is_a_key_error(tmp_path, monkeypatch):
    calls = []
    fake_registry(
        monkeypatch, "newer_model", model_entry(), resolve=lambda *args: calls.append(args)
    )
    with pytest.raises(KeyError):
        models.model_dir("newer_model", tmp_path)
    assert calls == []


@pytest.mark.parametrize(
    ("error", "advice"),
    [
        (ValueError("unsupported checksum: md5:00"), REGISTRY_ERROR),
        (PermissionError(errno.EACCES, "Permission denied", "/models/x/config.json"), LOCAL_FAULT),
    ],
)
def test_a_check_that_fails_after_a_download_is_classed_as_on_the_cache_path(
    tmp_path, monkeypatch, error, advice
):
    said_lines(monkeypatch)

    def verify_model(key, folder, cache):
        raise error

    def resolve(key, cache):  # as the registry does: download, then check
        snapshot = snapshot_of(cache, models._REQUIRED["emotion"])
        verify_model(key, snapshot, cache)

    fake_registry(monkeypatch, "emotion", model_entry(), resolve=resolve, verify_model=verify_model)
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion", tmp_path)
    message = str(raised.value)
    assert advice in message
    assert_one_line(message)


def test_a_wrong_checksum_found_after_a_download_is_a_registry_error(
    real_pins, tmp_path, monkeypatch
):
    entry = real_pins.MODELS["emotion_encoder"]
    wrong = real_pins.PinnedModel(
        entry.repo_id,
        entry.revision,
        entry.license,
        allow_patterns=entry.allow_patterns,
        digests=tuple((file, "md5:00") for file, _ in entry.digests),
    )
    monkeypatch.setattr(real_pins, "MODELS", {**real_pins.MODELS, "emotion_encoder": wrong})

    def snapshot_download(repo_id, revision, cache_dir, allow_patterns):
        folder = Path(cache_dir) / "models--facebook--wav2vec2-base" / "snapshots" / revision
        folder.mkdir(parents=True)
        for file in allow_patterns:
            (folder / file).write_bytes(b"downloaded")
        return str(folder)

    monkeypatch.setitem(
        sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download)
    )
    with pytest.raises(ModelError) as raised:
        models.model_dir("emotion_encoder", tmp_path)
    message = str(raised.value)
    assert REGISTRY_ERROR in message
    assert_one_line(message)


def test_a_broken_secure_connection_is_a_network_fault(tmp_path, monkeypatch):
    import ssl

    said = said_lines(monkeypatch)

    def resolve(key, cache):
        raise ssl.SSLError(1, "[SSL: DECRYPTION_FAILED_OR_BAD_RECORD_MAC] example.invalid")

    fake_registry(monkeypatch, "beats", file_entry(), resolve=resolve)
    with pytest.raises(ModelError) as raised:
        models.model_dir("beats", tmp_path)
    message = str(raised.value)
    assert "not in the model cache" in message
    assert_one_line(message, network=True)
    assert said == ["model cache: beats: SSLError (errno 1)"]


def test_a_message_may_name_the_wrong_file_of_the_cache_but_no_address(
    real_pins, tmp_path, monkeypatch
):
    doc = " ".join(models.model_dir.__doc__.split())
    assert "no path" not in doc
    assert "holds no address" in doc
    assert "may name the file of the model cache that is not the pinned one" in doc
    trial_file(real_pins, monkeypatch, "https://example.invalid/trial.bin", b"pinned")
    folder = real_pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    (folder / "trial.bin").write_bytes(b"other!")
    with pytest.raises(ModelError) as raised:
        models.model_dir("trial", tmp_path)
    message = str(raised.value)
    assert str(folder / "trial.bin") in message and "example.invalid" not in message
