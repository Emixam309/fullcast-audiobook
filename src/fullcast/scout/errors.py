"""Errors of the scout commands.

Speaker names, voice names and notes come from the work: they never go in a message, only in
``details``, shown or hidden in ``build/private/`` by ``FullcastError.render``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from fullcast.spoilers import FullcastError

if TYPE_CHECKING:
    from fullcast.project import Project


class ScoutError(FullcastError):
    """A scout problem; ``code`` names its kind (``table``, ``table_changed``...) for callers."""

    def __init__(
        self,
        message: str,
        /,
        details: Mapping[str, Any] | str | None = None,
        *,
        code: str = "scout",
        volume: str | None = None,
        project: Project | None = None,
        **params: int | float | PurePath,
    ) -> None:
        super().__init__(message, details, volume=volume, project=project, **params)
        self.code = code
