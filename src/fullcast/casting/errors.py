"""Casting errors and the strict reader of casting files.

Voice names, character names and reference file names are story information: a character
of a later volume can be a spoiler. They never go in an error message, only in ``details``,
which ``FullcastError.render`` hides past ``read_up_to``. Messages hold schema words written
in code, numbers and the casting file's own path.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from fullcast.spoilers import FullcastError, redact


class CastingError(FullcastError):
    """A casting problem. ``need`` names what is missing when a line cannot be cast:
    ``voice``, ``ref`` (a forced ref), ``family``; None for a malformed file."""

    def __init__(
        self,
        message: str,
        /,
        details: Any = None,
        *,
        need: str | None = None,
        volume: str | None = None,
        project: Any = None,
        **params: Any,
    ) -> None:
        if not params:  # a fixed message: braces in it are literal
            message = message.replace("{", "{{").replace("}", "}}")
        super().__init__(message, details, volume=volume, project=project, **params)
        self.need = need

    def render(self) -> str:
        """As ``FullcastError.render``, with every detail JSON-quoted: a short name in the
        details (a voice called ``line``) may then never be mistaken for the message."""
        if self.project is None:
            return str(self)
        details = self.details
        if isinstance(details, Mapping):
            details = {
                k: json.dumps(v, ensure_ascii=False, default=str) for k, v in details.items()
            }
        elif details is not None:
            details = json.dumps(details, ensure_ascii=False, default=str)
        return redact(self.project, self.volume, self.template, details, **self.params)


class Reader:
    """Checks one casting file; every failure names the file and keeps story words in details."""

    def __init__(self, path: Path, project: Any = None, volume: str | None = None) -> None:
        self.path = path
        self.project = project
        self.volume = volume

    def fail(self, problem: str, where: str = "", value: Any = None) -> CastingError:
        details: dict[str, Any] = {}
        if where:
            details["where"] = where
        if value is not None:
            details["value"] = value if isinstance(value, str | int | float | bool) else repr(value)
        return CastingError(
            "{path}: " + problem.replace("{", "{{").replace("}", "}}"),
            details or None,
            volume=self.volume,
            project=self.project,
            path=self.path,
        )

    def object(self, value: Any, where: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise self.fail("expected a JSON object", where, value)
        return value

    def keys(
        self,
        table: Mapping[str, Any],
        allowed: Collection[str],
        where: str,
        required: Collection[str] = (),
    ) -> None:
        for key in table:
            if key not in allowed:
                close = difflib.get_close_matches(key, list(allowed), n=1, cutoff=0.6)
                hint = f" (did you mean '{close[0]}'?)" if close else ""
                raise self.fail(f"unknown key{hint}; allowed: {', '.join(allowed)}", where, key)
        for key in required:
            if key not in table:
                raise self.fail(f"missing required key '{key}'", where)

    def text(self, value: Any, where: str, what: str = "a non-empty string") -> str:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise self.fail(f"expected {what} (no space at either end)", where, value)
        return value

    def flag(self, value: Any, where: str, what: str) -> bool:
        if not isinstance(value, bool):
            raise self.fail(f"{what}: expected true or false", where, value)
        return value
