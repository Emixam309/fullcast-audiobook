"""The tool's draft of a voice's ordinary tone (skills/reference/media.md, "Drafts"): clean clips of
a ``low`` or ``mid`` register, from the media items admitted for the destination only, taken closest
to the voice's centre first until the target length, then given back in story order; written in the
voice's proposal, which the agent then edits.

A key already proposed is kept unless ``replace``: the proposal is the owner's and the agent's
file. A hidden proposal (a volume not read, or a voice ``cast show`` would not name) is created
in the hidden store under ``prop-NNNN.json``.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.casting.prepare import ends_sentence
from fullcast.media.boundary import is_admitted
from fullcast.media.config import MediaConfig, ReferenceSettings
from fullcast.scout.candidates import clips_of_row, is_clean, voice_is_timbre_only
from fullcast.scout.clips import ClipText, read_texts
from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import (
    Part,
    Proposal,
    RefProposal,
    find_proposal,
    is_hidden_proposal,
    load_proposal,
    new_proposal_path,
    save_proposal,
)
from fullcast.scout.recordings import Lookup, Selection, select
from fullcast.scout.rows import RowClip
from fullcast.scout.speakers import Table

if TYPE_CHECKING:
    from fullcast.languages import Language
    from fullcast.project import Project

DRAFT_LEVELS = ("low", "mid")
WHY = "tool draft: the clean low or mid clips closest to the voice's centre, in story order"
WORD = re.compile(r"\w{2,}")  # a real word, as the clip's text counts them
_TARGET = re.compile(r"\s*(\d+(?:\.\d*)?)\s*-\s*(\d+(?:\.\d*)?)\s*")


def parse_target(text: str) -> tuple[float, float]:
    """``MIN-MAX`` in seconds (``8-12``, ``7.5-10``): the length aimed at by one draft. Refused
    with ``bad_target`` when it is not two numbers, or when the range is empty, inverted or not
    positive; no other bound."""
    found = _TARGET.fullmatch(text)
    low, high = (float(found[1]), float(found[2])) if found else (0.0, 0.0)
    if not found or low <= 0 or high <= low:
        raise ScoutError(
            "--target-seconds takes MIN-MAX in seconds, MIN above 0 and below MAX, such as 8-12",
            {"target": text},
            code="bad_target",
        )
    return low, high


@dataclass(frozen=True)
class Drafted:
    path: Path
    proposal: Proposal
    written: tuple[str, ...]
    kept: tuple[str, ...]
    hidden: bool
    unmeasured: int = 0  # clean clips with no distance to the voice's centre
    selection: Selection | None = None  # the recording drafted from; None: nothing drafted


def _text(texts: dict[str, ClipText], clip_id: str) -> str:
    found = texts.get(clip_id)
    return (found.text or found.heard) if found else ""


def fits_draft(
    found: RowClip, text: str, settings: ReferenceSettings, *, timbre_only: bool
) -> bool:
    """A clip of ``draft_clip_seconds`` whose text has ``draft_min_words`` real words (any text
    in timbre only)."""
    low, high = settings.draft_clip_seconds
    if not low <= found.clip.seconds <= high:
        return False
    return timbre_only or len(WORD.findall(text)) >= settings.draft_min_words


def _closest_first(clips: list[RowClip]) -> list[int]:
    """The ranks of ``clips``, closest to the voice's centre first; a tie, or no distance
    (after the others), keeps the order received."""
    return sorted(
        range(len(clips)),
        key=lambda i: (math.isnan(clips[i].distance), 0.0 if math.isnan(clips[i].distance)
                       else clips[i].distance, i),
    )  # fmt: skip


def draft_parts(
    clips: list[RowClip],
    texts: dict[str, ClipText],
    language: Language,
    *,
    target: tuple[float, float],
    gap: float,
    timbre_only: bool,
) -> tuple[Part, ...]:
    """Clean ``low`` or ``mid`` clips received in story order, taken closest to the voice's
    centre first until the low end of ``target`` is reached without passing its high end
    (``gap`` counted between two parts), then given back in story order; the last part ends a
    sentence (otherwise the draft steps back to one that does). In timbre only,
    ``text_unsure`` sets nothing aside and the sentence rule does not apply."""
    low, high = target
    taken: list[int] = []
    total = 0.0
    for rank in _closest_first(clips):
        found = clips[rank]
        if found.level not in DRAFT_LEVELS or not is_clean(found.flags, timbre_only=timbre_only):
            continue
        if not timbre_only and not _text(texts, found.clip.id).strip():
            continue
        added = found.clip.seconds + (gap if taken else 0.0)
        if total + added > high:
            continue
        taken.append(rank)
        total += added
        if total >= low:
            break
    chosen = [clips[rank] for rank in sorted(taken)]
    if not timbre_only:
        while chosen and not ends_sentence(_text(texts, chosen[-1].clip.id), language):
            chosen.pop()
    return tuple(
        Part(c.clip.id, (c.clip.start, round(c.clip.start + c.clip.seconds, 3))) for c in chosen
    )


def _story_order(config: MediaConfig, dub: str, clips: list[RowClip]) -> list[RowClip]:
    """By the rank of the media item in ``media.toml`` (sources in their order), then by start."""
    rank = {ref: i for i, ref in enumerate(config.refs(dub))}
    return sorted(clips, key=lambda c: (rank.get(c.ref, len(rank)), c.clip.start, c.clip.id))


def draft(
    project: Project,
    config: MediaConfig,
    table: Table,
    voice: str,
    *,
    key: str = "calm",
    volume: str | None = None,
    replace: bool = False,
    target: tuple[float, float] | None = None,
    recording: str | None = None,
) -> Drafted:
    """Open the proposal of ``(voice, volume)`` or create it, and draft ``key`` from the clips of
    one recording (``recordings.select``) of the media items admitted for that destination; only
    absent keys are written, unless ``replace``."""
    from fullcast.casting.commands import showable_voices
    from fullcast.languages import get_language

    lines = [r for r in table.of_voice(voice, volume) if r.use == "yes"]
    if not lines:
        raise ScoutError("no line of that voice in media/speakers.tsv", code="voice_without_row")
    hidden = is_hidden_proposal(project, voice, volume, showable_voices(project))
    path = find_proposal(project, voice, volume)
    existing = load_proposal(path) if path is not None else None
    dubs = list(dict.fromkeys(r.dub for r in lines))
    dub = existing.dub if existing is not None and existing.dub in dubs else dubs[0]
    if existing is not None and any(m.dub != dub for m in existing.made.values()):
        raise ScoutError(
            "the voice's clips are of another dub group than the keys already made: start a "
            "new proposal",
            code="two_dubs",
        )
    timbre_only = (
        existing.timbre_only
        if existing is not None
        else voice_is_timbre_only(project, voice, volume)
    )
    proposal = existing or Proposal(voice, dub, volume, timbre_only)
    if recording is not None:
        Lookup(project, config).check(recording)
    selection = None
    if key in proposal.refs and not replace:
        written, kept, unmeasured = (), (key,), 0
    else:
        seen: dict[str, RowClip] = {}
        for row in (r for r in lines if r.dub == dub):
            for found in clips_of_row(project, config, table, row):
                if found.clip.id not in seen and is_admitted(project, config, found.ref, volume):
                    seen[found.clip.id] = found
        ordered = _story_order(config, dub, list(seen.values()))
        texts: dict[str, ClipText] = {}
        for ref in dict.fromkeys(c.ref for c in ordered):
            texts.update(read_texts(project, ref))
        settings = config.reference
        selection = select(
            project, config, ordered, recording,
            lambda c: is_clean(c.flags, timbre_only=timbre_only),
        )  # fmt: skip
        if selection.empty:
            raise selection.refusal(project)
        ordered = [
            c for c in selection.clips
            if fits_draft(c, _text(texts, c.clip.id), settings, timbre_only=timbre_only)
        ]  # fmt: skip
        unmeasured = sum(
            math.isnan(c.distance) for c in ordered
            if is_clean(c.flags, timbre_only=timbre_only)
        )  # fmt: skip
        parts = draft_parts(
            ordered, texts, get_language(project.language),
            target=target or settings.target_seconds, gap=settings.gap,
            timbre_only=timbre_only,
        )  # fmt: skip
        if parts:
            refs = {**proposal.refs, key: RefProposal(parts, WHY)}
            proposal = dataclasses.replace(proposal, dub=dub, refs=refs)
            written, kept = (key,), ()
        else:
            written, kept = (), tuple(k for k in (key,) if k in proposal.refs)
    if path is None:
        path = new_proposal_path(project, voice, volume, hidden=hidden)
        save_proposal(path, proposal)
    elif written:
        save_proposal(path, proposal)
    return Drafted(path, proposal, written, kept, hidden, unmeasured, selection)
