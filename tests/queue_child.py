"""The child of the queue's tests: ``fullcast produce`` on the fake engine image.

``queue_child.py <folder> produce <vol> ...``. Every child shares the GPU lock of ``<folder>``.
Each step leaves a marker ``<vol>.<step>.in`` and, once run, ``<vol>.<step>.done`` in
``<folder>/marks``; a step named in ``<folder>/holds.json`` (``["vol01.audit"]``) waits for
the marker ``<vol>.<step>.go`` before it runs.
"""

import json
import os
import sys
import time
from pathlib import Path

from fullcast import cli, gpu_activity, machine, produce
from test_generate import Engine

PATIENCE = 90.0  # a gate nobody opens fails its test instead of hanging it


def main(folder: Path, argv: list[str]) -> int:
    volume = argv[1]
    # what conftest does in the test process: never the machine's settings, never its GPU
    machine.settings_path = lambda: folder / "machine-settings" / machine.SETTINGS_NAME
    gpu_activity.default_probe = lambda: gpu_activity.NoProbe("probe off in tests")
    marks = folder / "marks"
    marks.mkdir(exist_ok=True)
    try:
        holds = json.loads((folder / "holds.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        holds = []
    own = folder / "children" / f"{volume}-{os.getpid()}"
    own.mkdir(parents=True)
    engine = Engine(None, own)
    engine.harness.lock_dir = folder / "lock"
    produce._default_session = lambda: engine.session

    def marked(name, runner):
        def run(ctx):
            (marks / f"{volume}.{name}.in").write_text(str(os.getpid()), encoding="utf-8")
            if f"{volume}.{name}" in holds:
                deadline = time.monotonic() + PATIENCE
                while not (marks / f"{volume}.{name}.go").exists():
                    if time.monotonic() > deadline:
                        raise RuntimeError(f"{volume}.{name}: never let go")
                    time.sleep(0.02)
            runner(ctx)
            (marks / f"{volume}.{name}.done").touch()

        return run

    for name, runner in list(produce.RUNNERS.items()):
        produce.RUNNERS[name] = marked(name, runner)
    cli.configure_streams()
    print(f"child é≠: input {sys.stdin.read()!r}")
    return cli.main(argv)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
