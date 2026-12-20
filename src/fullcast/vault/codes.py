"""The closed list of the vault's check codes, and the problem line every check gives.

A problem names a file, a line, a severity and a code, and sometimes a count: never a word of
an extract (boundary rule R4). It has no field that could carry text, and its code and severity
come from closed lists.
"""

from __future__ import annotations

from dataclasses import dataclass

ERROR = "error"
WARNING = "warning"
INFO = "info"
SEVERITIES = (ERROR, WARNING, INFO)

CODES: dict[str, str] = {
    # errors
    "bad_header": ERROR,
    "bad_line": ERROR,
    "bad_facet": ERROR,
    "bad_target": ERROR,
    "bad_name": ERROR,
    "bad_type": ERROR,
    "bad_quote": ERROR,
    "duplicate_section": ERROR,
    "unknown_link": ERROR,
    "voice_without_note": ERROR,
    "type_conflict": ERROR,
    "alias_is_name": ERROR,
    "bad_identity": ERROR,
    "voice_twice": ERROR,
    "voice_unknown": ERROR,
    "name_from_cast": ERROR,
    "name_not_in_text": ERROR,
    "missing_quote": ERROR,
    "missing_extract": ERROR,
    "out_of_order": ERROR,
    "store_opened": ERROR,
    "view_ahead": ERROR,
    # warnings
    "former_name": WARNING,
    "possible_duplicate": WARNING,
    "voice_two_entities": WARNING,
    "unexpected_extract": WARNING,
    "view_stale": WARNING,
    "view_held": WARNING,
    # information
    "shared_alias": INFO,
    "address_change": INFO,
    "pending": INFO,
    "needs_merge": INFO,
    "recheck": INFO,
    "upkeep": INFO,
}


@dataclass(frozen=True)
class Problem:
    """One check line: ``<path>:<line>: <severity> <code>[ <count>]``; line 0 is the whole file.

    The severity is the code's own unless given (``name_not_in_text`` is only a warning for an
    event, for instance).
    """

    path: str
    line: int
    code: str
    severity: str = ""
    count: int | None = None

    def __post_init__(self) -> None:
        if self.code not in CODES:
            raise ValueError("not a code of the vault")
        if not self.severity:
            object.__setattr__(self, "severity", CODES[self.code])
        if self.severity not in SEVERITIES:
            raise ValueError("not a severity of the vault")
        if self.line < 0:
            raise ValueError("a line number is never negative")

    def render(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        text = f"{where}: {self.severity} {self.code}"
        return text if self.count is None else f"{text} {self.count}"
