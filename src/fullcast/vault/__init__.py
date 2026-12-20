"""The vault of a work: chapter extracts, merged copies, context packs and the reading view."""

from __future__ import annotations

from fullcast.spoilers import FullcastError


class VaultError(FullcastError):
    """An error of the vault. Story text only ever goes in ``details``."""
