"""skills/reference/media.md lists every provisional value of the code, and only those, with its
default."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fullcast.media.config import provisional_values

PAGE = Path(__file__).resolve().parents[2] / "skills" / "reference" / "media.md"
ROW = re.compile(r"^\| `([a-z_]+\.[a-z_]+)` \| (.+?) \|$", re.M)


def documented() -> dict[str, object]:
    text = PAGE.read_text(encoding="utf-8")
    match = re.search(r"^## Provisional values\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, "no section Provisional values"
    rows = ROW.findall(match.group(1))
    keys = [key for key, _ in rows]
    assert len(keys) == len(set(keys)), "a key listed twice"
    return {key: json.loads(value.strip().strip("`")) for key, value in rows}


def test_the_page_lists_exactly_the_provisional_values():
    assert set(documented()) == set(provisional_values())


def test_each_value_written_is_the_default_of_the_code():
    values = provisional_values()
    wrong = {
        key: (written, values[key])
        for key, written in documented().items()
        if key in values and (written != values[key] or isinstance(written, bool))
    }
    assert not wrong


def test_numbers_are_compared_as_numbers():
    # 60 and 60.0 are the same default; a bool is never a number here
    assert json.loads("60") == 60.0
    assert all(not isinstance(v, bool) for v in provisional_values().values())
