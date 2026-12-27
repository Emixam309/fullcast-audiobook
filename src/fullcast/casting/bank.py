"""The voice bank: voices kept outside every work, for the next one.

One folder per machine (``machine.bank_folder``), one folder per entry in it, which holds one
voice: ``entry.json``, with the transcripts, and a sound ``ref-NN.<suffix>`` for each reference
key. The format: skills/reference/formats.md, section 17.

Everything is copied, into the bank and out of it: a work stays whole when it moves, and an
entry survives the work it came from. An entry is never changed once written: a voice whose
content changed makes another one (its id ends with a digest of its content).

**The reading boundary.** An entry of a voice past ``read_up_to`` is ``unread``: it was given a
label by hand, and keeps no name of the work's story. What is shown of it (``public``) leaves
out its transcripts, and its keys that are not a common emotion or register.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from fullcast import filememo, machine
from fullcast.annotation.model import FAMILIES, NARRATOR
from fullcast.casting.cast import CAST_FILE, Cast, check_cast_file, written_voices
from fullcast.casting.cast_edit import edit_cast, ref_users, voice_entry, withdraw_approvals_of
from fullcast.casting.cast_file import REGISTER_PREFIX
from fullcast.casting.errors import CastingError
from fullcast.casting.prepare import (
    PrepareError,
    file_sha,
    record_path,
    reference_record,
    slug,
)
from fullcast.languages.registry import LANGUAGES
from fullcast.spoilers import FullcastError, atomic_write_text, replace_file, volume_number
from fullcast.ui.files import wav_seconds

ENTRY_FILE = "entry.json"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
# what an entry keeps of the checks of ``cast add``: its measures and its warnings, nothing of
# the recording, the media item or the volume it was made for
_CHECKS = ("sha256", "date", "seconds", "tail_db", "halves_distance", "errors", "warnings",
           "transcript")  # fmt: skip


class BankError(FullcastError):
    """The voice bank cannot do what was asked."""


@dataclass(frozen=True)
class BankRef:
    """A reference of an entry: its ``key``, its sound, its transcript (None: timbre only), its
    length when the file says it, and the ``check`` of ``cast add`` when it had one."""

    key: str
    path: Path
    text: str | None
    seconds: float | None
    check: dict[str, Any] | None = None


@dataclass(frozen=True)
class Entry:
    """A voice of the bank. ``voice`` is its name in the ``work`` it came from, None when it
    was past the reading boundary (``unread``)."""

    id: str
    folder: Path
    label: str
    description: str
    language: str
    timbre_only: bool
    lora: bool
    rights: str
    digest: str
    work: str
    voice: str | None
    date: str
    refs: tuple[BankRef, ...]

    @property
    def unread(self) -> bool:
        return self.voice is None

    @property
    def seconds(self) -> float | None:
        """The length of its sounds together, None when no file says it."""
        return round(sum(ref.seconds or 0.0 for ref in self.refs), 1) or None

    def shown_key(self, ref: BankRef) -> str:
        """The key as it may be shown: one of the work's own could tell something of a story
        not read yet, and is replaced by the name of its file."""
        common = ref.key in FAMILIES or ref.key.startswith(REGISTER_PREFIX)
        return ref.key if common or not self.unread else ref.path.stem

    def shown_text(self, ref: BankRef) -> str | None:
        return None if self.unread else ref.text

    def public(self) -> dict[str, Any]:
        """What the commands and the page show of it, its sounds apart."""
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "language": self.language,
            "keys": [self.shown_key(ref) for ref in self.refs],
            "seconds": self.seconds,
            "timbre_only": self.timbre_only,
            "lora": self.lora,
            "rights": self.rights,
            "work": self.work,
            "voice": self.voice,
            "unread": self.unread,
            "date": self.date,
        }

    def matches(self, search: str) -> bool:
        """Whether every word of ``search`` is in what is shown, accents and capitals aside."""
        shown = self.public()
        words = [shown[k] or "" for k in ("id", "label", "description", "rights", "work", "voice")]
        text = _plain(" ".join([*words, *shown["keys"]]))
        return all(word in text for word in _plain(search).split())


def _plain(text: str) -> str:
    parts = unicodedata.normalize("NFD", text)
    return "".join(c for c in parts if not unicodedata.combining(c)).casefold()


# -- reading the bank ------------------------------------------------------------------------


def bank_folder() -> Path:
    """The bank's folder; refused with what to do when none is set, or when it is not there."""
    folder = machine.bank_folder()
    if folder is None:
        raise BankError(
            "no voice bank on this machine yet: choose its folder, outside every work, with "
            "fullcast bank folder <path>"
        )
    if not folder.is_dir():
        raise BankError(
            "{path}: the folder of the voice bank is not there (a drive not connected?); to "
            "name another one: fullcast bank folder <path>",
            path=folder,
        )
    return folder


def _read_entry(folder: Path) -> Entry:
    data = json.loads((folder / ENTRY_FILE).read_text(encoding="utf-8"))
    source = data["source"]
    if data["language"] not in LANGUAGES or not data["refs"]:
        raise ValueError
    refs = []
    for key, ref in data["refs"].items():
        name = ref["file"]
        if Path(name).name != name or name in (".", ".."):  # never a file outside the entry
            raise ValueError
        refs.append(BankRef(key, folder / name, ref.get("text"), ref.get("seconds"),
                            ref.get("check")))  # fmt: skip
    return Entry(
        folder.name, folder, str(data["label"]), str(data.get("description") or ""),
        data["language"], data.get("timbre_only") is True, data.get("lora") is True,
        str(data.get("rights") or ""), str(data["digest"]), str(source["work"]),
        source.get("voice"), str(source["date"]), tuple(refs),
    )  # fmt: skip


def entries(folder: Path) -> tuple[list[Entry], int]:
    """The entries of the bank by label, and how many of its folders cannot be read as one."""
    found: list[Entry] = []
    unreadable = 0
    for child in folder.iterdir():
        if not _ID.fullmatch(child.name) or not (child / ENTRY_FILE).is_file():
            continue
        try:
            found.append(filememo.read("bank entry", child / ENTRY_FILE,
                                       lambda child=child: _read_entry(child)))  # fmt: skip
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            unreadable += 1
    return sorted(found, key=lambda e: (_plain(e.label), e.id)), unreadable


def find_entry(folder: Path, entry_id: str) -> Entry:
    for entry in entries(folder)[0]:
        if entry.id == entry_id:
            return entry
    raise BankError("no such entry in the voice bank: fullcast bank list gives their ids")


# -- into the bank ---------------------------------------------------------------------------


def is_hidden_voice(project: Any, name: str, volume: str | None) -> bool:
    """Whether the voice may not be named: the rule of ``fullcast cast show``."""
    from fullcast.casting.commands import showable_voices

    if volume is not None and project.is_restricted(volume):
        return True
    showable = showable_voices(project)
    return showable is not None and name not in showable


def _refuse_names(
    project: Any, cast: Cast, name: str, volume: str | None, texts: list[str]
) -> None:
    """The words given for a hidden voice name neither it nor a character it reads."""
    names = {name, cast.entry(name)[0]} - {NARRATOR}
    names |= {c.name for c in cast.characters.characters.values()
              if any(span.voice in names for span in c.voices)}  # fmt: skip
    for given in names:
        if re.search(rf"(?<!\w){re.escape(_plain(given))}(?!\w)", _plain(" ".join(texts))):
            raise CastingError(
                "this voice is past read_up_to, and the words given hold its name or that of a "
                "character it reads: describe how it sounds instead",
                volume=volume, project=project,
            )  # fmt: skip


def add_voice(
    project: Any,
    name: str,
    volume: str | None = None,
    *,
    label: str | None = None,
    description: str = "",
    rights: str = "",
    today: str | None = None,
) -> tuple[Entry, bool]:
    """Copy voice ``name``, as it plays now (in ``volume``), into the bank. Returns its entry,
    and whether it is a new one: the same content is kept once."""
    folder = bank_folder()
    cast = Cast.load(project, volume)
    if name not in cast.voices:
        raise CastingError(
            "no such voice in cast.json for this volume", {"voice": name},
            volume=volume, project=project,
        )  # fmt: skip
    label, description, rights = (" ".join((s or "").split()) for s in (label, description, rights))
    hidden = is_hidden_voice(project, name, volume)
    if hidden:
        if not label:
            raise CastingError(
                "this voice is past read_up_to: the bank keeps no name of it. Give it a "
                "--label that says how it sounds, never who it is",
                volume=volume, project=project,
            )  # fmt: skip
        _refuse_names(project, cast, name, volume, [label, description, rights])
    played = cast.entry(name)[1]
    if not played.refs:
        raise CastingError(
            "this voice has no reference: nothing to keep in the bank", {"voice": name},
            volume=volume, project=project,
        )  # fmt: skip
    refs: list[tuple[str, Path, str | None]] = []
    for key, relative in sorted(played.refs.items()):
        path = cast.ref_path(relative)
        beside = path.with_suffix(".txt")
        text = None
        if not played.timbre_only and beside.is_file():
            text = beside.read_text(encoding="utf-8-sig").strip()
        if not path.is_file() or not (text or played.timbre_only):
            raise CastingError(
                "a reference of this voice is missing, or has no transcript: fullcast cast check "
                "says which",
                {"voice": name, "key": key, "file": relative},
                volume=volume, project=project,
            )  # fmt: skip
        refs.append((key, path, text))
    content = [[key, file_sha(path), text] for key, path, text in refs]
    body = json.dumps([project.language, played.timbre_only, content])
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    for entry in entries(folder)[0]:
        if entry.digest == digest:
            return entry, False

    label = label or name
    target = folder / f"{slug(label)[:60].strip('-')}-{digest[:8]}"
    if target.exists():
        raise BankError(
            "{path}: this folder of the voice bank is in the way, and cannot be read as an entry",
            path=target,
        )
    source = {"work": project.title, "voice": name, "date": today or date.today().isoformat()}
    if hidden:
        source["voice"] = None
    data: dict[str, Any] = {
        "label": label, "description": description, "language": project.language,
        "timbre_only": played.timbre_only, "lora": played.lora is not None, "rights": rights,
        "digest": digest, "source": source, "refs": {},
    }  # fmt: skip
    staged = folder / f".{target.name}.part"  # never read as an entry: put in place whole
    shutil.rmtree(staged, ignore_errors=True)
    try:
        staged.mkdir()
        for number, (key, path, text) in enumerate(refs, 1):
            copy = staged / f"ref-{number:02d}{path.suffix.lower()}"
            shutil.copyfile(path, copy)
            record = reference_record(path) or {}
            seconds = wav_seconds(copy) or record.get("seconds")
            ref: dict[str, Any] = {"file": copy.name, "seconds": seconds}
            if text is not None:
                ref["text"] = text
            if record.get("sha256") == file_sha(path):
                ref["check"] = {k: record[k] for k in _CHECKS if k in record}
            data["refs"][key] = ref
        atomic_write_text(
            staged / ENTRY_FILE, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        )
        replace_file(staged, target)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    return _read_entry(target), True


# -- out of the bank -------------------------------------------------------------------------


@dataclass(frozen=True)
class Used:
    """What ``use_entry`` wrote: the files, and whether the voice plays its timbre only
    because the entry is in another language than the work (``foreign``)."""

    files: list[Path]
    timbre_only: bool
    foreign: bool


def use_entry(project: Any, entry: Entry, voice: str, volume: str | None = None) -> Used:
    """Give ``voice`` of the work the references of ``entry``, copied under ``voices/``: in the
    shared part of cast.json, or in ``volume``'s block. The voice is not approved. Refused for a
    voice that already has recordings, its own or borrowed: two people would speak in it."""
    root = Path(project.root)
    if not voice.strip() or voice != voice.strip():
        raise PrepareError("a voice needs a name, without space at either end")
    for part in [volume] if volume is not None else [None, *check_cast_file(project)]:
        there = written_voices(project, part).get(voice)
        if there is not None and (there.refs or there.same_as):
            raise PrepareError(
                "this voice already has references in cast.json, its own or borrowed (same_as): "
                "decide first what becomes of them (remove them, or give the entry to another "
                "voice)",
                codes=["voice_has_references"],
            )
    if missing := sum(1 for ref in entry.refs if not ref.path.is_file()):
        raise BankError("{count} sound(s) of this entry are missing from the bank", count=missing)
    foreign = entry.language != project.language
    timbre_only = entry.timbre_only or foreign
    cast_path = root / CAST_FILE
    data = json.loads(cast_path.read_text(encoding="utf-8")) if cast_path.is_file() else {}
    known = written_voices(project, volume).get(voice)
    base = f"voices/{slug(voice)}"
    if volume is not None:
        base += f"/vol{volume_number(volume):02d}"

    refs: dict[str, str] = {}
    written: list[Path] = []

    def free(stem: str, suffix: str) -> str:
        """A name no file has and that nothing in cast.json plays: nothing is written over."""
        number = 1
        while True:
            name = f"{base}/{stem}{f'-{number}' if number > 1 else ''}"
            sound = root / f"{name}{suffix}"
            taken = [sound, sound.with_suffix(".txt"), record_path(sound)]
            if not any(p.exists() for p in taken) and not ref_users(data, name + suffix, root):
                return name + suffix
            number += 1

    def write(cast: dict[str, Any]) -> None:
        fields = voice_entry(cast, voice, volume)
        fields["refs"] = refs
        if timbre_only or (known is not None and known.timbre_only):
            fields["timbre_only"] = timbre_only
        for relative in refs.values():  # nobody heard them here: no approval holds
            withdraw_approvals_of(cast, relative, root)

    folders = [root / base, (root / base).parent]
    made = [folder for folder in folders if not folder.exists()]
    try:
        for ref in entry.refs:
            refs[ref.key] = free(slug(ref.key), ref.path.suffix)
            sound = root / refs[ref.key]
            sound.parent.mkdir(parents=True, exist_ok=True)
            written.append(sound)
            shutil.copyfile(ref.path, sound)
            if not timbre_only and ref.text:
                written.append(sound.with_suffix(".txt"))
                atomic_write_text(written[-1], ref.text)
            if ref.check:
                record = {**ref.check, "destination": volume}
                if timbre_only:
                    record.pop("transcript", None)
                written.append(record_path(sound))
                atomic_write_text(written[-1], json.dumps(record, indent=2) + "\n")
        edit_cast(project, write)
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        for folder in made:
            try:
                folder.rmdir()  # only if empty
            except OSError:
                pass
        raise
    return Used([root / relative for relative in refs.values()], timbre_only, foreign)


def remove_entry(entry: Entry) -> None:
    shutil.rmtree(entry.folder)
