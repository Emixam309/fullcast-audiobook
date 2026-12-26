"""Check a final annotation against its source text: every issue, with a stable code.

Codes (severity): ``text_mismatch`` (error) the segments do not give the source text back,
review changes undone; ``edit_mismatch`` (error) a recorded review change no longer fits;
``missing_decision`` (error) a segment without a voice or family; ``invalid_field`` (error);
``unknown_voice`` (error) a voice missing from characters.json; ``duplicate_id`` (error);
``narrator_quote`` (warning) a quote read by the narrator; ``long_segment`` (warning);
``silent_text`` (error) words in a segment marked silent, which is never read;
``orphan_tag`` (warning) a dialogue tag with no quote just before it; ``uncertain`` (warning)
a decision the annotator was unsure of; ``text_edited`` (info) text changed by a review.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path

from fullcast.annotation.model import (
    FAMILIES,
    KINDS,
    NARRATOR,
    REGISTERS,
    Annotation,
    Segment,
    has_words,
    join_segments,
)

# Longest segment before a warning, in characters. A quote this long has usually swallowed
# narration (a closing quotation mark missing in the book).
LONG_SEGMENT = 2000
SEVERITIES = ("error", "warning", "info")


@dataclass(frozen=True)
class Issue:
    """One finding. ``message`` is written in code; ``details`` may quote the story."""

    id: str | None
    severity: str
    code: str
    message: str
    details: str | None = None


def _undo_edits(annotation: Annotation, issues: list[Issue]) -> list[Segment]:
    texts = {segment.id: segment.text for segment in annotation.segments}
    for edit in reversed(annotation.edits):
        if edit.field != "text" or edit.id not in texts or edit.start is None:
            continue
        text = texts[edit.id]
        end = edit.start + len(edit.after)
        if text[edit.start : end] != edit.after:
            issues.append(
                Issue(edit.id, "error", "edit_mismatch", "a recorded review change no longer fits")
            )
            continue
        texts[edit.id] = text[: edit.start] + edit.before + text[end:]
    return [replace(segment, text=texts[segment.id]) for segment in annotation.segments]


def _compare_text(segments: list[Segment], source: str, issues: list[Issue]) -> None:
    rebuilt = join_segments(segments)
    if rebuilt == source:
        return
    ours = rebuilt[:-1].split("\n\n")
    theirs = source[:-1].split("\n\n") if source.endswith("\n") else source.split("\n\n")
    first = next(
        (n for n in range(max(len(ours), len(theirs))) if ours[n : n + 1] != theirs[n : n + 1]), 0
    )
    ident = None
    if first < len(ours) and first < len(theirs):
        differ = len(os.path.commonprefix([ours[first], theirs[first]]))
        offset = 0
        for segment in (s for s in segments if s.para == first):
            ident = segment.id
            offset += len(segment.text)
            if offset > differ:
                break
    else:
        ident = next((s.id for s in segments if s.para == first), None)
    issues.append(
        Issue(
            ident,
            "error",
            "text_mismatch",
            f"the segments differ from the source text from paragraph {first}",
            "annotation: "
            + (ours[first] if first < len(ours) else "(missing)")[:200]
            + " | source: "
            + (theirs[first] if first < len(theirs) else "(missing)")[:200],
        )
    )


def _check_segment(
    segment: Segment, previous: Segment | None, voices: Collection[str] | None, issues: list[Issue]
) -> None:
    sid = segment.id
    if segment.kind not in KINDS:
        issues.append(Issue(sid, "error", "invalid_field", "unknown kind", segment.kind))
        return
    if segment.kind == "silent" and has_words(segment.text):
        issues.append(Issue(sid, "error", "silent_text", "a silent segment holds words"))
        return
    if segment.kind in ("break", "silent"):
        return
    if not segment.voice or not segment.family:
        issues.append(Issue(sid, "error", "missing_decision", "no voice or no family"))
    if segment.family and segment.family not in FAMILIES:
        issues.append(Issue(sid, "error", "invalid_field", "unknown family", segment.family))
    if segment.register is not None and segment.register not in REGISTERS:
        issues.append(Issue(sid, "error", "invalid_field", "unknown register", segment.register))
    if segment.intensity not in (1, 2, 3):
        issues.append(Issue(sid, "error", "invalid_field", "intensity must be 1, 2 or 3"))
    if voices is not None and segment.voice and segment.voice != NARRATOR:
        if segment.voice not in voices:
            issues.append(
                Issue(sid, "error", "unknown_voice", "voice not in characters.json", segment.voice)
            )
    if segment.kind == "quote" and segment.voice == NARRATOR and not segment.ignore:
        issues.append(Issue(sid, "warning", "narrator_quote", "a quote read by the narrator"))
    if len(segment.text.strip()) > LONG_SEGMENT:
        issues.append(
            Issue(sid, "warning", "long_segment", f"longer than {LONG_SEGMENT} characters")
        )
    if segment.dialogue_tag and (
        previous is None
        or previous.para != segment.para
        or previous.kind not in ("quote", "silent")
    ):
        issues.append(Issue(sid, "warning", "orphan_tag", "a dialogue tag with no quote before it"))
    if segment.uncertain:
        issues.append(Issue(sid, "warning", "uncertain", "the annotator was unsure"))


def validate(
    annotation: Annotation, source_text: str, *, voices: Collection[str] | None = None
) -> list[Issue]:
    """Every issue of ``annotation`` against ``source_text``, errors first, then by id order.

    ``voices``: the known voice names (from characters.json); None skips that check.
    """
    issues: list[Issue] = []
    seen: set[str] = set()
    for segment in annotation.segments:
        if segment.id in seen:
            issues.append(Issue(segment.id, "error", "duplicate_id", "two segments share this id"))
        seen.add(segment.id)
    original = _undo_edits(annotation, issues)
    _compare_text(original, source_text, issues)
    for edit in annotation.edits:
        if edit.field == "text":
            issues.append(
                Issue(edit.id, "info", "text_edited", "text changed by an accepted review")
            )
    previous: Segment | None = None
    for segment in annotation.segments:
        _check_segment(segment, previous, voices, issues)
        previous = segment
    order = {segment.id: n for n, segment in enumerate(annotation.segments)}
    return sorted(issues, key=lambda i: (SEVERITIES.index(i.severity), order.get(i.id or "", -1)))


def known_voices(characters: Path) -> set[str] | None:
    """Character names from ``characters.json``, or None when the file does not exist.

    An annotation's voice is ``narrator`` or one of these names (skills/reference/formats.md).
    """
    from fullcast.casting.characters import parse_characters
    from fullcast.casting.errors import Reader

    if not characters.is_file():
        return None
    reader = Reader(characters)
    try:
        data = json.loads(characters.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise reader.fail("not valid JSON") from None
    return set(parse_characters(data, reader).characters)
