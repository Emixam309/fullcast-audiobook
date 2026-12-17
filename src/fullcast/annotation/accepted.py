"""``checks_accepted.tsv``: warnings a person has looked at and settled, never shown again.

One line per settled warning, tab-separated::

    <check>  <scope>  <key>  <note>

``check`` is one of ``ACCEPTABLE``; ``scope`` is ``vol07/03`` (that chapter) or ``*`` (every
volume); ``key`` is the twelve-digit key printed with the warning; ``note`` says why (it may
not be empty). ``#`` lines and blank lines are skipped. Accepted warnings are counted, not
listed. A line for a chapter of the volume checked that settles nothing any more is
reported; a ``*`` line, by ``fullcast check --all`` only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.annotation.findings import Finding
from fullcast.spoilers import volume_number

ACCEPTED_FILE = "checks_accepted.tsv"
ACCEPTABLE = ("name", "first_person", "gender", "agreement", "variant", "elision", "capitals")
_SCOPE = re.compile(r"vol(\d+)/(\d+)")
_KEY = re.compile(r"[0-9a-f]{12}")


@dataclass(frozen=True)
class Acceptance:
    line: int
    check: str
    volume: int | None  # None: every volume
    chapter: int | None
    key: str
    note: str

    def in_volume(self, volume: str) -> bool:
        return self.volume is not None and self.volume == volume_number(volume)

    def settles(self, finding: Finding, volume: str) -> bool:
        if finding.check != self.check or finding.key != self.key:
            return False
        if self.volume is None:
            return True
        chapter = finding.chapter
        return (
            self.in_volume(volume)
            and chapter is not None
            and chapter.isdigit()
            and int(chapter) == self.chapter
        )


def _fault(path: Path, line: int, problem: str) -> Finding:
    return Finding(
        "accepted_file",
        "error",
        f"{path.name} line {line}",
        f"{path.name} line {line}: {problem}",
    )


def parse_accepted(
    text: str, path: Path = Path(ACCEPTED_FILE)
) -> tuple[list[Acceptance], list[Finding]]:
    """The lines of the file, and one error finding per faulty line."""
    lines: list[Acceptance] = []
    faults: list[Finding] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip() or raw.startswith("#"):
            continue
        fields = raw.split("\t")
        if len(fields) != 4:
            faults.append(_fault(path, number, "expected 4 tab-separated fields"))
            continue
        check, scope, key, note = (f.strip() for f in fields)
        if check not in ACCEPTABLE:
            faults.append(_fault(path, number, "unknown check; expected " + ", ".join(ACCEPTABLE)))
            continue
        match = _SCOPE.fullmatch(scope)
        if scope != "*" and not match:
            faults.append(_fault(path, number, "scope: expected * or a chapter such as vol07/03"))
            continue
        if not _KEY.fullmatch(key):
            faults.append(_fault(path, number, "key: expected the 12 hex digits of the warning"))
            continue
        if not note:
            faults.append(_fault(path, number, "note: say why the warning is accepted"))
            continue
        volume, chapter = (int(match.group(1)), int(match.group(2))) if match else (None, None)
        lines.append(Acceptance(number, check, volume, chapter, key, note))
    return lines, faults


def load_accepted(project: Any) -> tuple[list[Acceptance], list[Finding]]:
    path = Path(project.root) / ACCEPTED_FILE
    if not path.is_file():
        return [], []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        fault = Finding("accepted_file", "error", path.name, f"{path.name}: not UTF-8 text")
        return [], [fault]
    return parse_accepted(text, path)


def unused_finding(acceptance: Acceptance) -> Finding:
    """A line that settles nothing: told by line number only (its key is story-derived)."""
    where = f"{ACCEPTED_FILE} line {acceptance.line}"
    return Finding(
        "accepted_unused",
        "warning",
        where,
        f"{where} settles no warning any more: remove it",
    )
