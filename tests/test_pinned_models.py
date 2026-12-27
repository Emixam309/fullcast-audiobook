"""The pinned registry of the engine image (docker/pinned_models.py), tested on the host."""

import hashlib
import importlib.util
import os
import re
import sys
import time
from pathlib import Path

import pytest

DOCKER = Path(__file__).resolve().parent.parent / "docker"


@pytest.fixture(scope="module")
def pins():
    spec = importlib.util.spec_from_file_location(
        "pinned_models_under_test", DOCKER / "pinned_models.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["pinned_models_under_test"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha1(data: bytes) -> str:
    return "sha1:" + hashlib.sha1(data).hexdigest()


def forbid_reading(pins, monkeypatch):
    def refuse(path, algorithm):
        raise AssertionError(f"{path} was read again")

    monkeypatch.setattr(pins, "file_digest", refuse)


def count_reads(pins, monkeypatch) -> list:
    calls = []
    real = pins.file_digest

    def counted(path, algorithm):
        calls.append(path)
        return real(path, algorithm)

    monkeypatch.setattr(pins, "file_digest", counted)
    return calls


class FakeResponse:
    def __init__(self, data: bytes, fail_at: int | None = None):
        self.data = data
        self.offset = 0
        self.reads = 0
        self.fail_at = fail_at

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size: int) -> bytes:
        self.reads += 1
        if self.fail_at is not None and self.reads >= self.fail_at:
            raise OSError("connection reset")
        chunk = self.data[self.offset : self.offset + min(size, 4)]
        self.offset += len(chunk)
        return chunk


class FakeOpener:
    def __init__(self, data: bytes, fail_at: int | None = None):
        self.data = data
        self.fail_at = fail_at
        self.urls = []
        self.responses = []

    def __call__(self, url):
        self.urls.append(url)
        self.responses.append(FakeResponse(self.data, self.fail_at))
        return self.responses[-1]


CONTENT = b"pinned weights for a trial"


@pytest.fixture(autouse=True)
def no_network(pins, monkeypatch):
    """No test can reach a server: the default opener refuses, a test passes its own fake.

    Only the module object of this file (``pinned_models_under_test``) is patched: the same file
    loaded under another name keeps its real ``OPEN``.
    """

    def refuse(url):
        raise AssertionError(f"a test tried to open {url}")

    monkeypatch.setattr(pins, "OPEN", refuse)


@pytest.fixture
def trial(pins, monkeypatch):
    """A trial pinned file in the registry, named ``trial``."""
    entry = pins.PinnedFile(
        "https://example.invalid/files/trial.bin", "trial.bin", len(CONTENT), sha256(CONTENT), "MIT"
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "trial": entry})
    return entry


# -- the registry ---------------------------------------------------------------------------


def test_the_registry_has_exactly_its_eleven_names(pins):
    assert set(pins.MODELS) == {
        "voxcpm2",
        "whisper",
        "ecapa",
        "separator",
        "emotion",
        "emotion_encoder",
        "beats",
        "separator_roformer",
        "structure",
        "phonemes",
        "instruments",
    }


# what marks a licence with a non-commercial clause
NON_COMMERCIAL = ("NonCommercial", "-NC")


def test_each_entry_has_the_right_shape(pins):
    for name, entry in pins.MODELS.items():
        assert entry.license, name  # every licence is written, as it is
        # "no non-commercial weights" protects the default image: such weights only in a layer
        if any(mark in entry.license for mark in NON_COMMERCIAL):
            assert name in pins.LAYERS, name
        if isinstance(entry, pins.PinnedModel):
            assert re.fullmatch(r"[0-9a-f]{40}", entry.revision), name
            if name in {"voxcpm2", "whisper", "ecapa"}:
                assert entry.digests == (), name
            else:
                assert entry.digests, name
                for _, digest in entry.digests:
                    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), name
                assert entry.allow_patterns == tuple(f for f, _ in entry.digests), name
        elif isinstance(entry, pins.PinnedBundle):
            assert entry.files, name  # their shape: test_each_bundle_has_the_right_shape
        else:
            assert isinstance(entry, pins.PinnedFile), name
            assert entry.url.startswith("https://"), name
            assert "/" not in entry.filename and "\\" not in entry.filename, name
            assert entry.size > 0, name
            assert re.fullmatch(r"sha256:[0-9a-f]{64}|sha1:[0-9a-f]{40}", entry.digest), name


def test_the_new_entries_have_exactly_their_pins(pins):
    assert pins.MODELS["separator"] == pins.PinnedModel(
        "adefossez/HTDemucs",
        "cbc8a9b1a87023b7fd74e7b3412e6321c0eab003",
        "none stated for the weights, not clear according to the Demucs maintainer "
        "(MusDB data for research only); Demucs code: MIT",
        allow_patterns=("htdemucs.yaml", "955717e8.safetensors"),
        digests=(
            (
                "htdemucs.yaml",
                "sha256:239c445d0b14454d541ad8bd9bb271c9e536d267e8a4625208744cbb2e7bb66c",
            ),
            (
                "955717e8.safetensors",
                "sha256:d9fa14133cfcc034a6758923bb3a8ca9f8dfd0b582134643bbf83f72c17576dd",
            ),
        ),
    )
    emotion = (
        ("hyperparams.yaml", "4519de8fee8fef69ae5aeb8d2d307fa45a5d1795f0597b06e42aebbd96597237"),
        ("custom_interface.py", "b3b2060058f220e40c582f91da38cee416b3ce80a365f7dee46063a04ed180d7"),
        ("label_encoder.txt", "30afecda60619b67b50375bac880df4edc3862c14fb724c86701200b13e080ca"),
        ("model.ckpt", "e351bafc8c0a2699f174e2f43f13e732836731621a8e595b53ddaf5334abcefb"),
        ("wav2vec2.ckpt", "b6db170a487b2912cfe10359fad40dbb7563120656f26f47c521b1c7e578bdd0"),
    )
    assert pins.MODELS["emotion"] == pins.PinnedModel(
        "speechbrain/emotion-recognition-wav2vec2-IEMOCAP",
        "117a9c3dff08be81a3628eecf6a66b547ec1659b",
        "Apache-2.0",
        allow_patterns=tuple(f for f, _ in emotion),
        digests=tuple((f, "sha256:" + h) for f, h in emotion),
    )
    encoder = (
        ("config.json", "4937977e24d12d1bba70cdce8709c3c04807a8e4ae8ddac4229c48c436ae99ae"),
        (
            "preprocessor_config.json",
            "b225d617c025463b9e157e06afea8b90dc7078fc70b013c533328423e0486b4a",
        ),
        ("pytorch_model.bin", "3249fe98bfc62fcbc26067f724716a6ec49d12c4728a2af1df659013905dff21"),
    )
    assert pins.MODELS["emotion_encoder"] == pins.PinnedModel(
        "facebook/wav2vec2-base",
        "0b5b8e868dd84f03fd87d01f9c4ff0f080fecfe8",
        "Apache-2.0",
        allow_patterns=tuple(f for f, _ in encoder),
        digests=tuple((f, "sha256:" + h) for f, h in encoder),
    )
    phonemes = (
        ("config.json", "4609fb49b7e1d28aecb2840da1926c40bd915bc6f1120a940afacf7159bbfb13"),
        (
            "preprocessor_config.json",
            "a2254a5b58f72cd4de3632f8eee64f3f098b7c1402128d2f419e7d00ae13e335",
        ),
        ("vocab.json", "d732ab2456c0c017930001dc9af0b41b3b93d25b2eb9740bf9d925508d7d87d0"),
        ("model.safetensors", "cd23ca5a57a252ee44abfea3b06d28020285015b83b8bb0e59293193ef8c2bd4"),
    )
    assert not [f for f in pins.MODELS["phonemes"].allow_patterns if f.endswith(".bin")]
    assert pins.MODELS["phonemes"] == pins.PinnedModel(
        "facebook/wav2vec2-xlsr-53-espeak-cv-ft",
        "3e836924cfd3b858a0bbdbc1f7ef412105d00446",
        "Apache-2.0",
        allow_patterns=tuple(f for f, _ in phonemes),
        digests=tuple((f, "sha256:" + h) for f, h in phonemes),
    )
    assert pins.MODELS["beats"] == pins.PinnedFile(
        "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt",
        "final0.ckpt",
        81058141,
        "sha1:e1506282faf66ca10e8ab50ee26bd542b7b9ff0a",
        "MIT",
    )
    ast_files = (
        ("config.json", "a93d525511d77e8ecc933d09674b85099815bbbb417c228a4edd655e252fb9ff"),
        (
            "preprocessor_config.json",
            "8d04ba5a9c6fca5d39d0de2b1fd05ecf79deb589fbba279728bbebac39934231",
        ),
        ("model.safetensors", "ae0c1e2ad4e1381d851fa9bf298ba13ebc9c5a914cdee2dbe427a6583869924d"),
    )
    assert pins.MODELS["instruments"] == pins.PinnedModel(
        "MIT/ast-finetuned-audioset-10-10-0.4593",
        "f826b80d28226b62986cc218e5cec390b1096902",
        "BSD-3-Clause",
        allow_patterns=tuple(f for f, _ in ast_files),
        digests=tuple((f, "sha256:" + h) for f, h in ast_files),
    )


def test_a_pinned_file_has_its_folder_under_its_checksum(pins, tmp_path):
    assert pins.file_dir("beats", tmp_path) == (
        tmp_path / "files--beats" / "e1506282faf66ca10e8ab50ee26bd542b7b9ff0a"
    )
    with pytest.raises(TypeError):
        pins.file_dir("whisper", tmp_path)
    with pytest.raises(KeyError):
        pins.file_dir("absent", tmp_path)


# -- verify_once ----------------------------------------------------------------------------


@pytest.fixture
def witnessed(pins, monkeypatch):
    """Every file uses the witness, so that it is tried without writing a mebibyte."""
    monkeypatch.setattr(pins, "ALWAYS_READ_BELOW", 0)
    monkeypatch.setattr(pins, "_WITNESS_WARNED", set())


def test_a_good_file_is_remembered_and_not_read_again(pins, tmp_path, monkeypatch, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    witness = tmp_path / "verified" / f"{hashlib.sha256(b'good').hexdigest()}.txt"
    st = os.stat(path)
    assert witness.read_text(encoding="utf-8").strip() == (
        f"{st.st_size} {st.st_mtime_ns} {st.st_ino} {st.st_ctime_ns} {path}"
    )
    forbid_reading(pins, monkeypatch)
    pins.verify_once(path, sha256(b"good"), tmp_path)


def test_a_wrong_file_is_refused_and_left_in_place(pins, tmp_path, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"bad!")
    with pytest.raises(pins.PinMismatch) as caught:
        pins.verify_once(path, sha256(b"good"), tmp_path)
    message = str(caught.value)
    assert "\n" not in message and str(path) in message
    assert sha256(b"good") in message and sha256(b"bad!") in message
    assert path.read_bytes() == b"bad!"
    assert not (tmp_path / "verified").exists() or not list((tmp_path / "verified").iterdir())


def test_a_file_rewritten_after_its_check_is_read_again_and_refused(pins, tmp_path, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    path.write_bytes(b"other content")
    later = time.time() + 100
    os.utime(path, (later, later))
    with pytest.raises(pins.PinMismatch):
        pins.verify_once(path, sha256(b"good"), tmp_path)


def test_sha1_is_checked_as_well_as_sha256(pins, tmp_path, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha1(b"good"), tmp_path)
    assert (tmp_path / "verified" / f"{hashlib.sha1(b'good').hexdigest()}.txt").is_file()
    with pytest.raises(pins.PinMismatch):
        pins.verify_once(path, sha1(b"bad"), tmp_path)


def test_a_witness_that_cannot_be_written_is_said_once(pins, tmp_path, capsys, witnessed):
    (tmp_path / "verified").write_text("in the way")
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    pins.verify_once(path, sha256(b"good"), tmp_path)
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert str(tmp_path / "verified") in lines[0]
    assert "pinned files are read again at each use" in lines[0]


def test_an_absent_file_is_not_found(pins, tmp_path, witnessed):
    with pytest.raises(FileNotFoundError):
        pins.verify_once(tmp_path / "absent.bin", sha256(b"good"), tmp_path)


def test_a_small_file_is_read_at_each_call(pins, tmp_path, monkeypatch):
    path = tmp_path / "code.py"
    path.write_bytes(b"print(1)\n")
    reads = count_reads(pins, monkeypatch)
    pins.verify_once(path, sha256(b"print(1)\n"), tmp_path)
    pins.verify_once(path, sha256(b"print(1)\n"), tmp_path)
    assert len(reads) == 2


def test_a_small_file_rewritten_with_the_same_size_and_date_is_refused(pins, tmp_path):
    path = tmp_path / "code.py"
    path.write_bytes(b"print(1)\n")
    pins.verify_once(path, sha256(b"print(1)\n"), tmp_path)
    st = os.stat(path)
    path.write_bytes(b"print(2)\n")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(pins.PinMismatch):
        pins.verify_once(path, sha256(b"print(1)\n"), tmp_path)


# -- fetch_file -----------------------------------------------------------------------------


def parts(folder: Path) -> list:
    return list(folder.glob("*.part-*")) if folder.is_dir() else []


def test_a_good_download_is_kept_and_remembered(pins, tmp_path, monkeypatch, trial, witnessed):
    opener = FakeOpener(CONTENT)
    folder = pins.fetch_file("trial", tmp_path, opener=opener)
    assert folder == str(pins.file_dir("trial", tmp_path))
    assert (Path(folder) / "trial.bin").read_bytes() == CONTENT
    assert parts(Path(folder)) == []
    assert opener.urls == [trial.url]
    assert (tmp_path / "verified" / f"{hashlib.sha256(CONTENT).hexdigest()}.txt").is_file()
    forbid_reading(pins, monkeypatch)
    assert pins.fetch_file("trial", tmp_path, opener=opener) == folder
    assert opener.urls == [trial.url]


@pytest.mark.parametrize("data", [CONTENT[:-1], CONTENT[:-1] + b"X"])
def test_a_wrong_download_keeps_nothing(pins, tmp_path, trial, data):
    with pytest.raises(pins.PinMismatch) as caught:
        pins.fetch_file("trial", tmp_path, opener=FakeOpener(data))
    message = str(caught.value)
    assert "nothing was kept" in message and trial.url not in message
    folder = pins.file_dir("trial", tmp_path)
    assert not (folder / "trial.bin").exists()
    assert parts(folder) == []


def test_a_broken_download_keeps_nothing(pins, tmp_path, trial):
    with pytest.raises(OSError, match="connection reset"):
        pins.fetch_file("trial", tmp_path, opener=FakeOpener(CONTENT, fail_at=2))
    folder = pins.file_dir("trial", tmp_path)
    assert not (folder / "trial.bin").exists()
    assert parts(folder) == []


def test_a_good_file_already_there_is_served_without_download(pins, tmp_path, trial):
    folder = pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    (folder / "trial.bin").write_bytes(CONTENT)
    opener = FakeOpener(b"")
    assert pins.fetch_file("trial", tmp_path, opener=opener) == str(folder)
    assert opener.urls == []


@pytest.mark.parametrize("data", [CONTENT[:-1] + b"X", CONTENT + b"more"])
def test_a_wrong_file_already_there_is_left_alone(pins, tmp_path, trial, data):
    folder = pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    (folder / "trial.bin").write_bytes(data)
    opener = FakeOpener(CONTENT)
    with pytest.raises(pins.PinMismatch, match="delete it to have it downloaded again"):
        pins.fetch_file("trial", tmp_path, opener=opener)
    assert opener.urls == []
    assert (folder / "trial.bin").read_bytes() == data


def test_old_partial_downloads_are_removed_fresh_ones_left(pins, tmp_path, trial):
    folder = pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    old = folder / "trial.bin.part-1"
    fresh = folder / "trial.bin.part-2"
    old.write_bytes(b"x")
    fresh.write_bytes(b"y")
    two_days_ago = time.time() - 2 * 86400
    os.utime(old, (two_days_ago, two_days_ago))
    pins.fetch_file("trial", tmp_path, opener=FakeOpener(CONTENT))
    assert not old.exists()
    assert fresh.exists()


def test_the_module_opener_is_read_at_call_time(pins, tmp_path, monkeypatch, trial):
    opener = FakeOpener(CONTENT)
    monkeypatch.setattr(pins, "OPEN", opener)
    pins.fetch_file("trial", tmp_path)
    assert opener.urls == [trial.url]


# -- verify_model ---------------------------------------------------------------------------


def test_a_pinned_model_folder_is_checked_file_by_file(pins, tmp_path, monkeypatch):
    folder = tmp_path / "snapshot"
    folder.mkdir()
    (folder / "a.yaml").write_bytes(b"a: 1\n")
    (folder / "b.ckpt").write_bytes(b"weights")
    entry = pins.PinnedModel(
        "org/repo",
        "0" * 40,
        "MIT",
        allow_patterns=("a.yaml", "b.ckpt"),
        digests=(("a.yaml", sha256(b"a: 1\n")), ("b.ckpt", sha256(b"weights"))),
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "trial_model": entry})
    pins.verify_model("trial_model", folder, tmp_path)
    (folder / "b.ckpt").write_bytes(b"weightz")
    with pytest.raises(pins.PinMismatch, match=r"docs/developing/engine\.md, section 5"):
        pins.verify_model("trial_model", folder, tmp_path)


def test_a_model_without_checksums_is_not_read(pins, tmp_path, monkeypatch):
    forbid_reading(pins, monkeypatch)
    pins.verify_model("whisper", tmp_path, tmp_path)


# -- resolve --------------------------------------------------------------------------------


def test_resolve_checks_the_file_of_an_override_folder(pins, tmp_path, monkeypatch):
    entry = pins.PinnedFile(
        "https://example.invalid/final0.ckpt", "final0.ckpt", len(CONTENT), sha1(CONTENT), "MIT"
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "beats": entry})
    opener = FakeOpener(CONTENT)
    monkeypatch.setattr(pins, "OPEN", opener)
    override = tmp_path / "mine"
    override.mkdir()
    (override / "final0.ckpt").write_bytes(CONTENT)
    assert pins.resolve("beats", tmp_path, override=str(override)) == str(override)
    (override / "final0.ckpt").write_bytes(CONTENT[:-1] + b"X")
    with pytest.raises(pins.PinMismatch):
        pins.resolve("beats", tmp_path, override=str(override))
    assert opener.urls == []


# -- fix round 1 ----------------------------------------------------------------------------


def test_a_download_stops_past_its_pinned_size(pins, tmp_path, trial):
    opener = FakeOpener(CONTENT + b"x" * 10_000)
    with pytest.raises(pins.PinMismatch) as caught:
        pins.fetch_file("trial", tmp_path, opener=opener)
    message = str(caught.value)
    assert f"more than {len(CONTENT)} bytes" in message and "nothing was kept" in message
    assert trial.url not in message
    assert opener.responses[0].offset <= len(CONTENT) + 1  # the rest was never asked for
    folder = pins.file_dir("trial", tmp_path)
    assert not (folder / "trial.bin").exists()
    assert parts(folder) == []


def override_advice(message: str, override: Path) -> None:
    assert "\n" not in message
    assert f"put the right file in {override}" in message
    assert "remove the override to use the model cache" in message
    assert "downloaded again" not in message


def test_resolve_gives_override_advice_for_a_pinned_model(pins, tmp_path, monkeypatch):
    entry = pins.PinnedModel(
        "org/repo",
        "0" * 40,
        "MIT",
        allow_patterns=("code.py",),
        digests=(("code.py", sha256(b"print(1)\n")),),
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "trial_model": entry})
    override = tmp_path / "mine"
    override.mkdir()
    (override / "code.py").write_bytes(b"print(1)\n")
    assert pins.resolve("trial_model", tmp_path, override=str(override)) == str(override)
    (override / "code.py").write_bytes(b"print(2)\n")
    with pytest.raises(pins.PinMismatch) as caught:
        pins.resolve("trial_model", tmp_path, override=str(override))
    override_advice(str(caught.value), override)
    assert (override / "code.py").read_bytes() == b"print(2)\n"


def test_resolve_gives_override_advice_for_a_pinned_file(pins, tmp_path, monkeypatch):
    entry = pins.PinnedFile(
        "https://example.invalid/final0.ckpt", "final0.ckpt", len(CONTENT), sha1(CONTENT), "MIT"
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "beats": entry})
    override = tmp_path / "mine"
    override.mkdir()
    (override / "final0.ckpt").write_bytes(CONTENT[:-1] + b"X")
    with pytest.raises(pins.PinMismatch) as caught:
        pins.resolve("beats", tmp_path, override=str(override))
    override_advice(str(caught.value), override)


def test_a_large_file_replaced_with_its_date_restored_is_read_again(pins, tmp_path, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    st = os.stat(path)
    other = tmp_path / "other.bin"
    other.write_bytes(b"evil")
    os.replace(other, path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(pins.PinMismatch):
        pins.verify_once(path, sha256(b"good"), tmp_path)


def test_a_witness_in_the_old_format_is_ignored(pins, tmp_path, monkeypatch, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    st = os.stat(path)
    verified = tmp_path / "verified"
    verified.mkdir()
    (verified / f"{hashlib.sha256(b'good').hexdigest()}.txt").write_text(
        f"{st.st_size} {st.st_mtime_ns} {path}\n", encoding="utf-8"
    )
    reads = count_reads(pins, monkeypatch)
    pins.verify_once(path, sha256(b"good"), tmp_path)
    assert len(reads) == 1


def test_a_file_changed_while_it_is_read_gets_no_witness(pins, tmp_path, monkeypatch, witnessed):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    real = pins.file_digest

    def read_then_touch(p, algorithm):
        got = real(p, algorithm)
        later = time.time() + 100
        os.utime(p, (later, later))
        return got

    monkeypatch.setattr(pins, "file_digest", read_then_touch)
    pins.verify_once(path, sha256(b"good"), tmp_path)
    assert not (tmp_path / "verified" / f"{hashlib.sha256(b'good').hexdigest()}.txt").exists()


def test_a_dangling_link_in_place_is_refused_and_left(pins, tmp_path, trial):
    folder = pins.file_dir("trial", tmp_path)
    folder.mkdir(parents=True)
    link = folder / "trial.bin"
    try:
        os.symlink(tmp_path / "nowhere.bin", link)
    except OSError:
        pytest.skip("symbolic links cannot be made here")
    opener = FakeOpener(CONTENT)
    with pytest.raises(pins.PinMismatch, match="delete it to have it downloaded again"):
        pins.fetch_file("trial", tmp_path, opener=opener)
    assert opener.urls == []
    assert os.path.islink(link) and not (tmp_path / "nowhere.bin").exists()


def test_a_partial_download_has_a_unique_name(pins, tmp_path, trial, monkeypatch):
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(Path(src).name)
        return real_replace(src, dst)

    monkeypatch.setattr(pins.os, "replace", spy)
    pins.fetch_file("trial", tmp_path, opener=FakeOpener(CONTENT))
    part = [n for n in seen if n.startswith("trial.bin.part-")]
    assert len(part) == 1 and part[0] != f"trial.bin.part-{os.getpid()}"


def test_a_redirect_away_from_https_is_refused(pins):
    import urllib.error
    import urllib.request

    handler = pins._HttpsOnlyRedirects()
    request = urllib.request.Request("https://example.invalid/a")
    kept = handler.redirect_request(request, None, 302, "Found", {}, "https://example.invalid/b")
    assert kept.full_url == "https://example.invalid/b"
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.invalid/b")


def test_verify_model_refuses_a_pinned_file(pins, tmp_path):
    with pytest.raises(TypeError):
        pins.verify_model("beats", tmp_path, tmp_path)


# -- fix round 2 ----------------------------------------------------------------------------


@pytest.fixture
def umask_022():
    if os.name == "nt":
        pytest.skip("file modes have no meaning here")
    old = os.umask(0o022)
    yield 0o644
    os.umask(old)


def test_a_downloaded_file_has_a_normal_mode(pins, tmp_path, trial, umask_022):
    import stat

    folder = Path(pins.fetch_file("trial", tmp_path, opener=FakeOpener(CONTENT)))
    assert stat.S_IMODE(os.stat(folder / "trial.bin").st_mode) == umask_022
    witness = tmp_path / "verified" / f"{hashlib.sha256(CONTENT).hexdigest()}.txt"
    assert stat.S_IMODE(os.stat(witness).st_mode) == umask_022


def test_a_pinned_address_must_be_https(pins, tmp_path, monkeypatch):
    entry = pins.PinnedFile(
        "http://example.invalid/trial.bin", "trial.bin", len(CONTENT), sha256(CONTENT), "MIT"
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "trial": entry})
    opener = FakeOpener(CONTENT)
    with pytest.raises(ValueError, match="https"):
        pins.fetch_file("trial", tmp_path, opener=opener)
    assert opener.urls == []
    assert list(tmp_path.iterdir()) == []


def test_the_witness_is_written_under_a_unique_name(pins, tmp_path, monkeypatch, witnessed):
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append(Path(src).name)
        return real_replace(src, dst)

    monkeypatch.setattr(pins.os, "replace", spy)
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    hex_digest = hashlib.sha256(b"good").hexdigest()
    assert len(seen) == 1 and seen[0].startswith(f"{hex_digest}.txt.tmp-")
    assert seen[0] != f"{hex_digest}.txt.tmp-{os.getpid()}"
    assert [p.name for p in (tmp_path / "verified").iterdir()] == [f"{hex_digest}.txt"]


# -- fix round 3 ----------------------------------------------------------------------------


@pytest.fixture
def chmod_refused(pins, monkeypatch):
    """``chmod`` fails, as on a network share or a Docker volume backed by Windows."""

    def refuse(path, mode, *args, **kwargs):
        raise PermissionError(1, "Operation not permitted", str(path))

    monkeypatch.setattr(pins.os, "chmod", refuse)


def test_a_verified_download_is_kept_when_chmod_fails(pins, tmp_path, trial, chmod_refused):
    folder = Path(pins.fetch_file("trial", tmp_path, opener=FakeOpener(CONTENT)))
    assert (folder / "trial.bin").read_bytes() == CONTENT
    assert parts(folder) == []
    assert (tmp_path / "verified" / f"{hashlib.sha256(CONTENT).hexdigest()}.txt").is_file()


def test_a_witness_is_written_when_chmod_fails(pins, tmp_path, witnessed, chmod_refused, capsys):
    path = tmp_path / "w.bin"
    path.write_bytes(b"good")
    pins.verify_once(path, sha256(b"good"), tmp_path)
    hex_digest = hashlib.sha256(b"good").hexdigest()
    assert [p.name for p in (tmp_path / "verified").iterdir()] == [f"{hex_digest}.txt"]
    assert capsys.readouterr().err == ""


# -- pinned bundles -------------------------------------------------------------------------

FIRST = b"a small list of models"
SECOND = b"the weights of a trial bundle"


class Killed(BaseException):
    """The process ends in the middle of a download (no ``except Exception`` stops it)."""


class BundleOpener:
    """Serves each address its own bytes, and keeps the addresses it is asked for."""

    def __init__(self, served: dict, killed_at: str | None = None):
        self.served = served
        self.killed_at = killed_at
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if url == self.killed_at:
            return KilledResponse(self.served[url])
        return FakeResponse(self.served[url])


class KilledResponse(FakeResponse):
    def read(self, size: int) -> bytes:
        if self.offset:
            raise Killed
        return super().read(size)


@pytest.fixture
def bundle(pins, monkeypatch):
    """A trial pinned bundle of two small files in the registry, named ``trial_bundle``."""
    entry = pins.PinnedBundle(
        (
            pins.PinnedFile(
                "https://example.invalid/a/list.json",
                "list.json",
                len(FIRST),
                sha256(FIRST),
                "none stated",
            ),
            pins.PinnedFile(
                "https://example.invalid/b/weights.ckpt",
                "weights.ckpt",
                len(SECOND),
                sha256(SECOND),
                "none stated",
            ),
        ),
        "none stated",
    )
    monkeypatch.setattr(pins, "MODELS", {**pins.MODELS, "trial_bundle": entry})
    return entry


def serving(bundle, first: bytes = FIRST, second: bytes = SECOND, **kwargs) -> BundleOpener:
    return BundleOpener({bundle.files[0].url: first, bundle.files[1].url: second}, **kwargs)


def test_each_bundle_has_the_right_shape(pins):
    bundles = {n: e for n, e in pins.MODELS.items() if isinstance(e, pins.PinnedBundle)}
    assert bundles
    for name, entry in bundles.items():
        assert entry.license, name
        assert len(entry.files) >= 2, name
        filenames = [f.filename for f in entry.files]
        assert len(set(filenames)) == len(filenames), name
        for file in entry.files:
            assert isinstance(file, pins.PinnedFile), name
            assert "/" not in file.filename and "\\" not in file.filename, name
            assert file.url.startswith("https://"), name
            assert file.size > 0, name
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", file.digest), name
            assert file.license, name


def test_the_bundle_has_exactly_its_pins(pins):
    assert pins.MODELS["separator_roformer"] == pins.PinnedBundle(
        (
            pins.PinnedFile(
                "https://raw.githubusercontent.com/TRvlvr/application_data/8a65b784b5f075e46c43537cb0f3de3a802d00a9/filelists/download_checks.json",  # noqa: E501
                "download_checks.json",
                28267,
                "sha256:d3622e1fa19c161d3cf704927711b453d593a3f1eb0f2e0838c3136907935151",
                "none stated",
            ),
            pins.PinnedFile(
                "https://raw.githubusercontent.com/TRvlvr/application_data/22b79fc01ada8f3b9e3526ad0ed645af414a7cde/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml",  # noqa: E501
                "model_bs_roformer_ep_317_sdr_12.9755.yaml",
                2273,
                "sha256:2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f",
                "none stated",
            ),
            pins.PinnedFile(
                "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt",  # noqa: E501
                "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
                639331213,
                "sha256:5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa",
                "none stated",
            ),
        ),
        "none stated",
    )


def test_the_folder_of_the_bundle_is_named_by_the_checksums_of_its_files(pins, tmp_path):
    expected = "4dd4cc225718df3029ea2cc07f1108d9aa3f430f147df4c86fe3eee904e431ef"
    assert pins.file_dir("separator_roformer", tmp_path) == (
        tmp_path / "files--separator_roformer" / expected
    )


def test_the_folder_of_a_bundle_changes_with_a_checksum_or_the_order(pins, tmp_path, bundle):
    import dataclasses

    folder = pins.file_dir("trial_bundle", tmp_path)
    joined = "\n".join(f.digest for f in bundle.files).encode("utf-8")
    assert folder == tmp_path / "files--trial_bundle" / hashlib.sha256(joined).hexdigest()
    reordered = pins.PinnedBundle(bundle.files[::-1], bundle.license)
    other = dataclasses.replace(bundle.files[1], digest=sha256(SECOND + b"!"))
    changed = pins.PinnedBundle((bundle.files[0], other), bundle.license)
    names = set()
    for entry in (bundle, reordered, changed):
        pins.MODELS["trial_bundle"] = entry  # the registry is a copy made by the fixture
        names.add(pins.file_dir("trial_bundle", tmp_path).name)
    assert len(names) == 3


def test_a_bundle_is_downloaded_file_by_file_into_one_folder(pins, tmp_path, bundle):
    opener = serving(bundle)
    folder = pins.fetch_file("trial_bundle", tmp_path, opener=opener)
    assert folder == str(pins.file_dir("trial_bundle", tmp_path))
    assert (Path(folder) / "list.json").read_bytes() == FIRST
    assert (Path(folder) / "weights.ckpt").read_bytes() == SECOND
    assert parts(Path(folder)) == []
    assert opener.urls == [f.url for f in bundle.files]


def test_a_bundle_already_checked_is_neither_downloaded_nor_read_again(
    pins, tmp_path, monkeypatch, bundle, witnessed
):
    opener = serving(bundle)
    folder = pins.fetch_file("trial_bundle", tmp_path, opener=opener)
    forbid_reading(pins, monkeypatch)
    assert pins.fetch_file("trial_bundle", tmp_path, opener=opener) == folder
    assert len(opener.urls) == 2


def test_a_wrong_second_file_is_refused_and_the_first_stays(pins, tmp_path, bundle):
    opener = serving(bundle, second=SECOND[:-1] + b"X")
    with pytest.raises(pins.PinMismatch) as caught:
        pins.fetch_file("trial_bundle", tmp_path, opener=opener)
    message = str(caught.value)
    assert "weights.ckpt" in message and "nothing was kept" in message
    assert "\n" not in message and "example.invalid" not in message
    folder = pins.file_dir("trial_bundle", tmp_path)
    assert (folder / "list.json").read_bytes() == FIRST
    assert not (folder / "weights.ckpt").exists()
    assert parts(folder) == []


def test_only_the_missing_file_of_a_bundle_is_downloaded(pins, tmp_path, bundle):
    folder = pins.file_dir("trial_bundle", tmp_path)
    folder.mkdir(parents=True)
    (folder / "list.json").write_bytes(FIRST)
    opener = serving(bundle)
    assert pins.fetch_file("trial_bundle", tmp_path, opener=opener) == str(folder)
    assert opener.urls == [bundle.files[1].url]
    assert (folder / "weights.ckpt").read_bytes() == SECOND


def test_a_bundle_copied_by_hand_is_checked_and_served_without_download(
    pins, tmp_path, monkeypatch, bundle
):
    folder = pins.file_dir("trial_bundle", tmp_path)
    folder.mkdir(parents=True)
    (folder / "list.json").write_bytes(FIRST)
    (folder / "weights.ckpt").write_bytes(SECOND)
    reads = count_reads(pins, monkeypatch)
    opener = BundleOpener({})
    assert pins.fetch_file("trial_bundle", tmp_path, opener=opener) == str(folder)
    assert opener.urls == []
    assert sorted(Path(p).name for p in reads) == ["list.json", "weights.ckpt"]


@pytest.mark.parametrize(
    "copied",
    [
        {"list.json": FIRST[:-1] + b"X"},
        {"list.json": FIRST, "weights.ckpt": SECOND + b"more"},
    ],
    ids=["the first alone, wrong", "the second wrong"],
)
def test_a_wrong_file_copied_by_hand_into_a_bundle_is_refused_and_left(
    pins, tmp_path, bundle, copied
):
    folder = pins.file_dir("trial_bundle", tmp_path)
    folder.mkdir(parents=True)
    for filename, data in copied.items():
        (folder / filename).write_bytes(data)
    opener = serving(bundle)
    with pytest.raises(pins.PinMismatch, match="delete it to have it downloaded again"):
        pins.fetch_file("trial_bundle", tmp_path, opener=opener)
    assert opener.urls == []
    for filename, data in copied.items():
        assert (folder / filename).read_bytes() == data


def test_a_bundle_with_an_address_that_is_not_https_is_refused_before_anything(
    pins, tmp_path, monkeypatch, bundle
):
    import dataclasses

    plain = dataclasses.replace(bundle.files[1], url="http://example.invalid/b/weights.ckpt")
    monkeypatch.setitem(
        pins.MODELS, "trial_bundle", pins.PinnedBundle((bundle.files[0], plain), "x")
    )
    opener = serving(bundle)
    with pytest.raises(ValueError, match="https"):
        pins.fetch_file("trial_bundle", tmp_path, opener=opener)
    assert opener.urls == []
    assert list(tmp_path.iterdir()) == []


def test_a_download_cut_by_the_end_of_the_process_is_never_served(pins, tmp_path, bundle):
    cut = serving(bundle, killed_at=bundle.files[1].url)
    with pytest.raises(Killed):
        pins.fetch_file("trial_bundle", tmp_path, opener=cut)
    folder = pins.file_dir("trial_bundle", tmp_path)
    assert (folder / "list.json").read_bytes() == FIRST
    assert not (folder / "weights.ckpt").exists() and parts(folder) == []
    # a process killed outright leaves its partial download: it is never taken for the file
    (folder / "weights.ckpt.part-left").write_bytes(SECOND[:4])
    opener = serving(bundle)
    assert pins.fetch_file("trial_bundle", tmp_path, opener=opener) == str(folder)
    assert opener.urls == [bundle.files[1].url]
    assert (folder / "weights.ckpt").read_bytes() == SECOND


def test_resolve_checks_every_file_of_a_bundle_in_an_override_folder(
    pins, tmp_path, monkeypatch, bundle
):
    opener = BundleOpener({})
    monkeypatch.setattr(pins, "OPEN", opener)
    override = tmp_path / "mine"
    override.mkdir()
    (override / "list.json").write_bytes(FIRST)
    with pytest.raises(FileNotFoundError):  # two of the three files: never served
        pins.resolve("trial_bundle", tmp_path, override=str(override))
    (override / "weights.ckpt").write_bytes(SECOND)
    assert pins.resolve("trial_bundle", tmp_path, override=str(override)) == str(override)
    (override / "weights.ckpt").write_bytes(SECOND[:-1] + b"X")
    with pytest.raises(pins.PinMismatch) as caught:
        pins.resolve("trial_bundle", tmp_path, override=str(override))
    override_advice(str(caught.value), override)
    assert opener.urls == []


def test_resolve_fetches_a_bundle_into_the_model_cache(pins, tmp_path, monkeypatch, bundle):
    opener = serving(bundle)
    monkeypatch.setattr(pins, "OPEN", opener)
    assert pins.resolve("trial_bundle", tmp_path) == str(pins.file_dir("trial_bundle", tmp_path))
    assert opener.urls == [f.url for f in bundle.files]


def test_the_optional_layers_name_models_of_the_registry(pins):
    assert set(pins.LAYERS) <= set(pins.MODELS)
    assert pins.LAYERS == {
        "separator_roformer": pins.OptionalLayer(
            "/opt/fullcast/separator-roformer", "SEPARATOR_ROFORMER=1"
        ),
        "structure": pins.OptionalLayer("/opt/fullcast/structure-model", "STRUCTURE_MODEL=1"),
    }


# -- fix of the earlier tasks ----------------------------------------------------------------


@pytest.mark.parametrize("data", [CONTENT + b"x" * 100, CONTENT[:-1] + b"X"])
def test_a_refused_download_says_what_to_do(pins, tmp_path, trial, data):
    with pytest.raises(pins.PinMismatch) as caught:
        pins.fetch_file("trial", tmp_path, opener=FakeOpener(data))
    message = str(caught.value)
    assert "trial.bin" in message and "nothing was kept: run again" in message
    assert (
        "if this happens again, the file served at its address is no longer the pinned file"
        in message
    )
    assert "the registry of the engine image needs reviewing" in message
    assert "\n" not in message and "example.invalid" not in message


def test_weights_whose_licence_is_not_settled_are_never_in_the_default_image(pins):
    # the structure model's licence says MIT and CC-BY-NC-SA-4.0: it stays said, in a layer
    structure = pins.MODELS["structure"].license
    assert "MIT" in structure and "CC-BY-NC-SA-4.0" in structure
    assert "structure" in pins.LAYERS
    # the BS-Roformer weights state no licence: also only in a layer, the licence said as such
    assert pins.MODELS["separator_roformer"].license == "none stated"
    assert "separator_roformer" in pins.LAYERS
