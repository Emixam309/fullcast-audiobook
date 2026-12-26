"""The training set of a voice (skills/reference/media.md, "Training set"): the clean clips of its
lines, of one dub group, from the media items admitted for the destination only, with their text.

Written under ``voices/<voice>/lora/dataset/`` (``voices/<voice>/volNN/lora/dataset/`` for a
volume): ``train.jsonl`` and ``val.jsonl``, one object per line (``audio``, a path from the
work's root, ``text`` and ``duration`` in seconds: the form the official training code reads),
and ``dataset.json``, what the set was made from.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.casting.prepare import file_sha, slug
from fullcast.media import guard
from fullcast.media.boundary import is_admitted
from fullcast.scout.candidates import BLOCKING, clips_of_row, is_clean, voice_is_timbre_only
from fullcast.scout.clips import ClipText, clip_path, read_texts
from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import find_proposal, load_proposal
from fullcast.scout.recordings import holds, select
from fullcast.scout.rows import RowClip
from fullcast.scout.speakers import Table
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.media.config import MediaConfig
    from fullcast.project import Project

FORMAT = 1
DATASET_DIR = "dataset"
INFO_NAME = "dataset.json"
TRAIN_NAME = "train.jsonl"
VALIDATION_NAME = "val.jsonl"


@dataclass(frozen=True)
class DatasetInfo:
    path: Path
    voice: str
    dub: str
    volume: str | None
    train: int
    validation: int
    train_seconds: float
    validation_seconds: float
    digest: str
    recording: str = ""  # the one the set keeps to; empty when nothing is measured
    recordings: dict[str, float] = field(default_factory=dict)  # seconds each would give


def lora_dir(project: Project, voice: str, volume: str | None) -> Path:
    base = project.root / "voices" / slug(voice)
    return (base if volume is None else base / volume) / "lora"


def dataset_digest(entries: list[tuple[str, str]]) -> str:
    """The sha256 of the sorted pairs (sha256 of the clip, text)."""
    digest = hashlib.sha256()
    for sha, text in sorted(entries):
        digest.update(f"{sha}\t{text}\n".encode())
    return digest.hexdigest()


def read_dataset(folder: Path) -> DatasetInfo:
    """``folder``: the ``dataset/`` folder of a set."""
    data = json.loads((folder / INFO_NAME).read_text(encoding="utf-8"))
    return DatasetInfo(
        path=folder,
        voice=data["voice"],
        dub=data["dub"],
        volume=data.get("volume"),
        train=data["train"],
        validation=data["validation"],
        train_seconds=data["train_seconds"],
        validation_seconds=data["validation_seconds"],
        digest=data["digest"],
        recording=data.get("recording", ""),
        recordings=data.get("recordings", {}),
    )


def verify_dataset(project: Project, folder: Path) -> list[str]:
    """The ids of the clips of the set whose file is missing or changed since."""
    data = json.loads((folder / INFO_NAME).read_text(encoding="utf-8"))
    changed = []
    for ident, sha in data["clips"].items():
        path = clip_path(project, ident)
        if not path.is_file() or file_sha(path) != sha:
            changed.append(ident)
    return changed


def _text(texts: dict[str, ClipText], clip_id: str) -> str:
    found = texts.get(clip_id)
    return " ".join(((found.text or found.heard) if found else "").split())


def _jsonl(project: Project, items: list[tuple[RowClip, str]]) -> str:
    lines = []
    for found, text in items:
        audio = clip_path(project, found.clip.id).relative_to(project.root).as_posix()
        record = {"audio": audio, "text": text, "duration": round(found.clip.seconds, 3)}
        lines.append(json.dumps(record, ensure_ascii=False) + "\n")
    return "".join(lines)


def build_dataset(
    project: Project,
    config: MediaConfig,
    table: Table,
    voice: str,
    *,
    volume: str | None = None,
    recording: str | None = None,
) -> DatasetInfo:
    """The clean clips with a text of the voice's lines, of one dub group (the proposal's for
    this destination) and one recording (``recordings.select``), from the media items admitted for
    ``volume`` (None: the common part)."""
    settings = config.lora
    lines = [r for r in table.of_voice(voice, volume) if r.use == "yes"]
    if not lines:
        raise ScoutError("no line of that voice in media/speakers.tsv", code="voice_without_row")
    path = find_proposal(project, voice, volume)
    proposal = load_proposal(path) if path is not None else None
    if voice_is_timbre_only(project, voice, volume):
        raise ScoutError(
            "a voice in timbre only has no text to train on", code="dataset_needs_text"
        )
    dubs = list(dict.fromkeys(r.dub for r in lines))
    if proposal is not None:
        dub = proposal.dub
    elif len(dubs) == 1:
        dub = dubs[0]
    else:
        raise ScoutError(
            "the voice's lines are of two dub groups: write its proposal first "
            "(fullcast scout draft), its dub group is the set's",
            code="two_dubs",
        )
    used = [r for r in lines if r.dub == dub]
    seen: dict[str, RowClip] = {}
    for row in used:
        for found in clips_of_row(project, config, table, row):
            if found.clip.id not in seen and is_admitted(project, config, found.ref, volume):
                seen[found.clip.id] = found
    texts: dict[str, ClipText] = {}
    for ref in dict.fromkeys(c.ref for c in seen.values()):
        texts.update(read_texts(project, ref))

    def usable(found: RowClip) -> bool:
        return (
            is_clean(found.flags)
            and bool(_text(texts, found.clip.id))
            and found.clip.seconds >= settings.min_clip_seconds
            and clip_path(project, found.clip.id).is_file()
        )

    selection = select(project, config, [seen[i] for i in sorted(seen)], recording, usable)
    if selection.empty:
        raise selection.refusal(project)
    items = [(found, _text(texts, found.clip.id)) for found in selection.clips if usable(found)]
    seconds = sum(found.clip.seconds for found, _ in items)
    if len(items) < settings.min_clips or seconds < settings.min_seconds:
        kept_to = bool(selection.recording)
        raise ScoutError(
            "too little for a training set: {count} clean clips, {seconds} s; at least "
            "{min_clips} clips and {min_seconds} s are needed ([lora] min_clips, min_seconds)",
            {"recording": selection.recording, "seconds": holds(selection.seconds)}
            if kept_to
            else None,
            code="dataset_too_small",
            volume=guard.NO_MEDIA_ITEM_VOLUME if kept_to else None,
            project=project if kept_to else None,
            count=len(items),
            seconds=round(seconds, 1),
            min_clips=settings.min_clips,
            min_seconds=settings.min_seconds,
        )
    given = {name: value for name, value in selection.seconds.items() if name}
    measured = (
        {"recording": selection.recording, "recordings": given} if selection.recording else {}
    )
    every = max(1, round(1 / settings.validation_share)) if settings.validation_share else 0
    validation = [x for i, x in enumerate(items) if every and i % every == 0]
    train = [x for i, x in enumerate(items) if not (every and i % every == 0)]
    folder = lora_dir(project, voice, volume) / DATASET_DIR
    digest = dataset_digest([(found.clip.sha256, text) for found, text in items])
    train_seconds = round(sum(f.clip.seconds for f, _ in train), 3)
    validation_seconds = round(sum(f.clip.seconds for f, _ in validation), 3)
    record = {
        "format": FORMAT,
        "voice": voice,
        "dub": dub,
        **({"volume": volume} if volume is not None else {}),
        "rows": [r.id for r in used],
        **measured,
        "train": len(train),
        "validation": len(validation),
        "train_seconds": train_seconds,
        "validation_seconds": validation_seconds,
        "thresholds": {
            "blocking_flags": list(BLOCKING),
            "min_clip_seconds": settings.min_clip_seconds,
            "min_clips": settings.min_clips,
            "min_seconds": settings.min_seconds,
            "validation_share": settings.validation_share,
        },
        "digest": digest,
        "clips": {found.clip.id: found.clip.sha256 for found, _ in items},
    }
    atomic_write_text(folder / TRAIN_NAME, _jsonl(project, train))
    atomic_write_text(folder / VALIDATION_NAME, _jsonl(project, validation))
    atomic_write_text(folder / INFO_NAME, json.dumps(record, ensure_ascii=False, indent=1) + "\n")
    return DatasetInfo(
        folder, voice, dub, volume, len(train), len(validation), train_seconds,
        validation_seconds, digest, selection.recording, given,
    )  # fmt: skip
