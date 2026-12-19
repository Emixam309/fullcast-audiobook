"""Remarks left in the page on a take or on a voice, and the AI marking them done.

A remark on a take names its volume, chapter and segment; a remark on a voice (the Voices tab,
when the owner refuses a voice) names its volume and the voice, and no chapter or segment.

``review/remarks.jsonl`` is written by the page's server only (one JSON object per line, the
whole file replaced atomically on each remark); ``review/remarks_done.json`` by
``fullcast remarks done`` only. One author per file: marking a remark done never rewrites the
remarks.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path, PurePosixPath
from typing import Any

from fullcast.project import Project
from fullcast.review.requests import (
    ID_RE,
    MAX_TEXT,
    REVIEW_DIR,
    ReviewError,
    new_id,
    now_text,
    read_json,
    write_json,
)
from fullcast.spoilers import atomic_write_text

REMARKS_FILE = REVIEW_DIR / "remarks.jsonl"
DONE_FILE = REVIEW_DIR / "remarks_done.json"

_VOLUME_RE = re.compile(r"vol\d+")
_CHAPTER_RE = re.compile(r"\d{1,4}")
_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
MAX_VOICE = 200  # characters of a voice name (as a voice request's ``voice``)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")
_LOCK = threading.Lock()  # the server may take two remarks at once


def _check_text(text: object, problems: list[str]) -> None:
    if not isinstance(text, str) or not text.strip():
        problems.append("text: expected a non-empty text")
    elif len(text) > MAX_TEXT:
        problems.append(f"text: longer than {MAX_TEXT} characters")


class RemarkLog:
    """The remarks of one work."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.path = Path(project.root).joinpath(*REMARKS_FILE.parts)
        self.done_path = Path(project.root).joinpath(*DONE_FILE.parts)

    def _records(self) -> list[dict[str, Any]]:
        """Every readable remark. A truncated or corrupt line is skipped, never fatal."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return []
        records = []
        # lines end with \n only: U+2028, U+2029 or U+0085 inside a text (written as they are,
        # ensure_ascii=False) are no line end, as str.splitlines would take them
        for line in raw.decode("utf-8", errors="replace").split("\n"):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                records.append(record)
        return records

    def _done(self) -> set[str]:
        try:
            data = read_json(self.done_path)
        except ValueError:
            return set()
        done = data.get("done") if isinstance(data, dict) else None
        return {d for d in done if isinstance(d, str)} if isinstance(done, list) else set()

    def add(self, volume: str, chapter: str, segment_id: str, text: str) -> str:
        """Record a remark on one segment of a chapter; returns its id."""
        problems = []
        if not isinstance(volume, str) or not _VOLUME_RE.fullmatch(volume):
            problems.append("volume: expected a volume name like 'vol03'")
        if not isinstance(chapter, str) or not _CHAPTER_RE.fullmatch(chapter):
            problems.append("chapter: expected a chapter number like '07'")
        if not isinstance(segment_id, str) or not _SEGMENT_RE.fullmatch(segment_id):
            problems.append("segment_id: expected a segment id like '0012'")
        _check_text(text, problems)
        return self._append(problems, {"volume": volume, "chapter": chapter,
                                       "segment_id": segment_id, "text": text})  # fmt: skip

    def add_voice(self, volume: str, voice: str, text: str) -> str:
        """Record a remark on a voice of a volume (no chapter, no segment); returns its id."""
        problems = []
        if not isinstance(volume, str) or not _VOLUME_RE.fullmatch(volume):
            problems.append("volume: expected a volume name like 'vol03'")
        if (not isinstance(voice, str) or not voice.strip() or len(voice) > MAX_VOICE
                or _CONTROL_RE.search(voice)):  # fmt: skip
            problems.append(f"voice: expected a voice name of 1 to {MAX_VOICE} characters")
        _check_text(text, problems)
        return self._append(problems, {"volume": volume, "voice": voice, "text": text})

    def _append(self, problems: list[str], fields: dict[str, str]) -> str:
        if problems:
            raise ReviewError("remark refused: {count} problem(s)", problems, count=len(problems))
        with _LOCK:
            records = self._records()
            remark_id = new_id([r["id"] for r in records if ID_RE.fullmatch(r["id"])])
            records.append({"id": remark_id, "at": now_text(), **fields})
            atomic_write_text(
                self.path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
            )
        return remark_id

    def records(self) -> list[dict[str, Any]]:
        """Every readable remark, oldest first, each with ``done`` (marked done by the AI)."""
        done = self._done()
        return [{**r, "done": r["id"] in done} for r in self._records()]

    def pending(self) -> list[dict[str, Any]]:
        """The remarks not marked done, oldest first."""
        done = self._done()
        return [r for r in self._records() if r["id"] not in done]

    def mark_done(self, remark_id: str) -> None:
        """Mark a remark dealt with. Twice changes nothing."""
        if not isinstance(remark_id, str) or not ID_RE.fullmatch(remark_id):
            raise ReviewError("not a remark id (expected an id `fullcast remarks list` gave)")
        if remark_id not in {r["id"] for r in self._records()}:
            raise ReviewError(
                "no remark {remark} in {path}",
                remark=PurePosixPath(remark_id),
                path=REMARKS_FILE,
            )
        done = self._done()
        if remark_id not in done:
            write_json(self.done_path, {"done": sorted(done | {remark_id})})
