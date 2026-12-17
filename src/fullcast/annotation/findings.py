"""One finding of ``fullcast check``: what is wrong, where, and how to settle it.

``message`` is written in code (safe to show for any volume); everything taken from the work
(lines, names, forms, rules) goes in ``details``, shown only through ``spoilers.redact``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Finding:
    """``check``: the code (``name``, ``variant``, ``text_mismatch``, ``cast_family``...).
    ``where``: ``CC/id`` for a segment, ``CC`` for a chapter, or a file name. ``chapter``:
    the chapter it belongs to, if any (acceptance scope). ``key``: the stable key a person
    writes in ``checks_accepted.tsv`` to settle it (warnings of the seven checks only).
    ``beyond``: it relies on volumes past ``read_up_to`` (genders learned there), so its
    details are never shown, whatever the volume. ``count``: occurrences grouped in it."""

    check: str
    severity: str
    where: str
    message: str
    details: str | None = None
    chapter: str | None = None
    key: str | None = None
    beyond: bool = False
    count: int = 1


def normalise(text: str) -> str:
    """Text as it enters a key: spaces collapsed, ends stripped."""
    return _SPACES.sub(" ", text).strip()


def _letters(text: str) -> str:
    """Letters and digits of ``text``; a text of punctuation alone keeps its punctuation
    (spaces collapsed), marked so that it never equals a text of letters: ``!!!`` and ``?``
    are different lines."""
    letters = "".join(char for char in text if char.isalnum())
    if letters or not text.strip():
        return letters
    return "\x1e" + normalise(text)


def finding_key(check: str, *parts: str, exact: str = "") -> str:
    """Twelve hex digits from the check and the words that caused it, never from segment
    numbers or positions: renumbering a chapter keeps the key, and so does fixing punctuation
    or spacing (only letters and digits count, unless a part has none); changing the words
    (or the voice of the line) makes a new one. Identical lines of one chapter share a key.
    ``exact``: a part kept as it is (a lexicon rule, where punctuation is meaningful)."""
    body = "\x1f".join([check, exact, *(_letters(p) for p in parts)])
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
