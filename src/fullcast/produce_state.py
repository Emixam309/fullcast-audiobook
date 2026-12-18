"""What ``fullcast produce`` keeps between runs, and how it fingerprints files.

``build/produce/<vol>.json`` (``State``): each step's fingerprint and time, each chapter's
own fingerprints (assembled, extracts written) and the segment ids of its takes kept below
the threshold, the lines the retake pass asked, the audit file. Hashes, numbers, step names,
paths and segment ids only: nothing of the book.

``build/produce/<vol>.lock`` (``VolumeLock``): one ``produce`` of a volume at a time.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from fullcast.spoilers import FullcastError, atomic_write_text

STATE_DIR = Path("build") / "produce"
STATE_FORMAT = 2


class ProduceError(FullcastError):
    """A step that cannot go on (numbers and paths only; details hidden past the boundary)."""


class State:
    """``build/produce/<vol>.json`` (module docstring)."""

    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.steps: dict[str, dict[str, Any]] = data.get("steps", {})
        self.chapters: dict[str, dict[str, Any]] = data.get("chapters", {})
        self.auto_retaken: list[str] = list(data.get("auto_retaken", []))
        self.audit_file: str | None = data.get("audit_file")

    @classmethod
    def load(cls, root: Path, volume: str) -> State:
        path = Path(root) / STATE_DIR / f"{volume}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format") != STATE_FORMAT:
                data = {}
        except (OSError, ValueError):
            data = {}
        return cls(path, data)

    def save(self) -> None:
        body = {
            "format": STATE_FORMAT,
            "steps": self.steps,
            "chapters": self.chapters,
            "auto_retaken": self.auto_retaken,
            "audit_file": self.audit_file,
        }
        atomic_write_text(self.path, json.dumps(body, indent=1, sort_keys=True) + "\n")

    def fingerprint(self, step: str) -> str | None:
        return self.steps.get(step, {}).get("fingerprint")

    def forget(self, step: str) -> None:
        self.steps.pop(step, None)

    def record(self, step: str, fingerprint: str | None, seconds: float | None) -> None:
        if fingerprint is None:
            self.steps.pop(step, None)
            return
        entry: dict[str, Any] = {"fingerprint": fingerprint}
        if seconds is not None:
            entry["seconds"] = round(seconds, 1)
        elif "seconds" in self.steps.get(step, {}):
            entry["seconds"] = self.steps[step]["seconds"]
        self.steps[step] = entry

    def chapter(self, chapter: str) -> dict[str, Any]:
        return self.chapters.setdefault(chapter, {})


class Print:
    """A digest of values, of files by content, and of files by size and modification time."""

    def __init__(self, root: Path, *values: Any) -> None:
        self.root = root
        self._hash = hashlib.sha256()
        self.add(*values)

    def add(self, *values: Any) -> None:
        for value in values:
            self._hash.update(json.dumps(value, sort_keys=True, default=str).encode("utf-8"))
            self._hash.update(b"\0")

    def _name(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def content(self, path: Path) -> None:
        try:
            self.add(self._name(path), hashlib.sha256(path.read_bytes()).hexdigest())
        except OSError:
            self.add(self._name(path), None)

    def stat(self, path: Path) -> None:
        try:
            found = path.stat()
            self.add(self._name(path), found.st_size, found.st_mtime_ns)
        except OSError:
            self.add(self._name(path), None)

    def tree(self, folder: Path, each: Callable[[Path], None]) -> None:
        files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        self.add(self._name(folder), len(files))
        for path in files:
            each(path)

    def digest(self) -> str:
        return self._hash.hexdigest()[:32]


class VolumeLock:
    """``build/produce/<vol>.lock``, created alone or not at all; it names the process."""

    def __init__(self, root: Path, volume: str) -> None:
        self.path = Path(root) / STATE_DIR / f"{volume}.lock"

    @contextlib.contextmanager
    def held(self, project: Any = None) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise ProduceError(
                "{path}: another fullcast produce of this volume is running; if none is (a "
                "run killed outright), remove this file",
                project=project, path=self.path,
            ) from None  # fmt: skip
        token = f"{os.getpid()}"
        try:
            os.write(handle, token.encode())
        finally:
            os.close(handle)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                if self.path.read_text(encoding="utf-8") == token:
                    self.path.unlink()
