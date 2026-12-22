"""``fullcast lexicon census``: the foreign words of volumes that nothing respells yet.

Before a volume is generated, each word with the shape of the source language
(``WORD_SHAPES``) that the voice may say wrong is listed, to be respelt or translated. The
words of the book's language come from the owner's file (``--words``): none ships. The list
is a TSV under ``build/lexicon/census/``, under ``build/private/`` when one of the volumes is
past ``read_up_to``; the screen shows counts only. Nothing else is written.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.model import load_annotation
from fullcast.casting.cast import Cast
from fullcast.languages import get_language
from fullcast.languages.registry import WORD_SHAPES
from fullcast.spoilers import FullcastError
from fullcast.text.chapters import volume_chapters
from fullcast.text.lexicon import Lexicon

CENSUS_DIR = Path("lexicon") / "census"
HEADER = "word\tcount\tchapters\texample\n"
WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")  # letters, with inner hyphens
STRETCHED = re.compile(r"(.)\1\1")  # a letter three times in a row: a stretched cry
AROUND = 50  # characters of the example on each side of the word


class CensusError(FullcastError):
    """A census that cannot be made; ``code`` says why (``words``, ``unknown_source``,
    ``no_chapter``)."""

    def __init__(self, code: str, message: str, /, details: Any = None, **kwargs: Any) -> None:
        super().__init__(f"{code}: {message}", details, **kwargs)
        self.code = code


@dataclass
class Found:
    count: int = 0
    chapters: dict[str, None] = field(default_factory=dict)  # in order, once each
    example: str = ""


def _words(path: Path, project: Any) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise CensusError("words", "{path}: missing, or not UTF-8 text", path=path,
                          project=project) from None  # fmt: skip
    words = {line.strip().lower() for line in text.splitlines()} - {""}
    if not words:
        raise CensusError("words", "{path}: no word in it", path=path, project=project)
    return words


def _texts(project: Any, volume: str, chapter: str) -> Iterator[str]:
    """The segments of the chapter that are read; its text while it is not annotated."""
    path = project.annotations_dir / volume / f"{chapter}.json"
    if path.is_file():
        yield from (s.text for s in load_annotation(path).segments if not s.ignore)
    else:
        yield (project.text_dir / volume / f"{chapter}.txt").read_text(encoding="utf-8")


def _name_words(project: Any, volume: str) -> set[str]:
    """Every word of a name or alias of characters.json, and of a voice of cast.json."""
    cast = Cast.load(project, volume)
    names = list(cast.voices)
    for character in cast.characters.characters.values():
        names += [character.name, *character.aliases]
    return {word for name in names for word in re.split(r"[^\w]+", name.lower()) if word}


def census(project: Any, volumes: list[str], source: str, words_file: Path) -> dict[str, Found]:
    """The candidates of ``volumes`` (module docstring), by word in lower case."""
    shape = WORD_SHAPES.get(source)
    if shape is None:
        raise CensusError("unknown_source", "no word shape for this source language; those "
                          "that exist: " + ", ".join(sorted(WORD_SHAPES)), {"from": source},
                          project=project)  # fmt: skip
    listed = _words(words_file, project)
    chapters = {v: volume_chapters(project, v, checking=True) for v in volumes}
    for volume, names in chapters.items():
        if not names:
            raise CensusError("no_chapter", "{where} has no chapter", where=Path(volume),
                              volume=volume, project=project)  # fmt: skip
    language = get_language(project.language)
    rules = Lexicon.load(project).rules
    found: dict[str, Found] = {}
    for volume, names in chapters.items():
        known = _name_words(project, volume)

        def candidate(word: str, known: set[str] = known) -> bool:
            parts = word.split("-")
            return (
                len("".join(parts)) >= 4
                and all(shape.fullmatch(part) for part in parts)
                and not language.is_word(word, listed)
                and not all(language.is_word(part, listed) for part in parts)
                and not STRETCHED.search(word)
                and known.isdisjoint([word, *parts])
            )

        for chapter in names:
            for text in _texts(project, volume, chapter):
                covered: list[tuple[int, int]] | None = None
                for match in WORD.finditer(text):
                    word = match.group().lower()
                    if not candidate(word):
                        continue
                    if covered is None:  # every rule over the whole text, once
                        covered = [m.span() for rule in rules if rule.literal in text
                                   for m in rule.pattern.finditer(text)]  # fmt: skip
                    if any(start <= match.start() < end for start, end in covered):
                        continue
                    entry = found.setdefault(word, Found())
                    entry.count += 1
                    entry.chapters[f"{volume}/{chapter}"] = None
                    if not entry.example:
                        around = text[max(0, match.start() - AROUND) : match.end() + AROUND]
                        entry.example = re.sub(r"[\t\r\n]", " ", around)
    return found


def write(project: Any, volumes: list[str], found: dict[str, Found]) -> Path:
    """The TSV of the census, most frequent words first; private as soon as one of the
    volumes is past ``read_up_to``."""
    private = any(project.is_restricted(v) for v in volumes)
    folder = (project.private_dir if private else project.build_dir) / CENSUS_DIR
    name = volumes[0] if len(volumes) == 1 else f"{volumes[0]}_{volumes[-1]}"
    path = folder / f"{name}.tsv"
    lines = [
        f"{word}\t{entry.count}\t{' '.join(entry.chapters)}\t{entry.example}\n"
        for word, entry in sorted(found.items(), key=lambda kv: (-kv[1].count, kv[0]))
    ]
    spoilers.atomic_write_text(path, HEADER + "".join(lines))
    return path


def _run(args: Any) -> int:
    from fullcast.project import Project

    project = Project.load(args.project) if args.project else Project.find()
    for volume in args.volumes:
        project.volume_settings(volume)  # validates the name
    volumes = sorted(set(args.volumes), key=spoilers.volume_number)
    found = census(project, volumes, args.source, Path(args.words))
    path = write(project, volumes, found)
    print(
        f"{len(found)} word(s), {sum(f.count for f in found.values())} occurrence(s), "
        f"{len(volumes)} volume(s): {spoilers.public_path(project, path)}"
    )
    return 0


def add_step(steps: Any) -> None:
    """Add ``census`` to the steps of ``fullcast lexicon``."""
    parser = steps.add_parser(
        "census", help="list the foreign words of volumes that nothing respells yet"
    )
    parser.add_argument("volumes", nargs="+", metavar="VOLUME")
    parser.add_argument("--from", dest="source", required=True, help="their language (e.g. ja)")
    parser.add_argument("--words", required=True,
                        help="the words of the book's language, one per line (UTF-8)")  # fmt: skip
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.set_defaults(handler=_run)
