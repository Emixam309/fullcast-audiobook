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
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fullcast.engine.take import Plan, Take
from fullcast.spoilers import FullcastError, atomic_write_text

RETAKES_DIR = Path("retakes")


class Retakes:
    """Retake numbers of one volume, by line key."""

    def __init__(self, path: Path | None, numbers: dict[str, int] | None = None) -> None:
        self.path = path
        self.numbers = dict(numbers or {})

    @classmethod
    def path_for(cls, project: Any, volume: str) -> Path:
        return Path(project.root) / RETAKES_DIR / f"{volume}.json"

    @classmethod
    def load(cls, project: Any, volume: str) -> Retakes:
        path = cls.path_for(project, volume)
        if not path.is_file():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            numbers = {str(k): int(v) for k, v in data["retakes"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise FullcastError("{path}: not a retakes file", path=path) from None
        return cls(path, numbers)

    def number(self, line: str) -> int:
        return self.numbers.get(line, 0)

    def bump(self, line: str) -> int:
        self.numbers[line] = self.number(line) + 1
        return self.numbers[line]

    def unused(self, plans: Iterable[Plan]) -> int:
        """Entries that no take of ``plans`` (the whole volume) uses any more."""
        used = {take.line_key for plan in plans for take in plan}
        return sum(1 for line in self.numbers if line not in used)

    def save(self) -> None:
        if self.path is None:
            return
        body = json.dumps({"format": 1, "retakes": self.numbers}, sort_keys=True, indent=1)
        atomic_write_text(self.path, body + "\n")


def unused_note(volume: str, count: int) -> str:
    """The note for retake entries no take uses (numbers and a path only)."""
    path = (RETAKES_DIR / f"{volume}.json").as_posix()
    return (
        f"{count} retake(s) in {path} match no take any more (the line or its reference "
        "changed); they are kept: remove them by hand once checked"
    )


def request_retake(
    project: Any, volume: str, chapter: str, segment_id: str
) -> dict[str, list[Take]]:
    """Ask for a new take of every take of ``chapter`` that reads segment ``segment_id``
    (all pieces of its merged take, all its sentence chunks). Returns, for every chapter of
    the volume whose takes change (a line used in several chapters), those takes as they
    now are."""
    from fullcast.engine.commands import plan_volume, volume_chapters

    chapters = volume_chapters(project, volume)
    if chapter not in chapters:
        raise _unknown(project, volume, chapter, segment_id)
    plans = plan_volume(project, volume)
    concerned = [t for t in plans[chapters.index(chapter)] if segment_id in t.segment_ids]
    if not concerned:
        raise _unknown(project, volume, chapter, segment_id)
    retakes = Retakes.load(project, volume)
    lines = list(dict.fromkeys(t.line_key for t in concerned))
    for line in lines:
        retakes.bump(line)
    retakes.save()
    changed: dict[str, list[Take]] = {}
    for after in plan_volume(project, volume):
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
