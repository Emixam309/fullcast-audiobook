"""Changing cast.json from a command (``cast add``, ``cast approve``): read, change, check,
write atomically; a change that leaves the file invalid is undone."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.casting.bank_refs import ref_file
from fullcast.casting.cast import CAST_FILE, check_cast_file
from fullcast.spoilers import atomic_write_text, volume_number


def same_file(root: Path, a: str, b: str) -> bool:
    """Whether two references of cast.json (of the work in ``root``) name one file, as the
    platform sees it: asked to the disk when both exist (it knows whether it folds case),
    else compared after the platform's own folding (``os.path.normcase``)."""
    if a == b:
        return True
    first, second = ref_file(root, a), ref_file(root, b)
    if first.exists() and second.exists():
        try:
            return os.path.samefile(first, second)
        except OSError:
            pass
    return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))


def voice_entry(data: dict[str, Any], voice: str, volume: str | None) -> dict[str, Any]:
    """The entry of ``voice`` in the shared part, or in ``volume``'s block; created empty
    when missing (a block for the same volume number under another spelling is reused)."""
    if volume is None:
        part = data.setdefault("voices", {})
    else:
        blocks = data.setdefault("volumes", {})
        name = next((b for b in blocks if volume_number(b) == volume_number(volume)), volume)
        part = blocks.setdefault(name, {})
    return part.setdefault(voice, {})


def edit_cast(project: Any, change: Callable[[dict[str, Any]], None]) -> None:
    """Apply ``change`` to the data of cast.json (an empty cast when there is no file)."""
    path = Path(project.root) / CAST_FILE
    before = path.read_text(encoding="utf-8") if path.is_file() else None
    data = json.loads(before) if before is not None else {"voices": {}}
    change(data)
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    try:
        check_cast_file(project)
    except Exception:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write_text(path, before)
        raise


def _block_name(data: dict[str, Any], volume: str) -> str | None:
    return next(
        (b for b in data.get("volumes", {}) if volume_number(b) == volume_number(volume)), None
    )


def ref_users(data: dict[str, Any], relative: str, root: Path) -> list[tuple[str | None, str, str]]:
    """(block or None, voice, key) of every reference of cast.json naming the file
    ``relative`` (under any spelling of it, ``same_file``)."""
    out = []
    parts = [(None, data.get("voices", {}))]
    parts += list(data.get("volumes", {}).items())
    for block, part in parts:
        for name, entry in part.items():
            for key, path in entry.get("refs", {}).items():
                if same_file(root, path, relative):
                    out.append((block, name, key))
    return out


def file_identity(root: Path, path: str) -> Any:
    """What tells one file from another, as ``same_file`` does: the disk's own identity
    when the file exists, else the path after the platform's folding."""
    full = ref_file(root, path)
    try:
        stat = full.stat()
        return (stat.st_dev, stat.st_ino)
    except OSError:
        return os.path.normcase(os.path.normpath(full))


def spellings(data: dict[str, Any], root: Path) -> list[tuple[str, str]]:
    """Pairs of reference paths of ``data`` (cast.json's shape) written differently that
    name one file."""
    seen: dict[Any, str] = {}
    out = []
    parts = [data.get("voices", {})] + list(data.get("volumes", {}).values())
    for part in parts:
        for entry in part.values():
            for path in entry.get("refs", {}).values():
                if not isinstance(path, str):
                    continue
                first = seen.setdefault(file_identity(root, path), path)
                if first != path and (first, path) not in out:
                    out.append((first, path))
    return out


def _plays(data: dict[str, Any], block: str | None) -> dict[str, set[str]]:
    """The reference files each voice plays in the shared part (``block`` None) or in a
    volume's block merged over it (a borrowed voice plays its lender's)."""
    merged: dict[str, dict[str, Any]] = {
        name: {"refs": dict(entry.get("refs", {})), "same_as": entry.get("same_as")}
        for name, entry in data.get("voices", {}).items()
    }
    if block is not None:
        for name, entry in data.get("volumes", {}).get(block, {}).items():
            if "same_as" in entry:
                merged[name] = {"refs": {}, "same_as": entry["same_as"]}
            target = merged.setdefault(name, {"refs": {}, "same_as": None})
            target["refs"].update(entry.get("refs", {}))
    out = {}
    for name, fields in merged.items():
        lender = merged.get(fields["same_as"] or name, {"refs": {}})
        out[name] = set(lender["refs"].values())
    return out


def withdraw_approvals_of(data: dict[str, Any], relative: str, root: Path) -> None:
    """Unapprove, in every part, each voice that plays the file ``relative`` once it changed
    (recorded approvals and hand-written ones): reasoned by file, so a block that overrides
    the key, or makes the voice borrow another one, keeps its approval."""
    parts = [(None, data.get("voices", {}))]
    parts += list(data.get("volumes", {}).items())
    for block, part in parts:
        plays = _plays(data, block)
        for name, entry in part.items():
            if any(same_file(root, path, relative) for path in plays.get(name, set())):
                if entry.get("approved"):
                    entry["approved"] = False
                entry.pop("approval", None)


def withdraw_approvals_of_voice(data: dict[str, Any], voice: str, volume: str | None) -> None:
    """Unapprove ``voice``, given new recordings in the shared part (``volume`` None: in every
    block too) or in ``volume``'s block, and the voices that borrow it there. Another voice that
    plays the same files keeps its approval: they did not change."""
    shared = data.get("voices", {})
    parts = [shared, *data.get("volumes", {}).values()]
    if volume is not None:
        parts = [data["volumes"][_block_name(data, volume)]]
    for part in parts:
        for name, entry in part.items():
            lender = entry.get("same_as")
            if lender is None and not entry.get("refs"):
                lender = shared.get(name, {}).get("same_as")
            if voice in (name, lender):
                if entry.get("approved"):
                    entry["approved"] = False
                entry.pop("approval", None)
