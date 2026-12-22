"""The host package must stay importable without any GPU or engine library."""

import json
import pkgutil
import subprocess
import sys

import fullcast

FORBIDDEN = (
    "torch",
    "faster_whisper",
    "nanovllm_voxcpm",
    "voxcpm",
    "numpy",
    "scipy",
    "soundfile",
    "librosa",
    "speechbrain",
)
WORKER_PREFIX = "fullcast.worker"
# The only worker modules the host imports: the package marker and the shared protocol.
HOST_WORKER_MODULES = ("fullcast.worker", "fullcast.worker.protocol")
# Checks on audio: numpy arrays, run in the engine container only.
AUDIO_MODULES = (
    "fullcast.quality.signal",
    "fullcast.quality.tag_cut",
    "fullcast.quality.voice_drift",
    "fullcast.quality.take_check",
    "fullcast.quality.judge",
)


def _raise_import_error(name: str) -> None:
    raise  # re-raise the import failure instead of silently skipping the subpackage


def host_modules() -> list[str]:
    names = [
        info.name
        for info in pkgutil.walk_packages(
            fullcast.__path__, prefix="fullcast.", onerror=_raise_import_error
        )
        if (info.name in HOST_WORKER_MODULES or not info.name.startswith(WORKER_PREFIX + "."))
        and info.name not in AUDIO_MODULES
    ]
    return ["fullcast", *sorted(names)]


def test_host_modules_include_cli():
    assert "fullcast.cli" in host_modules()


def test_host_modules_include_the_worker_protocol_only():
    names = host_modules()
    assert "fullcast.worker.protocol" in names
    assert "fullcast.worker.main" not in names


def test_host_never_imports_gpu_libraries():
    code = (
        "import importlib, json, sys\n"
        f"for name in {host_modules()!r}:\n"
        "    importlib.import_module(name)\n"
        f"print(json.dumps([m for m in {FORBIDDEN!r} if m in sys.modules]))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []


def test_host_modules_include_the_host_safe_checks_only():
    names = host_modules()
    for name in ("fullcast.quality.transcript", "fullcast.quality.verdict",
                 "fullcast.quality.text_check", "fullcast.quality.report",
                 "fullcast.quality.phonemes"):  # fmt: skip
        assert name in names
    assert not set(AUDIO_MODULES) & set(names)


def loads_numpy(name: str) -> bool:
    """Whether importing ``name`` alone, in a fresh interpreter, loads numpy."""
    code = (
        f"import importlib, sys\nimportlib.import_module({name!r})\nprint('numpy' in sys.modules)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip() == "True"


def test_every_audio_module_really_needs_numpy():
    # a module listed as audio-only escapes the host check above: each must earn its place
    for name in AUDIO_MODULES:
        assert loads_numpy(name), name


def test_the_numpy_check_would_catch_a_host_module_listed_as_audio():
    assert not loads_numpy("fullcast.quality.verdict")
