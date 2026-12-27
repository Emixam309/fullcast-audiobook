"""The route of the Voice bank view: ``GET /api/bank``, which writes nothing.

The entries of the machine's voice bank (``casting.bank``), each with its facts and its sounds.
They belong to no work: the reading boundary was judged when each was kept, and what an entry
shows of a voice not read yet is decided there (``Entry.public``, ``Entry.shown_text``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fullcast import machine
from fullcast.casting import bank
from fullcast.casting.bank_refs import SOUNDS_DIR
from fullcast.ui.routing import Request, route


def _entry_view(request: Request, folder: Path, entry: bank.Entry) -> dict[str, Any]:
    refs = []
    for ref in entry.refs:
        try:
            audio = request.app.listed_media_url(
                ref.path, volume=None, bank=folder / SOUNDS_DIR, of_work=False
            )
        except ValueError:  # missing, or not a sound the page plays
            audio = None
        refs.append({"key": entry.shown_key(ref), "audio": audio, "seconds": ref.seconds,
                     "transcript": entry.shown_text(ref)})  # fmt: skip
    return {**entry.public(), "refs": refs}


@route("GET", "/api/bank")
def get_bank(request: Request) -> dict[str, Any]:
    folder = machine.bank_folder()
    state = "unset" if folder is None else "ok" if folder.is_dir() else "missing"
    found, unreadable = bank.entries(folder) if state == "ok" else ([], 0)
    return {
        "folder": state,
        "language": request.project.language,
        "unreadable": unreadable,
        "entries": [_entry_view(request, folder, entry) for entry in found],
    }
