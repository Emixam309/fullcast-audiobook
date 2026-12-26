"""Where the media files of a work live (skills/reference/media.md). Nothing here creates a folder.

``media/`` is the owner's; ``media-store/`` holds what was decided on hidden media items;
``build/media/`` holds numbers and sounds under opaque names; ``build/private/media/`` holds
everything that is text of the work.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fullcast.media.config import MediaItemRef
    from fullcast.project import Project

MIX_NAME = "mix.flac"
VOICE_NAME = "voice.flac"
REST_NAME = "rest.flac"
WORDS_NAME = "words.json"


def media_dir(project: Project) -> Path:
    return project.root / "media"


def store_dir(project: Project) -> Path:
    return project.root / "media-store"


def source_dir(project: Project, source: str) -> Path:
    return project.build_dir / "media" / "sources" / source


def media_item_dir(project: Project, ref: MediaItemRef) -> Path:
    return source_dir(project, ref.source) / ref.code


def private_media_dir(project: Project) -> Path:
    return project.private_dir / "media"


def private_source_dir(project: Project, source: str) -> Path:
    return private_media_dir(project) / "sources" / source


def private_media_item_dir(project: Project, ref: MediaItemRef) -> Path:
    return private_source_dir(project, ref.source) / ref.code


def dub_dir(project: Project, dub: str) -> Path:
    return project.build_dir / "media" / "dubs" / dub


def private_dub_dir(project: Project, dub: str) -> Path:
    return private_media_dir(project) / "dubs" / dub


# -- the tracks and words of a prepared media item ------------------------------------------------


def mix_path(project: Project, ref: MediaItemRef) -> Path:
    return media_item_dir(project, ref) / MIX_NAME


def voice_path(project: Project, ref: MediaItemRef) -> Path:
    return media_item_dir(project, ref) / VOICE_NAME


def rest_path(project: Project, ref: MediaItemRef) -> Path:
    return media_item_dir(project, ref) / REST_NAME


def words_path(project: Project, ref: MediaItemRef) -> Path:
    """``words.json`` (private): ``{"format": 1, "words": [{"text", "start", "end",
    "probability"}]}``, the words heard on ``voice.flac``."""
    return private_media_item_dir(project, ref) / WORDS_NAME
