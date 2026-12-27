"""Reading and checking ``cast.json`` (format in skills/reference/casting.md)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from fullcast.annotation.model import REGISTERS
from fullcast.casting import bank_refs
from fullcast.casting.errors import Reader
from fullcast.spoilers import volume_number

REGISTER_PREFIX = "register:"
VOICE_KEYS = ("refs", "lora", "timbre_only", "approved", "approval", "fallbacks", "same_as")
APPROVAL_KEYS = ("date", "refs", "lora")


@dataclass(frozen=True)
class Voice:
    """One voice of cast.json, after the exceptions of a volume are merged in.

    ``refs`` maps a key (a family, a nuance, a free name for ``ref=``, or
    ``register:<name>``) to a path relative to the project, or to a recording of the voice
    bank (``bank:<sound>``, ``casting.bank_refs``). A borrowed voice has only ``same_as``
    (and ``approved``).
    """

    name: str
    refs: Mapping[str, str] = field(default_factory=dict)
    lora: str | None = None
    timbre_only: bool = False
    approved: bool = False
    fallbacks: Mapping[str, str] = field(default_factory=dict)
    same_as: str | None = None
    # true when a volume's block changed the recordings (its approval is the block's own)
    block_changed: bool = False
    # what ``fullcast cast approve`` recorded: ``date``, ``refs`` (key -> content digest),
    # ``lora`` (digest or None); None for an approval written by hand
    approval: Mapping[str, Any] | None = None
    # keys whose content changed since the recorded approval (the voice is then unapproved)
    approval_stale: tuple[str, ...] = ()
    # true when the approval in force is written in a volume's block (approve it there)
    approved_in_block: bool = False


def _bad_part(part: str) -> bool:
    return part in ("", ".", "..") or part.startswith("~") or ":" in part


def _relative_path(reader: Reader, value: Any, where: str) -> str:
    text = reader.text(value, where, "a path relative to the project")
    if (
        "\\" in text
        or PurePosixPath(text).is_absolute()
        or PureWindowsPath(text).is_absolute()
        or any(_bad_part(part) for part in text.split("/"))
    ):
        raise reader.fail(
            "expected a path relative to the project: parts separated by '/', none empty, "
            "'.', '..', starting with '~' or holding ':'",
            where,
            text,
        )
    return text


def _ref_value(reader: Reader, value: Any, where: str) -> str:
    """A reference: a path relative to the project, or a recording of the voice bank."""
    if not isinstance(value, str) or not bank_refs.in_bank(value):
        return _relative_path(reader, value, where)
    if not bank_refs.is_sound_name(value.removeprefix(bank_refs.PREFIX)):
        raise reader.fail(
            "expected bank:<sound>, the name of a recording of the voice bank, as "
            "fullcast bank use writes it",
            where,
            value,
        )
    return value


def _lora_path(reader: Reader, value: Any, where: str) -> str:
    """A LoRA folder: absolute on this machine, or relative to the project like a reference."""
    text = reader.text(value, where, "a LoRA path")
    if Path(text).is_absolute():
        return text
    if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
        raise reader.fail(
            "lora: an absolute path of another kind of system (not absolute on this "
            "machine); give a path relative to the project or absolute here",
            where,
            text,
        )
    return _relative_path(reader, text, where)


def _key(reader: Reader, value: Any, where: str) -> str:
    key = reader.text(value, where, "a reference key")
    if key.startswith(REGISTER_PREFIX) and key[len(REGISTER_PREFIX) :] not in REGISTERS:
        raise reader.fail(
            f"unknown register; expected register: and one of {', '.join(REGISTERS)}", where, key
        )
    return key


def _approval(reader: Reader, value: Any, where: str) -> dict[str, Any]:
    """The record of ``cast approve``: the date and a digest of each reference approved."""
    table = reader.object(value, where)
    reader.keys(table, APPROVAL_KEYS, where, required=("date", "refs"))
    day = reader.text(table["date"], where, "a date (YYYY-MM-DD)")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise reader.fail("approval: expected a date written YYYY-MM-DD", where, day) from None
    refs = reader.object(table["refs"], f"{where} > refs")
    digests = {
        _key(reader, k, where): reader.text(v, f"{where} > refs", "a digest")
        for k, v in refs.items()
    }
    lora = table.get("lora")
    if lora is not None:
        lora = reader.text(lora, where, "a digest")
    return {"date": day, "refs": digests, "lora": lora}


def parse_block(reader: Reader, value: Any, where: str) -> dict[str, dict[str, Any]]:
    """A voice map (``voices`` or one volume's exceptions): name -> raw checked fields."""
    voices = reader.object(value, where)
    out: dict[str, dict[str, Any]] = {}
    for name, entry in voices.items():
        reader.text(name, where, "a voice name")
        spot = f"{where} > {name}"
        entry = reader.object(entry, spot)
        reader.keys(entry, VOICE_KEYS, spot)
        fields: dict[str, Any] = {}
        if "refs" in entry:
            refs = reader.object(entry["refs"], f"{spot} > refs")
            fields["refs"] = {
                _key(reader, k, spot): _ref_value(reader, v, f"{spot} > refs > {k}")
                for k, v in refs.items()
            }
        if "fallbacks" in entry:
            table = reader.object(entry["fallbacks"], f"{spot} > fallbacks")
            fields["fallbacks"] = {
                _key(reader, k, spot): _key(reader, v, spot) for k, v in table.items()
            }
        if "lora" in entry:
            fields["lora"] = _lora_path(reader, entry["lora"], f"{spot} > lora")
        for flag in ("timbre_only", "approved"):
            if flag in entry:
                fields[flag] = reader.flag(entry[flag], spot, flag)
        if "same_as" in entry:
            fields["same_as"] = reader.text(entry["same_as"], spot, "a voice name")
        if "approval" in entry:
            if entry.get("approved") is not True:
                raise reader.fail('approval: written with "approved": true only', spot)
            fields["approval"] = _approval(reader, entry["approval"], f"{spot} > approval")
        out[name] = fields
    return out


def parse_cast(data: Any, reader: Reader) -> tuple[dict[str, dict], dict[int, tuple[str, Any]]]:
    """Check the file's frame; return the shared voices and, by volume number, the name and
    raw block of each volume's exceptions (``vol5`` and ``vol05`` are one volume)."""
    top = reader.object(data, "top level")
    reader.keys(top, ("voices", "volumes"), "top level")
    shared = parse_block(reader, top.get("voices", {}), "voices")
    volumes = reader.object(top.get("volumes", {}), "volumes")
    blocks: dict[int, tuple[str, Any]] = {}
    for name, block in volumes.items():
        number = volume_number(name)
        if number is None:
            raise reader.fail("volumes: expected volume names like 'vol03'", "volumes", name)
        if number in blocks:
            raise reader.fail("volumes: two blocks name the same volume", "volumes", name)
        blocks[number] = (name, block)
    return shared, blocks


# What a person approves by listening; a volume block that changes any of them carries its own
# approval, or the voice is unapproved in that volume.
RECORDING_FIELDS = ("refs", "lora", "timbre_only", "same_as")


def merge(shared: Mapping[str, dict], exceptions: Mapping[str, dict]) -> dict[str, dict]:
    """Exceptions over the shared voices: ``refs`` and ``fallbacks`` key by key, the rest
    replaced; a ``same_as`` in a block starts the voice afresh.

    One approval rule: an approval holds in a volume only if it is written in the same part
    (shared or block) as the last change of the recordings the voice finally plays (its own,
    or its lender's). A voice whose played recordings were changed by the block and that
    the block does not approve is unapproved there, and marked ``block_changed``.
    """
    merged = {name: dict(fields) for name, fields in shared.items()}
    changed: set[str] = set()
    approved_here: set[str] = set()
    for name, fields in exceptions.items():
        if "same_as" in fields:
            merged[name] = {}
        target = merged.setdefault(name, {})
        if any(f in fields for f in RECORDING_FIELDS):
            changed.add(name)
        if "approved" in fields:
            approved_here.add(name)
            target.pop("approval", None)  # the record goes with the approval it describes
        for key, value in fields.items():
            if key in ("refs", "fallbacks"):
                target[key] = {**target.get(key, {}), **value}
            else:
                target[key] = value
    for name, fields in merged.items():
        plays = fields.get("same_as") or name
        if name in changed or plays in changed:
            fields["block_changed"] = True
            if name not in approved_here:
                fields["approved"] = False
                fields.pop("approval", None)
    for name in approved_here:
        merged[name]["approved_in_block"] = True
    return merged


def build_voices(
    reader: Reader,
    merged: Mapping[str, dict],
    local: Reader | None = None,
    local_names: Collection[str] = (),
) -> dict[str, Voice]:
    """Check what holds only once merged (borrowed voices, fallback targets); build them.

    Errors about a voice of ``local_names`` (a volume's own block) go through ``local``;
    the others through ``reader``.
    """
    voices: dict[str, Voice] = {}
    shared_reader = reader
    for name, fields in merged.items():
        reader = local if local is not None and name in local_names else shared_reader
        spot = f"voices > {name}"
        target = fields.get("same_as")
        if target is not None:
            if set(fields) - {"same_as", "approved", "approval", "block_changed",
                              "approved_in_block"}:  # fmt: skip
                raise reader.fail("a voice with same_as may only add 'approved'", spot)
            if target not in merged or target == name:
                raise reader.fail("same_as: expected another voice of cast.json", spot, target)
            if merged[target].get("same_as") is not None:
                raise reader.fail("same_as: a borrowed voice cannot be borrowed again", spot)
        refs = fields.get("refs", {})
        for key, value in fields.get("fallbacks", {}).items():
            if value not in refs:
                raise reader.fail(
                    "fallbacks: the target must be a reference key of the same voice",
                    f"{spot} > fallbacks > {key}",
                    value,
                )
        voices[name] = Voice(name=name, **fields)
    return voices
