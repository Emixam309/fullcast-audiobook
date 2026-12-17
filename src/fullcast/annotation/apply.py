"""Build the final annotation from a draft and the annotator's decisions.

Operations (split, merge, tag) run first, in file order; decision lines then apply in segment
order, whatever their order in the file. A narration line (a decision on a narration segment)
sets the voice and emotion of the narration from that segment until the next narration line.
"""

from __future__ import annotations

import dataclasses
import string
from dataclasses import dataclass

from fullcast.annotation.decisions import (
    TAG_KINDS,
    DecisionError,
    DecisionLine,
    Decisions,
    Flags,
    Operation,
    Problem,
    parse_decisions,
)
from fullcast.annotation.matching import find_unique
from fullcast.annotation.model import (
    NARRATOR,
    Annotation,
    AnnotationError,
    Draft,
    Segment,
    join_segments,
    sha256_text,
)
from fullcast.languages import get_language


@dataclass(frozen=True)
class _Style:
    voice: str
    family: str
    nuance: str
    intensity: int
    register: str
    ref: str | None
    pov: str | None


class _Work:
    """The segment list while operations run, with the fate of every retired id."""

    def __init__(self, segments: tuple[Segment, ...], spaced: bool = True) -> None:
        self.segments = list(segments)
        self.spaced = spaced  # scripts without spaces may be cut between any two characters
        self.retired: dict[str, str] = {}

    def index(self, ident: str, op: Operation, problems: list[Problem]) -> int | None:
        for position, segment in enumerate(self.segments):
            if segment.id == ident:
                return position
        problems.append(_unknown(op.line, ident, self.retired))
        return None


def _unknown(line: int, ident: str, retired: dict[str, str]) -> Problem:
    if ident in retired:
        return Problem(line, ident, "retired_id", f"this id no longer exists: {retired[ident]}")
    return Problem(line, ident, "unknown_id", "no segment has this id")


def _split(work: _Work, op: Operation, problems: list[Problem]) -> None:
    if len(op.args) < 2:
        problems.append(Problem(op.line, None, "syntax", "split<TAB>id<TAB>words[<TAB>words...]"))
        return
    position = work.index(op.args[0], op, problems)
    if position is None:
        return
    segment = work.segments[position]
    if len(op.args) - 1 > 25:
        problems.append(Problem(op.line, segment.id, "syntax", "at most 25 cuts in one split"))
        return
    cuts: list[int] = []
    for words in op.args[1:]:
        start, count = find_unique(segment.text, words)
        if start is None:
            code, message = (
                ("text_absent", "the quoted words are not in this segment")
                if count == 0
                else ("text_ambiguous", f"the quoted words occur {count} times; quote more words")
            )
            problems.append(Problem(op.line, segment.id, code, message, words))
            return
        if (
            work.spaced
            and 0 < start
            and segment.text[start - 1].isalnum()
            and segment.text[start].isalnum()
        ):
            problems.append(
                Problem(
                    op.line, segment.id, "not_word_boundary", "a cut must fall between words", words
                )
            )
            return
        if start == 0 or start in cuts:
            problems.append(
                Problem(op.line, segment.id, "empty_part", "a cut would leave an empty part", words)
            )
            return
        cuts.append(start)
    cuts.sort()
    bounds = [0, *cuts, len(segment.text)]
    parts = [
        dataclasses.replace(
            segment,
            id=segment.id + string.ascii_lowercase[n],
            text=segment.text[bounds[n] : bounds[n + 1]],
            dialogue_tag=segment.dialogue_tag and n == 0,
        )
        for n in range(len(bounds) - 1)
    ]
    work.segments[position : position + 1] = parts
    work.retired[segment.id] = "split into " + ", ".join(p.id for p in parts)


def _merge(work: _Work, op: Operation, problems: list[Problem]) -> None:
    if len(op.args) < 2:
        problems.append(Problem(op.line, None, "syntax", "merge<TAB>id<TAB>id[<TAB>id...]"))
        return
    positions = [work.index(ident, op, problems) for ident in op.args]
    if any(p is None for p in positions):
        return
    first = positions[0]
    assert first is not None
    group = work.segments[first : first + len(positions)]
    if positions != list(range(first, first + len(positions))):
        problems.append(
            Problem(
                op.line, op.args[0], "not_adjacent", "merged ids must follow each other, in order"
            )
        )
        return
    if len({s.para for s in group}) > 1 or any(s.kind == "break" for s in group):
        problems.append(
            Problem(
                op.line, op.args[0], "not_adjacent", "only segments of one paragraph can be merged"
            )
        )
        return
    # sayable text is never silent: the merge takes the kind of the first piece that is not
    lead = next((s for s in group if s.kind != "silent"), group[0])
    merged = dataclasses.replace(
        group[0],
        text="".join(s.text for s in group),
        kind=lead.kind,
        dialogue_tag=lead.dialogue_tag,
    )
    work.segments[first : first + len(group)] = [merged]
    for segment in group[1:]:
        work.retired[segment.id] = f"merged into {merged.id}"


def _tag(work: _Work, op: Operation, problems: list[Problem]) -> None:
    if len(op.args) != 2 or op.args[1] not in TAG_KINDS:
        problems.append(Problem(op.line, None, "syntax", "tag<TAB>id<TAB>quote|narr|tag"))
        return
    position = work.index(op.args[0], op, problems)
    if position is None:
        return
    segment = work.segments[position]
    if segment.kind == "break":
        problems.append(Problem(op.line, segment.id, "break", "a scene break cannot be re-tagged"))
        return
    kind = op.args[1]
    work.segments[position] = dataclasses.replace(
        segment, kind="quote" if kind == "quote" else "narr", dialogue_tag=kind == "tag"
    )


_OPERATIONS = {"split": _split, "merge": _merge, "tag": _tag}


def _segment_flags(segment: Segment, flags: Flags, scene: bool) -> Segment:
    return dataclasses.replace(
        segment,
        scene=scene or flags.scene,
        pause_before=flags.pause,
        ignore=flags.ignore,
        uncertain=flags.uncertain,
        pronounce=flags.pronounce,
    )


def _with_style(segment: Segment, style: _Style) -> Segment:
    return dataclasses.replace(
        segment,
        voice=style.voice,
        family=style.family,
        nuance=style.nuance,
        intensity=style.intensity,
        register=style.register,
        ref=style.ref,
        pov=style.pov,
    )


def _narration(
    segment: Segment, line: DecisionLine | None, run: _Style | None, problems: list[Problem]
) -> tuple[Segment, _Style | None]:
    if line is not None and line.voice:
        pov = line.flags.pov
        if not pov and line.voice != NARRATOR and run is not None and run.pov == line.voice:
            pov = run.pov  # the same teller goes on: the passage keeps its pov
        if line.voice != NARRATOR and not pov:
            problems.append(
                Problem(
                    line.line,
                    line.id,
                    "narration_voice",
                    "a character voice on narration needs pov=; if these are spoken words, "
                    "write tag<TAB>id<TAB>quote first",
                )
            )
            return segment, run
        if not line.family:
            problems.append(
                Problem(line.line, line.id, "no_family", "a narration line needs a family")
            )
            return segment, run
        run = _Style(
            voice=line.voice,
            family=line.family,
            nuance=line.nuance,
            intensity=line.intensity or 1,
            register=line.flags.register or "narration",
            ref=line.flags.ref,
            pov=pov,
        )
    elif line is not None and line.flags.run_flags:
        problems.append(
            Problem(
                line.line,
                line.id,
                "run_flag",
                "register, ref and pov change the narration: give a full narration line",
            )
        )
    if run is None:
        problems.append(
            Problem(
                0,
                segment.id,
                "missing_decision",
                "narration with no narration line before it in this scene (after *** the "
                "narration needs a new line)",
            )
        )
        return segment, run
    return _with_style(segment, run), run


def _quote(
    segment: Segment,
    line: DecisionLine | None,
    last: dict[str, tuple[str, str, int]],
    problems: list[Problem],
    in_sentence: bool = False,
) -> Segment:
    if line is None or not line.voice:
        number = line.line if line is not None else 0
        message = "a quote needs a line with its voice"
        if in_sentence:
            message += "; if it is a title or words inside a sentence, write tag<TAB>id<TAB>narr"
        problems.append(Problem(number, segment.id, "missing_decision", message))
        return segment
    if line.family:
        emotion = (line.family, line.nuance, line.intensity or 1)
    elif line.voice in last:
        emotion = last[line.voice]
    else:
        problems.append(
            Problem(
                line.line,
                line.id,
                "no_family",
                "no family, and no earlier quote of this voice in this scene to repeat it from",
                line.voice,
            )
        )
        return segment
    last[line.voice] = emotion
    flags = line.flags
    return dataclasses.replace(
        segment,
        voice=line.voice,
        family=emotion[0],
        nuance=emotion[1],
        intensity=emotion[2],
        register=flags.register or "dialogue",
        ref=flags.ref,
        pov=flags.pov,
    )


def _decide(
    segments: list[Segment], decisions: Decisions, retired: dict[str, str]
) -> list[Segment]:
    problems = decisions.problems
    known = {s.id for s in segments}
    lines: dict[str, DecisionLine] = {}
    for line in decisions.lines:
        if line.id not in known:
            problems.append(_unknown(line.line, line.id, retired))
        else:
            lines[line.id] = line
    out: list[Segment] = []
    run: _Style | None = None
    last: dict[str, tuple[str, str, int]] = {}
    scene = True
    for index, segment in enumerate(segments):
        line = lines.get(segment.id)
        if segment.kind in ("break", "silent"):
            if line is not None:
                problems.append(
                    Problem(
                        line.line, line.id, "no_decision", f"a {segment.kind} takes no decision"
                    )
                )
            if segment.kind == "break":
                run, last, scene = None, {}, True  # a new scene starts from nothing
                out.append(segment)
            else:
                out.append(dataclasses.replace(segment, ignore=True))
            continue
        flags = line.flags if line is not None else Flags()
        if flags.scene:
            last = {}
        before = len(problems)
        if segment.kind == "narr":
            decided, run = _narration(segment, line, run, problems)
        else:
            decided = _quote(segment, line, last, problems, _in_sentence(segments, index))
        if segment.id in decisions.refused_ids:  # its own line is already reported
            del problems[before:]
        out.append(_segment_flags(decided, flags, scene))
        scene = False
    return out


def _in_sentence(segments: list[Segment], index: int) -> bool:
    """Whether a quote sits inside a sentence: a letter just before it in its paragraph."""
    if index == 0 or segments[index - 1].para != segments[index].para:
        return False
    before = segments[index - 1].text.rstrip()
    return bool(before) and (before[-1].isalnum() or before[-1] in "'’")


def _check_text(draft: Draft, segments: list[Segment]) -> None:
    """The segments must give the source back; operations must never lose a character."""
    if sha256_text(join_segments(segments)) == draft.source_sha256:
        return
    expected: dict[int, str] = {}
    got: dict[int, str] = {}
    for segment in draft.segments:
        expected[segment.para] = expected.get(segment.para, "") + segment.text
    for segment in segments:
        got[segment.para] = got.get(segment.para, "") + segment.text
    paras = sorted(p for p in set(expected) | set(got) if expected.get(p) != got.get(p))
    shown = ", ".join(str(p) for p in paras[:10])
    raise AnnotationError(
        f"internal error: the annotation no longer gives the source text back (paragraph "
        f"{shown}); nothing written",
        volume=draft.volume,
    )


def apply_decisions(
    draft: Draft, decisions: str | Decisions, *, partial: bool = False
) -> Annotation:
    """The final annotation of ``draft`` under ``decisions`` (text of a decisions file).

    Any problem refuses the whole file with ``DecisionError`` listing every problem. With
    ``partial=True`` (measurements only), refused lines are skipped instead, segments left
    without a decision keep an empty voice, and the problems are in ``Annotation.refused``.
    """
    parsed = parse_decisions(decisions) if isinstance(decisions, str) else decisions
    if parsed.draft is not None and parsed.draft != draft.digest:
        parsed.problems.insert(
            0,
            Problem(
                0,
                None,
                "draft_changed",
                f"these decisions were written for another draft (current: {draft.digest}): "
                "draft the chapter again and redo the decisions",
            ),
        )
        if not partial:
            raise DecisionError(parsed.problems, volume=draft.volume)
    work = _Work(draft.segments, get_language(draft.language).spaced)
    for op in parsed.operations:
        _OPERATIONS[op.name](work, op, parsed.problems)
    segments = _decide(work.segments, parsed, work.retired)
    _check_text(draft, segments)
    if parsed.problems and not partial:
        ordered = sorted(parsed.problems, key=lambda p: (p.line == 0, p.line))
        raise DecisionError(ordered, volume=draft.volume)
    return Annotation(
        volume=draft.volume,
        chapter=draft.chapter,
        language=draft.language,
        draft=draft.digest,
        segments=tuple(segments),
        refused=tuple(parsed.problems),
    )
