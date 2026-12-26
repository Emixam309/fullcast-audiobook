"""The dubbed media items of the media work, as the music reads them (skills/reference/music.md).

The only module of ``fullcast.music`` that imports ``fullcast.media``, and through its public
functions only: it never builds a path under ``build/media/``. ``rest_track`` gives the track
without voices of a media item (music and effects), the one the music is recognized on.
``lines`` and ``words`` give text: they refuse a media item not admitted for ``for_volume``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast import media
from fullcast.media.config import MediaItemRef

if TYPE_CHECKING:
    from fullcast.project import Project


@dataclass(frozen=True)
class MediaItem:
    source: str
    code: str
    volume: str | None
    language: str

    @property
    def ref(self) -> MediaItemRef:
        return MediaItemRef(self.source, self.code)


@dataclass(frozen=True)
class Line:
    """A subtitle line; ``role`` is that of its track (``speakers`` or ``dub_text``)."""

    start: float
    end: float
    speakers: tuple[str, ...]
    text: str
    role: str


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


def media_items(project: Project, source: str | None = None) -> list[MediaItem]:
    return [
        MediaItem(info.ref.source, info.ref.code, info.volume, info.language)
        for info in media.media_items(project, source)
    ]


def media_item_codes(project: Project, source: str, given: Sequence[str]) -> list[str]:
    """The codes ``given`` names in ``source``, in the form of the media commands
    (``e01-e03,e05``, one or more arguments), in the source's order."""
    (chosen,) = [s for s in media.sources(project) if s.name == source]
    return media.media_item_list(chosen, ",".join(given))


def rest_track(project: Project, media_item: MediaItem) -> Path | None:
    """The media item's track without voices; None when it is not there or not up to date."""
    found = media.audio(project, media_item.ref, "rest")
    return found.path if found is not None and found.current else None


def full_mix(project: Project, media_item: MediaItem) -> Path | None:
    """The media item's whole dubbed track; None when the media work did not keep it."""
    found = media.audio(project, media_item.ref, "mix")
    return found.path if found is not None else None


def available(project: Project) -> bool:
    """Whether at least one media item of the project has an up-to-date track without voices."""
    return any(rest_track(project, e) is not None for e in media_items(project))


def admitted(project: Project, media_item: MediaItem, volume: str) -> bool:
    return media.is_admitted(project, media_item.ref, volume)


def lines(project: Project, media_item: MediaItem, *, for_volume: str) -> list[Line]:
    return [
        Line(c.start, c.end, c.speakers, c.text, c.role)
        for c in media.cues(project, media_item.ref, for_volume=for_volume)
    ]


def words(project: Project, media_item: MediaItem, *, for_volume: str) -> list[Word]:
    return [
        Word(w.text, w.start, w.end)
        for w in media.words(project, media_item.ref, for_volume=for_volume)
    ]
