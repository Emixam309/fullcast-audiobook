"""Runs the official training script on Windows, where no process can send SIGTERM to another.

``python train_child.py SCRIPT ARGS...``: the script runs as the main program, in this process.
Once this process's input is closed (the worker asks to stop, or is gone), SIGTERM is raised
here: the script's own handler saves the step in progress and exits, as it does on Linux. Started
by ``media_lora.OfficialTrainer``. Standard library only.
"""

import _thread
import os
import runpy
import signal
import sys
import threading


def _stop_when_closed(handle: int) -> None:
    while os.read(handle, 4096):
        pass
    _thread.interrupt_main(signal.SIGTERM)


def _leave(signum: int, frame: object) -> None:
    """Before the script has a handler of its own there is nothing to save."""
    os._exit(128 + signum)


def main() -> None:
    signal.signal(signal.SIGTERM, _leave)
    # the pipe is kept out of descriptor 0: a program started while a thread reads it would hang
    watched = os.dup(0)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    threading.Thread(target=_stop_when_closed, args=(watched,), daemon=True).start()
    del sys.argv[0]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
