"""Errors of the media commands.

Source names, file names, speaker names and subtitle text come from the owner's media or from
the work: they never go in a message, only in ``details``, shown or hidden in
``build/private/`` by ``FullcastError.render`` according to the media item's volume.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from fullcast.spoilers import FullcastError

if TYPE_CHECKING:
    from fullcast.project import Project


class MediaError(FullcastError):
    """A media problem; ``code`` names its kind (``config``, ``ref``...) for callers."""

    def __init__(
        self,
        message: str,
        /,
        details: Mapping[str, Any] | str | None = None,
        *,
        code: str = "media",
        volume: str | None = None,
        project: Project | None = None,
        **params: int | float | PurePath,
    ) -> None:
        super().__init__(message, details, volume=volume, project=project, **params)
        self.code = code
