"""The reference text of a chapter, and the comparison by tokens that every name check uses.

A chapter extract may only say what the text of its chapter establishes. Names and quotes are
compared with that text token by token, with the tokens of the work's language module: case is
ignored, accents are kept, all punctuation separates words (apostrophes and hyphens included),
and the tokens looked for must follow each other within one part of the text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from fullcast.annotation.model import Annotation, AnnotationError, load_annotation
from fullcast.languages import get_language
from fullcast.languages.base import Language
from fullcast.project import Project
from fullcast.vault import VaultError

# A final precision the agent writes to tell two entities apart: "Guard (north gate)".
_FINAL_PRECISION = re.compile(r"\s*\([^()]*\)\s*$")
# A language code in a comparison text's file name ("ja", "en", "pt-BR").
_LANGUAGE_CODE = r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*"


def words(language: Language, text: str) -> tuple[str, ...]:
    """The vault's comparison tokens of ``text``."""
    return tuple(language.tokens(text))


def has_run(haystack: Sequence[str], needle: Sequence[str]) -> bool:
    """Whether the tokens of ``needle`` follow each other in ``haystack``; never for none."""
    size = len(needle)
    if not size:
        return False
    target = list(needle)
    first = target[0]
    for start in range(len(haystack) - size + 1):
        if haystack[start] == first and list(haystack[start : start + size]) == target:
            return True
    return False


def name_words(language: Language, name: str) -> tuple[str, ...]:
    """Tokens of a name, a final precision in brackets set aside (``Guard (north gate)``)."""
    return words(language, _FINAL_PRECISION.sub("", name))


@dataclass(frozen=True)
class ReferenceText:
    """The reference text of a chapter: (label, tokens) parts, in the order they are read."""

    parts: tuple[tuple[str, tuple[str, ...]], ...]

    def has(self, needle: Sequence[str]) -> bool:
        """Whether ``needle`` is a run of tokens within one part (never across two)."""
        return any(has_run(tokens, needle) for _, tokens in self.parts)

    @property
    def empty(self) -> bool:
        return not any(tokens for _, tokens in self.parts)


def chapter_annotation(project: Project, volume: str, chapter: str) -> Annotation | None:
    """The annotation of a chapter, or None when there is none; unreadable: ``VaultError``."""
    path = project.annotations_dir / volume / f"{chapter}.json"
    if not path.is_file():
        return None
    try:
        return load_annotation(path)
    except (AnnotationError, OSError, UnicodeDecodeError, ValueError):
        raise VaultError(
            "{path}: unreadable annotation", volume=volume, project=project, path=path
        ) from None


def _comparison_files(project: Project, volume: str, chapter: str) -> list[Path]:
    folder = project.root / "source" / volume
    if not folder.is_dir():
        return []
    pattern = re.compile(rf"(?:{re.escape(chapter)}_)?{_LANGUAGE_CODE}\.txt")
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and pattern.fullmatch(p.name)),
        key=lambda p: p.name,
    )


def _read(project: Project, volume: str, path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise VaultError(
            "{path}: unreadable text", volume=volume, project=project, path=path
        ) from None


def reference_text(project: Project, volume: str, chapter: str) -> ReferenceText:
    """The reviewed text, the imported text, then each comparison text of the chapter."""
    language = get_language(project.language)
    parts: list[tuple[str, tuple[str, ...]]] = []
    annotation = chapter_annotation(project, volume, chapter)
    if annotation is not None:
        reviewed = "\n".join(segment.text for segment in annotation.segments)
        parts.append(("reviewed", words(language, reviewed)))
    imported = project.text_dir / volume / f"{chapter}.txt"
    if imported.is_file():
        parts.append(("imported", words(language, _read(project, volume, imported))))
    for path in _comparison_files(project, volume, chapter):
        parts.append(("comparison", words(language, _read(project, volume, path))))
    return ReferenceText(tuple(parts))
