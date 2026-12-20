"""Checks of a chapter extract against the text of its chapter and against its annotation.

A name an extract introduces must come from the reference text of its chapter (never from
``characters.json``, which knows names the chapter may not have taught yet); a ``quote:`` line
must be copied from it; the voices of the chapter's annotation must each be carried by a
section or declared ``unnamed:``, once. Every problem names a path, a line and a code, never a
word of the extract (boundary rule R4).
"""

from __future__ import annotations

from dataclasses import dataclass

from fullcast.annotation.model import NARRATOR
from fullcast.casting.characters import Characters
from fullcast.languages.base import Language
from fullcast.project import Project
from fullcast.vault.codes import ERROR, WARNING, Problem
from fullcast.vault.entities import Added, Registry
from fullcast.vault.extract import Extract, normal
from fullcast.vault.reftext import (
    ReferenceText,
    chapter_annotation,
    name_words,
    reference_text,
    words,
)

QUOTE_MIN_TOKENS = 4


@dataclass(frozen=True)
class ChapterInputs:
    """What the checks of one extract read besides the extract.

    ``voices``: the voices of the segments of the chapter's annotation, ``narrator`` left out;
    empty without an annotation. ``cast``: the tokens of each name and alias of
    ``characters.json``.
    """

    reference: ReferenceText
    voices: frozenset[str]
    cast: frozenset[tuple[str, ...]]


def cast_names(project: Project, language: Language) -> frozenset[tuple[str, ...]]:
    """The tokens of every ``name`` and alias of ``characters.json`` (none without the file)."""
    found: set[tuple[str, ...]] = set()
    for character in Characters.load(project).characters.values():
        for name in (character.name, *character.aliases):
            tokens = words(language, name)
            if tokens:
                found.add(tokens)
    return frozenset(found)


def chapter_inputs(
    project: Project,
    volume: str,
    chapter: str,
    language: Language,
    *,
    cast: frozenset[tuple[str, ...]] | None = None,
) -> ChapterInputs:
    """The reference text, the annotation's voices and the cast's names for one chapter.

    ``cast``, when given, saves reading ``characters.json`` again for each chapter.
    """
    return ChapterInputs(
        reference_text(project, volume, chapter),
        chapter_voices(project, volume, chapter),
        cast_names(project, language) if cast is None else cast,
    )


def chapter_voices(project: Project, volume: str, chapter: str) -> frozenset[str]:
    """The voices of the segments of a chapter's annotation, ``narrator`` left out; empty
    without an annotation. Reads the annotation only, never the text of the chapter."""
    annotation = chapter_annotation(project, volume, chapter)
    if annotation is None:
        return frozenset()
    return frozenset(
        normal(segment.voice)
        for segment in annotation.segments
        if segment.voice and segment.voice != NARRATOR
    )


def check_names(
    added: Added,
    inputs: ChapterInputs,
    *,
    path: str,
    language: Language,
    alone: bool = False,
) -> list[Problem]:
    """Each name the extract introduces must be a run of tokens of the reference text.

    Missing: ``name_from_cast`` (an error, whatever the type) when its tokens are a name or an
    alias of ``characters.json``, else ``name_not_in_text`` (an error, a warning for an event).
    ``alone``: the extract is checked without the other chapters of its volume, which may have
    introduced the name: both are warnings.
    """
    problems: list[Problem] = []
    for introduced in added.introduced:
        tokens = name_words(language, introduced.name)
        if inputs.reference.has(tokens):
            continue
        if tokens in inputs.cast:
            code, severity = "name_from_cast", ERROR
        else:
            code = "name_not_in_text"
            severity = WARNING if introduced.type == "event" else ERROR
        problems.append(Problem(path, introduced.line, code, WARNING if alone else severity))
    return problems


def check_quotes(
    extract: Extract, inputs: ChapterInputs, *, path: str, language: Language
) -> list[Problem]:
    """``bad_quote`` for a ``quote:`` line of fewer than four tokens, or whose tokens do not
    follow each other in any part of the reference text.

    The reader keeps a quote without its line: it is always the line right after the one it
    follows (a blank line between them is refused), so the problem is put there.
    """
    quoted: list[tuple[int, str]] = []
    for section in extract.sections:
        if section.aliases_line is not None and section.aliases_quote is not None:
            quoted.append((section.aliases_line, section.aliases_quote))
        quoted += [(fact.line, fact.quote) for fact in section.facts if fact.quote is not None]
    quoted += [(fact.line, fact.quote) for fact in extract.times if fact.quote is not None]
    quoted += [(ident.line, ident.quote) for ident in extract.identities if ident.quote]
    problems = []
    for line, quote in sorted(quoted):
        tokens = words(language, quote)
        if len(tokens) < QUOTE_MIN_TOKENS or not inputs.reference.has(tokens):
            problems.append(Problem(path, line + 1, "bad_quote"))
    return problems


def check_voices(
    extract: Extract, added: Added, inputs: ChapterInputs, *, path: str
) -> list[Problem]:
    """``voice_twice``, ``voice_unknown`` and ``voice_without_note``.

    The reader keeps no line for ``voice:`` nor ``unnamed:``: a declaration in ``voice:`` is
    put on the line of its section's title, one in ``unnamed:`` on line 0 (the whole file), and
    so is a voice of the annotation that nothing carries.
    """
    declared: list[tuple[int, str]] = [
        (section.line, voice) for section in extract.sections for voice in section.voices
    ]
    declared += [(0, voice) for voice in extract.unnamed]
    problems: list[Problem] = []
    first: dict[str, int] = {}
    twice: set[str] = set()
    # voice: lines in order, then unnamed:; the second declaration of a voice is the one
    # shown, on the line of the voice: line's section when it is in unnamed:
    for line, voice in sorted(declared, key=lambda item: (item[0] == 0, item[0])):
        if voice not in first:
            first[voice] = line
        elif voice not in twice:  # a third declaration says nothing more
            twice.add(voice)
            problems.append(Problem(path, line or first[voice], "voice_twice"))
    for line, voice in dict.fromkeys(declared):
        if voice not in inputs.voices:
            problems.append(Problem(path, line, "voice_unknown"))
    unnamed = set(extract.unnamed)
    for voice in sorted(inputs.voices):
        if voice not in added.carriers and voice not in unnamed:
            problems.append(Problem(path, 0, "voice_without_note"))
    return problems


def _joined_twice(extract: Extract, before: dict[str, str | None], registry: Registry) -> set[int]:
    """Lines of left-hand sections of a ``same`` this extract made, whose right-hand member has
    its section too: from this chapter on the two are one entity, so that is two sections for
    one entity (``duplicate_section``)."""
    titles = {section.name: section.line for section in extract.sections}
    lines: set[int] = set()
    for ident in extract.identities:
        if ident.op != "same" or ident.left not in titles or ident.right not in titles:
            continue
        left, right = before[ident.left], before[ident.right]
        if left is None or right is None or left == right:
            continue  # not a same that joined two known entities: the registry tells
        now_left, now_right = registry.find(ident.left), registry.find(ident.right)
        if now_left is not None and now_right is not None and now_left.handle == now_right.handle:
            lines.add(titles[ident.left])
    return lines


def validate_extract(
    registry: Registry,
    extract: Extract,
    inputs: ChapterInputs,
    *,
    path: str,
    language: Language,
    alone: bool = False,
) -> Added:
    """Add the extract to the registry, then check it against its text and its annotation.

    The ``Added`` returned holds every problem: the registry's and those of the checks.
    """
    members = {
        name
        for ident in extract.identities
        if ident.op == "same"
        for name in (ident.left, ident.right)
    }
    before = {name: _handle(registry, name) for name in members}
    added = registry.add(extract, path=path, voices=inputs.voices, alone=alone)
    problems = list(added.problems)
    problems += check_names(added, inputs, path=path, language=language, alone=alone)
    problems += check_quotes(extract, inputs, path=path, language=language)
    problems += check_voices(extract, added, inputs, path=path)
    problems += [
        Problem(path, line, "duplicate_section")
        for line in sorted(_joined_twice(extract, before, registry))
    ]
    added.problems = sorted(problems, key=lambda p: p.line)
    return added


def _handle(registry: Registry, name: str) -> str | None:
    entity = registry.find(name)
    return None if entity is None else entity.handle
