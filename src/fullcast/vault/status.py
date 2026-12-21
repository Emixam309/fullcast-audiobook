"""The state of the store as a whole: what is merged, pending, to merge again or to check again.

What comes out of here is numbers, codes and paths. For the volumes read (up to ``read_up_to``)
each volume is described; past the boundary, all is said in one bit, ``upkeep`` (boundary rule
R3): never a number nor a volume, which would say which unread volume changed. The reasons of
that bit, volume by volume, go to ``build/private/vault/upkeep.json``, for the agents only.

The state is read volume by volume, in order. An input of a volume that does not read (its
list of chapters, or an annotation) stops it there: from that volume on no reader goes
through, so neither it nor the volumes after it have a state.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from fullcast.project import ConfigError, Project
from fullcast.text import chapters as text_chapters
from fullcast.vault import VaultError
from fullcast.vault.codes import Problem
from fullcast.vault.merge import (
    NEEDS_MERGE,
    NONE,
    UNMERGED,
    dropped_chapters,
    merge_status,
    merged_table,
    pending_extracts,
)
from fullcast.vault.reftext import chapter_annotation
from fullcast.vault.store import (
    RECHECK_FILE,
    STORE_DIR,
    extract_path,
    read_recheck,
    rel,
    split_by_boundary,
    state_path,
    volume_dir,
    write_private,
)

UPKEEP_FILE = "upkeep.json"
UPKEEP_FORMAT = 1

# Anything raised while reading a volume past the boundary: none comes out (R3). Never
# BaseException: an interruption goes through.
_GUARDED = Exception


@dataclass
class VolumeStatus:
    """A volume read: its merge status, and the chapters to look at."""

    volume: str
    status: str
    pending: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    recheck: list[str] = field(default_factory=list)

    @property
    def again(self) -> bool:
        """To merge again: the one sense of ``to_merge_again``."""
        return self.status == NEEDS_MERGE or bool(self.dropped)


@dataclass
class StoreStatus:
    """``read``: the annotated volumes read, in order, up to the first with an unreadable
    input; ``upkeep``: one bit for every volume past the boundary; ``broken``: the unreadable
    inputs of the read volume where the state stops."""

    read: list[VolumeStatus] = field(default_factory=list)
    upkeep: bool = False
    broken: list[str] = field(default_factory=list)


def broken_inputs(project: Project, volume: str, *, annotations: bool = True) -> list[str]:
    """The paths of the inputs of a volume that do not read: its list of chapters alone when
    that one does not read; else, with ``annotations``, the annotation of each kept and
    annotated chapter and of each chapter of its merged table."""
    table_file = project.text_dir / volume / text_chapters.CHAPTERS_FILE
    if table_file.is_file():
        try:
            text_chapters.load_chapters(project, volume)
        except (ConfigError, OSError):
            return [rel(project, table_file)]
    if not annotations:
        return []
    chapters = set(text_chapters.volume_chapters(project, volume))
    chapters |= set(merged_table(project, volume) or {})
    broken = []
    for chapter in sorted(chapters, key=lambda c: (int(c), c)):
        try:
            chapter_annotation(project, volume, chapter)
        except (ConfigError, VaultError, OSError):
            broken.append(rel(project, project.annotations_dir / volume / f"{chapter}.json"))
    return broken


def _missing(project: Project, volume: str) -> list[str]:
    """The kept and annotated chapters of a volume without a working extract."""
    return [
        chapter
        for chapter in text_chapters.volume_chapters(project, volume)
        if not extract_path(project, volume, chapter).exists()
    ]


def _reasons(project: Project, volume: str, targeted: bool) -> list[str]:
    """The reasons of upkeep of a volume past the boundary."""
    status = merge_status(project, volume)
    reasons = []
    if status == UNMERGED:
        reasons.append("unmerged")
    if status == NEEDS_MERGE or dropped_chapters(project, volume):
        reasons.append("needs_merge")
    if pending_extracts(project, volume):
        reasons.append("pending")
    if state_path(project, volume).is_file() and _missing(project, volume):
        reasons.append("missing")
    if targeted:
        reasons.append("recheck")
    return reasons


def _volume_status(project: Project, volume: str, recheck: list[str]) -> VolumeStatus | None:
    status = merge_status(project, volume)
    dropped = dropped_chapters(project, volume)
    if status == NONE and not dropped:
        return None
    return VolumeStatus(
        volume=volume,
        status=status,
        pending=pending_extracts(project, volume),
        missing=_missing(project, volume),
        dropped=dropped,
        recheck=recheck,
    )


def store_status(project: Project) -> StoreStatus:
    """The state of the store; rewrites ``build/private/vault/upkeep.json``."""
    volumes = project.volumes()
    read_names, beyond_names = split_by_boundary(project, volumes)
    read = set(read_names)
    rows, _bad = read_recheck(project)
    treatable: dict[str, set[str]] = {}
    targeted: set[str] = set()
    for row in rows:
        if row.volume in read and row.requested_by in read:
            treatable.setdefault(row.volume, set()).add(row.chapter)
        elif row.volume not in read:
            targeted.add(row.volume)
    result = StoreStatus()
    upkeep: list[dict[str, object]] = []
    for volume in volumes:
        if volume in read:
            bad = broken_inputs(project, volume)
            if bad:
                result.broken = bad
                result.upkeep = bool(beyond_names)  # not looked at
                break
            chapters = sorted(treatable.get(volume, ()), key=lambda c: (int(c), c))
            found = _volume_status(project, volume, chapters)
            if found is not None:
                result.read.append(found)
            continue
        try:
            bad = broken_inputs(project, volume, annotations=False)
            reasons = ["input"] if bad else _reasons(project, volume, volume in targeted)
        except _GUARDED:
            bad, reasons = ["?"], ["input"]
        if reasons:
            upkeep.append({"volume": volume, "reasons": reasons})
            result.upkeep = True
        if bad:
            break
    record = {"format": UPKEEP_FORMAT, "volumes": upkeep}
    write_private(project, UPKEEP_FILE, json.dumps(record, indent=2) + "\n")
    return result


def store_problems(project: Project, status: StoreStatus | None = None) -> list[Problem]:
    """The lines of the store as a whole: for the volumes read, ``pending``, ``needs_merge``
    and ``recheck``; one ``upkeep`` line, without a number, for everything past the boundary;
    ``bad_line`` for a line of the re-check queue that is not a request, and for each
    unreadable input of the read volume where the state stops."""
    status = store_status(project) if status is None else status
    problems: list[Problem] = []
    for volume in status.read:
        path = rel(project, volume_dir(project, volume.volume))
        if volume.pending:
            problems.append(Problem(path, 0, "pending", count=len(volume.pending)))
        if volume.again:
            problems.append(Problem(path, 0, "needs_merge"))
        if volume.recheck:
            problems.append(Problem(path, 0, "recheck", count=len(volume.recheck)))
    if status.upkeep:
        problems.append(Problem(STORE_DIR, 0, "upkeep"))
    _rows, bad = read_recheck(project)
    queue = f"{STORE_DIR}/{RECHECK_FILE}"
    problems += [Problem(queue, number, "bad_line") for number in bad]
    problems += [Problem(path, 0, "bad_line") for path in status.broken]
    return problems
