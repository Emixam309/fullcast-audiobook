"""Dubbed media: sources of episodes prepared to find voice references in (docs/media.md).

The other parts of fullcast read this work through ``fullcast.media.api``, re-exported here.
"""

from fullcast.media import api
from fullcast.media.api import (
    AudioFile,
    EpisodeInfo,
    audio,
    container_can_read,
    cues,
    episode_volume,
    episodes,
    is_admitted,
    is_readable,
    passing_copy,
    sources,
    words,
)

__all__ = [
    "AudioFile",
    "EpisodeInfo",
    "api",
    "audio",
    "container_can_read",
    "cues",
    "episode_volume",
    "episodes",
    "is_admitted",
    "is_readable",
    "passing_copy",
    "sources",
    "words",
]
