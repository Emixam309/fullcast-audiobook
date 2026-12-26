"""Proposals (skills/reference/media.md, "Proposals"): for one voice, one dub group and one
destination (the common part or a volume), which clips each reference is made of, whole or cut, in
order, with the silence after each.

A proposal lives in ``media/proposals/<voice>.json`` (common part), in
``media/proposals/<voice>.<vol>.json`` (a volume read), or, when it is hidden (a hidden volume,
or a voice ``cast show`` would not name), in the hidden store as ``prop-NNNN.json``: that name
carries neither the voice nor the volume, which are in the file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting.prepare import slug
from fullcast.media import paths
from fullcast.media.config import parse_clip_id
from fullcast.scout import store
from fullcast.scout.clips import read_clips
from fullcast.scout.errors import ScoutError
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

FORMAT = 1
PROPOSALS_DIR = "proposals"
STORE_PATTERN = "prop-*.json"
_PROPOSAL_KEYS = {"format", "voice", "dub", "volume", "timbre_only", "refs", "made"}
_REF_KEYS = {"parts", "why"}
_PART_KEYS = {"clip", "window", "from", "to", "gap"}
_MADE_KEYS = {"dub", "date"}


@dataclass(frozen=True)
class Part:
    clip: str
    window: tuple[float, float]
    start: float | None = None  # "from": seconds into the clip
    end: float | None = None  # "to"
    gap: float | None = None  # silence before the next part


@dataclass(frozen=True)
class RefProposal:
    parts: tuple[Part, ...]
    why: str = ""


@dataclass(frozen=True)
class Made:
    dub: str
    date: str


@dataclass(frozen=True)
class Proposal:
    voice: str
    dub: str
    volume: str | None
    timbre_only: bool
    refs: dict[str, RefProposal] = field(default_factory=dict)
    made: dict[str, Made] = field(default_factory=dict)


def _bad(path: Path, what: str) -> ScoutError:
    return ScoutError(f"{{path}}: {what}", code="proposal", path=path)


def _keys(path: Path, data: Any, allowed: set[str], required: set[str]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise _bad(path, "an object was expected")
    unknown = set(data) - allowed
    if unknown:
        raise _bad(path, f"unknown key(s): {', '.join(sorted(unknown))}")
    missing = required - set(data)
    if missing:
        raise _bad(path, f"missing key(s): {', '.join(sorted(missing))}")
    return data


def _number(path: Path, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _bad(path, "a number was expected")
    return float(value)


def _part(path: Path, data: Any) -> Part:
    data = _keys(path, data, _PART_KEYS, {"clip", "window"})
    window = data["window"]
    if not isinstance(window, list) or len(window) != 2:
        raise _bad(path, "a window is [start, end]")
    if not isinstance(data["clip"], str):
        raise _bad(path, "a clip is an id")
    return Part(
        clip=data["clip"],
        window=(_number(path, window[0]) or 0.0, _number(path, window[1]) or 0.0),
        start=_number(path, data.get("from")),
        end=_number(path, data.get("to")),
        gap=_number(path, data.get("gap")),
    )


def load_proposal(path: Path) -> Proposal:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ScoutError("no proposal at {path}", code="proposal", path=path) from None
    except ValueError:
        raise _bad(path, "not valid JSON") from None
    data = _keys(path, data, _PROPOSAL_KEYS, {"format", "voice", "dub"})
    if data["format"] != FORMAT:
        raise _bad(path, f"format {FORMAT} was expected")
    refs = {}
    for key, ref in _keys(path, data.get("refs", {}), set(data.get("refs", {})), set()).items():
        ref = _keys(path, ref, _REF_KEYS, {"parts"})
        refs[key] = RefProposal(
            tuple(_part(path, p) for p in ref["parts"]), str(ref.get("why", ""))
        )
    made = {}
    for key, value in _keys(path, data.get("made", {}), set(data.get("made", {})), set()).items():
        value = _keys(path, value, _MADE_KEYS, _MADE_KEYS)
        made[key] = Made(str(value["dub"]), str(value["date"]))
    return Proposal(
        voice=str(data["voice"]),
        dub=str(data["dub"]),
        volume=data.get("volume") or None,
        timbre_only=bool(data.get("timbre_only", False)),
        refs=refs,
        made=made,
    )


def _part_json(part: Part) -> dict[str, Any]:
    data: dict[str, Any] = {"clip": part.clip, "window": [part.window[0], part.window[1]]}
    for name, value in (("from", part.start), ("to", part.end), ("gap", part.gap)):
        if value is not None:
            data[name] = value
    return data


def proposal_json(proposal: Proposal) -> str:
    data: dict[str, Any] = {"format": FORMAT, "voice": proposal.voice, "dub": proposal.dub}
    if proposal.volume:
        data["volume"] = proposal.volume
    data["timbre_only"] = proposal.timbre_only
    data["refs"] = {
        key: {"parts": [_part_json(p) for p in ref.parts], "why": ref.why}
        for key, ref in proposal.refs.items()
    }
    data["made"] = {key: {"dub": m.dub, "date": m.date} for key, m in proposal.made.items()}
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def save_proposal(path: Path, proposal: Proposal) -> None:
    atomic_write_text(path, proposal_json(proposal))


def is_hidden_proposal(
    project: Project, voice: str, volume: str | None, shown: set[str] | None
) -> bool:
    """For a hidden volume, or for a voice not in ``shown``: the callers pass
    ``casting.commands.showable_voices`` (a voice the annotations of a volume read name is
    showable, in cast.json or not). Never without a boundary."""
    if project.read_up_to is None:
        return False
    if volume is not None and project.is_restricted(volume):
        return True
    return shown is not None and voice not in shown


def proposals_dir(project: Project) -> Path:
    return paths.media_dir(project) / PROPOSALS_DIR


def store_proposals_dir(project: Project) -> Path:
    return paths.store_dir(project) / PROPOSALS_DIR


def readable_path(project: Project, voice: str, volume: str | None) -> Path:
    name = slug(voice) if volume is None else f"{slug(voice)}.{volume}"
    return proposals_dir(project) / f"{name}.json"


def stored_proposals(project: Project) -> list[tuple[Path, Proposal]]:
    """The proposals of the hidden store, by path."""
    folder = store_proposals_dir(project)
    if not folder.is_dir():
        return []
    return [(path, load_proposal(path)) for path in sorted(folder.glob(STORE_PATTERN))]


def find_proposal(project: Project, voice: str, volume: str | None) -> Path | None:
    path = readable_path(project, voice, volume)
    if path.is_file():
        return path
    for stored, proposal in stored_proposals(project):
        if proposal.voice == voice and proposal.volume == volume:
            return stored
    return None


def new_proposal_path(project: Project, voice: str, volume: str | None, *, hidden: bool) -> Path:
    if not hidden:
        return readable_path(project, voice, volume)
    store.ensure_store(project)
    return store_proposals_dir(project) / f"prop-{store.next_number(project, 'prop'):04d}.json"


def window_of(project: Project, clip_id: str) -> tuple[float, float]:
    """The start and end of the clip in its media item, from ``clips.tsv``."""
    ref, _ = parse_clip_id(clip_id)
    for clip in read_clips(project, ref):
        if clip.id == clip_id:
            return (clip.start, round(clip.start + clip.seconds, 3))
    raise ScoutError("no such clip in clips.tsv: cut it with fullcast scout clips",
                     code="clip_unknown")  # fmt: skip
