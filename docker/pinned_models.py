"""Models used by the engine image, pinned so that the same bytes are used everywhere.

Nothing is baked into the image: each entry is downloaded on first use into the model cache
(a Docker volume mounted at /models by default), then reused offline. There are three kinds of
entry:

- a pinned model: a Hugging Face repository at an exact revision, optionally with the checksum of
  each of its files;
- a pinned file: one file at a fixed address, with its size and checksum, kept under
  ``<cache>/files--<name>/<checksum>/<file>``;
- a pinned bundle: several pinned files that must be together in one folder, kept under
  ``<cache>/files--<name>/<SHA-256 of their checksums>/``; each is taken as a pinned file is.

An optional layer is a set of packages in a folder of their own, installed only when the image is
built with an argument (``LAYERS``): a model that needs one is served only by an image that has it.

A file pinned by a checksum is checked against it before its first use, downloaded or already
there, and the check is remembered: a witness under ``<cache>/verified`` keeps the file's size,
date and path, so a large file is not read again while they stay the same. A file smaller than
``ALWAYS_READ_BELOW`` is read again at each use. A file found in place that is not the pinned
one is never served, deleted, moved nor changed: ``PinMismatch`` says what to do. A download that
is not the pinned file is deleted, and stops as soon as it is longer than the pinned size.
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CACHE = Path("/models")

ALWAYS_READ_BELOW = 1 << 20  # smaller files are checked against their checksum at each use
_CHUNK = 1 << 20
_ALGORITHMS = ("sha256", "sha1")
_STALE_PART_S = 86400  # partial downloads older than this were left by a process that died

# Folders under which a witness could not be written, already said on the error output.
_WITNESS_WARNED: set[str] = set()


@dataclass(frozen=True)
class PinnedModel:
    repo_id: str
    revision: str
    license: str
    # Only these files are fetched (None: the whole repository).
    allow_patterns: tuple[str, ...] | None = None
    # (file name, "sha256:<hex>"): the files checked against their checksum before their first use.
    digests: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PinnedFile:
    url: str
    filename: str
    size: int
    digest: str  # "<algorithm>:<hex>", the algorithm among sha256 and sha1
    license: str


@dataclass(frozen=True)
class PinnedBundle:
    files: tuple[PinnedFile, ...]  # in the order they are taken: the small ones first
    license: str


@dataclass(frozen=True)
class OptionalLayer:
    path: str
    build_arg: str


class PinMismatch(Exception):
    """A file is not the pinned one. The message holds on one line and says what to do."""


MODELS: dict[str, PinnedModel | PinnedFile | PinnedBundle] = {
    # Speech synthesis.
    "voxcpm2": PinnedModel(
        "openbmb/VoxCPM2", "32279effe8c19989596f05d353d1447f51d9e915", "Apache-2.0"
    ),
    # Transcription for quality control (CTranslate2 conversion of Whisper large-v3-turbo).
    # The repository moved from mobiuslabsgmbh/ to dropbox-dash/; the revision is unchanged.
    "whisper": PinnedModel(
        "dropbox-dash/faster-whisper-large-v3-turbo",
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "MIT",
    ),
    # Speaker embeddings (voice similarity).
    "ecapa": PinnedModel(
        "speechbrain/spkrec-ecapa-voxceleb",
        "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286",
        "Apache-2.0",
        allow_patterns=("hyperparams.yaml", "*.ckpt", "label_encoder.txt"),
    ),
    # Source separation (Demucs, htdemucs): voices apart from music and effects.
    "separator": PinnedModel(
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
    ),
    # Speech emotion recognition; this model runs code shipped with its weights (custom_interface.py, and the constructors named in hyperparams.yaml): both files are pinned by the revision and by their checksums.  # noqa: E501
    "emotion": PinnedModel(
        "speechbrain/emotion-recognition-wav2vec2-IEMOCAP",
        "117a9c3dff08be81a3628eecf6a66b547ec1659b",
        "Apache-2.0",
        allow_patterns=(
            "hyperparams.yaml",
            "custom_interface.py",
            "label_encoder.txt",
            "model.ckpt",
            "wav2vec2.ckpt",
        ),
        digests=(
            (
                "hyperparams.yaml",
                "sha256:4519de8fee8fef69ae5aeb8d2d307fa45a5d1795f0597b06e42aebbd96597237",
            ),
            (
                "custom_interface.py",
                "sha256:b3b2060058f220e40c582f91da38cee416b3ce80a365f7dee46063a04ed180d7",
            ),
            (
                "label_encoder.txt",
                "sha256:30afecda60619b67b50375bac880df4edc3862c14fb724c86701200b13e080ca",
            ),
            (
                "model.ckpt",
                "sha256:e351bafc8c0a2699f174e2f43f13e732836731621a8e595b53ddaf5334abcefb",
            ),
            (
                "wav2vec2.ckpt",
                "sha256:b6db170a487b2912cfe10359fad40dbb7563120656f26f47c521b1c7e578bdd0",
            ),
        ),
    ),
    # Emotion, base encoder: the classifier loads its base encoder through this repository.
    "emotion_encoder": PinnedModel(
        "facebook/wav2vec2-base",
        "0b5b8e868dd84f03fd87d01f9c4ff0f080fecfe8",
        "Apache-2.0",
        allow_patterns=("config.json", "preprocessor_config.json", "pytorch_model.bin"),
        digests=(
            (
                "config.json",
                "sha256:4937977e24d12d1bba70cdce8709c3c04807a8e4ae8ddac4229c48c436ae99ae",
            ),
            (
                "preprocessor_config.json",
                "sha256:b225d617c025463b9e157e06afea8b90dc7078fc70b013c533328423e0486b4a",
            ),
            (
                "pytorch_model.bin",
                "sha256:3249fe98bfc62fcbc26067f724716a6ec49d12c4728a2af1df659013905dff21",
            ),
        ),
    ),
    # Phonemes heard in a sound, to measure a respelling tried with "lexicon try". The weights are
    # the safetensors file of the conversion the hub's bot proposed for this repository (a revision
    # pinned by its commit), so no pickle is read.
    "phonemes": PinnedModel(
        "facebook/wav2vec2-xlsr-53-espeak-cv-ft",
        "3e836924cfd3b858a0bbdbc1f7ef412105d00446",
        "Apache-2.0",
        allow_patterns=(
            "config.json",
            "preprocessor_config.json",
            "vocab.json",
            "model.safetensors",
        ),
        digests=(
            (
                "config.json",
                "sha256:4609fb49b7e1d28aecb2840da1926c40bd915bc6f1120a940afacf7159bbfb13",
            ),
            (
                "preprocessor_config.json",
                "sha256:a2254a5b58f72cd4de3632f8eee64f3f098b7c1402128d2f419e7d00ae13e335",
            ),
            (
                "vocab.json",
                "sha256:d732ab2456c0c017930001dc9af0b41b3b93d25b2eb9740bf9d925508d7d87d0",
            ),
            (
                "model.safetensors",
                "sha256:cd23ca5a57a252ee44abfea3b06d28020285015b83b8bb0e59293193ef8c2bd4",
            ),
        ),
    ),
    # Beat and downbeat tracking (beat_this); SHA-1 is the only checksum its host publishes.
    "beats": PinnedFile(
        "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt",
        "final0.ckpt",
        81058141,
        "sha1:e1506282faf66ca10e8ab50ee26bd542b7b9ff0a",
        "MIT",
    ),
    # Optional second separator: BS-Roformer weights, their configuration, and the model list
    # audio-separator reads before loading them; with the three files together, using it reaches
    # no network. No licence is stated for any of them.
    "separator_roformer": PinnedBundle(
        (
            PinnedFile(
                "https://raw.githubusercontent.com/TRvlvr/application_data/8a65b784b5f075e46c43537cb0f3de3a802d00a9/filelists/download_checks.json",  # noqa: E501
                "download_checks.json",
                28267,
                "sha256:d3622e1fa19c161d3cf704927711b453d593a3f1eb0f2e0838c3136907935151",
                "none stated",
            ),
            PinnedFile(
                "https://raw.githubusercontent.com/TRvlvr/application_data/22b79fc01ada8f3b9e3526ad0ed645af414a7cde/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml",  # noqa: E501
                "model_bs_roformer_ep_317_sdr_12.9755.yaml",
                2273,
                "sha256:2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f",
                "none stated",
            ),
            PinnedFile(
                "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt",  # noqa: E501
                "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
                639331213,
                "sha256:5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa",
                "none stated",
            ),
        ),
        "none stated",
    ),
    # Optional structure model (All-In-One, the eight folds of harmonix-all): beats, downbeats
    # and labelled segments. Its Hugging Face page says MIT; the checkpoint manifest of
    # all-in-one-infer says CC-BY-NC-SA-4.0: not settled, hence an image layer off by default.
    "structure": PinnedModel(
        "taejunkim/allinone",
        "379e5fd010b3fdd0ee8381ff8cbcfa51d70b5c19",
        "MIT on its Hugging Face page; CC-BY-NC-SA-4.0 in the all-in-one-infer manifest",
        allow_patterns=(
            "harmonix-fold0-0vra4ys2.pth",
            "harmonix-fold1-3ozjhtsj.pth",
            "harmonix-fold2-gmgo0nsy.pth",
            "harmonix-fold3-i92b7m8p.pth",
            "harmonix-fold4-1bql5qo0.pth",
            "harmonix-fold5-x4z5zeef.pth",
            "harmonix-fold6-x7t226rq.pth",
            "harmonix-fold7-qwwskhg6.pth",
        ),
        digests=(
            (
                "harmonix-fold0-0vra4ys2.pth",
                "sha256:0db596dfb0995f41d62f6267d76a9d54c046f1649bd35e1dbeca0c5f9a7b8acd",
            ),
            (
                "harmonix-fold1-3ozjhtsj.pth",
                "sha256:607b4864eaabccd4f6951410d5ea6676666ad1cfa6ce2e18bc99f3824b77c3b7",
            ),
            (
                "harmonix-fold2-gmgo0nsy.pth",
                "sha256:67c28ec7ca612d365e5fcb152f6530eb53e34c4303940afb30fd17a295c958a4",
            ),
            (
                "harmonix-fold3-i92b7m8p.pth",
                "sha256:446d05672b2669cdb7d9b8bbbc228a4f3592484335a7995cca89a744e3950ddc",
            ),
            (
                "harmonix-fold4-1bql5qo0.pth",
                "sha256:96327222ab9b33c005388b788ba602f529aa03cc4dde1c859c011f1004490493",
            ),
            (
                "harmonix-fold5-x4z5zeef.pth",
                "sha256:c87f162a1090290bcbb863688746784919cf912c56744fb3d81a1a7dba3b114e",
            ),
            (
                "harmonix-fold6-x7t226rq.pth",
                "sha256:13e7e639bf30fcd3fa049ad863088773a4e57b06d7c68581385b3ef625c60688",
            ),
            (
                "harmonix-fold7-qwwskhg6.pth",
                "sha256:b888b7fba95efa3d5a37ca013fe7efe2741621ea9ca335e6b2723e4fd0fade57",
            ),
        ),
    ),
    # Instruments heard in a track and likeness of tracks (Audio Spectrogram Transformer,
    # AudioSet).
    "instruments": PinnedModel(
        "MIT/ast-finetuned-audioset-10-10-0.4593",
        "f826b80d28226b62986cc218e5cec390b1096902",
        "BSD-3-Clause",
        allow_patterns=("config.json", "preprocessor_config.json", "model.safetensors"),
        digests=(
            (
                "config.json",
                "sha256:a93d525511d77e8ecc933d09674b85099815bbbb417c228a4edd655e252fb9ff",
            ),
            (
                "preprocessor_config.json",
                "sha256:8d04ba5a9c6fca5d39d0de2b1fd05ecf79deb589fbba279728bbebac39934231",
            ),
            (
                "model.safetensors",
                "sha256:ae0c1e2ad4e1381d851fa9bf298ba13ebc9c5a914cdee2dbe427a6583869924d",
            ),
        ),
    ),
}

# A model named here is served only by an image built with this argument; the folder is where the
# Dockerfile installs the optional packages.
LAYERS: dict[str, OptionalLayer] = {
    "separator_roformer": OptionalLayer("/opt/fullcast/separator-roformer", "SEPARATOR_ROFORMER=1"),
    "structure": OptionalLayer("/opt/fullcast/structure-model", "STRUCTURE_MODEL=1"),
}


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects to https addresses only."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise urllib.error.URLError("a redirect to an address that is not https was refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str):
    """Open ``url`` for reading: the default opener of pinned files."""
    request = urllib.request.Request(url, headers={"User-Agent": "fullcast-engine"})
    return urllib.request.build_opener(_HttpsOnlyRedirects()).open(request, timeout=60)


OPEN = open_url


def _split(digest: str) -> tuple[str, str]:
    algorithm, _, hex_digest = digest.partition(":")
    if algorithm not in _ALGORITHMS or not hex_digest:
        raise ValueError(f"unsupported checksum: {digest}")
    return algorithm, hex_digest


def file_digest(path: Path, algorithm: str) -> str:
    """Hexadecimal checksum of ``path``, read by chunks of a mebibyte."""
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _pinned_files(name: str) -> tuple[PinnedFile, ...]:
    """The files of pinned file or pinned bundle ``name``, in order."""
    entry = MODELS[name]
    if isinstance(entry, PinnedFile):
        return (entry,)
    if isinstance(entry, PinnedBundle):
        return entry.files
    raise TypeError(f"{name} is neither a pinned file nor a pinned bundle")


def file_dir(name: str, cache_dir: Path = DEFAULT_CACHE) -> Path:
    """Folder of pinned file or pinned bundle ``name`` in the model cache.

    A pinned file's folder is named by its checksum; a pinned bundle's, by the SHA-256 of the
    checksums of its files (``sha256:`` included), in order, joined by newlines.
    """
    files = _pinned_files(name)
    if isinstance(MODELS[name], PinnedBundle):
        key = hashlib.sha256("\n".join(f.digest for f in files).encode("utf-8")).hexdigest()
    else:
        key = _split(files[0].digest)[1]
    return Path(cache_dir) / f"files--{name}" / key


def _stamp(path: Path) -> tuple[int, str]:
    st = os.stat(path)  # follows links
    # The inode and the status change time cannot be set back by os.utime.
    return st.st_size, f"{st.st_size} {st.st_mtime_ns} {st.st_ino} {st.st_ctime_ns} {path}"


def _process_umask() -> int:
    """The process's file mode mask, read without changing it where the system allows."""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("Umask:"):
                    return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    mask = os.umask(0o022)  # elsewhere: read by setting it, then set back at once
    os.umask(mask)
    return mask


def _give_normal_mode(path: Path) -> None:
    """Give ``path`` (made by mkstemp, 0600) the mode a file created with open() would have.

    The mode is a comfort, the checksum is not: where the folder refuses it (a network share, a
    Docker volume backed by Windows), the file keeps its mode and is used all the same.
    """
    try:
        os.chmod(path, 0o666 & ~_process_umask())
    except OSError:
        pass


def _write_witness(cache_dir: Path, hex_digest: str, stamp: str) -> None:
    folder = Path(cache_dir) / "verified"
    temporary = None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # a unique name: containers sharing the model cache may have the same process numbers
        fd, name = tempfile.mkstemp(dir=folder, prefix=f"{hex_digest}.txt.tmp-")
        temporary = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(stamp + "\n")
        _give_normal_mode(temporary)
        os.replace(temporary, folder / f"{hex_digest}.txt")
    except OSError as error:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        if str(folder) not in _WITNESS_WARNED:
            _WITNESS_WARNED.add(str(folder))
            print(
                f"fullcast: cannot write under {folder} ({type(error).__name__}): "
                "pinned files are read again at each use",
                file=sys.stderr,
            )


def verify_once(path: Path, digest: str, cache_dir: Path = DEFAULT_CACHE) -> None:
    """Check ``path`` against ``digest`` before its first use, and remember the check.

    A file of at least ``ALWAYS_READ_BELOW`` bytes whose size, dates, inode and path match its
    witness is not read again. A file that does not match raises ``PinMismatch`` and is left as
    it is.
    """
    algorithm, expected = _split(digest)
    size, stamp = _stamp(path)  # FileNotFoundError for an absent file
    if size >= ALWAYS_READ_BELOW:
        witness = Path(cache_dir) / "verified" / f"{expected}.txt"
        try:
            if witness.read_text(encoding="utf-8").strip() == stamp:
                return
        except OSError:
            pass
    got = file_digest(path, algorithm)
    if got != expected:
        raise PinMismatch(
            f"{path} is not the pinned file (expected {digest}, got {algorithm}:{got})"
        )
    if _stamp(path)[1] == stamp:  # not changed while it was read
        _write_witness(cache_dir, expected, stamp)


def _check_model(name: str, folder: Path, cache_dir: Path) -> None:
    entry = MODELS[name]
    if not isinstance(entry, PinnedModel):
        raise TypeError(f"{name} is not a pinned model")
    for filename, digest in entry.digests:
        verify_once(Path(folder) / filename, digest, cache_dir)


def verify_model(name: str, folder: Path, cache_dir: Path = DEFAULT_CACHE) -> None:
    """Check each file of pinned model ``name`` that has a checksum, in ``folder``."""
    try:
        _check_model(name, folder, cache_dir)
    except PinMismatch as error:
        raise PinMismatch(
            f"{error}: remove this model's folder from the model cache to have it "
            "downloaded again (docs/developing/engine.md, section 5)"
        ) from None


def _remove_stale_parts(folder: Path, filename: str) -> None:
    now = time.time()
    for part in folder.glob(f"{filename}.part-*"):
        try:
            if now - part.stat().st_mtime > _STALE_PART_S:
                part.unlink()
        except OSError:
            pass


# What a refused download asks: the address may serve other bytes than the pinned ones.
_RUN_AGAIN = (
    "run again; if this happens again, the file served at its address is no longer the pinned "
    "file, and the registry of the engine image needs reviewing"
)


def fetch_file(name: str, cache_dir: Path = DEFAULT_CACHE, *, opener=None) -> str:
    """Folder of pinned file or pinned bundle ``name``, each file in it checked; each downloaded
    on first use.

    The files of a pinned bundle are taken in order, each as a pinned file is: a file refused
    raises ``PinMismatch``, and the files already checked stay. Every address and checksum of the
    entry is looked at before any request and any write.

    ``opener(url)`` returns a context manager whose value has ``read(size) -> bytes``; by default
    the module's ``OPEN``, read at call time.
    """
    files = _pinned_files(name)
    for entry in files:
        if not entry.url.lower().startswith("https://"):
            raise ValueError(
                f"the address of pinned file {entry.filename} is not https: the registry is wrong"
            )
        _split(entry.digest)
    folder = file_dir(name, cache_dir)
    if opener is None:
        opener = OPEN
    for entry in files:
        _fetch_one(entry, folder, cache_dir, opener)
    return str(folder)


def _fetch_one(entry: PinnedFile, folder: Path, cache_dir: Path, opener) -> None:
    """Check ``entry`` in ``folder``, or download it there, checked, if it is absent."""
    target = folder / entry.filename
    if os.path.lexists(target):  # a link to a missing file is there too, never overwritten
        advice = "delete it to have it downloaded again, or put the right file in its place"
        try:
            verify_once(target, entry.digest, cache_dir)
        except PinMismatch as error:
            raise PinMismatch(f"{error}: {advice}") from None
        except FileNotFoundError:
            raise PinMismatch(f"{target} is a link to a missing file: {advice}") from None
        return
    folder.mkdir(parents=True, exist_ok=True)
    _remove_stale_parts(folder, entry.filename)
    algorithm, expected = _split(entry.digest)
    # a unique name: containers sharing the model cache may have the same process numbers
    fd, name_of_part = tempfile.mkstemp(dir=folder, prefix=f"{entry.filename}.part-")
    part = Path(name_of_part)
    h = hashlib.new(algorithm)
    n = 0
    try:
        with os.fdopen(fd, "wb") as out, opener(entry.url) as response:
            # never more than one byte past the pinned size is asked for
            while chunk := response.read(min(_CHUNK, entry.size + 1 - n)):
                n += len(chunk)
                if n > entry.size:
                    break
                h.update(chunk)
                out.write(chunk)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if n > entry.size:
        part.unlink(missing_ok=True)
        raise PinMismatch(
            f"the downloaded file {entry.filename} is not the pinned file (expected {entry.size} "
            f"bytes and {entry.digest}, got more than {entry.size} bytes): nothing was kept: "
            f"{_RUN_AGAIN}"
        )
    got = h.hexdigest()
    if n != entry.size or got != expected:
        part.unlink(missing_ok=True)
        raise PinMismatch(
            f"the downloaded file {entry.filename} is not the pinned file (expected {entry.size} "
            f"bytes and {entry.digest}, got {n} bytes and {algorithm}:{got}): nothing was kept: "
            f"{_RUN_AGAIN}"
        )
    try:
        _give_normal_mode(part)
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    _write_witness(cache_dir, expected, _stamp(target)[1])


def resolve(name: str, cache_dir: Path = DEFAULT_CACHE, override: str | None = None) -> str:
    """Local directory of a pinned entry, downloaded into ``cache_dir`` on first use.

    ``override`` (a local directory) bypasses the cache, for models already on disk. Either way,
    each file pinned by a checksum is checked against it.
    """
    entry = MODELS[name]
    if override and not Path(override).is_dir():
        raise FileNotFoundError(f"model directory not found: {override}")
    if override:
        try:
            if isinstance(entry, (PinnedFile, PinnedBundle)):
                for file in _pinned_files(name):
                    verify_once(Path(override) / file.filename, file.digest, cache_dir)
            else:
                _check_model(name, Path(override), cache_dir)
        except PinMismatch as error:
            raise PinMismatch(
                f"{error}: put the right file in {override}, "
                "or remove the override to use the model cache"
            ) from None
        return override
    if isinstance(entry, (PinnedFile, PinnedBundle)):
        return fetch_file(name, cache_dir)
    from huggingface_hub import snapshot_download

    folder = snapshot_download(
        entry.repo_id,
        revision=entry.revision,
        cache_dir=str(cache_dir),
        allow_patterns=list(entry.allow_patterns) if entry.allow_patterns else None,
    )
    verify_model(name, Path(folder), cache_dir)
    return folder
