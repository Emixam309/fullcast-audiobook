"""The voice bank: voices kept outside every work, for the next one.

One folder per machine (``machine.bank_folder``). ``sounds/`` holds every recording once, named
by its content, with its transcript and its ``cast add`` record beside it, as beside a reference
of a work. One folder per entry holds ``entry.json``: a voice, and which sound each of its keys
plays. The format: skills/reference/formats.md, section 17.

No recording is held twice: ``add_voice`` moves those of a voice into the bank, and the work reads
them there (``bank:<sound>`` in its cast.json, ``bank_refs``), as every work ``use_entry`` gives
the voice to; ``detach`` brings them back. ``works.json`` lists the works that were linked, so
that ``remove_entry`` keeps the sounds they still read.

What an entry plays is never changed once written: a voice whose content changed makes another
one (its id ends with a digest of its content). ``edit_entry`` changes its words alone.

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
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from fullcast import filememo, machine
from fullcast.annotation.model import FAMILIES, NARRATOR
from fullcast.casting import bank_refs
from fullcast.casting.bank_refs import PREFIX, SOUNDS_DIR, in_bank, is_sound_name
from fullcast.casting.cast import CAST_FILE, Cast, check_cast_file, written_voices
from fullcast.casting.cast_edit import (
    edit_cast,
    ref_users,
    voice_entry,
    withdraw_approvals_of_voice,
)
from fullcast.casting.cast_file import REGISTER_PREFIX
from fullcast.casting.errors import CastingError
from fullcast.casting.prepare import (
    PrepareError,
    file_sha,
    record_path,
    reference_record,
    slug,
    transcript_sha,
)
from fullcast.languages.registry import LANGUAGES
from fullcast.spoilers import FullcastError, atomic_write_text, replace_file, volume_number
from fullcast.ui.files import wav_seconds

ENTRY_FILE = "entry.json"
WORKS_FILE = "works.json"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
# what the bank keeps of the checks of ``cast add``: its measures and its warnings, nothing of
# the recording, the media item or the volume it was made for
_CHECKS = ("sha256", "date", "seconds", "tail_db", "halves_distance", "errors", "warnings",
           "transcript")  # fmt: skip


class BankError(FullcastError):
    """The voice bank cannot do what was asked."""


@dataclass(frozen=True)
class BankRef:
    """A reference of an entry: its ``key``, its sound in ``sounds/`` (two keys may play the same
    one), and its length when the file says it."""

    key: str
    path: Path
    seconds: float | None

    @property
    def value(self) -> str:
        """It as a cast.json that reads the bank writes it."""
        return PREFIX + self.path.name

    @property
    def text(self) -> str | None:
        """Its transcript, read beside the sound; None without one."""
        return _words(self.path)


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
        sounds = {ref.path: ref.seconds or 0.0 for ref in self.refs}
        return round(sum(sounds.values()), 1) or None

    def shown_key(self, ref: BankRef) -> str:
        """The key as it may be shown: one of the work's own could tell something of a story
        not read yet, and is replaced by its rank."""
        common = ref.key in FAMILIES or ref.key.startswith(REGISTER_PREFIX)
        if common or not self.unread:
            return ref.key
        return f"ref-{self.refs.index(ref) + 1:02d}"

    def shown_text(self, ref: BankRef) -> str | None:
        return None if self.unread or self.timbre_only else ref.text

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


def _words(sound: Path) -> str | None:
    """The transcript beside ``sound``; None without one, or without a word in it."""
    try:
        return filememo.text(sound.with_suffix(".txt")).strip() or None
    except (OSError, UnicodeDecodeError):
        return None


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
        if not is_sound_name(ref["sound"]):  # never a file outside ``sounds/``
            raise ValueError
        refs.append(BankRef(key, folder.parent / SOUNDS_DIR / ref["sound"], ref.get("seconds")))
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


def _refuse_while_produced(project: Any) -> None:
    """The files of a voice do not move under a production that reads them."""
    from fullcast.produce_state import VolumeLock

    if any(VolumeLock(project.root, v).holder_alive() for v in project.volumes()):
        raise BankError(
            "a volume of this work is being produced, and may be reading these recordings: "
            "nothing was moved; run this command again once it is done"
        )


@dataclass(frozen=True)
class Added:
    """What ``add_voice`` did: the ``entry``, whether it is a ``new`` one, how many references
    of cast.json now read the bank (``linked``) and how many files left the work
    (``removed``); ``leftovers``: those that could not be removed."""

    entry: Entry
    new: bool
    linked: int = 0
    removed: int = 0
    leftovers: tuple[Path, ...] = ()


def add_voice(
    project: Any,
    name: str,
    volume: str | None = None,
    *,
    label: str | None = None,
    description: str = "",
    rights: str = "",
    today: str | None = None,
) -> Added:
    """Move voice ``name``, as it plays now (in ``volume``), into the bank: the recordings it
    lacks, then the entry (the same content is kept once), then cast.json, where everything that
    played the files moved now reads the bank; those files leave the work last. A failure before
    that last step takes nothing from the work."""
    folder = bank_folder()
    root = Path(project.root)
    cast = Cast.load(project, volume)
    if name not in cast.voices:
        raise CastingError(
            "no such voice in cast.json for this volume", {"voice": name},
            volume=volume, project=project,
        )  # fmt: skip
    played = cast.entry(name)[1]
    if not played.refs:
        raise CastingError(
            "this voice has no reference: nothing to keep in the bank", {"voice": name},
            volume=volume, project=project,
        )  # fmt: skip
    content = []
    for key, value in sorted(played.refs.items()):
        path = cast.ref_path(value)
        text = None if played.timbre_only else _words(path)
        if not path.is_file() or not (text or played.timbre_only):
            raise CastingError(
                "a reference of this voice is missing, or has no transcript: fullcast cast check "
                "says which",
                {"voice": name, "key": key, "file": value},
                volume=volume, project=project,
            )  # fmt: skip
        content.append([key, file_sha(path), text])
    body = json.dumps([project.language, played.timbre_only, content])
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    entry = next((e for e in entries(folder)[0] if e.digest == digest), None)
    sources = {v: cast.ref_path(v) for v in played.refs.values() if not in_bank(v)}
    if entry is not None and not sources:
        return Added(entry, False)

    label, description, rights = (" ".join((s or "").split()) for s in (label, description, rights))
    hidden = is_hidden_voice(project, name, volume)
    if hidden and entry is None:
        if not label:
            raise CastingError(
                "this voice is past read_up_to: the bank keeps no name of it. Give it a "
                "--label that says how it sounds, never who it is",
                volume=volume, project=project,
            )  # fmt: skip
        _refuse_names(project, cast, name, volume, [label, description, rights])
    if sources:
        _refuse_while_produced(project)
    label = label or name
    target = folder / f"{slug(label)[:60].strip('-')}-{digest[:8]}"
    if entry is None and target.exists():
        raise BankError(
            "{path}: this folder of the voice bank is in the way, and cannot be read as an entry",
            path=target,
        )
    new = entry is None
    made: list[Path] = []
    try:
        moved = _take_sounds(project, volume, folder, sources, made)
        _register(folder, project)
        if entry is None:
            refs = {}
            for key, value in sorted(played.refs.items()):
                sound = moved.get(value) or cast.ref_path(value)
                seconds = wav_seconds(sound) or (reference_record(sound) or {}).get("seconds")
                refs[key] = {"sound": sound.name, "seconds": seconds}
            data = {
                "label": label, "description": description, "language": project.language,
                "timbre_only": played.timbre_only, "lora": played.lora is not None,
                "rights": rights, "digest": digest,
                "source": {"work": project.title, "voice": None if hidden else name,
                           "date": today or date.today().isoformat()},
                "refs": refs,
            }  # fmt: skip
            _write_entry(target, data)
            entry = _read_entry(target)
    except BaseException:
        for path in made:
            path.unlink(missing_ok=True)
        raise
    if not moved:
        return Added(entry, new)
    linked = 0

    def link(data: dict[str, Any]) -> None:
        nonlocal linked
        for value, sound in moved.items():
            for block, voice, key in ref_users(data, value, root):
                part = data["voices"] if block is None else data["volumes"][block]
                part[voice]["refs"][key] = PREFIX + sound.name
                linked += 1

    try:
        edit_cast(project, link)
    except OSError as error:
        raise BankError(
            "the voice is in the bank, but cast.json could not be changed ("
            + type(error).__name__
            + "): nothing left the work; run this command again"
        ) from None
    removed, leftovers = _remove_from_work(project, sources.values())
    return Added(entry, new, linked, removed, tuple(leftovers))


def _write_entry(target: Path, data: dict[str, Any]) -> None:
    staged = target.with_name(f".{target.name}.part")  # never read as an entry: put in place whole
    shutil.rmtree(staged, ignore_errors=True)
    try:
        staged.mkdir()
        _write_json(staged / ENTRY_FILE, data)
        replace_file(staged, target)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def _write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _copy_whole(source: Path, target: Path) -> None:
    """Copy ``source``, its times kept, to ``target``, which appears only once its content is
    the source's."""
    staged = target.with_name(target.name + ".part")
    try:
        shutil.copy2(source, staged)
        if file_sha(staged) != file_sha(source):
            raise BankError("{path}: the copy differs from its source", path=target)
        replace_file(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def _take_sounds(
    project: Any, volume: str | None, folder: Path, sources: dict[str, Path], made: list[Path]
) -> dict[str, Path]:
    """The sound of the bank for each file of ``sources`` (by its value in cast.json), copied
    with its transcript and its record when the bank lacks them; every file written is added to
    ``made``. Refused before anything is written when a recording has another transcript there."""
    out: dict[str, Path] = {}
    texts: dict[Path, str] = {}
    for value, source in sources.items():
        sha = file_sha(source)
        sound = folder / SOUNDS_DIR / f"{sha[:16]}{source.suffix.lower()}"
        if not is_sound_name(sound.name) or (sound.is_file() and file_sha(sound) != sha):
            raise CastingError(
                "a recording of this voice cannot enter the bank: its file has no usual "
                "extension, or the bank holds a damaged copy of it",
                {"file": value, "in the bank": sound.name}, volume=volume, project=project,
            )  # fmt: skip
        out[value] = sound
        text = _words(source)
        there = texts.get(sound) or (_words(sound) if sound.is_file() else None)
        if text and there and transcript_sha(text) != transcript_sha(there):
            raise CastingError(
                "a recording of this voice has another transcript in the bank, or beside another "
                "file of this voice: nothing was moved. Make both texts the same, then run this "
                "command again",
                {"file": value, "transcript": text, "sound": sound.name,
                 "other transcript": there},
                volume=volume, project=project,
            )  # fmt: skip
        if text or there:
            texts[sound] = text or there
    for value, sound in out.items():
        source = sources[value]
        sound.parent.mkdir(exist_ok=True)
        record = reference_record(source) or {}
        if _words(source) and not (sound.is_file() and _words(sound)):
            made.append(sound.with_suffix(".txt"))
            _copy_whole(source.with_suffix(".txt"), made[-1])
        if record.get("sha256") == file_sha(source) and not record_path(sound).is_file():
            made.append(record_path(sound))
            _write_json(made[-1], {k: record[k] for k in _CHECKS if k in record})
        if not sound.is_file():  # last: a sound that is there is whole
            made.append(sound)
            _copy_whole(source, sound)
    return out


def _remove_from_work(project: Any, sounds: Iterable[Path]) -> tuple[int, list[Path]]:
    """Remove files of the work that nothing in cast.json plays any more, each with its
    transcript and its record (kept when another reference shares its stem), then the folders
    this empties. Returns how many went, and those that could not."""
    root = Path(project.root)
    data = json.loads((root / CAST_FILE).read_text(encoding="utf-8"))
    left = {bank_refs.ref_file(root, value).with_suffix("") for *_, value in _refs(data)}
    removed, leftovers = 0, []
    for sound in sounds:
        beside = [] if sound.with_suffix("") in left else [sound.with_suffix(".txt"),
                                                           record_path(sound)]  # fmt: skip
        for path in (sound, *beside):
            try:
                if path.is_file():
                    path.unlink()
                    removed += 1
            except OSError:
                leftovers.append(path)
        folder = sound.parent
        while folder.is_relative_to(root) and folder not in (root, root / "voices"):
            try:
                folder.rmdir()  # only if empty
            except OSError:
                break
            folder = folder.parent
    return removed, leftovers


def edit_entry(entry: Entry, changes: dict[str, str]) -> Entry:
    """Correct the words that describe ``entry`` (``label``, ``description``, ``rights``): its
    id, its content and the digest of it stay."""
    changes = {name: " ".join(words.split()) for name, words in changes.items()}
    if changes.get("label") == "":
        raise BankError("an entry of the voice bank needs a label")
    path = entry.folder / ENTRY_FILE
    _write_json(path, {**json.loads(path.read_text(encoding="utf-8")), **changes})
    return _read_entry(entry.folder)


# -- out of the bank -------------------------------------------------------------------------


@dataclass(frozen=True)
class Used:
    """What ``use_entry`` wrote: the references by key, and whether the voice plays its timbre
    only because the entry is in another language than the work (``foreign``)."""

    refs: dict[str, str]
    timbre_only: bool
    foreign: bool


def use_entry(project: Any, entry: Entry, voice: str, volume: str | None = None) -> Used:
    """Make ``voice`` of the work read the references of ``entry`` in the bank: in the shared
    part of cast.json, or in ``volume``'s block. Nothing is copied. The voice is not approved.
    Refused for a voice that already has recordings, its own or borrowed: two people would speak
    in it."""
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
    foreign = entry.language != project.language
    timbre_only = entry.timbre_only or foreign
    if missing := sum(
        1 for ref in entry.refs if not ref.path.is_file() or not (timbre_only or ref.text)
    ):
        raise BankError(
            "{count} reference(s) of this entry have lost their sound or their transcript in the "
            "bank",
            count=missing,
        )
    known = written_voices(project, volume).get(voice)
    refs = {ref.key: ref.value for ref in entry.refs}

    def write(data: dict[str, Any]) -> None:
        fields = voice_entry(data, voice, volume)
        fields["refs"] = refs
        if timbre_only or (known is not None and known.timbre_only):
            fields["timbre_only"] = timbre_only
        withdraw_approvals_of_voice(data, voice, volume)  # nobody heard it here

    _register(entry.folder.parent, project)
    edit_cast(project, write)
    return Used(refs, timbre_only, foreign)


def _refs(data: dict[str, Any]) -> list[tuple[str | None, str, str, str]]:
    """(block or None, voice, key, value) of every reference of cast.json."""
    parts = [(None, data.get("voices", {})), *data.get("volumes", {}).items()]
    return [(block, voice, key, value) for block, part in parts for voice, fields in part.items()
            for key, value in fields.get("refs", {}).items()]  # fmt: skip


@dataclass(frozen=True)
class Detached:
    """What ``detach`` did: how many references read the work again, and the sounds written."""

    refs: int = 0
    files: list[Path] = field(default_factory=list)


def detach(project: Any, voice: str | None, volume: str | None = None) -> Detached:
    """Copy back into the work the recordings that ``voice`` (its lender, when it borrows)
    reads in the bank, wherever cast.json writes it, or in ``volume``'s block alone; None: those
    of every voice. Only the references asked for are rewritten, those of one sound to one file.
    The content is the same: approvals and takes hold. Nothing changes in the bank."""
    root = Path(project.root)
    blocks = check_cast_file(project)
    data = json.loads((root / CAST_FILE).read_text(encoding="utf-8"))
    if volume is not None:
        blocks = [b for b in blocks if volume_number(b) == volume_number(volume)]
    scope = blocks if volume is not None else [None, *blocks]
    names: dict[str | None, str] = {}  # part -> the voice whose references are played there
    for part in scope if voice is not None else ():
        found = written_voices(project, part).get(voice)
        if found is not None:
            names[part] = found.same_as or found.name
    if voice is not None and not names:
        raise CastingError(
            "no such voice in cast.json (or in the block of this volume)", {"voice": voice},
            volume=volume, project=project,
        )  # fmt: skip
    asked = [one for one in _refs(data) if in_bank(one[3]) and one[0] in scope
             and (voice is None or names.get(one[0]) == one[1])]  # fmt: skip
    if not asked:
        return Detached()
    bank_folder()
    sounds = {value: bank_refs.ref_file(root, value) for *_, value in asked}
    if missing := sum(1 for sound in sounds.values() if not sound.is_file()):
        raise BankError(
            "{count} recording(s) read from the voice bank are missing there: nothing was "
            "changed; fullcast cast check says which",
            count=missing,
        )
    targets: dict[str, str] = {}  # the sound's value -> its file in the work
    written: list[Path] = []
    made: list[Path] = []

    def free(base: str, stem: str, suffix: str) -> str:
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
        for block, name, key, value in asked:
            part = cast["voices"] if block is None else cast["volumes"][block]
            part[name]["refs"][key] = targets[value]

    try:
        for block, name, key, value in asked:
            if value in targets:
                continue
            base = f"voices/{slug(name)}"
            if block is not None:
                base += f"/vol{volume_number(block):02d}"
            source = sounds[value]
            targets[value] = free(base, slug(key), source.suffix)
            sound = root / targets[value]
            made += [f for f in (sound.parent, sound.parent.parent) if not f.exists()]
            sound.parent.mkdir(parents=True, exist_ok=True)
            for kept, file in (
                (source, sound),
                (source.with_suffix(".txt"), sound.with_suffix(".txt")),
                (record_path(source), record_path(sound)),
            ):
                if kept.is_file():
                    written.append(file)
                    _copy_whole(kept, file)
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
    return Detached(len(asked), [root / relative for relative in targets.values()])


# -- the works that read the bank, and removing an entry -------------------------------------


@dataclass(frozen=True)
class Work:
    """A work that was linked to the bank, as ``works.json`` tells it."""

    title: str
    folder: Path


def _works(folder: Path) -> list[Work]:
    path = folder / WORKS_FILE
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))["works"]
        return [Work(str(row["title"]), Path(row["folder"])) for row in rows]
    except (OSError, ValueError, KeyError, TypeError):
        raise BankError(
            "{path}: the list of the works that read the voice bank cannot be read: correct it",
            path=path,
        ) from None


def _register(folder: Path, project: Any) -> None:
    """Note that this work reads the bank, before cast.json says it."""
    here = Work(project.title, Path(project.root))
    works = _works(folder)
    if here in works:
        return
    works = [work for work in works if work.folder != here.folder] + [here]
    rows = [{"title": work.title, "folder": work.folder.as_posix()} for work in works]
    _write_json(folder / WORKS_FILE, {"works": rows})


@dataclass(frozen=True)
class Removal:
    """What removing an entry does to its sounds: those that go (``sounds``), how many stay
    because another entry names them (``shared``), and those a work still reads (``read``: the
    work, how many, and False when its cast.json cannot be read, which keeps them all).
    ``not_found``: the works listed that are no longer at their folder, and so were not asked.
    ``unreadable``: entries of the bank that cannot be read, which keep every sound."""

    sounds: list[Path]
    shared: int
    read: list[tuple[Work, int, bool]]
    not_found: list[Work]
    unreadable: int


def removal_of(entry: Entry) -> Removal:
    """What ``remove_entry`` would do now, each work of ``works.json`` asked again."""
    folder = entry.folder.parent
    others, unreadable = entries(folder)
    named = {ref.path for other in others if other.id != entry.id for ref in other.refs}
    own = {ref.path for ref in entry.refs}
    alone = own - named
    read, not_found, kept = [], [], set()
    for work in _works(folder):
        path = work.folder / CAST_FILE
        if not path.is_file():
            not_found.append(work)
            continue
        try:
            values = {value for *_, value in _refs(json.loads(path.read_text(encoding="utf-8")))}
        except (OSError, ValueError, TypeError, AttributeError):
            read.append((work, len(alone), False))
            kept |= alone
            continue
        if here := {sound for sound in alone if PREFIX + sound.name in values}:
            read.append((work, len(here), True))
            kept |= here
    going = [] if unreadable else sorted(alone - kept)
    return Removal(going, len(own & named), read, not_found, unreadable)


def remove_entry(entry: Entry, removal: Removal) -> list[Path]:
    """Remove the entry and the sounds ``removal`` names. Returns the files that could not be."""
    shutil.rmtree(entry.folder)
    leftovers = []
    for sound in removal.sounds:
        for path in (sound, sound.with_suffix(".txt"), record_path(sound)):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                leftovers.append(path)
    return leftovers
