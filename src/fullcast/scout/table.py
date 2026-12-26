"""From a proposal to the table of ``fullcast cast add-many`` (skills/reference/media.md, "From a
proposal to references"): one line per part, with ``part``, ``gap`` and the clip's text in a file of
its own, under ``build/private/`` (the table carries names).

Every part is judged against the proposal's destination: a part of a media item not admitted
for it is refused. A part whose clip was cut again under another id finds it again by its
window in the media item. Messages name a reference key and a part's rank, nothing of a media item.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting.prepare import Finding, ends_sentence, slug
from fullcast.media import paths
from fullcast.media.boundary import is_admitted
from fullcast.media.config import MediaConfig, parse_clip_id
from fullcast.media.errors import MediaError
from fullcast.scout.candidates import QUIET_KEYS, clips_of_row, is_clean
from fullcast.scout.clips import Clip, ClipText, clip_path, read_clips, read_texts
from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import (
    Part,
    Proposal,
    is_hidden_proposal,
    load_proposal,
    proposals_dir,
    stored_proposals,
)
from fullcast.scout.recordings import Lookup
from fullcast.scout.speakers import Table
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

TABLES_DIR = "tables"
TEXTS_DIR = "texts"
COLUMNS = ("voice", "key", "recording", "from", "to", "part", "gap", "timbre_only", "text_file")
TEXT = "_text"  # the part's text in a row, until write_table puts it in its file


@dataclass
class TableCheck:
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)
    replaced: list[tuple[str, str]] = field(default_factory=list)


def _clip_index(project: Project, clip_id: str) -> tuple[Any, list[Clip]]:
    try:
        ref, _ = parse_clip_id(clip_id)
    except MediaError:
        raise ScoutError("a part names no clip id", code="clip_unknown") from None
    return ref, read_clips(project, ref)


def resolve_clip(project: Project, config: MediaConfig, part: Part) -> tuple[str, bool]:
    """The clip of the part today, and whether it was replaced: a clip cut again under another
    id is the one of the same media item whose window overlaps the part's best, when their common
    part is at least ``clips.rematch`` of the longer of the two."""
    _, clips = _clip_index(project, part.clip)
    if any(c.id == part.clip for c in clips):
        return part.clip, False
    a, b = part.window
    best, score = None, 0.0
    for clip in clips:
        start, end = clip.start, clip.start + clip.seconds
        common = max(0.0, min(b, end) - max(a, start))
        longer = max(b - a, end - start)
        share = common / longer if longer > 0 else 0.0
        if share > score:
            best, score = clip, share
    if best is None or score < config.clips.rematch:
        raise ScoutError("a part's clip is unknown or was cut too differently since",
                         code="clip_unknown")  # fmt: skip
    return best.id, True


def _part_text(project: Project, clip: Clip, text: ClipText, part: Part) -> str:
    """The clip's text; for a part cut with ``from`` / ``to``, the words heard inside it."""
    if part.start is None and part.end is None:
        return text.text or text.heard
    ref, _ = parse_clip_id(clip.id)
    a = clip.start + (part.start or 0.0)
    b = clip.start + (clip.seconds if part.end is None else part.end)
    try:
        words = json.loads(paths.words_path(project, ref).read_text(encoding="utf-8"))["words"]
    except (FileNotFoundError, ValueError, KeyError):
        return ""
    inside = [w["text"].strip() for w in words if w["start"] >= a - 0.01 and w["end"] <= b + 0.01]
    return " ".join(w for w in inside if w)


def _other_dub_made(project: Project, proposal: Proposal, path: Path) -> bool:
    """Whether another proposal of the voice, for another destination, was made on another
    dub group."""
    folder = proposals_dir(project)
    others = (
        [(p, load_proposal(p)) for p in sorted(folder.glob("*.json"))] if folder.is_dir() else []
    )
    others += stored_proposals(project)
    return any(
        other.voice == proposal.voice
        and other.volume != proposal.volume
        and p.resolve() != path.resolve()
        and any(m.dub != proposal.dub for m in other.made.values())
        for p, other in others
    )


def check_proposal(
    project: Project, config: MediaConfig, table: Table, proposal: Proposal, path: Path
) -> TableCheck:
    from fullcast.casting.commands import showable_voices
    from fullcast.languages import get_language

    check = TableCheck()
    error, warn = check.errors.append, check.warnings.append
    hidden = is_hidden_proposal(project, proposal.voice, proposal.volume, showable_voices(project))
    if hidden and path.resolve().is_relative_to(paths.media_dir(project).resolve()):
        error(Finding("proposal_misplaced", "a hidden proposal is in media/: it belongs to "
                      "media-store/proposals/"))  # fmt: skip
        return check
    lines = [r for r in table.of_voice(proposal.voice, proposal.volume) if r.use == "yes"]
    if not lines:
        error(Finding("voice_without_row", "no line of the voice in media/speakers.tsv"))
    if any(m.dub != proposal.dub for m in proposal.made.values()):
        error(Finding("two_dubs", "the proposal's dub group is not the one its keys were made on"))
    if _other_dub_made(project, proposal, path):
        warn(Finding("other_dub_made", "another proposal of the voice was made on another dub "
                     "group"))  # fmt: skip
    levels = {
        c.clip.id: c.level for row in lines for c in clips_of_row(project, config, table, row)
    }
    language = get_language(project.language)
    settings = config.reference
    texts: dict[Any, dict[str, ClipText]] = {}
    lookup = Lookup(project, config)
    used: set[str] = set()  # the recording of each reference that keeps to one
    for key, ref in proposal.refs.items():
        if not ref.parts:
            error(Finding("bad_part", f"{key}: no part"))
            continue
        if key in QUIET_KEYS and len(ref.parts) == 1:
            warn(Finding("single_part", f"{key}: one part only; a base reference is made of "
                         "several varied clips"))  # fmt: skip
        seconds, last_level, low = 0.0, "", False
        own: set[str] = set()
        for rank, part in enumerate(ref.parts, start=1):
            where = f"{key}, part {rank}"
            last = rank == len(ref.parts)
            try:
                clip_id, replaced = resolve_clip(project, config, part)
            except ScoutError as exc:
                error(Finding(exc.code, f"{where}: {exc.template}"))
                continue
            if replaced:
                check.replaced.append((part.clip, clip_id))
            media_item, _ = parse_clip_id(clip_id)
            try:
                dub = config.source(media_item.source).dub
            except MediaError:
                dub = ""
            if dub != proposal.dub:
                error(Finding("two_dubs", f"{where}: its clip is of another dub group"))
            if not is_admitted(project, config, media_item, proposal.volume):
                error(Finding("media_item_not_admitted", f"{where}: its media item is not admitted "
                              "for the destination"))  # fmt: skip
                continue
            clip = next(c for c in read_clips(project, media_item) if c.id == clip_id)
            if found := lookup.of(media_item, clip):
                own.add(found)
            start = 0.0 if part.start is None else part.start
            end = clip.seconds if part.end is None else part.end
            if not 0.0 <= start < end <= clip.seconds + 0.001:
                error(Finding("bad_part", f"{where}: from / to outside the clip"))
            gap = settings.gap if part.gap is None and not last else part.gap
            if last and part.gap is not None:
                error(Finding("bad_part", f"{where}: the last part has no gap"))
            elif gap is not None and not settings.gap_min <= gap <= settings.gap_max:
                error(Finding("bad_part", f"{where}: gap outside {settings.gap_min:.2f}-"
                              f"{settings.gap_max:.2f} s"))  # fmt: skip
            if not is_clean(clip.flags, timbre_only=proposal.timbre_only):
                warn(Finding("part_flagged", f"{where}: its clip carries a flag"))
            seconds += (end - start) + (gap if gap and not last else 0.0)
            last_level = levels.get(clip_id, "")
            low = low or last_level == "low"
            if media_item not in texts:
                texts[media_item] = read_texts(project, media_item)
            text = ""
            if not proposal.timbre_only:
                found = texts[media_item].get(clip_id, ClipText("", "", ""))
                text = _part_text(project, clip, found, part)
                if last and not ends_sentence(text, language):
                    warn(Finding("last_part_no_sentence_end", f"{where}: its text ends on no "
                                 "sentence end; it would be refused: choose another"))  # fmt: skip
            check.rows.append({
                "voice": proposal.voice, "key": key, "recording": str(clip_path(project, clip_id)),
                "from": "" if part.start is None else f"{part.start:g}",
                "to": "" if part.end is None else f"{part.end:g}",
                "part": str(rank), "gap": "" if last else f"{gap:g}",
                "timbre_only": "yes" if proposal.timbre_only else "no", TEXT: text,
            })  # fmt: skip
        if len(own) > 1:
            error(Finding("two_recordings", f"{key}: its parts come from two recordings"))
        else:
            used |= own
        if low and last_level == "high":
            warn(Finding("mixed_levels", f"{key}: a low part in a reference that ends high"))
        low_s, high_s = settings.target_seconds
        if seconds and not low_s <= seconds <= high_s:
            warn(Finding("length_out_of_range", f"{key}: {seconds:.1f} s joined, outside "
                         f"{low_s:g}-{high_s:g} s"))  # fmt: skip
    if len(used) > 1:
        warn(Finding("other_recording", "its references come from different recordings"))
    return check


def tables_dir(project: Project) -> Path:
    return paths.private_media_dir(project) / TABLES_DIR


def _relative(path: Path, folder: Path) -> str:
    return Path(os.path.relpath(path, folder)).as_posix()


def write_table(project: Project, proposal: Proposal, check: TableCheck, out: Path | None,
                *, name: str = "proposal") -> Path:  # fmt: skip
    """The table of ``cast add-many`` (paths relative to it), by default
    ``build/private/media/tables/<name>.tsv``, and one text file per part under
    ``build/private/media/tables/texts/``; none in timbre only."""
    table = out if out is not None else tables_dir(project) / f"{name}.tsv"
    folder = table.parent
    lines = ["\t".join(COLUMNS)]
    for row in check.rows:
        cells = dict(row)
        text = cells.pop(TEXT, "")
        cells["recording"] = _relative(Path(cells["recording"]), folder)
        cells["text_file"] = ""
        if not proposal.timbre_only:
            text_path = tables_dir(project) / TEXTS_DIR / (
                f"{table.stem}-{slug(cells['key'])}-{cells['part']}.txt")  # fmt: skip
            atomic_write_text(text_path, text + "\n")
            cells["text_file"] = _relative(text_path, folder)
        lines.append("\t".join(" ".join(cells[c].split()) for c in COLUMNS))
    atomic_write_text(table, "\n".join(lines) + "\n")
    return table
