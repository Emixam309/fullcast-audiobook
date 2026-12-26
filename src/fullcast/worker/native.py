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


def main(argv: list[str]) -> None:
    engine = Path(_taken(argv, "--engine"))
    files, models = _taken(argv, "--files"), _taken(argv, "--models")
    os.environ.update(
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
    main(sys.argv[1:])
