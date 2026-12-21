"""How a track is named on screen: the one place a track's label is made.

A title, a file name, a folder name, an original path and the text of a sheet are the work's
content. Without a reading boundary (``read_up_to`` left out) they show. With one, they show
only for the tracks the owner named in ``[titles] shown`` of ``music/music.toml`` (or for all
of them with ``shown = "all"``); any other track shows as its id (``t0012``).
"""

from __future__ import annotations

from fullcast.music.library import Track
from fullcast.music.settings import Settings
from fullcast.project import Project


def detail_open(project: Project, settings: Settings, track_id: str) -> bool:
    """Whether the title, names, paths and worker messages of ``track_id`` may show:
    ``shown = "all"`` (the owner's choice) lets every track's show."""
    if project.read_up_to is None or settings.titles_all:
        return True
    return track_id in settings.titles_shown


def track_label(project: Project, settings: Settings, track: Track) -> str:
    """The track's title, else its file name, when the titles rule allows it; else its id.
    Never its path."""
    if not detail_open(project, settings, track.id):
        return track.id
    return track.title or track.name
