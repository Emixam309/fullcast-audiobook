"""A volume as one m4b: what is encoded (chapters, times, tags, cover), and where it goes.

::

    covers/<vol>.jpg (or .jpeg, .png)   the volume's cover, optional (skills/reference/formats.md)
    build/m4b/<vol>.m4b                 the book
    build/m4b/archive/                  every earlier book of the volume, never overwritten
    <output_dir>/<title> - <vol>.m4b    the copy in the library ([project] output_dir;
                                        [project] output_name gives another path under it;
                                        "<title>.m4b" for a work shown as one book)
    <output_dir>/archive/               earlier copies, never overwritten

The encoding itself runs in the worker (``worker.m4b_encode``: ffmpeg exists only in the
engine image), without the GPU. Here, on the host: the chapters are read with
``read_chapter`` only (an audio and timeline that do not match are refused) and must hold the
takes of the current plan, in order: a chapter assembled from other takes is refused, and so
is a volume with a chapter missing. Chapter ``n`` starts after the chapters before it and
``GAP_SECONDS`` of silence after each (another value at a boundary the caller gives: none
before an ending that went on from the last chapter, skills/reference/music.md).

Tags: ``title`` (``book_title`` of ``text/<vol>/chapters.toml``, else "<work> - <vol>"),
``album`` (the work), ``artist`` and ``album_artist`` (its author), ``genre``, ``track`` (the
volume number) and, for a work of more than one volume, ``grouping`` ("<work> #<number>"):
Audiobookshelf reads it as the series and the place in it when there is no ``series`` tag.
``grouping`` stays out of the fingerprint of the m4b step (``series_tag``). Chapter titles come
from the kept sections of ``chapters.toml`` (the section whose file is the chapter's text),
else "Chapter <n>". A work shown as one book (``Project.one_book``) has no volume in its title
("<work>" alone) and no ``track``. Titles are story text: they travel only into the book and the
worker's work folder under ``build/private/``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import shutil
import struct
import tomllib
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO

from fullcast import spoilers
from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter, write_error
from fullcast.engine.take import Plan
from fullcast.worker.protocol import ChapterMark, EncodeItem, MetaTag

M4B_DIR = Path("build") / "m4b"
COVERS_DIR = Path("covers")
COVER_SUFFIXES = (".jpg", ".jpeg", ".png")
ARCHIVE_DIR = "archive"
GAP_SECONDS = 2.0  # silence between two chapters, as the tool replaced had
LOUDNESS_LUFS = -16.0  # the book's integrated loudness: the level of commercial audiobooks
PEAK_DB = -1.5  # its highest peak
BITRATE_K = 96  # mono AAC
# a book with a chapter mix: stereo at the mixes' rate (skills/reference/music.md)
STEREO_RATE = 48000
GENRE = "Audiobook"
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

# ISO 639-2/T code of each language the engine speaks (the audio track's language).
ISO_639_2 = {
    "ar": "ara", "my": "mya", "zh": "zho", "da": "dan", "nl": "nld", "en": "eng", "fi": "fin",
    "fr": "fra", "de": "deu", "el": "ell", "he": "heb", "hi": "hin", "id": "ind", "it": "ita",
    "ja": "jpn", "km": "khm", "ko": "kor", "lo": "lao", "ms": "msa", "no": "nor", "pl": "pol",
    "pt": "por", "ru": "rus", "es": "spa", "sw": "swa", "sv": "swe", "tl": "tgl", "th": "tha",
    "tr": "tur", "vi": "vie",
}  # fmt: skip


def book_path(project: Any, volume: str) -> Path:
    return Path(project.root) / M4B_DIR / f"{volume}.m4b"


def book_seconds(path: Path) -> float | None:
    """The length its header gives (the ``mvhd`` box); None when it has none that is whole."""
    try:
        with open(path, "rb") as file:
            end = os.fstat(file.fileno()).st_size
            for name in (b"moov", b"mvhd"):
                found = _find_box(file, name, end)
                if found is None:
                    return None
                end = found
            header = file.read(32)
        if header[0] == 1:
            scale, length = struct.unpack(">IQ", header[20:32])
        else:
            scale, length = struct.unpack(">II", header[12:20])
    except (OSError, struct.error, IndexError):
        return None
    return round(length / scale, 1) if scale else None


def _find_box(file: BinaryIO, name: bytes, end: int) -> int | None:
    """Go to the content of the box ``name``, from here up to ``end``; returns where it ends."""
    while (start := file.tell()) + 8 <= end:
        size, kind = struct.unpack(">I4s", file.read(8))
        if size == 1:
            size = struct.unpack(">Q", file.read(8))[0]
        stop = end if size == 0 else start + size
        if kind == name:
            return min(stop, end)
        if stop < file.tell():
            return None
        file.seek(stop)
    return None


def part_path(project: Any, volume: str) -> Path:
    return Path(project.root) / M4B_DIR / f"{volume}.m4b.part"


def find_cover(project: Any, volume: str) -> Path | None:
    """``covers/<vol>.jpg``, ``.jpeg`` or ``.png``; None when the volume has none."""
    for suffix in COVER_SUFFIXES:
        path = Path(project.root) / COVERS_DIR / f"{volume}{suffix}"
        if path.is_file():
            return path
    return None


def _chapters_file(project: Any, volume: str) -> dict[str, Any]:
    path = Path(project.text_dir) / volume / "chapters.toml"
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def chapter_titles(project: Any, volume: str, chapters: Sequence[str]) -> dict[str, str]:
    """Each chapter's title: its kept section in chapters.toml, else "Chapter <n>"."""
    sections = _chapters_file(project, volume).get("section", [])
    by_file = {}
    for section in sections if isinstance(sections, list) else []:
        if isinstance(section, dict) and section.get("kept") and section.get("file"):
            title = str(section.get("title", "")).strip()
            if title:
                by_file[str(section["file"])] = title
    out = {}
    for chapter in chapters:
        fallback = f"Chapter {int(chapter)}" if chapter.isdigit() else f"Chapter {chapter}"
        out[chapter] = by_file.get(f"{chapter}.txt", fallback)
    return out


def book_tags(project: Any, volume: str) -> tuple[MetaTag, ...]:
    book_title = str(_chapters_file(project, volume).get("book_title", "")).strip()
    alone = project.title if project.one_book else f"{project.title} - {volume}"
    tags = [
        MetaTag("title", book_title or alone),
        MetaTag("album", project.title),
        MetaTag("genre", GENRE),
    ]
    if project.author:
        tags += [MetaTag("artist", project.author), MetaTag("album_artist", project.author)]
    number = spoilers.volume_number(volume)
    if number is not None and not project.one_book:
        tags.append(MetaTag("track", str(number)))
    return tuple(tags)


def series_tag(project: Any, volume: str) -> MetaTag | None:
    """``grouping``, "<work> #<number>"; None for a work of one volume or a volume without a
    number. Apart from ``book_tags``, which the fingerprint of the m4b step reads: a book made
    before this tag, or before the work had a second volume, is not made again for it."""
    number = spoilers.volume_number(volume)
    if number is None or len(project.volumes()) < 2:
        return None
    return MetaTag("grouping", f"{project.title} #{number}")


def chapter_seconds(project: Any, volume: str, chapter: str) -> float:
    timeline = read_chapter(chapter_path(Path(project.root), volume, chapter), project)
    return timeline.samples / timeline.rate if timeline.rate else 0.0


def _relative(project: Any, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def book_order(names: Sequence[str], bookends: Mapping[str, str], mode: str) -> list[str]:
    """``names`` (a volume's chapters) in the book's order; ``bookends``: ``{chapter: kind}``
    of its opening, quote and ending. ``mix`` mode: opening, quote, the text, ending, whatever
    their numbers; ``voice`` mode: the text only (an announcement is never read without its
    music, skills/reference/music.md); without bookends: every chapter, in order."""
    if not bookends:
        return list(names)
    text = [c for c in names if c not in bookends]
    if mode == "voice":
        return text
    first = {kind: c for c, kind in bookends.items()}
    head = [first[k] for k in ("opening", "quote") if k in first]
    return head + text + ([first["ending"]] if "ending" in first else [])


def place_chapters(seconds: Sequence[float], gaps: Sequence[float]) -> list[tuple[float, float]]:
    """Where chapters of these lengths start and end in the book; ``gaps``: the silence before
    each one after the first."""
    spans = []
    start = 0.0
    for index, length in enumerate(seconds):
        if index:
            start += gaps[index - 1]
        spans.append((start, start + length))
        start += length
    return spans


def older_than(made_ns: int, files: Mapping[str, int]) -> bool:
    """Whether a book made at ``made_ns`` is older than one of its chapters or mixes
    (``files``: the names in ``build/chapters/<vol>/`` with their modification times)."""
    return any(
        time_ns > made_ns for name, time_ns in files.items() if name.endswith((".wav", ".flac"))
    )


@dataclasses.dataclass(frozen=True)
class MixEntry:
    """A chapter's mix as the book takes it: the audio and its length in samples (48 kHz)."""

    audio: Path
    samples: int


def book_item(
    project: Any,
    volume: str,
    plans: Sequence[Plan],
    *,
    mixes: Mapping[str, MixEntry] | None = None,
    bitrate_k: int | None = None,
    titles: Mapping[str, str] | None = None,
    gaps: Mapping[str, float] | None = None,
    measure: Sequence[str] | None = None,
) -> EncodeItem:
    """What the worker encodes for ``volume``: every chapter of ``plans``, in the book's
    order (the caller's), each checked against its plan (module docstring).

    ``mixes`` (chapter -> its mix; given in the ``mix`` mode only) makes a stereo book: a
    chapter in it enters by its mix (its mark at the start of the mix, lead-in included),
    the others by their voice; the gain is measured on the voice chapters alone.
    ``titles`` replaces the title of the chapters it names; ``gaps`` gives the silence
    before a chapter (default ``GAP_SECONDS``), one value per boundary in ``EncodeItem.gaps``;
    ``measure`` names the chapters whose voice sets the gain, in that order (default: all).
    Without them, nothing changes."""
    root = Path(project.root)
    names = chapter_titles(project, volume, [p.chapter for p in plans])
    names.update({c: t for c, t in (titles or {}).items() if c in names})
    boundaries: list[float] = []
    lengths: list[float] = []
    inputs: list[str] = []
    voices: list[str] = []
    channels: list[int] = []
    for index, plan in enumerate(plans):
        audio = chapter_path(root, volume, plan.chapter)
        timeline = read_chapter(audio, project)  # refuses an audio and timeline apart
        if [e.key for e in timeline.takes] != [t.key for t in plan]:
            raise AssemblyError(
                "{where}: the chapter is not assembled from the current takes; assemble it "
                "again", project=project, volume=volume, where=Path(volume) / plan.chapter,
            )  # fmt: skip
        if index:
            boundaries.append(GAP_SECONDS if gaps is None else gaps.get(plan.chapter, GAP_SECONDS))
        seconds = timeline.samples / timeline.rate if timeline.rate else 0.0
        mix = None if mixes is None else mixes.get(plan.chapter)
        if mix is not None:
            seconds = mix.samples / STEREO_RATE
        lengths.append(seconds)
        inputs.append(str(audio if mix is None else mix.audio))
        voices.append(str(audio))
        channels.append(1 if mix is None else 2)
    marks = [
        ChapterMark(names[plan.chapter], round(start * 1000), round(end * 1000))
        for plan, (start, end) in zip(plans, place_chapters(lengths, boundaries), strict=True)
    ]
    cover = find_cover(project, volume)
    series = series_tag(project, volume)
    item = EncodeItem(
        id=volume,
        inputs=tuple(inputs),
        output=_relative(project, part_path(project, volume)),
        work=(Path("build") / "private" / "tmp" / f"m4b-{volume}").as_posix(),
        chapters=tuple(marks),
        tags=book_tags(project, volume) + (() if series is None else (series,)),
        cover=None if cover is None else _relative(project, cover),
        language=ISO_639_2.get(project.language, ""),
        gap=GAP_SECONDS,
        loudness=LOUDNESS_LUFS,
        peak=PEAK_DB,
        bitrate_k=BITRATE_K,
    )
    if gaps is not None:
        item = dataclasses.replace(item, gaps=tuple(boundaries))
    if measure is not None:
        voices = [str(chapter_path(root, volume, chapter)) for chapter in measure]
        item = dataclasses.replace(item, measure_inputs=tuple(voices))
    if mixes is None:
        return item
    return dataclasses.replace(
        item,
        channels=2,
        rate=STEREO_RATE,
        input_channels=tuple(channels),
        measure_inputs=tuple(voices),
        bitrate_k=BITRATE_K if bitrate_k is None else bitrate_k,
    )


def archive(path: Path, folder: Path | None = None) -> Path | None:
    """Move ``path`` into ``folder`` (default: ``archive/`` next to it), named after its
    modification time; a name already taken gets a number. None when there is nothing to
    archive."""
    if not path.exists():
        return None
    stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
    folder = folder or path.parent / ARCHIVE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{path.stem}.{stamp}{path.suffix}"
    number = 2
    while target.exists():
        target = folder / f"{path.stem}.{stamp}-{number}{path.suffix}"
        number += 1
    os.replace(path, target)
    return target


def same_content(a: Path, b: Path) -> bool:
    """Whether two files hold the same bytes (read by blocks; sizes first)."""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with a.open("rb") as one, b.open("rb") as two:
            while True:
                block = one.read(1 << 20)
                if block != two.read(1 << 20):
                    return False
                if not block:
                    return True
    except OSError:
        return False


def install(part: Path, final: Path, archive_dir: Path | None = None) -> Path | None:
    """Put the finished ``part`` at ``final``, the book there before archived first. A book
    the same as the one in place is not archived: the one in place stays, untouched."""
    try:
        return _install(part, final, archive_dir)
    except OSError as error:
        raise write_error(final, error) from None


def _install(part: Path, final: Path, archive_dir: Path | None) -> Path | None:
    if final.exists() and same_content(part, final):
        part.unlink()
        return None
    archived = archive(final, archive_dir)
    os.replace(part, final)
    return archived


def safe_name(text: str) -> str:
    """``text`` usable as a file name on any system."""
    return re.sub(r"\s+", " ", _UNSAFE.sub(" ", text)).strip(" .") or "book"


def library_path(project: Any, volume: str) -> Path | None:
    if project.output_dir is None:
        return None
    title = safe_name(project.title)
    if project.output_name is None:
        name = title if project.one_book else f"{title} - {volume}"
        return Path(project.output_dir) / f"{name}.m4b"
    number = spoilers.volume_number(volume)
    if number is None and "{number" in project.output_name:
        raise AssemblyError(
            "output_name uses {{number}}, but the volume name has no number", project=project
        )
    name = project.output_name.format(title=title, vol=volume, number=number)
    return Path(project.output_dir, *PureWindowsPath(name).parts)


def copy_to_library(project: Any, volume: str, book: Path) -> tuple[Path, Path | None]:
    """Copy ``book`` to the library (``output_dir``): written whole under another name, then
    the copy there before archived and the new one put in its place."""
    dest = library_path(project, volume)
    if dest is None:
        raise AssemblyError("no output_dir in project.toml", project=project)
    try:
        return _copy(book, dest, Path(project.output_dir) / ARCHIVE_DIR)
    except OSError as error:
        raise write_error(dest, error) from None


def _copy(book: Path, dest: Path, archive_dir: Path) -> tuple[Path, Path | None]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and same_content(book, dest):
        return dest, None  # already there: nothing copied, nothing archived
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copyfile(book, part)
        archived = install(part, dest, archive_dir)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise
    return dest, archived
