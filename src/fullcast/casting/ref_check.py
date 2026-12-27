"""What ``fullcast cast check`` says about the reference recordings a volume uses.

Read on the host, without any audio library: the record ``fullcast cast add`` stored next to
each reference (``casting.prepare``), and its transcript.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.casting import bank_refs
from fullcast.casting.prepare import (
    Finding,
    ends_sentence,
    file_sha,
    reference_record,
    transcript_sha,
)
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


def reference_findings(
    project: Any,
    annotations: Iterable[Any],
    cast: Any,
    reads: Callable[[Any], bool] | None = None,
) -> list[RefFinding]:
    """What ``cast check`` says about the references the lines of a volume use. Read on the
    host, without any audio library: the record ``cast add`` stored next to each reference
    (missing: never measured; another content: changed since), and its transcript (it must
    end on a sentence end of the project's language). ``reads``: as ``needs.missing_needs``."""
    from fullcast.casting.errors import CastingError
    from fullcast.casting.needs import readable
    from fullcast.casting.resolve import resolve

    annotations = list(annotations)
    reads = reads or readable(cast, annotations)
    language = get_language(project.language)
    used: dict[Path, tuple[str, str, bool]] = {}
    names: set[str] = set()  # by name: a Windows path compares without case
    for annotation in annotations:
        for segment in annotation.segments:
            if not reads(segment):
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
            for part in record.get("parts", []):  # a reference made of parts: their warnings
                for item in part.get("warnings", []):
                    add("warning", item.get("code", "warning"),
                        f"part {part.get('rank')}: {item.get('message', '')}")  # fmt: skip
        if record is not None:  # the reading boundary, judged again today
            from fullcast.casting.media_item_check import past_volume_findings

            for finding in past_volume_findings(project, record, cast.volume):
                add("warning", finding.code, finding.message)
        transcript = path.with_suffix(".txt")
        checked = (record or {}).get("transcript")
        if not timbre_only and transcript.is_file() and isinstance(checked, dict):
            # a record written before transcripts were recorded has no digest: no warning
            text = filememo.text(transcript)
            if checked.get("sha256") not in (None, transcript_sha(text)):
                if bank_refs.reads_bank(project.root, path):
                    # cast add writes in the work alone: its recordings come back there first
                    todo = (
                        "it is read from the voice bank: put its words back there, or bring the "
                        "recordings back into this work with fullcast bank detach, then run "
                        "fullcast cast check again, which says how to verify it"
                    )
                else:
                    command = verify_command(project, cast, voice, key, path)
                    todo = (
                        "verify it again, which compares it with the words heard and writes it "
                        f"as it is if they match: `{command}`, run from the project folder (the "
                        "reference is then a new one: listen to it and approve its voice again)"
                    )
                add("warning", "transcript_changed_since_add",
                    "the transcript changed since fullcast cast add checked it against the "
                    f"audio (edited by hand?): {todo}")  # fmt: skip
        if not timbre_only and transcript.is_file():
            text = filememo.text(transcript).strip()
            if text and not ends_sentence(text, language):
                add("error", "transcript_no_sentence_end",
                    "the transcript does not end on a sentence end: a word or a sentence cut "
                    "(the model continues the end of its reference)")  # fmt: skip
            elif text[:1].islower():
                add("warning", "starts_mid_sentence", "the transcript starts lowercase")
    out += approval_findings(annotations, cast, reads)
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
        shown = spoilers_path(project, bank_refs.ref_file(project.root, second))
        message = f"names the same file as {first}: write it one way"
        out.append(RefFinding("error", "", "", shown, Finding("two_spellings", message)))
    return out


def approval_findings(
    annotations: Iterable[Any], cast: Any, reads: Callable[[Any], bool] | None = None
) -> list[RefFinding]:
    """Voices of the volume approved without a record (``"approved": true`` written by hand,
    or by an older tool): a change of their files cannot be seen. They stay approved."""
    from fullcast.casting.audition import approve_command
    from fullcast.casting.needs import readable

    annotations = list(annotations)
    reads = reads or readable(cast, annotations)
    names: list[str] = []
    for annotation in annotations:
        for segment in annotation.segments:
            if not reads(segment):
                continue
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


def verify_command(project: Any, cast: Any, voice: str, key: str, path: Path) -> str:
    """The ``cast add`` that checks a reference's own transcript against its own audio and
    writes it back in place: the file kept whole, at its path, in the part (shared, or the
    volume's block) that names it."""
    from fullcast.casting.cast import CAST_FILE
    from fullcast.casting.cast_edit import _block_name

    shown = spoilers_path(project, path)
    text = shown[: -len(path.suffix)] + ".txt" if path.suffix else shown + ".txt"
    in_block = False
    if cast.volume:
        try:
            raw = json.loads((Path(project.root) / CAST_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        block = _block_name(raw, cast.volume)
        refs = raw.get("volumes", {}).get(block, {}).get(voice, {}).get("refs", {})
        in_block = block is not None and key in refs

    def quoted(value: str) -> str:
        return f'"{value}"' if any(c.isspace() for c in value) else value

    parts = ["fullcast cast add", quoted(voice), quoted(key), quoted(shown), "--as-is",
             "--file", quoted(shown), "--text-file", quoted(text)]  # fmt: skip
    if in_block:
        parts += ["--volume", cast.volume]
    return " ".join(parts)


def spoilers_path(project: Any, path: Path) -> str:
    return bank_refs.shown(project.root, path)
