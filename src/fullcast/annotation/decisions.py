"""The compact decisions file an annotator writes (``CC_decisions.tsv``): parsing only.

Tab-separated lines (format in ``skills/reference/formats.md``)::

    draft   <digest>
    split   <id>    <words starting the new part>   [<words>...]
    merge   <id>    <id>    [<id>...]
    tag     <id>    quote|narr|tag
    <id>    <voice> <family>    <nuance>    <intensity> <flag>  <flag> ...

Blank lines and lines starting with ``#`` are ignored. Trailing empty fields may be left out.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from fullcast.annotation.model import FAMILIES, ID_RE, REGISTERS, AnnotationError

OPERATIONS = ("split", "merge", "tag")
TAG_KINDS = ("quote", "narr", "tag")
# Flags that describe the whole narration run when given on a narration line.
RUN_FLAGS = ("ref", "pov", *REGISTERS)
# A pronounce= side between double quotes, a double quote inside being doubled.
QUOTED_SIDE = r'"(?:[^"]|"")*"'


@dataclass(frozen=True)
class Problem:
    """One refused line. ``message`` is written in code; ``details`` may quote the story."""

    line: int
    id: str | None
    code: str
    message: str
    details: str | None = None

    def render(self) -> str:
        where = f"line {self.line}" if self.line else "segment"
        target = f" {self.id}" if self.id else ""
        return f"{where}{target}: {self.code}: {self.message}"


class DecisionError(AnnotationError):
    """Decisions refused; every problem is listed, none is guessed."""

    subject = "decisions"

    def __init__(self, problems: list[Problem], *, volume: str | None = None, project: Any = None):
        self.problems = problems
        # JSON-quoted: a quoted value can never also appear in the message, which has no "
        details = {
            f"{p.line}:{p.id or ''}:{n}": json.dumps(p.details, ensure_ascii=False)
            for n, p in enumerate(problems)
            if p.details
        }
        lines = "; ".join(p.render() for p in problems[:50])
        more = f"; and {len(problems) - 50} more" if len(problems) > 50 else ""
        super().__init__(
            "{count} problem(s) in the "
            + self.subject
            + ", nothing applied: "
            + _escape(lines + more),
            details or None,
            volume=volume,
            project=project,
            count=len(problems),
        )


def _escape(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


@dataclass(frozen=True)
class Flags:
    register: str | None = None
    ref: str | None = None
    pov: str | None = None
    scene: bool = False
    ignore: bool = False
    uncertain: bool = False
    pause: float | None = None
    pronounce: tuple[tuple[str, str], ...] = ()
    run_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Operation:
    line: int
    name: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class DecisionLine:
    line: int
    id: str
    voice: str
    family: str
    nuance: str
    intensity: int | None
    flags: Flags


@dataclass
class Decisions:
    draft: str | None = None
    operations: list[Operation] = field(default_factory=list)
    lines: list[DecisionLine] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    # ids whose line was refused: not reported again as missing
    refused_ids: set[str] = field(default_factory=set)


def _side(text: str) -> str:
    """One side of ``pronounce=``: between double quotes it is read exactly, else stripped."""
    text = text.strip()
    return text[1:-1].replace('""', '"') if re.fullmatch(QUOTED_SIDE, text) else text


def _pronounce(value: str) -> tuple[str, str] | None:
    """``<written>><spoken>``, or ``None`` without a ``>`` or a written side."""
    quoted = re.match(rf"\s*{QUOTED_SIDE}\s*(?=>)", value)  # a ">" between the quotes is text
    cut = quoted.end() if quoted else value.find(">")
    if cut < 0 or not _side(value[:cut]).strip():
        return None
    return _side(value[:cut]), _side(value[cut + 1 :])


def _flags(raw: list[str], number: int, ident: str, problems: list[Problem]) -> Flags:
    values: dict[str, Any] = {}
    pronounce: list[tuple[str, str]] = []
    run: list[str] = []
    for flag in (f.strip() for f in raw):
        if not flag:
            continue
        name, _, value = flag.partition("=")
        if name in REGISTERS and not value:
            if "register" in values:
                problems.append(Problem(number, ident, "bad_flag", "two registers on one line"))
            values["register"] = name
            run.append(name)
        elif name in ("scene", "ignore", "uncertain") and not value:
            values[name] = True
        elif name in ("ref", "pov") and value.strip():
            values[name] = value.strip()
            run.append(name)
        elif name == "pause":
            try:
                seconds = float(value)
            except ValueError:
                seconds = -1.0
            if not 0 < seconds <= 10:
                problems.append(
                    Problem(number, ident, "bad_flag", "pause must be a number of seconds, 0 to 10")
                )
            values["pause"] = seconds
        elif name == "pronounce" and (pair := _pronounce(value)):
            pronounce.append(pair)
        else:
            problems.append(Problem(number, ident, "bad_flag", "unknown or malformed flag", flag))
    return Flags(**values, pronounce=tuple(pronounce), run_flags=tuple(run))


def _decision(fields: list[str], number: int, problems: list[Problem]) -> DecisionLine | None:
    ident = fields[0]
    voice = fields[1].strip() if len(fields) > 1 else ""
    family = fields[2].strip() if len(fields) > 2 else ""
    nuance = fields[3].strip() if len(fields) > 3 else ""
    raw_intensity = fields[4].strip() if len(fields) > 4 else ""
    count = len(problems)
    if family and family not in FAMILIES:
        problems.append(
            Problem(
                number, ident, "bad_family", "family must be one of: " + ", ".join(FAMILIES), family
            )
        )
    intensity: int | None = None
    if raw_intensity:
        if raw_intensity not in ("1", "2", "3"):
            problems.append(Problem(number, ident, "bad_intensity", "intensity must be 1, 2 or 3"))
        else:
            intensity = int(raw_intensity)
    if not family and (nuance or intensity is not None):
        problems.append(
            Problem(number, ident, "no_family", "a nuance or an intensity needs a family")
        )
    if not voice and (family or nuance or intensity is not None):
        problems.append(Problem(number, ident, "no_voice", "an emotion needs a voice"))
    flags = _flags(fields[5:], number, ident, problems)
    if len(problems) > count:
        return None
    return DecisionLine(number, ident, voice, family, nuance, intensity, flags)


def parse_decisions(text: str) -> Decisions:
    """Read a decisions file. Problems are collected, not raised (see ``apply_decisions``)."""
    out = Decisions()
    seen: dict[str, int] = {}
    for number, raw in enumerate(text.removeprefix("\ufeff").splitlines(), start=1):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        head = fields[0].strip()
        if head == "draft":
            if len(fields) != 2 or out.draft is not None:
                out.problems.append(
                    Problem(number, None, "syntax", "expected one line: draft<TAB><digest>")
                )
            else:
                out.draft = fields[1].strip()
            continue
        if head in OPERATIONS:
            args = tuple(f.strip() for f in fields[1:])
            while args and not args[-1]:
                args = args[:-1]
            ids = args if head == "merge" else args[:1]
            wrong = [a for a in ids if not ID_RE.fullmatch(a)]
            if wrong or not args:
                message = f"{head}: expected an id after the operation"
                out.problems.append(
                    Problem(number, None, "syntax", message, wrong[0] if wrong else None)
                )
                continue
            out.operations.append(Operation(number, head, args))
            continue
        if not ID_RE.fullmatch(head):
            message = "expected an id, an operation (split, merge, tag) or draft, then tabs"
            if "\t" not in line and " " in line.strip():
                message = "fields must be separated by tabs, not spaces"
                first = line.split()[0]
                if ID_RE.fullmatch(first):  # reported here, not again as a missing decision
                    out.refused_ids.add(first)
            out.problems.append(Problem(number, None, "syntax", message, line[:80]))
            continue
        if head in seen:
            out.problems.append(
                Problem(
                    number,
                    head,
                    "duplicate",
                    f"a second line for this id (first: line {seen[head]})",
                )
            )
            continue
        seen[head] = number
        fields[0] = head
        decision = _decision(fields, number, out.problems)
        if decision is not None:
            out.lines.append(decision)
        else:
            out.refused_ids.add(head)
    if out.draft is None:
        out.problems.insert(
            0,
            Problem(0, None, "no_draft", "the first line must be: draft<TAB><digest of the draft>"),
        )
    return out
