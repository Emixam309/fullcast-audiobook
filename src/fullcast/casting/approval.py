"""Approving a voice by listening: what was approved, and when it no longer holds.

``fullcast cast approve`` writes, next to ``"approved": true``, an ``approval`` record: the
date and a digest of each reference approved (the audio, its transcript, timbre only) and
of the LoRA. When the content the voice plays differs from that record (a reference
changed, its transcript, its LoRA, a reference added or removed), the voice is unapproved
in ``Cast.load`` and ``cast check`` says what changed. An ``"approved": true`` written by
hand, without a record, holds as before.

``fullcast audition`` records the digests of what it made heard
(``build/private/auditions.json``: voice names are story information), so that
``cast approve`` can say what was approved without being listened to.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.casting.bank_refs import ref_file
from fullcast.casting.cast_file import Voice
from fullcast.casting.errors import CastingError
from fullcast.spoilers import atomic_write_text

AUDITIONS_FILE = Path("build") / "private" / "auditions.json"
LORA_KEY = "LoRA"  # how a changed LoRA is named among the changed keys


@dataclass(frozen=True)
class Content:
    """What a voice plays: a digest per reference key, and of its LoRA (None: none)."""

    refs: dict[str, str]
    lora: str | None

    def revision(self, block: bool) -> str:
        """Bind a pending confirmation to the recordings, adapter and approval scope."""
        version = json.dumps([self.refs, self.lora, block], sort_keys=True)
        return hashlib.sha256(version.encode()).hexdigest()


class VoiceChanged(Exception):
    """The pending confirmation no longer describes what would be approved."""


def _hashes(project: Any) -> Any:
    from fullcast.engine.keys import FileHashes

    return FileHashes.for_project(project)


def _path(project: Any, relative: str) -> Path:
    given = Path(relative)
    return given if given.is_absolute() else ref_file(project.root, relative)


def key_digest(project: Any, voice: Voice, key: str, hashes: Any) -> str:
    """Digest of reference ``key`` of ``voice``: its audio, transcript and timbre-only flag."""
    ref = _path(project, voice.refs[key])
    if not ref.is_file():
        return "missing"
    text = ""
    transcript = ref.with_suffix(".txt")
    if not voice.timbre_only and transcript.is_file():
        text = filememo.text(transcript).strip()
    body = json.dumps([hashes.file(ref), text, voice.timbre_only])
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def content_of(project: Any, voices: Mapping[str, Voice], name: str, hashes: Any) -> Content:
    """What voice ``name`` plays (a borrowed voice plays its lender's references)."""
    voice = voices[name]
    if voice.same_as is not None:
        voice = voices[voice.same_as]
    refs = {key: key_digest(project, voice, key, hashes) for key in sorted(voice.refs)}
    lora = None
    if voice.lora is not None:
        folder = _path(project, voice.lora)
        lora = hashes.lora(folder)[:16] if folder.is_dir() else "missing"
    return Content(refs, lora)


def changed_keys(approval: Mapping[str, Any], content: Content) -> list[str]:
    """Keys whose content differs from the record (added and removed ones included)."""
    recorded = approval.get("refs", {})
    keys = sorted(set(recorded) | set(content.refs))
    changed = [k for k in keys if recorded.get(k) != content.refs.get(k)]
    if approval.get("lora") != content.lora:
        changed.append(LORA_KEY)
    return changed


def apply_records(project: Any, voices: dict[str, Voice]) -> dict[str, Voice]:
    """Unapprove the voices whose recorded approval no longer matches what they play."""
    recorded = [n for n, v in voices.items() if v.approved and v.approval is not None]
    if not recorded:
        return voices
    hashes = _hashes(project)
    out = dict(voices)
    for name in recorded:
        changed = changed_keys(voices[name].approval, content_of(project, voices, name, hashes))
        if changed:
            out[name] = dataclasses.replace(
                voices[name], approved=False, approval_stale=tuple(changed)
            )
    hashes.save()
    return out


# -- auditions -------------------------------------------------------------------------------


def _read_auditions(project: Any) -> dict[str, Any]:
    path = Path(project.root) / AUDITIONS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"voices": {}}
    return data if isinstance(data.get("voices"), dict) else {"voices": {}}


def record_audition(project: Any, volume: str, name: str, key: str, cast: Any,
                    today: str | None = None) -> None:  # fmt: skip
    """Note that reference ``key`` of voice ``name`` was made heard (``fullcast audition``)."""
    hashes = _hashes(project)
    content = content_of(project, cast.voices, name, hashes)
    hashes.save()
    data = _read_auditions(project)
    entry = data["voices"].get(name)
    if not isinstance(entry, dict):  # an odd value read back: the record starts again
        entry = data["voices"][name] = {}
    entry[key] = {
        "digest": content.refs.get(key, "missing"),
        "date": today or date.today().isoformat(),
        "volume": volume,
    }
    path = Path(project.root) / AUDITIONS_FILE
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


# -- approve ---------------------------------------------------------------------------------


@dataclass
class Approved:
    """What ``approve_voice`` did. ``unheard``: (key, reason) of the references approved
    without being heard in their current content; ``blocks_to_approve``: volumes whose
    block changes the voice's recordings (an approval of the shared part does not hold
    there); ``part``: where the approval was written (None: the shared part)."""

    name: str
    part: str | None
    date: str
    keys: list[str]
    unheard: list[tuple[str, str]] = field(default_factory=list)
    blocks_to_approve: list[str] = field(default_factory=list)


def _blocks_changing(project: Any, name: str) -> list[str]:
    from fullcast.casting.cast import Cast, check_cast_file

    out = []
    for block in check_cast_file(project):
        voice = Cast.load(project, block).voices.get(name)
        if voice is not None and voice.block_changed and not voice.approved:
            out.append(block)
    return out


def blocks_shown(project: Any, blocks: list[str]) -> tuple[list[str], int]:
    """What may be said of ``blocks`` (``Approved.blocks_to_approve``): the volumes the owner
    has read, by name, and how many others lie past ``read_up_to`` (a count only: that a voice
    speaks with other recordings in a volume not read yet is a spoiler). The one rule of
    ``fullcast cast approve`` and of the page's Voices tab."""
    shown = [b for b in blocks if not project.is_restricted(b)]
    return shown, len(blocks) - len(shown)


def approve_voice(
    project: Any,
    name: str,
    volume: str | None = None,
    today: str | None = None,
    *,
    revision: str | None = None,
) -> Approved:
    """Approve voice ``name`` (in ``volume``'s block when given): write ``approved`` and the
    record of what it plays now in cast.json. Never refused for want of an audition: the
    result says what was not heard."""
    from fullcast.casting.cast import Cast
    from fullcast.casting.cast_edit import edit_cast, voice_entry

    cast = Cast.load(project, volume)
    if name not in cast.voices:
        raise CastingError(
            "no such voice in cast.json for this volume", {"voice": name},
            volume=volume, project=project,
        )  # fmt: skip
    hashes = _hashes(project)
    content = content_of(project, cast.voices, name, hashes)
    hashes.save()
    if revision is not None and revision != content.revision(volume is not None):
        raise VoiceChanged
    day = today or date.today().isoformat()
    heard = _read_auditions(project)["voices"].get(name)
    heard = heard if isinstance(heard, dict) else {}  # an odd value read back: none heard
    unheard = []
    for key, digest in content.refs.items():
        record = heard.get(key)
        if not isinstance(record, dict):
            unheard.append((key, "no audition"))
        elif record.get("digest") != digest:
            unheard.append((key, "changed since the audition"))
    record = {"date": day, "refs": content.refs, "lora": content.lora}

    def write(data: dict[str, Any]) -> None:
        entry = voice_entry(data, name, volume)
        entry["approved"] = True
        entry["approval"] = record

    edit_cast(project, write)
    blocks = [] if volume is not None else _blocks_changing(project, name)
    return Approved(name, volume, day, sorted(content.refs), unheard, blocks)
