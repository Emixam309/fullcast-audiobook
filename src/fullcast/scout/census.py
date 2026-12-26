"""The census of the speakers of a dub (skills/reference/media.md, "Speakers"): who speaks in the
prepared media items, how many lines and seconds each, and the spellings that may be one speaker.

Only the cues of the ``speakers`` role count. A cue that names nobody counts for nobody; a cue
that names several speakers (``Ilse / Brann``) is a **shared** line: it counts in ``shared``
for each of them, never in their lines or seconds (it gives no clip). A cue laid out on the
picture (a sign, a song) is not speech and is left out. A name that a general line of the table
lists among its spellings counts for that line's speaker.

What a caller shows is computed on the media items it passes: the command passes the readable
ones, or those admitted for the volume asked, never more.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.boundary import readable_refs
from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.media.subtitles import read_cues, same_speaker
from fullcast.scout import store
from fullcast.scout.speakers import Row, Table, load_table
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

ROLE = "speakers"
NAMES_NAME = "speakers.json"
NAMES_FORMAT = 1
_FINAL_MARK = re.compile(r"^(.*\S)\s+([^\W\d_]|\d+)$")


@dataclass(frozen=True)
class SpeakerCount:
    """One speaker: its own ``cues`` and their ``seconds``, the ``media_items`` it speaks in,
    its ``shared`` lines, and the ``near`` spellings among the names counted with it."""

    speaker: str
    cues: int
    seconds: float
    media_items: tuple[MediaItemRef, ...]
    shared: int
    near: tuple[str, ...]


@dataclass
class _Tally:
    names: list[str] = field(default_factory=list)  # the spellings seen, first one first
    cues: int = 0
    seconds: float = 0.0
    media_items: list[MediaItemRef] = field(default_factory=list)
    shared: int = 0


def _general_line(table: Table, dub: str, name: str) -> Row | None:
    """The general line of the table that holds ``name``, as its speaker or an alias."""
    for row in table.find(dub, name):
        if not row.volume:
            return row
    return None


def _tallies(
    project: Project, table: Table, dub: str, refs: list[MediaItemRef]
) -> dict[str, _Tally]:
    found: dict[str, _Tally] = {}
    for ref in refs:
        try:
            cues = read_cues(project, ref)
        except ValueError:
            continue  # unreadable cues: the media item says nothing
        for cue in cues:
            if cue.role != ROLE or cue.overlay or not cue.speakers:
                continue
            for name in cue.speakers:
                row = _general_line(table, dub, name)
                key = row.id if row is not None else name.strip().casefold()
                tally = found.setdefault(key, _Tally())
                if not any(same_speaker(name, seen) for seen in tally.names):
                    tally.names.append(name.strip())
                if len(cue.speakers) > 1:
                    tally.shared += 1
                else:
                    tally.cues += 1
                    tally.seconds += cue.end - cue.start
                if ref not in tally.media_items:
                    tally.media_items.append(ref)
    return found


def _shown_name(table: Table, key: str, tally: _Tally) -> str:
    """The line's speaker when the counted media items say it, else the first spelling seen:
    never a name these media items do not hold."""
    if key.startswith("spk-"):
        speaker = table.row(key).speaker
        if any(same_speaker(speaker, seen) for seen in tally.names):
            return speaker
    return tally.names[0]


def count_speakers(
    project: Project, config: MediaConfig, dub: str, refs: list[MediaItemRef]
) -> list[SpeakerCount]:
    """The speakers of the ``speakers`` cues of ``refs`` (those of ``dub``), most lines first."""
    refs = [ref for ref in refs if ref in config.refs(dub)]
    table = load_table(project)
    tallies = _tallies(project, table, dub, refs)
    near = near_spellings([n for tally in tallies.values() for n in tally.names])
    counts = []
    for key, tally in tallies.items():
        spellings = tuple(
            dict.fromkeys(
                other
                for name in tally.names
                for other in near.get(name, ())
                if not any(same_speaker(other, mine) for mine in tally.names)
            )
        )
        counts.append(
            SpeakerCount(
                speaker=_shown_name(table, key, tally),
                cues=tally.cues,
                seconds=round(tally.seconds, 3),
                media_items=tuple(tally.media_items),
                shared=tally.shared,
                near=spellings,
            )
        )
    return sorted(counts, key=lambda c: (-c.cues, -c.seconds, c.speaker.casefold()))


# -- near spellings ----------------------------------------------------------------------------


def _one_edit(a: str, b: str) -> bool:
    """Whether ``a`` and ``b`` are one substitution, insertion or deletion apart."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1 :] == b[i + 1 :]
    return a[i:] == b[i + 1 :]


def _numbered_pair(a: str, b: str) -> bool:
    """``Guard A`` and ``Guard B``, ``Guard 1`` and ``Guard 2``: two speakers, never near."""
    first, second = _FINAL_MARK.match(a), _FINAL_MARK.match(b)
    return bool(first and second and first.group(1) == second.group(1))


def near_spellings(names: list[str]) -> dict[str, tuple[str, ...]]:
    """For each name, the other names one letter apart (case ignored): candidates for an alias.
    Two names that differ only by a final letter or number are left apart."""
    unique = list(dict.fromkeys(name.strip() for name in names if name.strip()))
    near: dict[str, tuple[str, ...]] = {}
    for name in unique:
        mine = name.casefold()
        near[name] = tuple(
            other
            for other in unique
            if other.casefold() != mine
            and _one_edit(mine, other.casefold())
            and not _numbered_pair(mine, other.casefold())
        )
    return near


# -- hidden totals, new lines, the private names -----------------------------------------------


def hidden_totals(project: Project, config: MediaConfig, dub: str) -> tuple[int, int]:
    """The speakers seen only in hidden media items of ``dub``, and their lines there."""
    readable = readable_refs(project, config, dub)
    hidden = [ref for ref in config.refs(dub) if ref not in readable]
    if not hidden:
        return 0, 0
    table = load_table(project)
    seen = _tallies(project, table, dub, readable)
    only = {
        key: tally
        for key, tally in _tallies(project, table, dub, hidden).items()
        if key not in seen
    }
    return len(only), sum(tally.cues + tally.shared for tally in only.values())


def sync_rows(project: Project, config: MediaConfig, table: Table, dub: str) -> Table:
    """``table`` with one new line for each speaker of the dub that has none (the label of a
    source of one voice included); the lines already there are left as they are. The new
    line's place (file or store) is decided by ``save_table``."""
    tallies = _tallies(project, table, dub, config.refs(dub))
    for key, tally in tallies.items():
        if key.startswith("spk-") or table.find(dub, tally.names[0]):
            continue
        ident = f"spk-{store.next_number(project, 'spk'):04d}"
        table = table.with_row(Row(id=ident, dub=dub, speaker=tally.names[0]))
    for label in dict.fromkeys(s.speaker for s in config.sources if s.dub == dub and s.speaker):
        if not table.find(dub, label):  # a source of one voice: the line of its label
            ident = f"spk-{store.next_number(project, 'spk'):04d}"
            table = table.with_row(Row(id=ident, dub=dub, speaker=label))
    return table


def names_path(project: Project, dub: str) -> Path:
    return paths.private_dub_dir(project, dub) / NAMES_NAME


def write_names(project: Project, table: Table, dub: str) -> Path:
    """``build/private/media/dubs/<dub>/speakers.json``: the name and aliases of every line of
    the dub, hidden ones included (the table merges the store)."""
    speakers = {
        row.id: {"name": row.speaker, "aliases": list(row.aliases)} for row in table.of_dub(dub)
    }
    path = names_path(project, dub)
    body = {"format": NAMES_FORMAT, "speakers": speakers}
    atomic_write_text(path, json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    return path
