"""The reading boundary of media items (skills/reference/media.md, "The reading boundary").

Without ``read_up_to`` nothing is hidden. Otherwise a media item is **readable** when it is tied
to a volume the owner has read, or belongs to a source of another story (``story = "other"``);
every other media item is **hidden**. A media item is **admitted for a volume V** when it is
readable or tied to a volume up to V; an unattached media item of a source that tells the book is
admitted for no volume. **Admitted for the common part** means readable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.spoilers import volume_number

if TYPE_CHECKING:
    from fullcast.project import Project

OTHER_STORY_VOLUME = "vol00"


def media_item_volume(config: MediaConfig, ref: MediaItemRef) -> str | None:
    """The volume the media item is tied to, or None."""
    return config.media_item(ref).volume


def _other_story(config: MediaConfig, ref: MediaItemRef) -> bool:
    return config.source(ref.source).story == "other"


def is_readable(project: Project, config: MediaConfig, ref: MediaItemRef) -> bool:
    if project.read_up_to is None or _other_story(config, ref):
        return True
    volume = media_item_volume(config, ref)
    return volume is not None and not project.is_restricted(volume)


def is_admitted(
    project: Project, config: MediaConfig, ref: MediaItemRef, volume: str | None
) -> bool:
    """Whether the media item may serve work on ``volume`` (None: the common part)."""
    if is_readable(project, config, ref):
        return True
    own = media_item_volume(config, ref)
    if volume is None or own is None:
        return False
    own_number, target = volume_number(own), volume_number(volume)
    return own_number is not None and target is not None and own_number <= target


def redaction_volume(project: Project, config: MediaConfig, ref: MediaItemRef) -> str | None:
    """The volume that decides what output about this media item may show: its own volume,
    ``vol00`` for a source of another story, None for an unattached media item of the book."""
    if _other_story(config, ref):
        return OTHER_STORY_VOLUME
    return media_item_volume(config, ref)


def readable_refs(
    project: Project, config: MediaConfig, dub: str | None = None
) -> list[MediaItemRef]:
    return [ref for ref in config.refs(dub) if is_readable(project, config, ref)]


def admitted_refs(
    project: Project, config: MediaConfig, volume: str | None, dub: str | None = None
) -> list[MediaItemRef]:
    return [ref for ref in config.refs(dub) if is_admitted(project, config, ref, volume)]
