"""Where a reference of ``cast.json`` is: in the work, or in the machine's voice bank.

A value of ``refs`` is a path relative to the project, or ``bank:<sound>``: a recording of the
voice bank (``casting.bank``), read there and never copied. ``ref_file`` is the one way from the
value to the file; ``shown`` the way back, for what is printed. Nothing here writes in the bank,
and a missing one is no error: the value then leads to a file that does not exist, which every
reader reports as a missing reference, with ``problem``'s words.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from fullcast import filememo, machine

PREFIX = "bank:"
SOUNDS_DIR = "sounds"
# the start of the sha256 of the recording, and its suffix
SOUND_NAME = re.compile(r"[0-9a-f]{16}\.[a-z0-9]{1,8}")
# where a value leads on a machine without a bank: nothing is ever written there
_NOWHERE = ("build", "no-voice-bank")


def in_bank(value: str) -> bool:
    return value.startswith(PREFIX)


def is_sound_name(name: object) -> bool:
    return isinstance(name, str) and SOUND_NAME.fullmatch(name) is not None


def folder() -> Path | None:
    """The bank's folder as the machine's settings name it (it may not be there)."""
    return filememo.read("bank folder", machine.settings_path(), machine.bank_folder)


def _sounds(root: Path) -> Path:
    return (folder() or Path(root).joinpath(*_NOWHERE)) / SOUNDS_DIR


def ref_file(root: Path, value: str) -> Path:
    """The file of a reference as ``cast.json`` writes it."""
    if in_bank(value) and is_sound_name(name := value.removeprefix(PREFIX)):
        return _sounds(root) / name
    return Path(root).joinpath(*value.split("/"))


def reads_bank(root: Path, path: Path) -> bool:
    """Whether ``path`` (of ``ref_file``, or its transcript) is a file of the bank."""
    return path.parent == _sounds(root)


def shown(root: Path, path: Path) -> str:
    """A reference, or its transcript, as it is said: ``bank:...``, else relative to the project
    when inside it."""
    if reads_bank(root, path):
        return PREFIX + path.name
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def problem() -> str:
    """Why a file of the bank is not there, and what to do."""
    base = folder()
    if base is None:
        return (
            "read from the voice bank, and this machine has none: name its folder with "
            "fullcast bank folder <path>"
        )
    if not base.is_dir():
        return (
            "read from the voice bank, whose folder is not there (a drive not connected?): "
            "bring it back, or name another one with fullcast bank folder <path>"
        )
    return (
        "read from the voice bank, which does not hold this file any more: put it back, give the "
        "voice another reference with fullcast cast add, or, when it is not the right folder, "
        "name the other one with fullcast bank folder <path>"
    )


def outside(root: Path, paths: Iterable[Path]) -> list[Path]:
    """What a worker session must be given of ``paths``: those outside the project, resolved;
    the folder of the bank's sounds once, for them all."""
    top = Path(root).resolve()
    found = set()
    for path in paths:
        if folder() is not None and reads_bank(root, path):
            found.add(path.parent)
        elif not (real := path.resolve()).is_relative_to(top):
            found.add(real)
    return sorted(found)
