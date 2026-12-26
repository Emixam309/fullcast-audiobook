"""The heard units of a media item (skills/reference/media.md, "Sources without speaker names").

When no subtitle line says who speaks, the unit is the sentence heard on ``voice.flac``: the
words of ``words.json`` cut after a word that ends a sentence (the language's own rules) or
before a pause of at least ``pause_seconds``; a sentence longer than ``max_unit_seconds`` is
cut at its longest pause, again until it fits; one shorter than ``min_sentence_seconds`` is not
kept. The units are written once in ``units.json`` (private: they hold the words) and read back
after.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.casting.prepare import ends_sentence
from fullcast.languages.base import Language
from fullcast.languages.registry import get_language
from fullcast.media import paths
from fullcast.quality.transcript import Word
from fullcast.scout.clips import Unit
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.media.config import GroupSettings, MediaConfig, MediaItemRef, Source
    from fullcast.media.subtitles import Cue
    from fullcast.project import Project

UNITS_NAME = "units.json"
UNITS_FORMAT = 1
ROLE = "speakers"
SINGLE, NAMED, UNNAMED_CUES, HEARD = "single", "named", "unnamed_cues", "heard"


def source_mode(source: Source, cues: list[Cue]) -> str:
    """``single``: the source is one voice; ``named``: lines of the ``speakers`` role name
    someone; ``unnamed_cues``: such lines name nobody (the unit is the line); ``heard``: no
    such line (the unit is the sentence heard)."""
    if source.speaker:
        return SINGLE
    lines = [cue for cue in cues if cue.role == ROLE]
    if any(cue.speakers for cue in lines):
        return NAMED
    return UNNAMED_CUES if lines else HEARD


# -- the words, the sentences ------------------------------------------------------------------


def read_words(project: Project, ref: MediaItemRef) -> list[Word]:
    """The words of ``words.json``; empty when the media item is not transcribed."""
    path = paths.words_path(project, ref)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Word(str(w["text"]), float(w["start"]), float(w["end"]), float(w["probability"]))
        for w in data.get("words", [])
    ]


def _gap(words: Sequence[Word], index: int) -> float:
    """The pause before ``words[index]``."""
    return round(words[index].start - words[index - 1].end, 3)


def _seconds(words: Sequence[Word]) -> float:
    return words[-1].end - words[0].start


def _fit(words: list[Word], longest: float) -> list[list[Word]]:
    """``words`` cut at its longest pause until every piece lasts at most ``longest``."""
    if len(words) < 2 or _seconds(words) <= longest:
        return [words]
    cut = max(range(1, len(words)), key=lambda i: _gap(words, i))
    return _fit(words[:cut], longest) + _fit(words[cut:], longest)


def _sentences(words: list[Word], language: Language, pause: float) -> list[list[Word]]:
    found: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        if current and round(word.start - current[-1].end, 3) >= pause:
            found.append(current)
            current = []
        current.append(word)
        if ends_sentence(word.text, language):
            found.append(current)
            current = []
    if current:
        found.append(current)
    return found


def heard_units(words: list[Word], language: Language | str, settings: GroupSettings) -> list[Unit]:
    """The sentences heard in ``words`` (by start), as units naming nobody."""
    if isinstance(language, str):
        language = get_language(language)
    words = sorted((w for w in words if w.text.strip()), key=lambda w: w.start)
    units = []
    for sentence in _sentences(words, language, settings.pause_seconds):
        for piece in _fit(sentence, settings.max_unit_seconds):
            if _seconds(piece) < settings.min_sentence_seconds:
                continue
            start, end = round(piece[0].start, 3), round(piece[-1].end, 3)
            text = " ".join(w.text.strip() for w in piece)
            units.append(Unit(f"u-{round(start * 100):07d}", start, end, (), text))
    return units


# -- units.json --------------------------------------------------------------------------------


def units_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.private_media_item_dir(project, ref) / UNITS_NAME


def read_units(project: Project, ref: MediaItemRef) -> list[Unit]:
    path = units_path(project, ref)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Unit(str(u["id"]), float(u["start"]), float(u["end"]), (), str(u["text"]))
        for u in data.get("units", [])
    ]


def write_units(project: Project, ref: MediaItemRef, units: list[Unit]) -> None:
    body = {
        "format": UNITS_FORMAT,
        "units": [{"id": u.id, "start": u.start, "end": u.end, "text": u.text} for u in units],
    }
    atomic_write_text(units_path(project, ref), json.dumps(body, ensure_ascii=False) + "\n")


def ensure_units(project: Project, config: MediaConfig, ref: MediaItemRef) -> list[Unit]:
    """The heard units of ``ref``: written once from ``words.json``, read back after; empty
    (and nothing written) while the media item is not transcribed."""
    if units_path(project, ref).is_file():
        return read_units(project, ref)
    words = read_words(project, ref)
    if not words:
        return []
    units = heard_units(words, config.source(ref.source).language, config.groups)
    write_units(project, ref, units)
    return units
