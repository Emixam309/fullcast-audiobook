"""The worker's entry on Windows without Docker: started by path by ``fullcast.native``.

It says where things are, under the names the engine image uses, then runs the same loop as in
the container (``fullcast.worker.main``). The variables reach every process the worker starts;
nothing is read from the user's own environment but the PATH (ffmpeg).

The processes the engine starts import this file again: nothing happens at import.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _taken(argv: list[str], name: str) -> str:
    at = argv.index(name)
    value = argv[at + 1]
    del argv[at : at + 2]
    return value


def end_together() -> int | None:
    """Everything this process starts ends with it, however it ends, as with a container: a job
    whose only handle is held here, returned (None: refused). Without it, the engine's processes
    would outlive a worker that crashed, and keep the GPU."""
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [
            ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD),
            ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD), ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
            ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4),
        ]  # fmt: skip

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    )  # fmt: skip
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = kernel.CreateJobObjectW(None, None)
    if (
        job
        and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        return job
    sys.stderr.write("note: the engine's processes could not be tied to the worker\n")
    return None


def main(argv: list[str]) -> None:
    engine = Path(_taken(argv, "--engine"))
    files, models = _taken(argv, "--files"), _taken(argv, "--models")
    # torch brings the CUDA libraries; Whisper, which may be loaded without torch, looks for them
    # on the PATH
    cuda = engine / "python" / "Lib" / "site-packages" / "torch" / "lib"
    os.environ.update(
        PATH=str(cuda) + os.pathsep + os.environ.get("PATH", ""),
        FULLCAST_ENGINE_FILES=files,
        FULLCAST_MODELS_DIR=models,
        FULLCAST_NATIVE="1",
        FULLCAST_LORA_TRAINER=str(engine / "voxcpm-train"),
        FULLCAST_SEPARATOR_ROFORMER=str(engine / "layers" / "separator-roformer"),
        FULLCAST_STRUCTURE_MODEL=str(engine / "layers" / "structure-model"),
        TRITON_CACHE_DIR=str(engine / "triton"),
        # the model cache holds copies instead of links when Windows refuses links: expected
        HF_HUB_DISABLE_SYMLINKS_WARNING="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        PYTHONUTF8="1",
    )
    # last: the engine's own packages always win over what lies beside this package
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    from fullcast.worker import main as worker

    worker.main(argv)


if __name__ == "__main__":
    _job = end_together()  # held until this process ends
    main(sys.argv[1:])
