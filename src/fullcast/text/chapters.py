"""``fullcast import <epub> <vol>``: one text file per section and ``chapters.toml``.

Every section of the book is listed in ``text/<vol>/chapters.toml``, in reading order, with
its number, title, whether it is kept (annotated and read) and why. A person may edit it. A
re-import that would change any existing file refuses unless ``--force``; an identical
re-import does nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast import filememo, spoilers
from fullcast.languages import Language, get_language
from fullcast.project import ConfigError, Project
from fullcast.spoilers import FullcastError, atomic_write_text
from fullcast.text.epub import Book, Section, read_epub

CHAPTERS_FILE = "chapters.toml"
REASONS = {
    "chapter": "a chapter in the table of contents",
    "skipped_title": "front or back matter, from its title",
    "no_text": "no text",
    "not_in_toc": "not in the table of contents",
    "toc_page": "the table of contents itself",
    "not_linear": "outside the reading order",
    "anchor_not_found": "a table-of-contents entry whose anchor is missing; its text is in "
    "the section before",
    "file_not_in_spine": "a table-of-contents entry whose file is not in the reading order",
    "same_place_as": "a table-of-contents entry at the same place as the next one, which "
    "holds the text",
}


class ImportRefused(FullcastError):
    """Import refused. Messages carry numbers and paths only."""


@dataclass(frozen=True)
class ChapterEntry:
    number: str
    title: str
    kept: bool
    reason: str
    file: str | None
    characters: int


def _paragraphs(section: Section) -> list[str]:
    paragraphs = list(section.paragraphs)
    if section.headings and len(paragraphs) > 1 and paragraphs[1] == paragraphs[0]:
        del paragraphs[1]  # a heading repeated as the first paragraph
    title = section.title
    if (
        title
        and section.in_toc
        and not section.headings
        and paragraphs
        and paragraphs[0].casefold() != title.casefold()
    ):
        paragraphs.insert(0, title)  # the title, read first, as the chapter's heading
    return paragraphs


def _decide(section: Section, paragraphs: list[str], language: Language) -> tuple[bool, str]:
    if section.missing:
        return False, section.missing
    if section.nav:
        return False, "toc_page"
    if not section.linear:
        return False, "not_linear"
    if not paragraphs:
        return False, "no_text"
    if not section.in_toc:
        return False, "not_in_toc"
    if section.title and language.is_skipped_section(section.title):
        return False, "skipped_title"
    return True, "chapter"


def plan(book: Book, language: Language) -> tuple[list[ChapterEntry], dict[str, str]]:
    """Entries of chapters.toml and the text of each chapter file."""
    width = max(2, len(str(len(book.sections))))
    entries: list[ChapterEntry] = []
    files: dict[str, str] = {}
    for number, section in enumerate(book.sections, start=1):
        name = str(number).zfill(width)
        paragraphs = _paragraphs(section)
        kept, reason = _decide(section, paragraphs, language)
        text = "\n\n".join(paragraphs) + "\n" if paragraphs else ""
        file = f"{name}.txt" if paragraphs else None
        if file:
            files[file] = text
        entries.append(
            ChapterEntry(name, section.title or "", kept, reason, file, len(text.rstrip("\n")))
        )
    return entries, files


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_chapters(book: Book, entries: list[ChapterEntry], source: str) -> str:
    lines = [
        "# Sections of this volume in reading order, written by `fullcast import`.",
        "# Set `kept` to choose what is annotated and read. A re-import never overwrites",
        "# this file or the chapter texts unless you pass --force.",
        "# Reasons: " + "; ".join(f"{k} = {v}" for k, v in REASONS.items()) + ".",
        f"source = {_string(source)}",
        f"book_title = {_string(book.title or '')}",
        f"book_author = {_string(book.author or '')}",
        f"book_language = {_string(book.language or '')}",
    ]
    for entry in entries:
        lines += [
            "",
            "[[section]]",
            f"number = {_string(entry.number)}",
            f"title = {_string(entry.title)}",
            f"kept = {'true' if entry.kept else 'false'}",
            f"reason = {_string(entry.reason)}",
        ]
        if entry.file:
            lines.append(f"file = {_string(entry.file)}")
        lines.append(f"characters = {entry.characters}")
    return "\n".join(lines) + "\n"


def load_chapters(project: Project, volume: str) -> list[ChapterEntry]:
    """The sections listed in ``text/<vol>/chapters.toml``."""
    path = project.text_dir / volume / CHAPTERS_FILE
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return [
            ChapterEntry(
                number=str(s["number"]),
                title=str(s.get("title", "")),
                kept=bool(s["kept"]),
                reason=str(s.get("reason", "")),
                file=s.get("file"),
                characters=int(s.get("characters", 0)),
            )
            for s in data.get("section", [])
        ]
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found; run fullcast import first") from None
    except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError):
        raise ConfigError(f"{path}: not a valid chapters file") from None


def volume_chapters(project: Project, volume: str, *, checking: bool = False) -> list[str]:
    """The chapters of ``volume`` that are read, in order: the one list every step uses
    (``check``, ``plan``, ``generate``, ``audit``, ``assemble``, ``relisten``, ``m4b``,
    ``produce``).

    With a ``chapters.toml``, only its kept sections count: an annotation of a section with
    ``kept = false`` is never planned (``fullcast check`` warns about it). Without one, every
    annotated chapter. The steps that make sound take the annotated chapters among those;
    ``checking`` (``fullcast check``) also lists the read chapters not annotated yet."""
    key = ("volume chapters", str(project.root), volume, str(checking))
    return list(filememo.once(key, lambda: _volume_chapters(project, volume, checking)))


def _volume_chapters(project: Project, volume: str, checking: bool) -> list[str]:
    project.volume_settings(volume)  # validates the name
    folder = project.text_dir / volume
    annotated = {p.stem for p in (project.annotations_dir / volume).glob("*.json")}
    if (folder / CHAPTERS_FILE).is_file():
        names = {Path(e.file).stem for e in load_chapters(project, volume) if e.kept and e.file}
        if not checking:
            names &= annotated
    else:
        names = set(annotated)
        if checking:
            names.update(p.stem for p in folder.glob("*.txt"))
    return sorted((n for n in names if n.isdigit()), key=lambda n: (int(n), n))


def excluded_annotations(project: Project, volume: str) -> list[str]:
    """Annotated chapters that ``chapters.toml`` does not keep: never read."""
    if not (project.text_dir / volume / CHAPTERS_FILE).is_file():
        return []
    kept = set(volume_chapters(project, volume, checking=True))
    annotated = (p.stem for p in (project.annotations_dir / volume).glob("*.json"))
    return sorted((n for n in annotated if n.isdigit() and n not in kept), key=int)


def _source_name(project: Project, epub: Path) -> str:
    try:
        return epub.resolve().relative_to(project.root).as_posix()
    except ValueError:
        return epub.name


@dataclass(frozen=True)
class ImportResult:
    folder: Path
    sections: int
    kept: int
    written: int
    unchanged: bool
    # files of an earlier import that no longer belong to it, moved there by --force
    moved: int = 0
    moved_to: Path | None = None


def import_epub(
    project: Project, epub: str | os.PathLike[str], volume: str, *, force: bool = False
) -> ImportResult:
    """Write ``text/<vol>/CC.txt`` for every section with text, and ``chapters.toml``."""
    project.volume_settings(volume)  # validates the volume name
    path = Path(epub)
    book = read_epub(path)
    entries, files = plan(book, get_language(project.language))
    files[CHAPTERS_FILE] = render_chapters(book, entries, _source_name(project, path))
    folder = project.text_dir / volume
    changed = [
        name
        for name, text in files.items()
        if (folder / name).exists() and (folder / name).read_text(encoding="utf-8") != text
    ]
    stale = [p.name for p in folder.glob("*.txt") if p.name not in files] if folder.is_dir() else []
    if (changed or stale) and not force:
        raise ImportRefused(
            "{count} existing file(s) in {folder} would change or no longer belong to the "
            "import (edited by hand, or another book); nothing written. Use --force to "
            "overwrite them",
            {"files": sorted(changed + stale)},
            volume=volume,
            project=project,
            count=len(changed) + len(stale),
            folder=folder,
        )
    moved_to = None
    if stale:
        # kept, never deleted: an earlier import's chapter may hold hand edits
        from tempfile import mkdtemp

        backup = project.build_dir / "previous-import" / volume
        backup.mkdir(parents=True, exist_ok=True)
        moved_to = Path(mkdtemp(dir=backup))
        for name in stale:
            (folder / name).rename(moved_to / name)
    written = 0
    for name, text in files.items():
        target = folder / name
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            atomic_write_text(target, text)
            written += 1
    return ImportResult(
        folder=folder,
        sections=len(entries),
        kept=sum(e.kept for e in entries),
        written=written,
        unchanged=written == 0 and not stale,
        moved=len(stale),
        moved_to=moved_to,
    )


def _run_import(args: argparse.Namespace) -> int:
    # a block of project.toml may already name the volume being imported
    if args.project:
        project = Project.load(args.project, adding=args.volume)
    else:
        project = Project.find(adding=args.volume)
    alone = project.one_book
    result = import_epub(project, args.epub, args.volume, force=args.force)
    print(
        spoilers.format_message(
            project,
            "{sections} sections, {kept} kept, {written} file(s) written -> {path}",
            dict(
                sections=result.sections,
                kept=result.kept,
                written=result.written,
                path=result.folder / CHAPTERS_FILE,
            ),
        )
    )
    if result.moved:
        print(
            spoilers.format_message(
                project,
                "{count} chapter file(s) of the earlier import no longer belong to it: moved "
                "to {path}",
                dict(count=result.moved, path=result.moved_to),
            )
        )
    for line in sections_table(project, args.volume):
        print(line)
    if alone and not project.one_book:
        print(
            "The work has a second volume: it is shown as a series again, whatever single_volume "
            "says in project.toml."
        )
    print("Check the kept sections in that file before annotating.")
    return 0


def sections_table(project: Project, volume: str) -> list[str]:
    """Every section of ``chapters.toml``: number, kept or not, reason, and its title up to
    ``read_up_to`` (past it, no title: the rest is numbers and reason codes)."""
    titled = not project.is_restricted(volume)
    rows = [["section", "kept", "reason", *(["title"] if titled else [])]]
    for entry in load_chapters(project, volume):
        row = [entry.number, "yes" if entry.kept else "no", entry.reason]
        rows.append(row + ([entry.title] if titled else []))
    return [" | ".join(row) for row in rows]


def register(subparsers: Any) -> None:
    """Register ``fullcast import``."""
    parser = subparsers.add_parser("import", help="import an EPUB as the text of a volume")
    parser.add_argument("epub", help="the EPUB file")
    parser.add_argument("volume", help="a volume such as vol03")
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.add_argument(
        "--force", action="store_true", help="overwrite chapter files and chapters.toml"
    )
    parser.set_defaults(handler=_run_import)
