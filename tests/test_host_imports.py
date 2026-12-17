"""The host package must stay importable without any GPU or engine library."""

import json
import pkgutil
import subprocess
import sys

import fullcast

FORBIDDEN = ("torch", "faster_whisper", "nanovllm_voxcpm", "voxcpm")
WORKER_PREFIX = "fullcast.worker"
# The only worker modules the host imports: the package marker and the shared protocol.
HOST_WORKER_MODULES = ("fullcast.worker", "fullcast.worker.protocol")


def _raise_import_error(name: str) -> None:
    raise  # re-raise the import failure instead of silently skipping the subpackage


def host_modules() -> list[str]:
    names = [
        info.name
        for info in pkgutil.walk_packages(
            fullcast.__path__, prefix="fullcast.", onerror=_raise_import_error
        )
        if info.name in HOST_WORKER_MODULES or not info.name.startswith(WORKER_PREFIX + ".")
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
