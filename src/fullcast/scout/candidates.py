"""The candidate clips of a voice (skills/reference/media.md, "Candidates"): the clips of the lines
tied to the voice, with their numbers, flags and texts, for choosing a reference.

The boundary is judged clip by clip: only the clips of media items admitted for the volume worked
on (the common part without one) enter the listing and its counts. For a hidden volume the
listing goes under ``build/private/`` and the screen keeps counts and a path.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.boundary import is_admitted, redaction_volume
from fullcast.media.config import MediaConfig
from fullcast.scout.clips import ClipText, clip_path, read_texts
from fullcast.scout.errors import ScoutError
from fullcast.scout.recordings import Selection, select
from fullcast.scout.rows import RowClip, row_clips
from fullcast.scout.speakers import Row, Table, covered
from fullcast.spoilers import atomic_write_text, is_hidden

if TYPE_CHECKING:
    from fullcast.project import Project

BLOCKING = ("other_voice", "overlap", "text_unsure", "no_speech", "clipped")
LEVELS = ("low", "mid", "high")
QUIET_KEYS = ("calm", "neutral")
CANDIDATES_DIR = "candidates"
COLUMNS = (
    "clip", "source", "media_item", "volume", "seconds", "level", "intensity", "distance",
    "worst_window", "agreement", "flags", "recording", "start", "end", "path",
)  # fmt: skip
TEXT_COLUMNS = ("text_source", "text", "heard", "subtitle")


@dataclass(frozen=True)
class Candidate:
    clip: str
    source: str
    media_item: str
    volume: str
    seconds: float
    level: str
    intensity: float
    distance: float
    worst_window: float
    agreement: float
    flags: tuple[str, ...]
    emotion: dict[str, float]
    text: str
    heard: str
    subtitle: str
    text_source: str
    start: float
    end: float
    path: str
    recording: str = ""


@dataclass(frozen=True)
class Listing:
    items: tuple[Candidate, ...]
    hidden_by_flag: dict[str, int]
    total: int
    selection: Selection | None = None


def is_clean(flags: tuple[str, ...], *, timbre_only: bool = False) -> bool:
    """No blocking flag; for a voice in timbre only, ``text_unsure`` does not count."""
    return not any(f in BLOCKING and not (timbre_only and f == "text_unsure") for f in flags)


def voice_is_timbre_only(project: Project, voice: str, volume: str | None) -> bool:
    from fullcast.casting.cast import Cast
    from fullcast.scout.proposals import find_proposal, load_proposal

    found = Cast.load(project, volume).voices.get(voice)
    if found and found.timbre_only:
        return True
    path = find_proposal(project, voice, volume)
    return path is not None and load_proposal(path).timbre_only


def clips_of_row(project: Project, config: MediaConfig, table: Table, row: Row) -> list[RowClip]:
    """The clips of the line; a line ``same_as`` another has those of that one; a line for a
    volume without numbers of its own has those of its speaker's general lines, in the
    media items it covers."""
    if row.same_as:
        row = table.row(row.same_as)
    found = row_clips(project, config, table, row)
    if found or not row.volume:
        return found
    refs = set(covered(config, table, row))
    general = [r for r in table.find(row.dub, row.speaker) if not r.volume and not r.same_as]
    return [c for g in general for c in row_clips(project, config, table, g) if c.ref in refs]


def _candidate(
    project: Project, config: MediaConfig, found: RowClip, text: ClipText, recording: str
) -> Candidate:
    clip = found.clip
    return Candidate(
        clip=clip.id,
        source=found.ref.source,
        media_item=found.ref.code,
        volume=redaction_volume(project, config, found.ref) or "",
        seconds=clip.seconds,
        level=found.level,
        intensity=found.intensity,
        distance=found.distance,
        worst_window=found.worst_window,
        agreement=clip.agreement,
        flags=found.flags,
        emotion=dict(clip.emotion),
        text=text.text,
        heard=text.heard,
        subtitle=text.subtitle,
        text_source=clip.text_source,
        start=clip.start,
        end=round(clip.start + clip.seconds, 3),
        path=clip_path(project, clip.id).relative_to(project.root).as_posix(),
        recording=recording,
    )


def _last_if_nan(value: float, sign: float = 1.0) -> tuple[bool, float]:
    return (math.isnan(value), 0.0 if math.isnan(value) else sign * value)


def _order(items: list[Candidate], key: str | None, label: str | None = None) -> list[Candidate]:
    """Without a key: closest to the voice's centre first. With a key whose ``label`` of the
    emotion model (``[emotion.keys]``) has scores: the highest score first, clips without one
    last. Otherwise ``calm`` and ``neutral``: the quietest first; any other key: the most
    intense first. A sort only: every clip stays."""
    if key is None:
        return sorted(items, key=lambda c: (_last_if_nan(c.distance), c.clip))
    sign = 1.0 if key in QUIET_KEYS else -1.0
    scored = label is not None and any(label in c.emotion for c in items)

    def score(c: Candidate) -> tuple[bool, float]:
        return _last_if_nan(c.emotion.get(label, math.nan), -1.0) if scored else (False, 0.0)

    return sorted(
        items,
        key=lambda c: (
            score(c), _last_if_nan(c.intensity, sign), _last_if_nan(c.distance), c.clip
        ),
    )  # fmt: skip


def candidates(
    project: Project,
    config: MediaConfig,
    table: Table,
    voice: str,
    *,
    volume: str | None = None,
    key: str | None = None,
    level: str | None = None,
    show_all: bool = False,
    recording: str | None = None,
) -> Listing:
    """The clips of the lines of ``voice`` (its general lines, and its lines for ``volume``)
    whose media item is admitted for ``volume``, of one recording (``recordings.select``); the
    clean ones unless ``show_all``."""
    lines = [r for r in table.of_voice(voice, volume) if r.use == "yes"]
    if not lines:
        raise ScoutError("no line of that voice in media/speakers.tsv", code="voice_without_row")
    timbre_only = voice_is_timbre_only(project, voice, volume)
    seen: dict[str, RowClip] = {}
    for row in lines:
        for found in clips_of_row(project, config, table, row):
            if found.clip.id not in seen and is_admitted(project, config, found.ref, volume):
                seen[found.clip.id] = found
    selection = select(
        project, config, list(seen.values()), recording,
        lambda c: is_clean(c.flags, timbre_only=timbre_only), may_take_all=True,
    )  # fmt: skip
    admitted = [c for c in seen.values() if level is None or c.level == level]
    hidden: dict[str, int] = {}
    kept = []
    for found in (c for c in selection.clips if level is None or c.level == level):
        if show_all or is_clean(found.flags, timbre_only=timbre_only):
            kept.append(found)
            continue
        for flag in found.flags:
            if flag in BLOCKING and not (timbre_only and flag == "text_unsure"):
                hidden[flag] = hidden.get(flag, 0) + 1
    texts: dict = {}
    items = []
    for found in kept:
        if found.ref not in texts:
            texts[found.ref] = read_texts(project, found.ref)
        text = texts[found.ref].get(found.clip.id, ClipText("", "", ""))
        items.append(_candidate(project, config, found, text, selection.of[found.clip.id]))
    ordered = {flag: hidden[flag] for flag in BLOCKING if flag in hidden}
    label = config.emotion.label(key) if key is not None else None
    return Listing(tuple(_order(items, key, label)), ordered, len(admitted), selection)


def _cell(value: object) -> str:
    if isinstance(value, float):
        return "" if math.isnan(value) else f"{value:.3f}"
    return " ".join(str(value).split())


def render(listing: Listing) -> list[str]:
    """The listing as tab-separated lines, a header first."""
    labels = sorted({label for c in listing.items for label in c.emotion})
    lines = ["\t".join((*COLUMNS, *(f"emo_{label}" for label in labels), *TEXT_COLUMNS))]
    for c in listing.items:
        cells = [_cell(getattr(c, name)) for name in COLUMNS if name != "flags"]
        cells.insert(COLUMNS.index("flags"), ",".join(c.flags))
        cells += [_cell(c.emotion.get(label, math.nan)) for label in labels]
        cells += [_cell(getattr(c, name)) for name in TEXT_COLUMNS]
        lines.append("\t".join(cells))
    return lines


def write_listing(
    project: Project, listing: Listing, voice: str, volume: str | None
) -> Path | None:
    """For a hidden volume, the listing under ``build/private/media/candidates/`` and its path;
    otherwise None (the listing goes to the screen)."""
    if volume is None or not is_hidden(project, volume):
        return None
    digest = hashlib.sha256(voice.encode("utf-8")).hexdigest()[:8]
    path = paths.private_media_dir(project) / CANDIDATES_DIR / f"{volume}-{digest}.tsv"
    atomic_write_text(path, "\n".join(render(listing)) + "\n")
    return path
