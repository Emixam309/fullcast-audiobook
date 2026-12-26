"""``nuances.tsv``: an annotated nuance -> the reference key to try before the family.

The nuance never reaches the voice model; only the reference does. A nuance that does not
name a reference of the voice exactly can still point to one here (``quiet grief`` ->
``grave``), for every voice that has that reference. One ``nuance<TAB>key`` per line; lines
starting with ``#`` and blank lines are skipped (skills/reference/casting.md).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fullcast.casting.errors import Reader

NUANCES_FILE = "nuances.tsv"


def parse_nuances(text: str, reader: Reader) -> dict[str, str]:
    table: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        where = f"line {number}"
        cells = line.split("\t")
        if len(cells) != 2:
            raise reader.fail(f"line {number}: expected two tab-separated cells, nuance and key")
        nuance = reader.text(cells[0], where, "a nuance")
        key = reader.text(cells[1], where, "a reference key")
        if nuance in table:
            raise reader.fail(f"line {number}: this nuance is already listed", where, nuance)
        table[nuance] = key
    return table


def load_nuances(project: Any, volume: str | None = None) -> dict[str, str]:
    """Read ``nuances.tsv``; a missing file means an empty table."""
    path = Path(project.root) / NUANCES_FILE
    if not path.is_file():
        return {}
    reader = Reader(path, project, volume)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise reader.fail("not valid UTF-8") from None
    return parse_nuances(text, reader)
