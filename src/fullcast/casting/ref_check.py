"""What ``fullcast cast check`` says about the reference recordings a volume uses.

Read on the host, without any audio library: the record ``fullcast cast add`` stored next to
each reference (``casting.prepare``), and its transcript.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.casting.prepare import Finding, ends_sentence, file_sha, reference_record
from fullcast.languages import get_language


@dataclass(frozen=True)
class RefFinding:
    """A finding about one reference used by a volume: ``level`` is ``error`` or
    ``warning``; ``voice``, ``key`` and ``path`` are story information."""

    level: str
    voice: str
    key: str
    path: str
    finding: Finding


def reference_findings(project: Any, annotations: Iterable[Any], cast: Any) -> list[RefFinding]:
    """What ``cast check`` says about the references the lines of a volume use. Read on the
    host, without any audio library: the record ``cast add`` stored next to each reference
    (missing: never measured; another content: changed since), and its transcript (it must
    end on a sentence end of the project's language)."""
    from fullcast.casting.errors import CastingError
    from fullcast.casting.resolve import resolve

    language = get_language(project.language)
    used: dict[Path, tuple[str, str, bool]] = {}
    names: set[str] = set()  # by name: a Windows path compares without case
    for annotation in annotations:
        for segment in annotation.segments:
            if segment.kind in ("break", "silent") or segment.ignore:
                continue
            try:
                resolution = resolve(segment, cast)
            except CastingError:
                continue  # told by the needs
            names.add(resolution.voice)
            used.setdefault(
                resolution.ref, (resolution.voice, resolution.key, resolution.timbre_only)
            )
    out: list[RefFinding] = []
    for path, (voice, key, timbre_only) in sorted(used.items()):
        if not path.is_file():
            continue  # a ref_file need
        shown = spoilers_path(project, path)

        def add(level: str, code: str, message: str) -> None:
            out.append(RefFinding(level, voice, key, shown, Finding(code, message)))  # noqa: B023

        record = reference_record(path)
        if record is None:
            add("warning", "not_measured",
                "never checked by fullcast cast add; listen to it (checking it with cast add "
                "--as-is rewrites it as a new file, so its lines are made again)")  # fmt: skip
        elif record.get("sha256") != file_sha(path):
            add("warning", "changed_since_measured",
                "the file changed since fullcast cast add checked it")  # fmt: skip
        else:
            for item in record.get("errors", []):
                add("error", item.get("code", "error"), item.get("message", ""))
            for item in record.get("warnings", []):
                add("warning", item.get("code", "warning"), item.get("message", ""))
        transcript = path.with_suffix(".txt")
        if not timbre_only and transcript.is_file():
            text = transcript.read_text(encoding="utf-8-sig").strip()
            if text and not ends_sentence(text, language):
                add("error", "transcript_no_sentence_end",
                    "the transcript does not end on a sentence end: a word or a sentence cut "
                    "(the model continues the end of its reference)")  # fmt: skip
            elif text[:1].islower():
                add("warning", "starts_mid_sentence", "the transcript starts lowercase")
    out += approval_findings(annotations, cast)
    out += spelling_findings(project, cast, names)
    return out


def spelling_findings(project: Any, cast: Any, names: set[str]) -> list[RefFinding]:
    """Two paths written differently in cast.json for one file (a case the disk folds),
    among the voices ``names`` of the volume, in the shared part and in the volume's block:
    approvals and cast add would otherwise treat them as two files."""
    from fullcast.casting.cast import CAST_FILE
    from fullcast.casting.cast_edit import _block_name, spellings

    try:
        raw = json.loads((Path(project.root) / CAST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []  # told by the cast's own checks
    block = _block_name(raw, cast.volume) if cast.volume else None
    blocks = raw.get("volumes", {})
    data = {
        "voices": {n: e for n, e in raw.get("voices", {}).items() if n in names},
        "volumes": {block: {n: e for n, e in blocks.get(block, {}).items() if n in names}}
        if block
        else {},
    }
    out = []
    for first, second in spellings(data, Path(project.root)):
        shown = spoilers_path(project, Path(project.root) / second)
        message = f"names the same file as {first}: write it one way"
        out.append(RefFinding("error", "", "", shown, Finding("two_spellings", message)))
    return out


def approval_findings(annotations: Iterable[Any], cast: Any) -> list[RefFinding]:
    """Voices of the volume approved without a record (``"approved": true`` written by hand,
    or by an older tool): a change of their files cannot be seen. They stay approved."""
    from fullcast.casting.audition import approve_command

    names: list[str] = []
    for annotation in annotations:
        for segment in annotation.segments:
            name = cast.voice_name(segment.voice) if segment.voice else None
            if name in cast.voices and name not in names:
                names.append(name)
    out = []
    for name in names:
        voice = cast.voices[name]
        if not voice.approved or voice.approval is not None:
            continue
        command = approve_command(
            name, cast.volume if voice.block_changed or voice.approved_in_block else None
        )
        out.append(RefFinding("warning", name, "", "", Finding(
            "approved_without_record",
            "approved without a record of what was heard: a change of its files cannot be "
            f"seen; listen, then record the approval with `{command}`",
        )))  # fmt: skip
    return out


def spoilers_path(project: Any, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return path.as_posix()
