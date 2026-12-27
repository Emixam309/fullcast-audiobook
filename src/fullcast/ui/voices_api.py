"""The routes of the Voices tab: the voices of a volume heard, approved or refused, and an
audition launched.

- ``GET /api/volumes/<volume>/voices``: the voices that read a line of the volume, in the order
  of ``cast.json``, each with its state (refused, with the date and the owner's remark, before
  any other; approved, and when; to approve; changed since its approval; cannot be approved yet,
  and why), its references by key (a sound address and how
  long it is, the transcript, how many lines of the volume read with it, whether an audition
  made it heard as it is now, what ``cast check`` says of it), what ``cast check`` says of the
  voice, its fallbacks written in the cast, its audition examples (``build/audition/<vol>/``),
  and the open ``voice`` requests about it. Then the state of the audition the page started.
- ``POST /api/volumes/<volume>/voices/<voice>/approve`` ``{"revision", "sounds"}`` (what the
  page's players were loaded from: another pair is refused, 409 ``voice_changed``): lot 1's own
  ``approval.approve_voice``, the function ``fullcast cast approve`` calls (the same record:
  the date and the digest of what the voice plays), in the part where the approval holds for
  this volume (its block when the block changes the voice's recordings: the rule of
  ``fullcast audition``'s approve commands). Closes the owner's open refusals of the voice in
  this volume, and answers the open ``voice`` requests about it.
- ``POST /api/volumes/<volume>/voices/<voice>/refuse`` ``{"text"}``: a remark on the voice in
  ``review/remarks.jsonl`` (``RemarkLog.add_voice``), which the AI reads with ``fullcast
  remarks list``. It writes nothing in ``cast.json``: the voice is ``refused`` in this volume
  while such a remark is open (``fullcast remarks done`` closes it), and ``fullcast cast check``
  and ``fullcast produce`` stop on it. Answers the open requests too.
- ``POST /api/volumes/<volume>/audition`` ``{}`` or ``{"voices": [ids]}``: starts ``fullcast
  audition <volume> [--voices a,b]`` detached (``jobs``): every voice still to approve, or the
  ones named. Its GPU lock and queue are lot 1's own; the page refuses a second audition of the
  volume, or one while a production of it runs.

``<voice>`` is an id (``voice_id``: the first 16 hex digits of the SHA-256 of the name): a
voice name may hold spaces or brackets that no address segment takes.

**Spoilers.** A volume past ``read_up_to`` gets counts only (``volume_view``): no name, no
transcript, no sound. Approving, refusing and auditioning there are refused (403
``restricted_volume``) before anything is looked up, so that nothing tells whether a voice
exists.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.annotation.model import NARRATOR
from fullcast.casting import approval, bank_refs
from fullcast.casting.cast import CAST_FILE, Cast, written_voices
from fullcast.casting.characters import CHARACTERS_FILE
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import KINDS as NEED_KINDS
from fullcast.casting.nuances import NUANCES_FILE
from fullcast.casting.prepare import record_path, slug
from fullcast.engine.keys import LORA_WEIGHTS
from fullcast.media.config import config_path as media_config_path
from fullcast.produce_state import VolumeLock
from fullcast.project import Project
from fullcast.review.remarks import RemarkLog, usable_voice_name
from fullcast.review.requests import MAX_TEXT, RequestStore, ReviewError
from fullcast.spoilers import FullcastError, Label
from fullcast.text.chapters import CHAPTERS_FILE
from fullcast.text.lexicon import LEXICON_FILE
from fullcast.ui import facts, follow, jobs, views
from fullcast.ui.files import AUDIO_TYPES, wav_seconds
from fullcast.ui.routing import ApiError, Reply, Request, route

# the refusals of these routes: each has a sentence in the page's string table
ERROR_CODES = ("unknown_volume", "unknown_voice", "bad_body", "bad_remark", "restricted_volume",
               "cannot_approve", "voice_changed", "cast_unreadable", "already_running",
               "audition_running", "another_running", "unusable_voice_name",
               "start_failed")  # fmt: skip
STATES = ("refused", "approved", "to_approve", "changed", "blocked")
# why a voice cannot be approved yet: one of its references cannot be heard as it would be
BLOCK_CODES = ("no_reference", "ref_missing", "bank_missing", "ref_not_playable",
               "transcript_missing", "lora")  # fmt: skip
# what ``cast check`` says, by its codes: the needs (``needs.KINDS``), then what it reads of the
# references (``ref_check``: its own codes and those ``cast add`` recorded); any other code is
# ``unknown``, so that no word of lot 1's reaches the page unsaid
REF_CODES = (
    "not_measured", "changed_since_measured", "transcript_changed_since_add",
    "transcript_no_sentence_end", "starts_mid_sentence", "approved_without_record",
    "two_spellings",
    # recorded by ``cast add`` (``prepare``)
    "too_short", "short", "long", "loud_end", "end_not_silent", "end_above_room_tone",
    "room_tone_unknown", "digital_silence_end", "no_sentence_end", "end_unmarked",
    "last_word_changed", "two_voices", "nothing_heard", "text_mismatch", "no_start", "no_end",
    "part_too_short", "part_nothing_heard", "part_tight_edge", "part_text_mismatch",
    "part_other_voice", "timbre_only_mismatch",
    "media_item_past_volume", "reference_past_volume",
)  # fmt: skip
FINDING_CODES = (*NEED_KINDS, *REF_CODES, "unknown")
# the restricted views' own field names (``volume_view(fields=...)``)
FIELDS = ("states", "cast", "audition", "production", "started", *STATES)

_ID = re.compile(r"[0-9a-f]{16}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# a voice name given to ``fullcast audition --voices``: no comma (the separator), no leading
# dash (an option), no control character, no space at either end (the command strips them)
_UNSAFE = r"\x00-\x1f\x7f\x85\u2028\u2029,"
_ARGUMENT_NAME = re.compile(rf"[^{_UNSAFE}\s-][^{_UNSAFE}]{{0,199}}")
MAX_TRANSCRIPT = 2000  # characters of a transcript shown
MAX_LISTING = 4 << 20  # bytes of listen.txt read
MAX_VOICES = 500  # voices named in one audition


def voice_id(name: str) -> str:
    """The voice's id in the page's addresses."""
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


# -- what the volume's voices are ------------------------------------------------------------


@dataclass
class RefInfo:
    key: str
    path: Path
    exists: bool
    transcript: str | None
    lines: int
    heard: str  # never, current, earlier: what an audition made heard of it
    digest: str  # what it plays now (``approval.key_digest``)
    findings: list[dict[str, Any]] = field(default_factory=list)
    # the file ``fullcast audition`` copies as the reference heard: the prepared reference
    # when there is one, else the recording itself (``run_audition``)
    source: Path | None = None
    # the volume of the audition on record for it (``auditions.json``), if any
    heard_in: str | None = None
    # the newest modification time (ns) of what it plays besides its audio: its transcript
    # and its LoRA's files; an example older than that cannot have been made from them
    inputs_mtime: int | None = None
    bank: bool = False  # read from the voice bank, not from the work


@dataclass
class VoiceInfo:
    revision: str
    name: str
    lines: int
    required: bool
    state: str
    approval: dict[str, Any] | None
    changed: list[str]
    block: bool  # its approval for this volume goes in the volume's block
    scope: str | None  # where it goes: the volume (its block), None for the shared part
    same_as: str | None
    timbre_only: bool
    refs: list[RefInfo]
    findings: list[dict[str, Any]]
    blocked: list[dict[str, Any]]
    fallbacks: list[dict[str, Any]]
    refusal: dict[str, str] | None = None  # the owner's open refusal: ``at``, ``text``

    @property
    def id(self) -> str:
        return voice_id(self.name)


@dataclass
class Analysis:
    voices: list[VoiceInfo] = field(default_factory=list)
    unvoiced: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None  # the cast cannot be read: lot 1's message
    # the files read beyond the first stamp, each with its stamp before it was read
    stamps: dict[Path, tuple[int, ...] | None] = field(default_factory=dict)

    def by_id(self, ident: object) -> VoiceInfo | None:
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            return None
        return next((v for v in self.voices if v.id == ident), None)


def _code(code: object) -> str:
    return code if isinstance(code, str) and code in FINDING_CODES else "unknown"


def _transcript(path: Path) -> str | None:
    try:
        text = filememo.text(path).strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text[:MAX_TRANSCRIPT] or None


def _lora_ok(folder: Path | None) -> bool:
    return folder is None or (folder / "lora_config.json").is_file()


@dataclass
class Played:
    """What a voice of a cast plays, and where its approval stands: all that is found without
    the lines of a volume."""

    content: approval.Content
    refs: list[RefInfo]
    blocked: list[dict[str, Any]]
    state: str
    approval: dict[str, Any] | None
    paths: list[Path]  # the files it plays, looked at
    refusal: dict[str, str] | None  # the owner's open refusal in the volume: ``at``, ``text``


def played_of(cast: Cast, name: str, hashes: Any, heard: dict[str, Any],
              stamps: dict[Path, tuple[int, ...] | None]) -> Played:  # fmt: skip
    """What voice ``name`` of ``cast`` plays. ``heard``: the auditions on record; ``stamps``:
    where the prepared references looked at are noted."""
    from fullcast.engine import cache

    project = cast.project
    root = Path(project.root).resolve()
    voice = cast.voices[name]
    played = cast.voices[voice.same_as or name]
    content = approval.content_of(project, cast.voices, name, hashes)
    refs: list[RefInfo] = []
    paths: list[Path] = []
    blocked: list[dict[str, Any]] = []
    lora = cast.lora_path(played)
    if not played.refs:
        blocked.append({"code": "no_reference"})
    for key in sorted(played.refs):
        path = cast.ref_path(played.refs[key])
        paths += [path, path.with_suffix(".txt"), record_path(path)]
        exists = path.is_file()
        in_bank = bank_refs.reads_bank(cast.project.root, path)
        place = path.parent.resolve() if in_bank else root
        text = None if played.timbre_only else _transcript(path.with_suffix(".txt"))
        if not exists:
            blocked.append({"code": "bank_missing" if in_bank else "ref_missing", "key": key})
        elif path.suffix.lower() not in AUDIO_TYPES or not path.resolve().is_relative_to(place):
            # the page plays files of the work and of the voice bank only
            blocked.append({"code": "ref_not_playable", "key": key})
        source = None
        if exists:
            try:
                prepared = cache.prepared_reference(root, hashes.file(path))
            except OSError:
                prepared = None
            if prepared is not None:  # prepared later: what the audition copies changes
                stamps[prepared] = _stat(prepared)
            source = prepared if prepared is not None and prepared.is_file() else path
        if not played.timbre_only and text is None:
            blocked.append({"code": "transcript_missing", "key": key})
        record = heard.get(name, {}).get(key) if isinstance(heard.get(name), dict) else None
        digest = content.refs.get(key, "missing")
        state = "never"
        heard_in = None
        if isinstance(record, dict):
            state = "current" if record.get("digest") == digest else "earlier"
            heard_in = record.get("volume") if isinstance(record.get("volume"), str) else ""
        inputs = [path.with_suffix(".txt")] if not played.timbre_only else []
        inputs += _lora_files(lora)
        times = [s.st_mtime_ns for s in map(_stat_of, inputs) if s is not None]
        refs.append(RefInfo(key, path, exists, text, 0, state, digest, [], source, heard_in,
                            max(times) if times else None, in_bank))  # fmt: skip
    if lora is not None:
        # its weights too, as ``FileHashes.lora`` reads them (D/M-1)
        paths += [lora, *_lora_files(lora)]
        if not _lora_ok(lora):
            blocked.append({"code": "lora"})
    part = "volume" if voice.approved_in_block else "shared"
    shown = None
    if voice.approval is not None:
        shown = {"date": voice.approval.get("date"), "recorded": True, "part": part}
    elif voice.approved:
        shown = {"date": None, "recorded": False, "part": part}
    refused = cast.refused.get(name)
    if refused is not None:
        state = "refused"
    elif blocked:
        state = "blocked"
    elif voice.approved:
        state = "approved"
    elif voice.approval_stale:
        state = "changed"
    else:
        state = "to_approve"
    refusal = {"at": refused["at"], "text": refused["text"]} if refused is not None else None
    return Played(content, refs, blocked, state, shown, paths, refusal)


def analyse(project: Project, volume: str) -> Analysis:
    """What ``cast check`` and the cast say of the voices of ``volume``; an ``Analysis`` with
    ``error`` when the casting files or the annotations cannot be read."""
    from fullcast.casting.audition import approval_scope
    from fullcast.casting.commands import check_volume_cast, volume_annotations
    from fullcast.casting.needs import readable
    from fullcast.casting.ref_check import reference_findings
    from fullcast.casting.resolve import candidates, resolve

    try:
        before = played_stamps(project, volume)
        annotations = volume_annotations(project, volume)
        cast = Cast.load(project, volume)
        reads = readable(cast, annotations)  # once for all the passes over the lines
        check = check_volume_cast(project, volume, annotations, reads, cast)
        found = reference_findings(project, annotations, cast, reads)
    except (FullcastError, ValueError, OSError) as error:
        message = error.render() if isinstance(error, FullcastError) else str(error)
        return Analysis(error=message or type(error).__name__)
    present: list[str] = []
    lines: Counter[str] = Counter()
    key_lines: Counter[tuple[str, str]] = Counter()
    through: Counter[tuple[str, str]] = Counter()  # (voice, fallback from) -> lines
    for annotation in annotations:
        for segment in annotation.segments:
            if segment.kind in ("break", "silent") or segment.ignore or not segment.voice:
                continue
            name = cast.voice_name(segment.voice)
            if name is None or name not in cast.voices:
                continue
            if name not in present:
                present.append(name)
            lines[name] += 1
            try:
                resolution = resolve(segment, cast)
            except CastingError:
                continue
            key_lines[(name, resolution.key)] += 1
            if resolution.fallback:
                entry = cast.entry(name)
                table = entry[1].fallbacks if entry else {}
                source = next((k for k in candidates(segment, cast.nuances)
                               if table.get(k) == resolution.key), None)  # fmt: skip
                if source is not None:
                    through[(name, source)] += 1
    hashes = approval._hashes(project)
    heard = approval._read_auditions(project)["voices"]
    out = Analysis()
    paths: list[Path] = []
    for name in (n for n in cast.voices if n in present):  # the order of cast.json
        voice = cast.voices[name]
        played_name = voice.same_as or name
        played = cast.voices[played_name]
        plays = played_of(cast, name, hashes, heard, out.stamps)
        paths += plays.paths
        for ref in plays.refs:
            ref.lines = key_lines[(name, ref.key)]
            ref.findings = [{"code": _code(f.finding.code), "level": f.level} for f in found
                            if f.voice == played_name and f.key == ref.key]  # fmt: skip
        findings = []
        for need in check.needs:
            own = need.voice == name and need.kind in ("ref", "family", "approval")
            lent = need.voice == played_name and need.kind in ("ref_file", "transcript", "lora")
            if need.kind == "approval" and plays.refusal is not None:
                continue  # its state says it, with the remark
            if own or lent:
                item = {"code": need.kind, "level": "error", "count": need.count}
                if need.key is not None:
                    item["key"] = need.key
                findings.append(item)
        findings += [{"code": _code(f.finding.code), "level": f.level} for f in found
                     if f.voice == name and not f.key]  # fmt: skip
        fallbacks = [{"from": k, "to": v, "lines": through[(name, k)]}
                     for k, v in sorted(played.fallbacks.items())]  # fmt: skip
        # lot 1's own rule: where an approval of what an audition of this volume let the
        # owner hear is recorded (``fullcast cast approve --audition`` and the listing alike)
        scope = approval_scope(cast, name, volume)
        block = scope is not None
        out.voices.append(VoiceInfo(
            revision=plays.content.revision(block),
            name=name, lines=lines[name], required=cast.requires_approval(name), state=plays.state,
            approval=plays.approval, changed=list(voice.approval_stale), block=block, scope=scope,
            same_as=voice.same_as, timbre_only=played.timbre_only, refs=plays.refs,
            findings=findings, blocked=plays.blocked, fallbacks=fallbacks,
            refusal=plays.refusal,
        ))  # fmt: skip
    hashes.save()
    # one row per character (and kind), its lines in all: the needs come by emotion too (P-1)
    unvoiced: dict[tuple[str, Any], int] = {}
    for need in check.needs:
        if need.kind in ("voice", "decision"):
            row = (need.kind, need.voice)
            unvoiced[row] = unvoiced.get(row, 0) + need.count
    out.unvoiced = [{"code": kind, "name": voice, "count": count}
                    for (kind, voice), count in unvoiced.items()]  # fmt: skip
    out.findings = [{"code": _code(f.finding.code), "level": f.level} for f in found
                    if not f.voice]  # fmt: skip
    # one not stamped before (the cast just changed) matches no file: looked at again
    out.stamps.update((p, before.get(p)) for p in paths)
    return out


def _stat_of(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


def _lora_files(folder: Path | None) -> list[Path]:
    """The files of a LoRA folder that make its sound: its settings and its weights."""
    if folder is None:
        return []
    try:
        weights = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix in LORA_WEIGHTS)
    except OSError:
        weights = []
    return [folder / "lora_config.json", *weights]


# a file's stamp with the fields ``FileHashes`` reads (size, modification and change times,
# file id): a file replaced by one of the same size and time is seen (D/M-1)
_stat = filememo.stamp


def played_stamps(project: Project, volume: str | None) -> dict[Path, tuple[int, ...] | None]:
    """The stamps of every file the voices of ``volume`` play, taken before any is read."""
    cast = Cast(project, volume, written_voices(project, volume))
    paths: set[Path] = set()
    for voice in cast.voices.values():
        for ref in map(cast.ref_path, voice.refs.values()):
            paths |= {ref, ref.with_suffix(".txt"), record_path(ref)}
        lora = cast.lora_path(voice)
        if lora is not None:
            paths |= {lora, *_lora_files(lora)}
    return {p: _stat(p) for p in paths}


def _first_stamp(project: Project, volume: str) -> tuple[Any, ...]:
    """What ``analyse`` reads before it knows the references: the project's settings (as
    given: ``project`` may be older than its file), the casting files, the lexicon (a line it
    leaves nothing to say needs no voice), the media items' boundary, the record of auditions, the
    voices refused, the volume's chapters and annotations."""
    root = Path(project.root)
    files = [root / CAST_FILE, root / CHARACTERS_FILE, root / NUANCES_FILE,
             root / approval.AUDITIONS_FILE, root / LEXICON_FILE, media_config_path(project),
             project.text_dir / volume / CHAPTERS_FILE]  # fmt: skip
    folder = project.annotations_dir / volume
    annotations = sorted(folder.glob("*.json")) if folder.is_dir() else []
    return (project, str(bank_refs.folder()), RemarkLog(project).refusals(volume),
            tuple(_stat(p) for p in files),
            _stat(folder),
            tuple((p.name, _stat(p)) for p in annotations))  # fmt: skip


_memo: dict[tuple[str, str], tuple[tuple[Any, ...], Any]] = {}
_memo_lock = threading.Lock()
_making: dict[tuple[str, str], threading.Lock] = {}


def analysis_of(project: Project, volume: str) -> Analysis:
    """``analyse``, kept while none of the files it read changes (by size and time): a poll
    costs a few ``stat`` per reference, not a reading of every annotation and reference. Two
    answers never analyse the same volume at once: the second waits for the first."""
    return kept((str(project.root), volume), lambda: _first_stamp(project, volume),
                lambda: analyse(project, volume))  # fmt: skip


def is_known(project: Project, volume: str) -> bool:
    """Whether ``analysis_of`` has nothing to analyse."""
    return _known((str(project.root), volume), _first_stamp(project, volume)) is not None


def _known(key: tuple[str, str], first: tuple[Any, ...]) -> Any:
    """What ``kept`` holds for ``key``, in memory or in the index of the work, when neither
    ``first`` nor the files it names changed; else None."""
    with _memo_lock:
        before = _memo.get(key)
    found = before[1] if before is not None and before[0] == first else None
    if found is None:
        found = filememo.recall(Path(key[0]), "voices", key[1], first)
        if found is filememo.MISSING:
            return None
    if any(_stat(path) != stamp for path, stamp in found.stamps.items()):
        return None
    _keep(key, first, found)
    return found


def _keep(key: tuple[str, str], first: tuple[Any, ...], found: Any) -> None:
    with _memo_lock:
        if len(_memo) > 256:
            _memo.clear()
        _memo[key] = (first, found)


def kept(key: tuple[str, str], first_stamp: Callable[[], tuple[Any, ...]],
         make: Callable[[], Any]) -> Any:  # fmt: skip
    """``make()``, an answer that names the files it read (``stamps``), kept under ``key`` while
    ``first_stamp()`` and those files stay the same (in the index of the work too, unless it is
    an ``error``); made by one thread at a time."""
    with _memo_lock:
        making = _making.setdefault(key, threading.Lock())
    with making:
        first = first_stamp()
        known = _known(key, first)
        if known is not None:
            return known
        found = make()
        _keep(key, first, found)
        if found.error is None:  # what could not be read may be readable at the next launch
            filememo.remember(Path(key[0]), "voices", key[1], first, found)
        return found


def forget() -> None:
    """Drop what is kept (after a write of the page's own, so the next read is fresh)."""
    with _memo_lock:
        _memo.clear()
    facts.poke()


# -- the audition folder ----------------------------------------------------------------------

_HEADER = re.compile(r"([a-z0-9-]{1,200})/  (.+)")
# a line of ``audition.listing_lines``: the key, how it is read (a fallback written in cast.json,
# or the example of a fallback for another key), the reference copied, the example made
_ENTRY = re.compile(
    r"  (?! )(?P<key>.+?)"
    r"(?: \(a fallback written in cast\.json\)"
    r"|, through the fallback written in cast\.json for (?P<via>.+?))?"
    r": (?P<stem>[a-z0-9-]{1,200})\.reference\.wav(?: \(the original file: not prepared yet\))?"
    r" \| (?P<said>[^|]*?) \| "
)
_SAMPLE = re.compile(r"([a-z0-9-]{1,200}(?:\.fallback-[a-z0-9-]{1,200})?\.example\.wav)\b.*")


@dataclass
class Listing:
    """What ``listen.txt`` says: the voice of each folder, the key of each reference stem, and
    the examples of fallbacks (folder -> [(key, the key its lines ask for, file name)])."""

    voices: dict[str, str] = field(default_factory=dict)
    keys: dict[tuple[str, str], str] = field(default_factory=dict)
    fallbacks: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)


def audition_folder(project: Project, volume: str) -> Path:
    return Path(project.root) / "build" / "audition" / volume


def _listing(folder: Path) -> Listing:
    """``listen.txt`` of an audition folder, as lot 1's ``listing_lines`` writes it."""
    found = Listing()
    try:
        with open(folder / "listen.txt", "rb") as handle:
            text = handle.read(MAX_LISTING).decode("utf-8", errors="replace")
    except OSError:
        return found
    current = None
    for line in text.split("\n"):
        line = line.removesuffix("\r")
        header = _HEADER.fullmatch(line)
        if header:
            current = header.group(1)
            found.voices[current] = header.group(2)
            continue
        entry = _ENTRY.match(line)
        if not entry or current is None:
            continue
        if entry.group("via") is None:
            found.keys[(current, entry.group("stem"))] = entry.group("key")
            continue
        sample = _SAMPLE.fullmatch(entry.group("said"))
        if sample:
            found.fallbacks.setdefault(current, []).append(
                (entry.group("key"), entry.group("via"), sample.group(1))
            )
    return found


def _same_file(hashes: Any, one: Path, other: Path | None) -> bool:
    if other is None:
        return False
    try:
        return hashes.file(one) == hashes.file(other)
    except OSError:
        return False


def _cannot_tell(volume: str, ref: RefInfo, made: Path) -> bool:
    """Whether it cannot be told that the file ``made`` of this volume's audition was made
    from reference ``ref`` as it is now: the audition on record was made for another volume,
    or the file is older than the reference's transcript or LoRA files (D/I-1)."""
    if ref.heard_in is not None and ref.heard_in != volume:
        return True
    found = _stat_of(made)
    if found is None or ref.inputs_mtime is None:
        return False
    return found.st_mtime_ns < ref.inputs_mtime


def examples_of(project: Project, volume: str, info: Analysis) -> dict[str, list[dict[str, Any]]]:
    """Each voice's audition files, by key: ``{"key", "reference", "example", "from",
    "current", "differs"}``; ``from``: for the example of a fallback, the key its lines ask
    for (None otherwise); ``current``: made from the reference as it is now, for this volume
    (the reference file the audition copied is the one the reference gives now, and the
    record of what was heard holds its content: transcript and all); ``differs``: else why
    (``reference``: another version of the recording; ``cannot_tell``: the audition on
    record was for another volume, or the file is older than the reference's transcript or
    LoRA; ``not_heard``: no audition recorded the reference as it is now). Folders and stems
    as ``listen.txt`` names them; a voice it does not name is looked for under the slug of its
    name only when that folder cannot be another voice's (no other voice of the volume has
    that slug, or that slug with a ``-N`` lot 1 adds to tell two apart): else nothing is
    shown rather than another voice's sound. Files are
    written whole by lot 1 (a ``.part`` then a rename): a name that exists is a whole file."""
    folder = audition_folder(project, volume)
    if not folder.is_dir():
        return {}
    listing = _listing(folder)
    claimed = {voice: name for name, voice in listing.voices.items()}
    hashes = approval._hashes(project)
    out: dict[str, list[dict[str, Any]]] = {}
    slugs = {v.name: slug(v.name) for v in info.voices}
    for voice in info.voices:
        name = claimed.get(voice.name)
        if name is None and voice.name not in listing.voices.values():
            # not named by the listing (an audition of other voices wrote it since): the
            # folder of its slug, only when it cannot be another voice's (lot 1 gives "Zoe"
            # and "Zoé" zoe and zoe-2, and "Zoe 2" is zoe-2 too)
            guess = slugs[voice.name]
            others = [s for n, s in slugs.items() if n != voice.name]
            if guess not in listing.voices and not any(
                guess == s or re.fullmatch(re.escape(s) + r"-[0-9]+", guess) for s in others
            ):
                name = guess
        if name is None or not (folder / name).is_dir():
            continue
        stems = {key: stem for (where, stem), key in listing.keys.items() if where == name}
        found = []
        for ref in voice.refs:
            stem = stems.get(ref.key, slug(ref.key))
            reference = folder / name / f"{stem}.reference.wav"
            example = folder / name / f"{stem}.example.wav"
            if not (reference.is_file() or example.is_file()):
                continue
            differs = None
            if not _same_file(hashes, reference, ref.source):
                differs = "reference"
            elif _cannot_tell(volume, ref, example if example.is_file() else reference):
                differs = "cannot_tell"
            elif ref.heard != "current":
                differs = "not_heard"
            entry = {"key": ref.key, "from": None, "current": differs is None, "differs": differs,
                     "reference": reference if reference.is_file() else None,
                     "example": example if example.is_file() else None}  # fmt: skip
            found.append(entry)
            for key, asked, file in listing.fallbacks.get(name, []):
                sample = folder / name / file
                if key == ref.key and sample.is_file():
                    found.append({**entry, "from": asked, "reference": None, "example": sample})
        if found:
            out[voice.name] = found
    hashes.save()
    return out


# -- voice requests ------------------------------------------------------------------------------


def open_requests(project: Project, volume: str, name: str) -> list[Any]:
    """The open ``voice`` requests about voice ``name`` of ``volume`` the page may show."""
    store = RequestStore(project)
    found = []
    for request_id in store.ids():
        try:
            request = store.load(request_id)
        except (ReviewError, OSError):
            continue
        if request.kind != "voice" or request.voice != name or request.volume != volume:
            continue
        if store.is_hidden(request) or store.state(request) != "open":
            continue
        if (store.base / request.id / "answer.json").is_file():
            continue
        found.append(request)
    return found


def answer_requests(project: Project, volume: str, name: str, decision: str,
                    remark: str = "") -> int:  # fmt: skip
    """Answer every open ``voice`` request about ``name`` of ``volume`` with ``decision``;
    its items (sounds the AI joined) are skipped, the remark of a refusal kept on the first.
    Returns how many were answered (one answered meanwhile elsewhere is left as it is)."""
    store = RequestStore(project)
    count = 0
    for request in open_requests(project, volume, name):
        items: dict[str, Any] = {item.id: {"skipped": True} for item in request.items}
        if remark and request.items:
            items[request.items[0].id]["remark"] = remark
        try:
            store.submit(request.id, {"items": items, "decision": decision})
        except ReviewError:
            continue
        count += 1
    return count


# -- the routes -----------------------------------------------------------------------------


def _volume(request: Request, *, annotated: bool = True) -> str:
    """The volume of the address. Read: any volume of the work (``views.known_volumes``, the
    overview's list); ``annotated``: only one with a text or annotations folder (an action)."""
    volume = request.params["volume"]
    known = request.project.volumes() if annotated else views.known_volumes(request.project)
    if not (views.is_volume_name(volume) and volume in known):
        raise ApiError(404, "unknown_volume")
    return volume


def _refuse_if_restricted(project: Project, volume: str) -> None:
    if project.is_restricted(volume):
        raise ApiError(403, "restricted_volume")


def _production_running(project: Project, volume: str) -> bool:
    if jobs.running(project, f"produce:{volume}") is not None:
        return True
    return VolumeLock(project.root, volume).holder_alive() is not False


def _audition_job(project: Project, volume: str) -> dict[str, Any] | None:
    job = jobs.latest(project, f"audition:{volume}")
    if job is None:
        return None
    named = None
    if "--voices" in job.args:
        named = job.args[job.args.index("--voices") + 1].split(",")
    return {"running": job.running(), "code": job.code(), "voices": named}


def _sound(request: Request, path: Path | None, volume: str | None, *,
           bank: bool = False) -> str | None:  # fmt: skip
    """The address of a sound of the work, or, ``bank``, of one it reads in the voice bank."""
    if path is None:
        return None
    try:
        return request.app.listed_media_url(path, volume=volume,
                                            bank=path.parent if bank else None)  # fmt: skip
    except ValueError:  # gone, or not a sound
        return None


def sounds_of(voice: VoiceInfo, examples: list[dict[str, Any]]) -> str:
    """A digest of every sound the open voice offers to hear: what it plays (``revision``:
    references, transcripts, adapter, scope) and each audition file as it is on disk. The page
    sends the one it loaded its players from; an approval of anything else is refused."""
    files = [(e["key"], e["from"], str(p), _stat(p)) for e in examples
             for p in (e["reference"], e["example"]) if p is not None]  # fmt: skip
    body = json.dumps([voice.revision, files], default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]


def ref_view(request: Request, ref: RefInfo, volume: str | None) -> dict[str, Any]:
    """A reference as the page plays and tells it; ``volume``: the one it is heard for."""
    return {
        "key": ref.key,
        "audio": _sound(request, ref.path, volume, bank=ref.bank) if ref.exists else None,
        "seconds": wav_seconds(ref.path) if ref.exists else None,
        "transcript": ref.transcript,
        "heard": ref.heard,
    }


def _voice_view(request: Request, volume: str, voice: VoiceInfo,
                examples: list[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    # a reference counts as heard here when this volume's audition example of it is current
    here = {e["key"] for e in examples if e["current"] and e["from"] is None}
    requests = open_requests(request.project, volume, voice.name)
    return {
        "id": voice.id,
        "revision": voice.revision,
        "sounds": sounds_of(voice, examples),
        "name": voice.name,
        "narrator": voice.name == NARRATOR,
        "lines": voice.lines,
        "required": voice.required,
        "state": voice.state,
        "approval": voice.approval,
        "refusal": voice.refusal,
        "changed": voice.changed,
        "block": voice.block,
        "same_as": voice.same_as,
        "timbre_only": voice.timbre_only,
        "bank": any(ref.bank for ref in voice.refs),
        "refs": [
            {
                **ref_view(request, ref, volume),
                "lines": ref.lines,
                "heard_here": ref.key in here,
                "findings": ref.findings,
            }
            for ref in voice.refs
        ],  # fmt: skip
        "findings": voice.findings,
        "blocked": voice.blocked,
        "fallbacks": voice.fallbacks,
        "examples": [
            {
                "key": e["key"],
                "from": e["from"],
                "reference": _sound(request, e["reference"], volume),
                "reference_seconds": wav_seconds(e["reference"]) if e["reference"] else None,
                "example": _sound(request, e["example"], volume),
                "example_seconds": wav_seconds(e["example"]) if e["example"] else None,
                "current": e["current"],
                "differs": e["differs"],
            }
            for e in examples
        ],  # fmt: skip
        "requests": [{"id": r.id, "title": r.title} for r in requests],
    }


@route("GET", "/api/volumes/<volume>/voices")
def get_voices(request: Request) -> dict[str, Any]:
    volume = _volume(request, annotated=False)
    project = request.project
    if volume not in project.volumes():  # listed by the overview, its text moved away

        def nothing() -> dict[str, Any]:
            return {"cast": Label("ok"), "annotated": False, "voices": [], "unvoiced": [],
                    "findings": [], "audition": None, "production": False}  # fmt: skip

        return views.volume_view(project, volume, nothing, lambda: {"count": 0},
                                 fields=FIELDS)  # fmt: skip
    info = analysis_of(project, volume)
    job = _audition_job(project, volume)
    production = _production_running(project, volume)

    def restricted() -> dict[str, Any]:
        states = Counter(v.state for v in info.voices)
        return {"cast": Label("unreadable" if info.error else "ok"), "count": len(info.voices),
                "states": {Label(s): states[s] for s in STATES if states[s]},
                "audition": {"running": job["running"], "code": job["code"]} if job else None,
                "production": production}  # fmt: skip

    def readable() -> dict[str, Any]:
        if info.error is not None:
            return {"cast": "unreadable", "message": info.error, "voices": [], "unvoiced": [],
                    "findings": [], "audition": job, "production": production}  # fmt: skip
        examples = examples_of(project, volume, info)
        shown = [_voice_view(request, volume, voice, examples.get(voice.name, []))
                 for voice in info.voices]  # fmt: skip
        return {"cast": "ok", "voices": shown, "unvoiced": info.unvoiced,
                "findings": info.findings, "audition": job, "production": production}  # fmt: skip

    return views.volume_view(project, volume, readable, restricted, fields=FIELDS)


def _voice(project: Project, volume: str, ident: str) -> VoiceInfo:
    if not _ID.fullmatch(ident):
        raise ApiError(404, "unknown_voice")
    info = analysis_of(project, volume)
    if info.error is not None:
        raise ApiError(409, "cast_unreadable")
    voice = info.by_id(ident)
    if voice is None:
        raise ApiError(404, "unknown_voice")
    return voice


_write_lock = threading.Lock()  # one approval or refusal at a time


@route("POST", "/api/volumes/<volume>/voices/<voice>/approve")
def post_approve(request: Request) -> dict[str, Any]:
    volume = _volume(request)
    project = request.project
    _refuse_if_restricted(project, volume)
    body = request.body
    # what was heard: the revision and the sounds the page loaded its players from (D/I-2)
    if not isinstance(body, dict) or set(body) != {"revision", "sounds"}:
        raise ApiError(400, "bad_body")
    with _write_lock:
        voice = _voice(project, volume, request.params["voice"])
        if voice.blocked:
            raise ApiError(409, "cannot_approve")
        examples = examples_of(project, volume, analysis_of(project, volume))
        heard = (body["revision"], body["sounds"])
        if heard != (voice.revision, sounds_of(voice, examples.get(voice.name, []))):
            raise ApiError(409, "voice_changed")
        # the references with no current example here: not heard, whatever lot 1's record
        # says (it cannot see a LoRA written again, or an example of another volume)
        own = examples.get(voice.name, [])
        here = {e["key"] for e in own if e["current"] and e["from"] is None}
        not_here = [ref.key for ref in voice.refs if ref.key not in here]
        # the part where an approval holds for this volume: lot 1's rule
        # (``audition.approval_scope``, as ``fullcast cast approve --audition`` applies it)
        part = voice.scope
        try:
            done = approval.approve_voice(project, voice.name, part, revision=voice.revision)
        except approval.VoiceChanged:
            raise ApiError(409, "voice_changed") from None
        except CastingError:
            raise ApiError(409, "cast_unreadable") from None
        RemarkLog(project).close_refusals(volume, voice.name)
        forget()
        answered = answer_requests(project, volume, voice.name, "approved")

    # the other volumes whose block needs its own approval: by name only when read (D/I-3)
    blocks, blocks_past = approval.blocks_shown(project, done.blocks_to_approve)

    def answer() -> dict[str, Any]:
        return {"approved": True, "date": done.date, "part": "volume" if part else "shared",
                "unheard": list(dict.fromkeys([*(key for key, _ in done.unheard), *not_here])),
                "blocks": blocks,
                "blocks_past": blocks_past, "answered": answered}  # fmt: skip

    return views.volume_view(project, volume, answer, dict)


@route("POST", "/api/volumes/<volume>/voices/<voice>/refuse")
def post_refuse(request: Request) -> Reply:
    volume = _volume(request)
    project = request.project
    _refuse_if_restricted(project, volume)
    body = request.body
    if not isinstance(body, dict) or set(body) != {"text"} or not isinstance(body["text"], str):
        raise ApiError(400, "bad_body")
    text = body["text"]
    if not text.strip() or len(text) > MAX_TEXT or _CONTROL.search(text):
        raise ApiError(400, "bad_remark")
    with _write_lock:
        voice = _voice(project, volume, request.params["voice"])
        if not usable_voice_name(voice.name):
            raise ApiError(409, "unusable_voice_name")  # the cast's name, not the owner's text
        try:
            remark = RemarkLog(project).add_voice(volume, voice.name, text)
        except ReviewError:
            raise ApiError(400, "bad_remark") from None
        forget()
        answered = answer_requests(project, volume, voice.name, "refused", text)

    def answer() -> dict[str, Any]:
        return {"id": remark, "answered": answered}

    return Reply(201, views.volume_view(project, volume, answer, dict))


def _check_audition(project: Project, args: list[str]) -> None:
    """``fullcast audition <volume> [--all] [--voices a,b]``: one volume of this work, each
    voice named a voice of its cast and a safe argument; nothing else (never ``--out``)."""
    if not args or not views.is_volume_name(args[0]) or args[0] not in project.volumes():
        raise ValueError("audition takes one volume of this work")
    rest = list(args[1:])
    if rest[:1] == ["--all"]:
        rest = rest[1:]
    if not rest:
        return
    if len(rest) != 2 or rest[0] != "--voices":
        raise ValueError("audition takes at most --all and one --voices <names>")
    try:
        cast = Cast.load(project, args[0])
    except FullcastError as error:
        raise ValueError("the cast cannot be read") from error
    for name in rest[1].split(","):
        if name not in cast.voices:
            raise ValueError("audition --voices names voices of the volume's cast only")
        if name != name.strip() or not _ARGUMENT_NAME.fullmatch(name):
            raise ValueError("this voice name cannot be given to audition --voices")


jobs.allow("audition", _check_audition)


@route("POST", "/api/volumes/<volume>/audition")
def post_audition(request: Request) -> Reply:
    volume = _volume(request)
    project = request.project
    _refuse_if_restricted(project, volume)
    body = request.body
    if not isinstance(body, dict) or set(body) - {"voices"}:
        raise ApiError(400, "bad_body")
    extra: tuple[str, ...] = ()
    if "voices" in body:
        idents = body["voices"]
        if (not isinstance(idents, list) or not 0 < len(idents) <= MAX_VOICES
                or not all(isinstance(i, str) for i in idents)
                or len(set(idents)) != len(idents)):  # fmt: skip
            raise ApiError(400, "bad_body")
        names = [_voice(project, volume, ident).name for ident in idents]
        if not all(_ARGUMENT_NAME.fullmatch(name) for name in names):
            # a leading dash, a comma, a space at either end: --voices cannot take it
            raise ApiError(409, "unusable_voice_name")
        extra = ("--voices", ",".join(names))
    key = f"audition:{volume}"
    with follow._start_lock:  # with the productions' starts: one or the other
        if jobs.running(project, key) is not None:
            return Reply(409, {"error": "audition_running"})
        if _production_running(project, volume):
            return Reply(409, {"error": "already_running"})
        refused = follow.refuse_if_elsewhere(project, volume)
        if refused is not None:
            return refused
        try:
            jobs.start(project, ["audition", volume, *extra], key=key)
        except (jobs.JobRefused, OSError) as error:
            from fullcast.ui.server import report_internal

            report_internal(project, error)
            raise ApiError(500, "start_failed") from None

    def answer() -> dict[str, Any]:
        return {"started": True}

    return Reply(202, views.volume_view(project, volume, answer, answer, fields=FIELDS))
