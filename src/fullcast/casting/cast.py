"""The cast of one volume: cast.json (shared voices plus that volume's exceptions),
characters.json and nuances.tsv, checked and merged."""

from __future__ import annotations

import functools
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.annotation.model import NARRATOR
from fullcast.casting.bank_refs import ref_file
from fullcast.casting.cast_file import Voice, build_voices, merge, parse_block, parse_cast
from fullcast.casting.characters import Characters
from fullcast.casting.errors import Reader
from fullcast.casting.nuances import load_nuances
from fullcast.spoilers import volume_number

CAST_FILE = "cast.json"


def _read(project: Any, path: Path) -> tuple[dict[str, dict], dict[int, tuple[str, Any]]]:
    if not path.is_file():
        return {}, {}
    reader = Reader(path, project, None)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise reader.fail("not valid JSON") from None
    return parse_cast(data, reader)


def _with_block(
    project: Any, path: Path, shared: dict, block: tuple[str, Any], volume: str | None
) -> dict[str, Voice]:
    name, raw = block
    local = Reader(path, project, volume or name)
    exceptions = parse_block(local, raw, f"volumes > {name}")
    return build_voices(
        Reader(path, project, None), merge(shared, exceptions), local, set(exceptions)
    )


def check_cast_file(project: Any) -> list[str]:
    """Check the shared voices and every volume's block; return the block names.

    An error in a block is told for that block's volume (hidden past ``read_up_to``).
    """
    path = Path(project.root) / CAST_FILE
    shared, blocks = _read(project, path)
    build_voices(Reader(path, project, None), shared)
    for block in blocks.values():
        _with_block(project, path, shared, block, None)
    return [name for name, _ in blocks.values()]


def voice_names(project: Any) -> dict[str | None, set[str]]:
    """The names cast.json holds: those of the shared part (None), then those of each volume's
    block by the block's name. Story information: the caller judges what may be shown."""
    shared, blocks = _read(project, Path(project.root) / CAST_FILE)
    return {None: set(shared)} | {
        name: set(block) if isinstance(block, dict) else set() for name, block in blocks.values()
    }


def written_voices(project: Any, volume: str | None) -> dict[str, Voice]:
    """The voices as cast.json writes them for ``volume``, no recording looked at."""
    path = Path(project.root) / CAST_FILE
    shared, blocks = _read(project, path)
    number = volume_number(volume) if volume is not None else None
    # the shared part alone first, so that its errors are never told for a volume
    voices = build_voices(Reader(path, project, None), shared)
    if number in blocks:
        voices = _with_block(project, path, shared, blocks[number], volume)
    return voices


@dataclass(frozen=True)
class Cast:
    """Voices usable in ``volume`` (None: the shared part only)."""

    project: Any
    volume: str | None
    voices: Mapping[str, Voice] = field(default_factory=dict)
    characters: Characters = field(default_factory=Characters)
    nuances: Mapping[str, str] = field(default_factory=dict)
    # the voices the owner refused in this volume (``RemarkLog.refusals``): cast.json says
    # nothing of them
    refused: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # each path made once: every line of a volume asks for its reference's
    _paths: dict[str, Path] = field(default_factory=dict, init=False, compare=False, repr=False)
    _loras: dict[str, Path] = field(default_factory=dict, init=False, compare=False, repr=False)
    # what ``resolve`` found, by all it reads of a line: a volume has few different ones
    _resolved: dict[tuple, Any] = field(default_factory=dict, init=False, compare=False, repr=False)

    @classmethod
    def load(cls, project: Any, volume: str | None = None) -> Cast:
        """Read the casting files of ``project`` for ``volume``. Missing files are empty.

        Errors in the shared part are reported without a volume (hidden whenever a boundary
        is set); errors in a volume's own block are reported for that volume.
        """
        from fullcast.casting.approval import apply_records
        from fullcast.review.remarks import RemarkLog

        # an approval whose content changed is gone
        voices = apply_records(project, written_voices(project, volume))
        return cls(
            project=project,
            volume=volume,
            voices=voices,
            # both files cover every volume: their errors are never told for one volume
            characters=Characters.load(project),
            nuances=load_nuances(project),
            refused=RemarkLog(project).refusals(volume),
        )

    def voice_name(self, annotated: str) -> str | None:
        """Voice reading what the annotation gives to ``annotated`` in this volume."""
        return self.characters.voice_for(annotated, self.volume)

    def entry(self, name: str) -> tuple[str, Voice] | None:
        """The voice that carries ``name`` (a borrowed voice gives its lender), or None."""
        voice = self.voices.get(name)
        if voice is None:
            return None
        if voice.same_as is not None:
            return voice.same_as, self.voices[voice.same_as]
        return name, voice

    def ref_path(self, relative: str) -> Path:
        """The file of a reference, in the work or in the voice bank (``bank_refs``)."""
        if relative not in self._paths:
            self._paths[relative] = ref_file(self.project.root, relative)
        return self._paths[relative]

    def lora_path(self, voice: Voice) -> Path | None:
        """The LoRA folder of ``voice``, absolute (relative ones are under the project)."""
        if voice.lora is None:
            return None
        if voice.lora not in self._loras:
            given = Path(voice.lora)
            self._loras[voice.lora] = given if given.is_absolute() else self.ref_path(voice.lora)
        return self._loras[voice.lora]

    def requires_approval(self, voice: str) -> bool:
        """The narrator's voice and the voices of main or narrating characters."""
        return voice == NARRATOR or voice in self._main_voices

    @functools.cached_property
    def _main_voices(self) -> set[str]:
        return self.characters.main_voices(self.volume)
