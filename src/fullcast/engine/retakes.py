"""Retakes asked after listening: a new take of a line with other seeds.

A retake is a person's decision, so it lives in a project file meant to be kept and
versioned, ``retakes/<volume>.json`` at the project root, never in ``build/`` (disposable)
nor in the annotation (which generation never writes). Each number is stored under the
line's identity (``keys.line_key``: text, carrier, tag, reference bytes, transcript, LoRA,
steps), so that:

- it survives any edit elsewhere in the book, renumbering, a move of the project, and an
  upgrade of the engine, of the key, of the seeds, cfg or reference preparation;
- it no longer applies when the line itself changes (its words, its reference): that is a
  new line, which starts again from the first seeds. The entry is kept and reported by
  ``fullcast plan`` and ``fullcast check`` (``unused``), never dropped silently;
- a line used twice in a volume is retaken in both places, as it is one generation;
- the file holds only hashes and numbers: nothing of the book, even for a volume past
  ``read_up_to``.

Two fullcast processes may ask for retakes at once (a listening tool and the command line):
the file is read, changed and written under a lock file next to it (``<vol>.json.lock``),
so that neither loses the other's numbers. A lock held longer than ``LOCK_WAIT_SECONDS`` is
refused with its path, never taken from its owner.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from fullcast.engine.take import Plan, Take
from fullcast.spoilers import FullcastError, atomic_write_text

RETAKES_DIR = Path("retakes")
# How long a retake request waits for another process holding the retakes file.
LOCK_WAIT_SECONDS = 30.0
_LOCK_POLL_SECONDS = 0.05


class Retakes:
    """Retake numbers of one volume, by line key."""

    def __init__(self, path: Path | None, numbers: dict[str, int] | None = None) -> None:
        self.path = path
        self.numbers = dict(numbers or {})
        self.tried: dict[str, int] = {}
        self.pending: dict[str, tuple[int, str]] = {}

    @classmethod
    def path_for(cls, project: Any, volume: str) -> Path:
        return Path(project.root) / RETAKES_DIR / f"{volume}.json"

    @classmethod
    def lock_path_for(cls, project: Any, volume: str) -> Path:
        return Path(project.root) / RETAKES_DIR / f"{volume}.json.lock"

    @classmethod
    @contextlib.contextmanager
    def locked(cls, project: Any, volume: str) -> Iterator[None]:
        """Hold the lock of the volume's retakes file (see the module docstring)."""
        lock = cls.lock_path_for(project, volume)
        lock.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise FullcastError(
                        "{path}: the retakes file is locked by another fullcast; wait for it, "
                        "or remove this lock file if no other fullcast is running",
                        path=lock,
                    ) from None
                time.sleep(_LOCK_POLL_SECONDS)
        token = f"{os.getpid()} {uuid.uuid4().hex}"
        try:
            try:
                _write_token(handle, token)
            finally:
                os.close(handle)
        except BaseException:
            _release(lock, token)
            raise
        try:
            yield
        finally:
            _release(lock, token)

    @classmethod
    def load(cls, project: Any, volume: str) -> Retakes:
        path = cls.path_for(project, volume)
        if not path.is_file():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            numbers = {str(k): int(v) for k, v in data["retakes"].items()}
            result = cls(path, numbers)
            result.tried = {k: int(v) for k, v in data.get("tried", {}).items()}
            result.pending = {
                k: (int(n), str(key)) for k, (n, key) in data.get("pending", {}).items()
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise FullcastError("{path}: not a retakes file", path=path) from None
        return result

    def number(self, line: str) -> int:
        return self.numbers.get(line, 0)

    def bump(self, line: str) -> int:
        self.pending.pop(line, None)
        self.numbers[line] = max(self.number(line), self.tried.pop(line, 0)) + 1
        return self.numbers[line]

    def unused(self, plans: Iterable[Plan]) -> int:
        """Entries that no take of ``plans`` (the whole volume) uses any more."""
        used = {take.line_key for plan in plans for take in plan}
        return sum(1 for line in self.numbers if line not in used)

    def save(self) -> None:
        if self.path is None:
            return
        data: dict[str, Any] = {"format": 1, "retakes": self.numbers}
        if self.tried:
            data["tried"] = self.tried
        if self.pending:
            data["pending"] = self.pending
        body = json.dumps(data, sort_keys=True, indent=1)
        atomic_write_text(self.path, body + "\n")


def _write_token(handle: int, token: str) -> None:
    os.write(handle, token.encode())


def _release(lock: Path, token: str) -> None:
    """Remove the lock only if it is still ours (a person may have removed it as stale and
    another fullcast taken it); a failure here never hides the error being raised."""
    with contextlib.suppress(OSError):
        if lock.read_text(encoding="utf-8") in (token, ""):
            lock.unlink()


def unused_note(volume: str, count: int) -> str:
    """The note for retake entries no take uses (numbers and a path only)."""
    path = (RETAKES_DIR / f"{volume}.json").as_posix()
    return (
        f"{count} retake(s) in {path} match no take any more (the line or its reference "
        "changed); they are kept: remove them by hand once checked"
    )


def request_retake(
    project: Any, volume: str, chapter: str, segment_id: str, *, validate_only: bool = False
) -> dict[str, list[Take]]:
    """Ask for a new take of every take of ``chapter`` that reads segment ``segment_id``
    (all pieces of its merged take, all its sentence chunks). Returns, for every chapter of
    the volume whose takes change (a line used in several chapters), those takes as they
    now are."""
    from fullcast.engine.commands import plan_volume, volume_chapters
    from fullcast.engine.plan import PlanError

    chapters = volume_chapters(project, volume)
    if chapter not in chapters:
        raise _unknown(project, volume, chapter, segment_id)
    # the chapter asked is planned alone: another chapter's needs never refuse the retake
    (plan,) = plan_volume(project, volume, [chapter])
    concerned = [t for t in plan if segment_id in t.segment_ids]
    if not concerned:
        raise _unknown(project, volume, chapter, segment_id)
    if validate_only:
        return {}
    lines = list(dict.fromkeys(t.line_key for t in concerned))
    with Retakes.locked(project, volume):  # read, change and write as one step
        retakes = Retakes.load(project, volume)
        for line in lines:
            retakes.bump(line)
        retakes.save()
    changed: dict[str, list[Take]] = {}
    for name in chapters:  # the other chapters that use the same line, those that can be planned
        try:
            (after,) = plan_volume(project, volume, [name])
        except PlanError:
            continue
        takes = [t for t in after if t.line_key in lines]
        if takes:
            changed[after.chapter] = takes
    return changed


def _unknown(project: Any, volume: str, chapter: str, segment_id: str) -> FullcastError:
    return FullcastError(
        "{name}: no take of this chapter reads this segment (unknown id, ignored, or "
        "nothing to say)",
        {"chapter": chapter, "segment": segment_id},
        project=project,
        volume=volume,
        name=Path(volume),
    )
