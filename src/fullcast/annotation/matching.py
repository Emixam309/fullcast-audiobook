"""Find words quoted by an annotator inside a segment, tolerant of typography only.

An annotator copying text often flattens typography. Both sides are compared after these
equivalences, and nothing else: Unicode NFC (chapter texts are NFC already); any run of spaces
(no-break spaces included) is one space; ’ ‘ ` ´ ʼ are ' ; “ ” „ are " ; … is ... ; — – ― ‐ ‑
are - . Case and every other character must match. The quoted words must occur exactly once.
"""

from __future__ import annotations

import unicodedata

_SINGLE = {"’": "'", "‘": "'", "`": "'", "´": "'", "ʼ": "'"}
_DOUBLE = {"“": '"', "”": '"', "„": '"'}
_DASHES = {"—": "-", "–": "-", "―": "-", "‐": "-", "‑": "-"}
_MAP = {**_SINGLE, **_DOUBLE, **_DASHES, "…": "..."}


def _normalise(text: str) -> tuple[str, list[int]]:
    """Normalised text and, for each of its characters, the index in ``text`` it comes from."""
    out: list[str] = []
    origin: list[int] = []
    previous_space = False
    for index, char in enumerate(text):
        if char.isspace():
            if not previous_space:
                out.append(" ")
                origin.append(index)
            previous_space = True
            continue
        previous_space = False
        for piece in _MAP.get(char, char):
            out.append(piece)
            origin.append(index)
    return "".join(out), origin


def find_span(haystack: str, needle: str) -> tuple[tuple[int, int] | None, int]:
    """Slice of ``haystack`` that ``needle`` matches, and how many times it occurs.

    The slice is None unless there is exactly one occurrence.
    """
    # chapter texts are NFC already (import writes them so); only the quoted words are normalised
    hay, origin = _normalise(haystack)
    pin, _ = _normalise(unicodedata.normalize("NFC", needle.strip()))
    if not pin:
        return None, 0
    count = 0
    start = hay.find(pin)
    first = start
    while start >= 0:
        count += 1
        start = hay.find(pin, start + 1)
    if count != 1:
        return None, count
    return (origin[first], origin[first + len(pin) - 1] + 1), 1


def find_unique(haystack: str, needle: str) -> tuple[int | None, int]:
    """Index in ``haystack`` where ``needle`` starts, and how many times it occurs."""
    span, count = find_span(haystack, needle)
    return (span[0] if span else None), count


def same_text(a: str, b: str) -> bool:
    """Whether two texts are equal under the equivalences above (ends stripped)."""
    return (
        _normalise(unicodedata.normalize("NFC", a.strip()))[0]
        == _normalise(unicodedata.normalize("NFC", b.strip()))[0]
    )
