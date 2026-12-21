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
    episode_list,
    episode_volume,
    episodes,
    is_admitted,
    is_readable,
    passing_copy,
    sources,
    words,
)
from fullcast.media.config import EpisodeRef
from fullcast.media.errors import MediaError
from fullcast.media.subtitles import Cue
from fullcast.quality.transcript import Word

__all__ = [
    "AudioFile",
    "Cue",
    "EpisodeInfo",
    "EpisodeRef",
    "MediaError",
    "Word",
    "api",
    "audio",
    "container_can_read",
    "cues",
    "episode_list",
    "episode_volume",
    "episodes",
    "is_admitted",
    "is_readable",
    "passing_copy",
    "sources",
    "words",
]
