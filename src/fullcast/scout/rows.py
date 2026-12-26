"""The numbers of each line of the speakers table (skills/reference/media.md, "Clips"): the centre
of its voice, each clip's distance to it, its worst window and its register relative to the line.

They are kept per line under ``build/media/dubs/<dub>/rows/<id>/`` (``row.tsv``,
``centre.json``) and made again, without the GPU, whenever the clips of the line change. The
clips of a line ``same_as`` another count for the line it names.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare
from fullcast.media import guard, paths
from fullcast.media.config import MediaConfig, MediaItemRef, parse_clip_id, parse_ref
from fullcast.media.state import inputs_digest, read_state
from fullcast.scout.clips import (
    STEP,
    Clip,
    embeddings_path,
    read_clips,
    unit_row,
    units_of,
)
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import Row, Table, covered
from fullcast.session import WorkerError
from fullcast.spoilers import atomic_write_text, is_label
from fullcast.worker.protocol import VoiceClip, VoicesItem

if TYPE_CHECKING:
    from fullcast.project import Project

ROWS_DIR = "rows"
ROW_NAME = "row.tsv"
CENTRE_NAME = "centre.json"
INPUTS_NAME = "inputs.txt"
ERRORS_LOG = "errors.log"
SIGNAL_KINDS = ("actor_change", "timbre_only_suggested")
_UNSURE = ("text_unsure", "language")


@dataclass(frozen=True)
class RowClip:
    clip: Clip
    ref: MediaItemRef
    distance: float
    worst_window: float
    intensity: float
    level: str
    flags: tuple[str, ...]


@dataclass(frozen=True)
class Signal:
    kind: str
    row: str
    ref: MediaItemRef | None
    value: float


def row_dir(project: Project, row: Row) -> Path:
    return paths.dub_dir(project, row.dub) / ROWS_DIR / row.id


def _members(table: Table, row: Row) -> list[Row]:
    return [row, *(r for r in table.of_dub(row.dub) if r.same_as == row.id)]


def _clips_of(
    project: Project, config: MediaConfig, table: Table, row: Row
) -> list[tuple[MediaItemRef, Clip]]:
    """The clips whose line belongs to ``row`` or to a line ``same_as`` it, by media item."""
    members = _members(table, row)
    ids = {m.id for m in members}
    refs = list(dict.fromkeys(ref for m in members for ref in covered(config, table, m)))
    found = []
    for ref in refs:
        clips = read_clips(project, ref)
        if not clips:
            continue
        units = {u.id: u for u in units_of(project, config, ref)}
        for clip in clips:
            unit = units.get(clip.unit)
            owner = unit_row(project, config, table, ref, unit) if unit else None
            if owner is not None and owner.id in ids:
                found.append((ref, clip))
    return found


def _log(project: Project, row: Row, code: str, text: str) -> Path:
    folder = paths.private_dub_dir(project, row.dub)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ERRORS_LOG).open("a", encoding="utf-8") as handle:
        handle.write(f"{row.id}\t{code}\t{' '.join(text.split())}\n")
    return folder


def measure_rows(
    project: Project, config: MediaConfig, table: Table, rows: list[Row], *, session: Any = None
) -> None:
    """One ``media_voices`` request, one item per line with clips whose clips changed."""
    items, digests, refs = [], {}, set()
    for row in rows:
        if row.same_as:
            continue  # its clips count for the line it names
        clips = _clips_of(project, config, table, row)
        if not clips:
            continue
        folder = row_dir(project, row)
        item = VoicesItem(
            id=row.id,
            mode="row",
            clips=tuple(
                VoiceClip(c.id, str(embeddings_path(project, ref)), str(ref), c.db, c.f0,
                          c.centroid)
                for ref, c in clips
            ),
            output=str(folder / ROW_NAME),
            centre=str(folder / CENTRE_NAME),
        )  # fmt: skip
        tracks = sorted({str(ref): read_state(project, ref).step(STEP).inputs
                         for ref, _ in clips}.items())  # fmt: skip
        digest = inputs_digest(
            [(c.id, c.sha256) for _, c in clips], tracks, config.clips.other_voice,
            config.clips.far_from_centre, config.clips.centre_drop,
        )  # fmt: skip
        done = folder / INPUTS_NAME
        if (
            done.is_file()
            and done.read_text(encoding="utf-8").strip() == digest
            and (folder / ROW_NAME).is_file()
            and (folder / CENTRE_NAME).is_file()
        ):
            continue
        items.append(item)
        digests[row.id] = digest
        refs |= {ref for ref, _ in clips}
    if not items:
        return
    factory = session or prepare.default_session()
    by_id = {row.id: row for row in rows}
    settings = config.clips
    try:
        with factory(project, prepare.NO_VOLUME, outside=()) as worker:
            for result in worker.media_voices(
                items, other_voice=settings.other_voice,
                far_from_centre=settings.far_from_centre, centre_drop=settings.centre_drop,
            ):  # fmt: skip
                row = by_id[result.item]
                if result.ok:
                    atomic_write_text(row_dir(project, row) / INPUTS_NAME, digests[row.id] + "\n")
                    continue
                code = result.error_code if is_label(result.error_code) else "failed"
                folder = _log(project, row, code, result.error or "")
                error = ScoutError(
                    f"{code}: see {ERRORS_LOG} in {{folder}}",
                    code="row",
                    volume=guard.NO_MEDIA_ITEM_VOLUME,
                    project=project,
                    folder=folder,
                )
                print(f"error: {row.id}: {error.render()}", file=sys.stderr)
    except WorkerError as exc:
        raise guard.batch_error(project, config, sorted(refs, key=str), exc) from None


def _number(text: str) -> float:
    return float(text) if text else math.nan


def row_clips(project: Project, config: MediaConfig, table: Table, row: Row) -> list[RowClip]:
    """The clips of the line with their numbers relative to it (empty before ``row.tsv``)."""
    path = row_dir(project, row) / ROW_NAME
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    header = lines[0].split("\t") if lines else []
    media_items: dict[MediaItemRef, dict[str, Clip]] = {}
    found = []
    for line in lines[1:]:
        cells = dict(zip(header, line.split("\t"), strict=False))
        ref, _ = parse_clip_id(cells["clip"])
        if ref not in media_items:
            media_items[ref] = {c.id: c for c in read_clips(project, ref)}
        clip = media_items[ref].get(cells["clip"])
        if clip is None:
            continue  # cut again since
        own = tuple(f for f in cells.get("flags", "").split(",") if f)
        found.append(
            RowClip(
                clip=clip,
                ref=ref,
                distance=_number(cells.get("distance", "")),
                worst_window=_number(cells.get("worst_window", "")),
                intensity=_number(cells.get("intensity", "")),
                level=cells.get("level", ""),
                flags=(*clip.flags, *(f for f in own if f not in clip.flags)),
            )
        )
    return found


def _distance(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / norm if norm else math.nan


def signals(
    project: Project, config: MediaConfig, table: Table, row: Row, refs: list[MediaItemRef]
) -> list[Signal]:
    """``actor_change`` for a media item of ``refs`` whose centre is further than
    ``actor_change`` from the line's; ``timbre_only_suggested`` when the share of the line's
    clips of ``refs`` flagged ``text_unsure`` or ``language`` reaches ``timbre_only_share``."""
    settings = config.clips
    found = []
    try:
        record = json.loads((row_dir(project, row) / CENTRE_NAME).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    centre = record.get("centre") or []
    for key, vector in record.get("media_items", {}).items():
        ref = parse_ref(key)
        if ref not in refs:
            continue
        distance = _distance(vector, centre)
        if distance > settings.actor_change:
            found.append(Signal("actor_change", row.id, ref, round(distance, 3)))
    clips = [c for c in row_clips(project, config, table, row) if c.ref in refs]
    if clips:
        share = sum(any(f in _UNSURE for f in c.flags) for c in clips) / len(clips)
        if share >= settings.timbre_only_share:
            found.append(Signal("timbre_only_suggested", row.id, None, round(share, 3)))
    return found
