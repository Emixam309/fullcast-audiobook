"""Dubbed media: sources of media items prepared to find voice references in
(skills/reference/media.md).

The other parts of fullcast read this work through ``fullcast.media.api``, re-exported here.
"""

from fullcast.media import api
from fullcast.media.api import (
    AudioFile,
    MediaItemInfo,
    audio,
    container_can_read,
    cues,
    is_admitted,
    is_readable,
    media_item_list,
    media_item_volume,
    media_items,
    passing_copy,
    sources,
    words,
)
from fullcast.media.config import MediaItemRef
from fullcast.media.errors import MediaError
from fullcast.media.subtitles import Cue
from fullcast.quality.transcript import Word

__all__ = [
    "AudioFile",
    "Cue",
    "MediaItemInfo",
    "MediaItemRef",
    "MediaError",
    "Word",
    "api",
    "audio",
    "container_can_read",
    "cues",
    "media_item_list",
    "media_item_volume",
    "media_items",
    "is_admitted",
    "is_readable",
    "passing_copy",
    "sources",
    "words",
]
