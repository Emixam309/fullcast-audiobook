"""The reading boundary of a reference cut from an episode (docs/casting.md, "References cut
from an episode").

A recording is the clip of an episode when it lies under ``build/media/sources/<source>/<code>/``,
or when its content is the content of a known clip (a file is hashed only when its size is the
``bytes`` of a clip of a ``clips.tsv``, then compared with its ``sha256``). Such a recording
only goes into a reference whose destination (a volume, or the shared part) admits its episode
(``fullcast.media.boundary.is_admitted``). ``media/media.toml`` is read only for a recording
recognised that way: a reference made of ordinary recordings never opens it.

The imports of ``fullcast.media`` and ``fullcast.scout`` stay inside the functions: those
packages import ``fullcast.casting.prepare``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting.prepare import Finding, PrepareError, file_sha

if TYPE_CHECKING:
    from fullcast.media.config import EpisodeRef

PAST_VOLUME = "episode_past_volume"
PAST_VOLUME_WARNING = "reference_past_volume"


def _sources_dir(project: Any) -> Path:
    from fullcast.media import paths

    return paths.source_dir(project, "-").parent  # build/media/sources/


def _ref(source: str, code: str) -> EpisodeRef | None:
    from fullcast.media.config import EpisodeRef
    from fullcast.media.errors import MediaError

    try:
        return EpisodeRef(source, code)
    except MediaError:
        return None


def episode_of(project: Any, recording: Path) -> EpisodeRef | None:
    """The episode ``recording`` was cut from, or None (never reads ``media/media.toml``)."""
    sources = _sources_dir(project)
    if not sources.is_dir():
        return None
    recording = Path(recording).resolve()
    try:
        inside = recording.relative_to(sources.resolve()).parts
    except ValueError:
        inside = ()
    if len(inside) >= 3:
        return _ref(inside[0], inside[1])
    from fullcast.scout.clips import read_clips

    try:
        size = recording.stat().st_size
    except OSError:
        return None
    known: list[tuple[EpisodeRef, str]] = []
    for source in sorted(p for p in sources.iterdir() if p.is_dir()):
        for code in sorted(p for p in source.iterdir() if p.is_dir()):
            ref = _ref(source.name, code.name)
            if ref is not None:
                known += [(ref, c.sha256) for c in read_clips(project, ref) if c.bytes == size]
    if not known:
        return None
    digest = file_sha(recording)
    return next((ref for ref, sha in known if sha == digest), None)


def _admitted(project: Any, config: Any, ref: EpisodeRef, volume: str | None) -> bool:
    from fullcast.media.boundary import is_admitted
    from fullcast.media.errors import MediaError

    try:
        return is_admitted(project, config, ref, volume)
    except MediaError:  # a source or an episode no longer in media.toml: never admitted
        return False


def check_admitted(
    project: Any,
    recording: Path,
    volume: str | None,
    *,
    rank: int | None = None,
    line: int | None = None,
) -> EpisodeRef | None:
    """The episode of ``recording`` (None: an ordinary recording); refused
    (``episode_past_volume``) when that episode is not admitted for ``volume`` (None: the
    shared part). The message names the part by its rank and line, never the episode."""
    ref = episode_of(project, recording)
    if ref is None:
        return None
    from fullcast.media.config import load_config

    if _admitted(project, load_config(project), ref, volume):
        return ref
    where = "the recording"
    params: dict[str, int] = {}
    if rank is not None and line is not None:
        where, params = "part {rank} (line {line} of the table)", {"rank": rank, "line": line}
    elif line is not None:
        where, params = "the recording (line {line} of the table)", {"line": line}
    raise PrepareError(
        where + " comes from an episode not admitted for the destination of the reference "
        '(--volume, or the shared part without it): see docs/casting.md, "References cut from '
        'an episode"',
        codes=[PAST_VOLUME],
        **params,
    )


def episode_entry(ref: EpisodeRef | None) -> dict[str, str] | None:
    """What a ``.check.json`` keeps of the episode of a recording."""
    return None if ref is None else {"source": ref.source, "code": ref.code}


def past_volume_findings(project: Any, record: dict, playing: str | None) -> list[Finding]:
    """``reference_past_volume`` for a reference already written: a part (or the simple
    reference) whose episode is no longer admitted for its ``destination`` by today's
    boundary; a reference made for the block of a hidden volume played by another volume."""
    from fullcast.spoilers import volume_number

    out: list[Finding] = []
    destination = record.get("destination")
    entries = [(None, record.get("episode"))] + [
        (part.get("rank"), part.get("episode"))
        for part in record.get("parts", [])
        if isinstance(part, dict)
    ]
    entries = [(rank, e) for rank, e in entries if isinstance(e, dict)]
    if entries:
        from fullcast.media.config import load_config
        from fullcast.media.errors import MediaError

        try:
            config = load_config(project)
        except MediaError:
            config = None
        if config is None:
            message = (
                "media/media.toml cannot be read: the episodes this reference was cut from "
                "cannot be judged against the reading boundary"
            )
            out.append(Finding(PAST_VOLUME_WARNING, message))
        else:
            past = []
            for rank, entry in entries:
                ref = _ref(str(entry.get("source")), str(entry.get("code")))
                if ref is None or not _admitted(project, config, ref, destination):
                    past.append(rank)
            if past:
                which = ", ".join(f"part {r}" for r in past if r is not None) or "the recording"
                out.append(Finding(PAST_VOLUME_WARNING,
                                   f"{which}: cut from an episode no longer admitted for the "
                                   "destination of this reference (the boundary moved back, or "
                                   "the episode was tied to a later volume): make a new "
                                   "reference"))  # fmt: skip
    if (
        playing is not None
        and isinstance(destination, str)
        and project.is_restricted(destination)
        and volume_number(destination) != volume_number(playing)
    ):
        out.append(Finding(PAST_VOLUME_WARNING,
                           "made for the block of a volume not read yet, and played by another "
                           "volume: make a new reference for this one"))  # fmt: skip
    return out
