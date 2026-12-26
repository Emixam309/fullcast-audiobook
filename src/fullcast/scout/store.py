"""The hidden store, ``media-store/`` (skills/reference/media.md, "The hidden store").

What was decided on hidden media items waits there, durable and out of the owner's sight, until the
reading boundary moves past it. No file name in it comes from the work, and no command ever
quotes its content: only paths, identifiers and counts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

README_NAME = "README.txt"
README_TEXT = (
    "Do not open: fullcast keeps here what concerns media items past read_up_to "
    '(skills/reference/media.md, "The hidden store").\n'
)
COUNTERS_NAME = "counters.json"
SPEAKERS_DIR = "speakers"
KINDS = ("spk", "group", "prop")


def ensure_store(project: Project) -> Path:
    """``media-store/`` and its one-line ``README.txt``."""
    folder = paths.store_dir(project)
    readme = folder / README_NAME
    if not readme.is_file():
        atomic_write_text(readme, README_TEXT)
    return folder


def store_speakers_path(project: Project, dub: str) -> Path:
    return paths.store_dir(project) / SPEAKERS_DIR / f"{dub}.tsv"


def next_number(project: Project, kind: str) -> int:
    """The next number of an identifier (``spk-NNNN``, ``group-NNNN``, ``prop-NNNN``); a number
    given is never given again."""
    if kind not in KINDS:
        raise ValueError(kind)
    path = ensure_store(project) / COUNTERS_NAME
    try:
        counters = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        counters = {}
    number = int(counters.get(kind, 0)) + 1
    counters[kind] = number
    atomic_write_text(path, json.dumps(counters, indent=2, sort_keys=True) + "\n")
    return number


@dataclass(frozen=True)
class Reconciled:
    revealed_rows: int = 0
    hidden_rows: int = 0
    revealed_proposals: int = 0
    revealed_groups: int = 0
    conflicts: tuple[str, ...] = ()


def _stored_ids(project: Project) -> set[str]:
    from fullcast.scout.speakers import read_rows

    folder = paths.store_dir(project) / SPEAKERS_DIR
    if not folder.is_dir():
        return set()
    return {row.id for path in folder.glob("*.tsv") for row in read_rows(path)[0]}


def reconcile(project: Project) -> Reconciled:
    """Move what became readable out of the store, and what became hidden into it; replayed, it
    changes nothing. Without a ``media/`` folder it does nothing."""
    if not paths.media_dir(project).is_dir():
        return Reconciled()
    from fullcast.media.config import load_config
    from fullcast.scout.speakers import load_table, save_table

    config = load_config(project)
    before = _stored_ids(project)
    table = load_table(project)
    save_table(project, config, table, expect=table.stamp)
    after = _stored_ids(project)
    revealed, conflicts = _reveal_proposals(project)
    from fullcast.scout.groups import reveal_centres

    return Reconciled(
        revealed_rows=len(before - after),
        hidden_rows=len(after - before),
        revealed_proposals=revealed,
        revealed_groups=reveal_centres(project),
        conflicts=(*table.conflicts, *conflicts),
    )


def _reveal_proposals(project: Project) -> tuple[int, tuple[str, ...]]:
    """Each stored proposal that became readable goes to ``media/proposals/``: the target
    written first, then the entry removed; the same content already there: the entry is only
    removed; another content: a conflict, both kept."""
    from fullcast.casting.commands import showable_voices
    from fullcast.scout.proposals import is_hidden_proposal, readable_path, stored_proposals

    stored = stored_proposals(project)
    if not stored:
        return 0, ()
    shown = showable_voices(project)
    revealed, conflicts = 0, []
    for path, proposal in stored:
        if is_hidden_proposal(project, proposal.voice, proposal.volume, shown):
            continue
        target = readable_path(project, proposal.voice, proposal.volume)
        content = path.read_text(encoding="utf-8")
        if target.is_file() and target.read_text(encoding="utf-8") != content:
            conflicts.append(path.stem)
            continue
        if not target.is_file():
            atomic_write_text(target, content)
        path.unlink()
        revealed += 1
    return revealed, tuple(conflicts)


def report(reconciled: Reconciled) -> list[str]:
    """Counts and identifiers only."""
    lines = []
    if reconciled.revealed_rows:
        lines.append(
            f"{reconciled.revealed_rows} speaker line(s) became readable: "
            "their columns are back in media/speakers.tsv"
        )
    if reconciled.hidden_rows:
        lines.append(
            f"{reconciled.hidden_rows} speaker line(s) became hidden: "
            "moved to media-store/, only their id stays in media/speakers.tsv"
        )
    if reconciled.revealed_proposals:
        lines.append(f"{reconciled.revealed_proposals} proposal(s) became readable")
    if reconciled.revealed_groups:
        lines.append(f"{reconciled.revealed_groups} group centre(s) became readable")
    lines += [
        f"reveal_conflict: {ident}: media/proposals/ already holds another file for this "
        "proposal; both are kept, settle it by hand"
        if ident.startswith("prop-")
        else f"reveal_conflict: {ident}: media/speakers.tsv already holds other values for this "
        "line; both are kept, settle the line by hand"
        for ident in reconciled.conflicts
    ]
    return lines
