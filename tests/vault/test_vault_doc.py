"""``docs/vault.md`` names every check code, and its case table names real codes only."""

from __future__ import annotations

import re
from pathlib import Path

from fullcast.vault.codes import CODES

PAGE = Path(__file__).resolve().parents[2] / "docs" / "vault.md"

# the codes of the reading view, documented with the view
NOT_YET = {"store_opened", "view_ahead", "view_stale", "view_held"}


def _text() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_every_code_is_in_the_vault_page():
    text = _text()
    missing = [code for code in CODES if code not in NOT_YET and f"`{code}`" not in text]
    assert not missing


def test_the_case_table_names_only_real_codes():
    text = _text()
    start = text.index("## Case table")
    end = text.find("\n## ", start + 1)
    table = text[start : end if end != -1 else len(text)]
    rows = [line for line in table.splitlines() if line.startswith("| ")][1:]
    assert rows
    for row in rows:
        answer = row.rstrip().rstrip("|").rsplit(" | ", 1)[-1]
        if answer.strip() in ("accepted", "warning"):  # no code of its own
            continue
        quoted = re.findall(r"`([a-z_]+)`", answer)
        assert quoted, row
        assert set(quoted) <= set(CODES), row
