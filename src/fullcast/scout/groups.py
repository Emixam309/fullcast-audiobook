"""``fullcast scout groups``: the voices nobody is named for (skills/reference/media.md, "Voices
without names").

Each unit of the media items whose units name nobody is cut once (``clips.make_unit_clips``);
the worker groups their clips by likeness (``media_voices``, mode ``groups``); a unit too short
to found a group, or of a group too small, is attached to a group or left out: counted, never
listed, and given no line. A group keeps its
identity from one run to the next: a group found takes the number of the group of the run
before with which it shares most of its clips, else of the known centre closest to it when
that one is under ``attach`` and the second is further by ``doubt`` at least; else it takes a
new number. A group found is a candidate the owner confirms, never a finding: nothing is named
here, and a name the owner gave is never moved. A named group whose identity is in doubt gets
``recheck = yes`` (its line and its label stay) and gives no clips until the owner confirms.

The centres of the groups whose line carries a decision are kept, numbers only, in
``media/groups/<dub>.json``; those of a group with no readable media item wait in the hidden store
(``media-store/groups/<dub>.json``). With ``build/`` deleted, the grouping made again finds
them back by these centres.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare
from fullcast.media import guard, paths
from fullcast.media.boundary import readable_refs
from fullcast.media.config import MediaItemRef, parse_clip_id
from fullcast.scout import store
from fullcast.scout.clips import (
    clip_path,
    embeddings_path,
    make_unit_clips,
    read_clips,
    units_of,
)
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import Row, Table, save_table
from fullcast.session import WorkerError
from fullcast.spoilers import atomic_write_text, is_label
from fullcast.worker.protocol import VoiceClip, VoicesItem

if TYPE_CHECKING:
    from fullcast.media.config import GroupSettings, MediaConfig
    from fullcast.project import Project

GROUPS_NAME = "groups.json"
GROUPS_FORMAT = 1
CENTRES_FORMAT = 1
CENTRES_DIR = "groups"
LISTEN_DIR = "groups"
WORK_DIR = "grouping"
PREFIX = "group-"


@dataclass(frozen=True)
class Group:
    id: str
    centre: tuple[float, ...]
    clips: tuple[str, ...]
    media_items: dict[str, int]
    seconds: float
    representatives: tuple[str, ...]


@dataclass(frozen=True)
class Match:
    cluster: int  # -1: a decided group no cluster takes
    group: str | None  # None: a new number to give
    doubtful: bool


@dataclass(frozen=True)
class GroupsOutcome:
    groups: int
    new: int
    kept: int
    doubtful: int
    split: int
    left_out: int = 0  # units in no group


# -- the files ---------------------------------------------------------------------------------


def groups_path(project: Project, dub: str) -> Path:
    return paths.dub_dir(project, dub) / GROUPS_NAME


def read_groups(project: Project, dub: str) -> list[Group]:
    try:
        data = json.loads(groups_path(project, dub).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return [
        Group(
            id=str(g["id"]),
            centre=tuple(float(v) for v in g["centre"]),
            clips=tuple(str(c) for c in g["clips"]),
            media_items={str(k): int(v) for k, v in g["media_items"].items()},
            seconds=float(g["seconds"]),
            representatives=tuple(str(c) for c in g["representatives"]),
        )
        for g in data.get("groups", [])
    ]


def write_groups(project: Project, dub: str, groups: list[Group]) -> None:
    body = {
        "format": GROUPS_FORMAT,
        "groups": [
            {
                "id": g.id,
                "centre": list(g.centre),
                "clips": list(g.clips),
                "media_items": g.media_items,
                "seconds": round(g.seconds, 3),
                "representatives": list(g.representatives),
            }  # fmt: skip
            for g in groups
        ],
    }
    atomic_write_text(groups_path(project, dub), json.dumps(body) + "\n")


_UNIT_CACHE: dict[tuple, dict[str, str]] = {}


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size


def unit_groups(project: Project, config: MediaConfig, ref: MediaItemRef) -> dict[str, str]:
    """By unit id of ``ref``, the group of its clip in ``groups.json``."""
    from fullcast.scout.clips import clips_tsv

    dub = config.source(ref.source).dub
    key = (str(groups_path(project, dub)), _stamp(groups_path(project, dub)),
           str(clips_tsv(project, ref)), _stamp(clips_tsv(project, ref)))  # fmt: skip
    if key not in _UNIT_CACHE:
        member = {clip: g.id for g in read_groups(project, dub) for clip in g.clips}
        _UNIT_CACHE.clear()
        _UNIT_CACHE[key] = {
            c.unit: member[c.id] for c in read_clips(project, ref) if c.id in member
        }
    return _UNIT_CACHE[key]


def _centres_file(folder: Path, dub: str) -> Path:
    return folder / CENTRES_DIR / f"{dub}.json"


def _read_centres(path: Path) -> dict[str, tuple[float, ...]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return {str(k): tuple(float(v) for v in c) for k, c in data.get("centres", {}).items()}


def _write_centres(path: Path, centres: dict[str, tuple[float, ...]]) -> None:
    if not centres:
        path.unlink(missing_ok=True)
        return
    body = {"format": CENTRES_FORMAT, "centres": {k: list(centres[k]) for k in sorted(centres)}}
    text = json.dumps(body) + "\n"
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except FileNotFoundError:
        pass
    atomic_write_text(path, text)


def readable_centres_path(project: Project, dub: str) -> Path:
    return _centres_file(paths.media_dir(project), dub)


def stored_centres_path(project: Project, dub: str) -> Path:
    return _centres_file(paths.store_dir(project), dub)


def kept_centres(project: Project, dub: str) -> dict[str, tuple[float, ...]]:
    """The centres kept of the decided groups: ``media/groups/`` and the hidden store."""
    return {
        **_read_centres(stored_centres_path(project, dub)),
        **_read_centres(readable_centres_path(project, dub)),
    }


def _decided(row: Row) -> bool:
    return bool(
        row.label or row.voice or row.same_as or row.split or row.recheck or row.use == "no"
    )


def _readable_set(project: Project, config: MediaConfig, dub: str) -> set[str]:
    return {str(ref) for ref in readable_refs(project, config, dub)}


def save_centres(
    project: Project, config: MediaConfig, table: Table, dub: str, groups: list[Group]
) -> None:
    """The centre of each group whose line carries a decision: in ``media/groups/<dub>.json``
    when the group has a readable media item, else in the hidden store. Numbers and ids only; the
    new place written first, the old one cleared after."""
    decided = {row.id for row in table.of_dub(dub) if row.id.startswith(PREFIX) and _decided(row)}
    readable = _readable_set(project, config, dub)
    shown = _read_centres(readable_centres_path(project, dub))
    hidden = _read_centres(stored_centres_path(project, dub))
    for group in groups:
        if group.id not in decided:
            continue
        if any(media_item in readable for media_item in group.media_items):
            shown[group.id] = group.centre
            hidden.pop(group.id, None)
        else:
            hidden[group.id] = group.centre
            shown.pop(group.id, None)
    if hidden:
        store.ensure_store(project)
    _write_centres(stored_centres_path(project, dub), hidden)
    _write_centres(readable_centres_path(project, dub), shown)


def reveal_centres(project: Project) -> int:
    """Each stored centre of a group that now has a readable media item goes to ``media/groups/``:
    the target written first, the store's entry removed after. The count moved."""
    folder = paths.store_dir(project) / CENTRES_DIR
    if not folder.is_dir():
        return 0
    from fullcast.media.config import load_config

    config = load_config(project)
    moved = 0
    for path in sorted(folder.glob("*.json")):
        dub = path.stem
        hidden = _read_centres(path)
        readable = _readable_set(project, config, dub)
        media_items = {g.id: g.media_items for g in read_groups(project, dub)}
        leaving = [
            ident for ident in hidden if any(e in readable for e in media_items.get(ident, {}))
        ]
        if not leaving:
            continue
        shown = _read_centres(readable_centres_path(project, dub))
        _write_centres(readable_centres_path(project, dub),
                       {**shown, **{i: hidden[i] for i in leaving}})  # fmt: skip
        _write_centres(path, {i: c for i, c in hidden.items() if i not in leaving})
        moved += len(leaving)
    return moved


@dataclass(frozen=True)
class Counts:
    clips: int
    seconds: float
    media_items: int


def readable_counts(project: Project, group: Group, readable: set[str]) -> Counts:
    """The clips, seconds and media items of ``group`` in the readable media items only."""
    members = [c for c in group.clips if str(parse_clip_id(c)[0]) in readable]
    refs = {parse_clip_id(c)[0] for c in members}
    seconds = {c.id: c.seconds for ref in refs for c in read_clips(project, ref)}
    total = round(sum(seconds.get(c, 0.0) for c in members), 3)
    return Counts(len(members), total, len(refs))


# -- identity ----------------------------------------------------------------------------------


def _members(cluster: dict) -> set[str]:
    return set(cluster.get("clips", ())) | set(cluster.get("loose", ()))


def identify(
    clusters: list[dict],
    known: dict[str, tuple[float, ...]],
    previous: list[Group],
    decided: set[str],
    settings: GroupSettings,
) -> list[Match]:
    """Which known group each cluster found is. A cluster takes the group of ``previous`` that
    holds most of its clips (more than half), else the known centre closest to it (its
    ``nearest``) when under ``settings.attach`` and the second is further by ``settings.doubt``
    at least. Two clusters taking one group: the stronger keeps it, the other takes a new
    number. A group of ``decided`` that no cluster takes, or that two take, is doubtful."""
    before = {g.id: set(g.clips) for g in previous}
    claims: dict[str, list[tuple[tuple, int]]] = {}
    for rank, cluster in enumerate(clusters):
        members = _members(cluster)
        claim = None
        for ident, clips in before.items():
            shared = len(members & clips)
            if members and shared * 2 > len(members) and (claim is None or -shared < claim[1][1]):
                claim = (ident, (0, -shared))
        if claim is None:
            near = [(str(n), float(d)) for n, d in cluster.get("nearest", ()) if n in known]
            if (
                near
                and near[0][1] < settings.attach
                and (len(near) < 2 or near[1][1] - near[0][1] >= settings.doubt)
            ):
                claim = (near[0][0], (1, near[0][1]))
        if claim is not None:
            claims.setdefault(claim[0], []).append((claim[1], rank))
    taken: dict[int, str] = {}
    doubtful: set[str] = set()
    for ident, found in claims.items():
        found.sort()
        taken[found[0][1]] = ident
        if len(found) > 1 and ident in decided:
            doubtful.add(ident)
    matches = [
        Match(rank, taken.get(rank), taken.get(rank) in doubtful) for rank in range(len(clusters))
    ]
    matches += [Match(-1, ident, True) for ident in sorted(decided) if ident not in claims]
    return matches


def representatives(cluster: dict, readable: set[str], count: int) -> tuple[str, ...]:
    """The ids of the clips closest to the centre, one per media item first, drawn from the
    readable media items only."""
    ranked = sorted(
        (float(d), clip)
        for clip, d in zip(cluster.get("clips", ()), cluster.get("distances", ()), strict=False)
        if str(parse_clip_id(clip)[0]) in readable
    )
    chosen: list[str] = []
    seen: set[str] = set()
    for _, clip in ranked:
        media_item = str(parse_clip_id(clip)[0])
        if media_item not in seen:
            seen.add(media_item)
            chosen.append(clip)
    chosen += [clip for _, clip in ranked if clip not in chosen]
    return tuple(chosen[:count])


# -- the run -----------------------------------------------------------------------------------


def _unnamed_refs(project: Project, config: MediaConfig, dub: str) -> list[MediaItemRef]:
    from fullcast.media.subtitles import read_cues
    from fullcast.scout import units as heard

    found = []
    for ref in config.refs(dub):
        try:
            mode = heard.source_mode(config.source(ref.source), read_cues(project, ref))
        except ValueError:
            continue
        if mode in (heard.UNNAMED_CUES, heard.HEARD):
            found.append(ref)
    return found


def _voice_clips(
    project: Project, config: MediaConfig, refs: list[MediaItemRef]
) -> tuple[list[VoiceClip], list[VoiceClip], dict[str, float]]:
    """One clip per unit (its first): long enough to be grouped, or loose; their seconds."""
    grouped, loose, seconds = [], [], {}
    shortest = config.groups.min_unit_seconds
    for ref in refs:
        units = {u.id for u in units_of(project, config, ref)}
        seen: set[str] = set()
        for clip in sorted(read_clips(project, ref), key=lambda c: c.start):
            if clip.unit not in units or clip.unit in seen:
                continue
            seen.add(clip.unit)
            voice = VoiceClip(clip.id, str(embeddings_path(project, ref)), str(ref), clip.db,
                              clip.f0, clip.centroid)  # fmt: skip
            (grouped if clip.seconds >= shortest else loose).append(voice)
            seconds[clip.id] = clip.seconds
    return grouped, loose, seconds


def _ask(
    project: Project, config: MediaConfig, worker: Any, items: list[VoicesItem], hidden: bool
) -> dict[str, list[dict]]:
    """``media_voices`` in mode groups; by item id, the clusters found. A failed item stops
    the run: its text (it may cite a file) only in the details, without a volume as soon as a
    hidden media item is in the batch."""
    settings = config.clips
    outputs = {item.id: Path(item.output) for item in items}
    found = {}
    for result in worker.media_voices(
        items, other_voice=settings.other_voice, far_from_centre=settings.far_from_centre,
        centre_drop=settings.centre_drop,
    ):  # fmt: skip
        if not result.ok:
            code = result.error_code if is_label(result.error_code) else "failed"
            raise ScoutError(
                f"{code}: the worker could not group the voices (see the details)",
                result.error or "",
                code="groups",
                volume=None if hidden else guard.NO_MEDIA_ITEM_VOLUME,
                project=project,
            )
        data = json.loads(outputs[result.item].read_text(encoding="utf-8"))
        found[result.item] = list(data.get("clusters", []))
    return found


def _write_known(path: Path, known: dict[str, tuple[float, ...]]) -> str:
    atomic_write_text(path, json.dumps({k: list(v) for k, v in known.items()}) + "\n")
    return str(path)


def _group(ident: str, cluster: dict, seconds: dict[str, float], readable: set[str], count: int):
    members = [*cluster.get("clips", ()), *cluster.get("loose", ())]
    media_items: dict[str, int] = {}
    for clip in members:
        media_item = str(parse_clip_id(clip)[0])
        media_items[media_item] = media_items.get(media_item, 0) + 1
    return Group(
        id=ident,
        centre=tuple(float(v) for v in cluster["centre"]),
        clips=tuple(members),
        media_items=media_items,
        seconds=round(sum(seconds.get(c, 0.0) for c in members), 3),
        representatives=representatives(cluster, readable, count),
    )


def _new_id(project: Project) -> str:
    return f"{PREFIX}{store.next_number(project, 'group'):04d}"


def _append_note(note: str, text: str) -> str:
    return f"{note}; {text}" if note else text


def _listen(project: Project, dub: str, groups: list[Group]) -> None:
    """``build/media/dubs/<dub>/groups/<group>/``: a copy of each representative clip."""
    root = paths.dub_dir(project, dub) / LISTEN_DIR
    shutil.rmtree(root, ignore_errors=True)
    for group in groups:
        for clip in group.representatives:
            source = clip_path(project, clip)
            if source.is_file():
                target = root / group.id / f"{clip}.wav"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)


def listen_dir(project: Project, dub: str) -> Path:
    return paths.dub_dir(project, dub) / LISTEN_DIR


def run_groups(
    project: Project, config: MediaConfig, table: Table, dub: str, *, session: Any = None
) -> GroupsOutcome:
    """Units, their clips, the grouping, the identities, the lines of the new groups,
    ``recheck`` on a doubtful decided group, the split groups grouped again tighter, the
    centres kept, the listening folders, then the numbers of the named groups."""
    settings = config.groups
    factory = session or prepare.default_session()
    refs = _unnamed_refs(project, config, dub)
    make_unit_clips(project, config, dub, refs, session=factory)
    grouped, loose, seconds = _voice_clips(project, config, refs)
    if not grouped:
        return GroupsOutcome(0, 0, 0, 0, 0, len(loose))
    readable = _readable_set(project, config, dub)
    hidden = any(c.media_item not in readable for c in (*grouped, *loose))
    previous = read_groups(project, dub)
    known = {**{g.id: g.centre for g in previous}, **kept_centres(project, dub)}
    rows = {row.id: row for row in table.of_dub(dub)}
    split_ids = {i for i, r in rows.items() if i.startswith(PREFIX) and r.split == "yes"}
    decided = {
        i for i, r in rows.items() if i.startswith(PREFIX) and _decided(r) and i not in split_ids
    }
    # the pieces of each split group (their clips are among its own): identified in the split
    whole = {g.id: set(g.clips) for g in previous if g.id in split_ids}
    pieces_of = {
        ident: {
            g.id for g in previous if g.id not in split_ids and g.clips and set(g.clips) <= clips
        }
        for ident, clips in whole.items()
    }
    in_pieces = set().union(*pieces_of.values()) if pieces_of else set()
    piece_doubts: set[str] = set()
    work = paths.dub_dir(project, dub) / WORK_DIR
    # (its id, or None for a new one; the cluster; the group it is a piece of, split now)
    found: list[tuple[str | None, dict, str]] = []
    try:
        with factory(project, prepare.NO_VOLUME, outside=()) as worker:
            item = VoicesItem(
                id="groups", mode="groups", clips=tuple(grouped), loose=tuple(loose),
                output=str(work / GROUPS_NAME), known=_write_known(work / "known.json", known),
                link=settings.link, loose_link=settings.loose_link,
                min_group_units=settings.min_group_units, centre_link=settings.centre_link,
            )  # fmt: skip
            clusters = _ask(project, config, worker, [item], hidden)["groups"]
            matches = identify(clusters, known, previous, decided - in_pieces, settings)
            again = [(m.group, clusters[m.cluster]) for m in matches
                     if m.cluster >= 0 and m.group in split_ids]  # fmt: skip
            found += [(m.group, clusters[m.cluster], "") for m in matches
                      if m.cluster >= 0 and m.group not in split_ids]  # fmt: skip
            if again:
                rest = {k: v for k, v in known.items() if k not in split_ids}
                by_id = {c.id: c for c in (*grouped, *loose)}
                items = [
                    VoicesItem(
                        id=ident,
                        mode="groups",
                        clips=tuple(by_id[c] for c in cluster["clips"]),
                        loose=tuple(by_id[c] for c in cluster.get("loose", ())),
                        output=str(work / f"{ident}.json"),
                        known=_write_known(work / "known-split.json", rest),
                        link=settings.link * settings.split_tighten,
                        loose_link=settings.loose_link,
                        min_group_units=settings.min_group_units,
                        centre_link=settings.centre_link * settings.split_tighten,
                    )  # fmt: skip
                    for ident, cluster in again
                ]
                pieces = _ask(project, config, worker, items, hidden)
                for ident, _ in again:
                    parts = pieces[ident]
                    if rows[ident].use == "yes":  # split now: every piece takes a new number
                        found += [(None, part, ident) for part in parts]
                    else:
                        before = [g for g in previous if g.id not in split_ids]
                        own = decided & pieces_of.get(ident, set())
                        ids = identify(parts, rest, before, own, settings)
                        found += [(m.group, parts[m.cluster], "") for m in ids if m.cluster >= 0]
                        piece_doubts |= {m.group for m in ids if m.doubtful and m.group}
    except WorkerError as exc:
        refs_seen = sorted({parse_clip_id(c.id)[0] for c in (*grouped, *loose)}, key=str)
        raise guard.batch_error(project, config, refs_seen, exc) from None
    placed = set().union(*(_members(c) for _, c, _ in found))
    for ident, cluster in again:
        if not pieces[ident]:  # nothing to replace it: its units stay with it
            placed |= _members(cluster)
    # a split group first, with all its clips: its pieces, after it, hold its units
    groups = [_group(i, c, seconds, readable, settings.representatives) for i, c in again]
    split_into: dict[str, list[str]] = {}
    new = kept = 0
    for ident, cluster, piece_of in found:
        if ident is None:
            ident = _new_id(project)
            new += 1
            table = table.with_row(Row(id=ident, dub=dub, speaker=ident))
            if piece_of:
                split_into.setdefault(piece_of, []).append(ident)
        else:
            kept += 1
        groups.append(_group(ident, cluster, seconds, readable, settings.representatives))
    doubtful = {m.group for m in matches if m.doubtful and m.group} | piece_doubts
    split_found = {ident for ident, _ in again}
    for ident, pieces in pieces_of.items():  # a split group found nowhere: its pieces neither
        if ident not in split_found:
            doubtful |= (decided & pieces) - {m.group for m in matches if m.cluster >= 0}
    for ident in sorted(doubtful):
        row = table.row(ident)
        if row.recheck != "yes":
            table = table.with_row(replace(row, recheck="yes"))
    for ident, pieces in split_into.items():
        row = table.row(ident)
        note = _append_note(row.note, "split into " + ", ".join(pieces))
        table = table.with_row(replace(row, use="no", note=note))
    table = save_table(project, config, table, expect=table.stamp)
    write_groups(project, dub, groups)
    save_centres(project, config, table, dub, groups)
    shown = [g for g in groups if g.id not in split_ids]
    _listen(project, dub, shown)
    _measure_named(project, config, table, dub, factory)
    left_out = sum(c.id not in placed for c in (*grouped, *loose))
    return GroupsOutcome(len(shown), new, kept, len(doubtful), len(split_into), left_out)


def named_rows(table: Table, dub: str) -> list[Row]:
    """The group lines named (``label`` or ``voice``), used, not ``same_as`` another, not to be
    listened to again; and the lines a group is ``same_as``."""
    rows = table.of_dub(dub)
    found = [
        r for r in rows
        if r.id.startswith(PREFIX) and (r.label or r.voice) and r.use == "yes"
        and not r.same_as and r.recheck != "yes"
    ]  # fmt: skip
    targets = {r.same_as for r in rows if r.id.startswith(PREFIX) and r.same_as}
    found += [r for r in rows if r.id in targets and r not in found]
    return found


def _measure_named(
    project: Project, config: MediaConfig, table: Table, dub: str, factory: Any
) -> None:
    from fullcast.scout.rows import measure_rows

    chosen = named_rows(table, dub)
    if chosen:
        measure_rows(project, config, table, chosen, session=factory)
