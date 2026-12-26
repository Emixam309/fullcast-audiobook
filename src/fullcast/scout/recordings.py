"""The recordings inside a source (skills/reference/media.md, "Recordings"): inside one audiobook or
series the room and the mastering change, and the clips of a reference or of a training set come
from one recording, never mixed.

``fullcast scout recordings`` has the worker measure each prepared media item by parts
(``spectrum.json``) and group the parts of the source (``recordings.json``). A clip's recording,
``<source>:rN``, is looked up there, never stored: that of the part holding the middle of the
clip. ``select`` is the one rule by which ``scout candidates``, ``draft`` and ``dataset`` keep
to one recording. Ids, codes and numbers only: nothing here says anything of the work.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare
from fullcast.media import guard, paths
from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.media.state import inputs_digest
from fullcast.scout.clips import track_digest
from fullcast.scout.errors import ScoutError
from fullcast.session import WorkerError
from fullcast.worker.protocol import RecordingMediaItem, RecordingsItem

if TYPE_CHECKING:
    from pathlib import Path

    from fullcast.project import Project
    from fullcast.scout.rows import RowClip

SPECTRUM_NAME = "spectrum.json"
RECORDINGS_NAME = "recordings.json"
ALL = "all"


def spectrum_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / SPECTRUM_NAME


def recordings_path(project: Project, source: str) -> Path:
    return paths.source_dir(project, source) / RECORDINGS_NAME


def _read(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    return found if isinstance(found, dict) else None


# -- the recording of a clip, and the selection ------------------------------------------------


class Lookup:
    """The recording of a clip, read from the measures of its source."""

    def __init__(self, project: Project, config: MediaConfig) -> None:
        self.project, self.config = project, config
        self._records: dict[str, dict[str, Any] | None] = {}
        self._tracks: dict[MediaItemRef, str | None] = {}

    def _record(self, source: str) -> dict[str, Any] | None:
        if source not in self._records:
            self._records[source] = _read(recordings_path(self.project, source))
        return self._records[source]

    def of(self, ref: MediaItemRef, clip: Any) -> str:
        """``<source>:rN`` of the part holding the middle of ``clip``; empty when the source is
        not measured, or when the media item's voice track changed since."""
        record = self._record(ref.source)
        if record is None:
            return ""
        if ref not in self._tracks:
            self._tracks[ref] = track_digest(self.project, ref)
        if self._tracks[ref] is None or record["media_items"].get(str(ref)) != self._tracks[ref]:
            return ""
        middle = clip.start + clip.seconds / 2
        for part in record["parts"]:
            if part["media_item"] == str(ref) and part["start"] <= middle <= part["end"]:
                return f"{ref.source}:{part['recording']}" if part["recording"] else ""
        return ""

    def ids(self) -> list[str]:
        """Every recording of every measured source."""
        return [
            f"{source.name}:{found['id']}"
            for source in self.config.sources
            for found in (self._record(source.name) or {}).get("recordings", [])
        ]

    def check(self, asked: str) -> None:
        """Refuse a recording id that does not exist, with those that do."""
        known = self.ids()
        if asked not in known:
            raise ScoutError(
                "no recording of that id: give one of those measured, in the details (fullcast "
                "scout recordings SOURCE measures a source)",
                {"ids": ", ".join(known) or "none"},
                code="unknown_recording",
                volume=guard.NO_MEDIA_ITEM_VOLUME,
                project=self.project,
            )


def holds(seconds: dict[str, float]) -> str:
    return ", ".join(f"{name or 'not measured'} {value:.1f} s" for name, value in seconds.items())


@dataclass(frozen=True)
class Selection:
    """What ``select`` keeps. ``recording``: the one kept to; empty when nothing is measured;
    ``all``. ``of``: each clip's recording. ``seconds``: the usable seconds of each recording,
    those of clips with none under the empty id; empty when nothing is measured."""

    recording: str
    clips: list[RowClip]
    of: dict[str, str] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def aside(self) -> dict[str, float]:
        if self.recording in ("", ALL):
            return {}
        return {name: value for name, value in self.seconds.items() if name != self.recording}

    @property
    def empty(self) -> bool:
        """Kept to a recording with nothing usable, when others hold something."""
        return bool(self.aside) and not self.seconds.get(self.recording)

    def aside_line(self) -> str:
        """The clips set aside, as one line; empty when there is nothing to say."""
        if not self.aside:
            return ""
        return (
            f"recording {self.recording}; set aside, seconds of other recordings: "
            f"{holds(self.aside)} (--recording SOURCE:rN takes another)"
        )

    def refusal(self, project: Project) -> ScoutError:
        return ScoutError(
            "nothing of the voice to take in the recording kept to: the details give the "
            "seconds of each (--recording SOURCE:rN takes another); nothing written",
            {"recording": self.recording, "holds": holds(self.seconds)},
            code="nothing_in_recording",
            volume=guard.NO_MEDIA_ITEM_VOLUME,
            project=project,
        )


def select(
    project: Project,
    config: MediaConfig,
    clips: list[RowClip],
    asked: str | None,
    usable: Callable[[RowClip], bool],
    *,
    may_take_all: bool = False,
) -> Selection:
    """The clips of one recording among a voice's admitted ``clips``: ``asked``, else the main
    one (``r1``) of the measured source that gives the voice the most ``usable`` seconds. With
    nothing asked and no clip of a measured recording, every clip is kept."""
    lookup = Lookup(project, config)
    every = asked == ALL and may_take_all
    if asked is not None and not every:
        lookup.check(asked)
    of = {found.clip.id: lookup.of(found.ref, found.clip) for found in clips}
    if every:
        return Selection(ALL, list(clips), of)
    if asked is None and not any(of.values()):
        return Selection("", list(clips), of)
    seconds: dict[str, float] = {}
    sources: dict[str, float] = {}
    for found in clips:
        name = of[found.clip.id]
        value = found.clip.seconds if usable(found) else 0.0
        seconds[name] = seconds.get(name, 0.0) + value
        if name:
            sources[found.ref.source] = sources.get(found.ref.source, 0.0) + value
    chosen = asked or f"{min(sources, key=lambda s: (-sources[s], s))}:r1"
    ordered = {
        name: round(seconds[name], 3)
        for name in sorted(seconds, key=lambda n: (not n, n))
        if seconds[name]
    }
    return Selection(chosen, [c for c in clips if of[c.clip.id] == chosen], of, ordered)


# -- the command -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    record: dict[str, Any] | None  # ``recordings.json`` as it stands; None: nothing measured
    unprepared: int
    errors: int


def _measured(path: Path, track: str, cut: list[float]) -> bool:
    found = _read(path)
    return found is not None and found.get("track") == track and found.get("cut") == cut


def run_recordings(
    project: Project, config: MediaConfig, source: str, *, session: Any = None
) -> Outcome:
    """Measure the prepared media items of ``source`` whose voice track is new or changed, then
    group; no worker session when nothing changed, settings included."""
    refs = [MediaItemRef(source, e.code) for e in config.source(source).media_items]
    tracks = {ref: track_digest(project, ref) for ref in sorted(refs, key=str)}
    unprepared = sum(track is None for track in tracks.values())
    tracks = {ref: track for ref, track in tracks.items() if track is not None}
    if not tracks:
        return Outcome(None, unprepared, 0)
    settings = config.recordings
    cut = [settings.parts, settings.min_part_seconds]
    values = {
        "parts": settings.parts,
        "min_part_seconds": settings.min_part_seconds,
        "link_db": settings.link_db,
        "floor_weight": settings.floor_weight,
        "join_db": settings.join_db,
        "join_floor_db": settings.join_floor_db,
    }

    def inputs(found: list[MediaItemRef]) -> str:
        return inputs_digest("recordings", [(str(r), tracks[r]) for r in found], values)

    todo = [r for r in tracks if not _measured(spectrum_path(project, r), tracks[r], cut)]
    output = recordings_path(project, source)
    record = _read(output)
    if not todo and record is not None and record.get("inputs") == inputs(list(tracks)):
        return Outcome(record, unprepared, 0)
    failed: set[MediaItemRef] = set()
    factory = session or prepare.default_session()
    try:
        with factory(project, prepare.NO_VOLUME, outside=()) as worker:
            items = {
                str(ref): RecordingsItem(
                    str(ref),
                    "measure",
                    str(spectrum_path(project, ref)),
                    audio=str(paths.voice_path(project, ref)),
                    digest=tracks[ref],
                )
                for ref in todo
            }
            by_id = {str(ref): ref for ref in todo}
            for result in worker.media_recordings(list(items.values()), **values):
                if not result.ok:
                    ref = by_id[result.item]
                    failed.add(ref)
                    error = guard.item_failure(project, config, ref, result)
                    print(f"error: {error.render()}", file=sys.stderr)
            done = [ref for ref in tracks if ref not in failed]
            if done:
                item = RecordingsItem(
                    source,
                    "group",
                    str(output),
                    digest=inputs(done),
                    media_items=tuple(
                        RecordingMediaItem(str(r), str(spectrum_path(project, r))) for r in done
                    ),
                )
                for result in worker.media_recordings([item], **values):
                    if not result.ok:  # it names no media item: the rule of a whole batch
                        exc = WorkerError("the grouping of the recordings failed",
                                          details=result.error)  # fmt: skip
                        raise guard.batch_error(project, config, done, exc)
    except WorkerError as exc:
        raise guard.batch_error(project, config, list(tracks), exc) from None
    record = _read(output) if len(failed) < len(tracks) else None
    return Outcome(record, unprepared, len(failed))


def render(source: str, outcome: Outcome) -> list[str]:
    """The recordings found and the map of each media item: ids, codes and numbers only."""
    record = outcome.record
    lines = []
    if record is not None:
        parts = record["parts"]
        media_items = list(dict.fromkeys(p["media_item"] for p in parts))
        lines.append(
            f"{source}: {len(media_items)} media item(s) measured, "
            f"{len(record['recordings'])} recording(s)"
        )
        for found in record["recordings"]:
            own = [p for p in parts if p["recording"] == found["id"]]
            main = " (main)" if found["id"] == "r1" else ""
            lines.append(
                f"  {source}:{found['id']}{main}: {len(own)} part(s) in "
                f"{len({p['media_item'] for p in own})} media item(s), {found['seconds']:.1f} s, "
                f"distance {found['distance']:.2f} dB, floor {found['floor']:.1f} dB"
            )
        lines.append("one id per part of each media item (-: no sound):")
        for media_item in media_items:
            ids = " ".join(p["recording"] or "-" for p in parts if p["media_item"] == media_item)
            lines.append(f"  {media_item}  {ids}")
    if outcome.unprepared:
        lines.append(
            f"{outcome.unprepared} media item(s) not prepared (fullcast media prepare {source})"
        )
    if record is not None:
        lines.append(
            f"a voice keeps to the main recording; for another: fullcast scout candidates VOICE "
            f"--recording {source}:rN (draft and dataset take it too)"
        )
        lines.append("ids may change when this command runs again on a source that grew")
    return lines
