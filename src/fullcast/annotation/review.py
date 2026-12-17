"""Review rows (``CC_review.tsv``) and their application to an annotation.

One row per change: ``id, field, before, after, reason, status``, tab-separated, with that
header line first. Only ``accepted`` rows are applied. A row whose ``before`` no longer matches
is refused; a row already applied is skipped, so applying a file twice changes nothing.
"""

from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass

from fullcast.annotation.decisions import ID_RE, DecisionError, Problem
from fullcast.annotation.matching import find_span
from fullcast.annotation.model import FAMILIES, REGISTERS, Annotation, Edit, Segment

HEADER = ("id", "field", "before", "after", "reason", "status")
FIELDS = ("text", "voice", "family", "nuance", "intensity", "register", "ref", "pov", "ignore")
STATUSES = ("proposed", "accepted", "rejected")


class ReviewError(DecisionError):
    subject = "review"


@dataclass(frozen=True)
class ReviewRow:
    line: int
    id: str
    field: str
    before: str
    after: str
    reason: str
    status: str

    @property
    def key(self) -> str:
        raw = "\t".join((self.id, self.field, self.before, self.after))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def parse_review(text: str) -> list[ReviewRow]:
    """Rows of a review file; any malformed row refuses the file."""
    rows: list[ReviewRow] = []
    problems: list[Problem] = []
    lines = text.removeprefix("\ufeff").splitlines()
    if not lines or tuple(f.strip() for f in lines[0].split("\t")) != HEADER:
        problems.append(
            Problem(1, None, "syntax", "the first line must be: " + "<TAB>".join(HEADER))
        )
    for number, raw in enumerate(lines[1:], start=2):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        fields = raw.split("\t")
        if len(fields) != len(HEADER):
            problems.append(
                Problem(number, None, "syntax", f"expected {len(HEADER)} tab-separated fields")
            )
            continue
        ident, field, before, after, reason, status = fields
        row = ReviewRow(number, ident.strip(), field.strip(), before, after, reason, status.strip())
        if not ID_RE.fullmatch(row.id):
            problems.append(
                Problem(number, None, "syntax", "the first field must be an id", row.id)
            )
        elif row.field not in FIELDS:
            problems.append(
                Problem(number, row.id, "syntax", "field must be one of: " + ", ".join(FIELDS))
            )
        elif row.status not in STATUSES:
            problems.append(
                Problem(number, row.id, "syntax", "status must be one of: " + ", ".join(STATUSES))
            )
        else:
            rows.append(row)
    if problems:
        raise ReviewError(problems)
    return rows


def _value(segment: Segment, field: str) -> str:
    value = getattr(segment, field)
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _new_value(row: ReviewRow, problems: list[Problem]) -> object:
    after = row.after.strip()
    valid = {
        "family": after in FAMILIES,
        "intensity": after in ("1", "2", "3"),
        "register": after in REGISTERS,
        "voice": bool(after),
        "ignore": after in ("true", "false"),
    }.get(row.field, True)
    if not valid:
        problems.append(Problem(row.line, row.id, "bad_value", f"not a valid {row.field}", after))
        return None
    if row.field == "intensity":
        return int(after)
    if row.field == "ignore":
        return after == "true"
    if row.field in ("ref", "pov"):
        return after or None
    return after


def _apply_row(
    segment: Segment, row: ReviewRow, problems: list[Problem]
) -> tuple[Segment, Edit] | None:
    if row.field == "text":
        if segment.kind == "silent" and any(c.isalnum() for c in row.after):
            message = "a silent segment is never read: it cannot receive words"
            problems.append(Problem(row.line, row.id, "silent_text", message))
            return None
        if not row.before.strip():
            problems.append(
                Problem(
                    row.line, row.id, "syntax", "a text change must quote the words it replaces"
                )
            )
            return None
        span, count = find_span(segment.text, row.before)
        if span is None:
            code = "before_mismatch" if count == 0 else "text_ambiguous"
            problems.append(
                Problem(
                    row.line,
                    row.id,
                    code,
                    f"'before' found {count} times in the segment",
                    row.before,
                )
            )
            return None
        start, end = span
        before = segment.text[start:end]
        changed = dataclasses.replace(
            segment, text=segment.text[:start] + row.after + segment.text[end:]
        )
        return changed, Edit(row.key, row.id, "text", before, row.after, row.reason, start)
    if _value(segment, row.field) != row.before.strip():
        problems.append(
            Problem(
                row.line,
                row.id,
                "before_mismatch",
                f"the {row.field} is no longer 'before'",
                row.before,
            )
        )
        return None
    value = _new_value(row, problems)
    if value is None and row.field not in ("ref", "pov"):
        return None
    changed = dataclasses.replace(segment, **{row.field: value})
    return changed, Edit(
        row.key, row.id, row.field, row.before.strip(), row.after.strip(), row.reason
    )


def apply_review(annotation: Annotation, review: str | list[ReviewRow]) -> Annotation:
    """Apply the accepted rows of ``review``; refuse all of them if one does not apply."""
    rows = parse_review(review) if isinstance(review, str) else review
    done = {edit.key for edit in annotation.edits}
    segments = list(annotation.segments)
    where = {segment.id: n for n, segment in enumerate(segments)}
    edits = list(annotation.edits)
    problems: list[Problem] = []
    for row in rows:
        if row.status != "accepted" or row.key in done:
            continue
        if row.id not in where:
            problems.append(Problem(row.line, row.id, "unknown_id", "no segment has this id"))
            continue
        result = _apply_row(segments[where[row.id]], row, problems)
        if result is not None:
            segments[where[row.id]], edit = result
            edits.append(edit)
            done.add(row.key)
    if problems:
        raise ReviewError(problems, volume=annotation.volume)
    return dataclasses.replace(annotation, segments=tuple(segments), edits=tuple(edits))
