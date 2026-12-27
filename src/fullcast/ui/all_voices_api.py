"""The route of the work's Voices view: every voice, under the character it reads.

- ``GET /api/voices``: the characters (``characters.json``), the narration first, then the main
  characters, then the others by name, each with its voices in the order of the volumes they
  read, the variants of a name ("Ilse", "Ilse (child)") as one (``_together``); the voices of
  ``cast.json`` that no character reads (``others``); each voice once (``voices``, by id), with
  its references, its state and where it can be approved.

It writes nothing and approves nothing: what a voice plays and where its approval stands are
found by the Voices tab's own function (``voices_api.played_of``), for the last volume read
where the voice speaks (``volume``), whose tab holds the approval. Where the block of another
volume read changes its recordings or its approval, ``elsewhere`` names that volume. A voice
the owner refused in a volume read is ``refused`` wherever it plays the same recordings, and
``elsewhere`` names the volume of the refusal when it is another one.

**The reading boundary.** With ``read_up_to`` set, a character is named only when the
annotations of a volume read name them, a voice only when it reads one of those characters in
such a volume or lends its recordings to one that does (the rule of ``fullcast cast show``). Any
other voice of ``cast.json``, of a later volume or of none, is only counted (``hidden``), never
under a character. A span that reaches the boundary or goes past it has no end: that a voice
changes later is not said. A character no volume read names is only counted too
(``hidden_characters``): the variants of a name are put together among those shown.
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.annotation.model import NARRATOR
from fullcast.casting import approval, bank_refs
from fullcast.casting.cast import CAST_FILE, Cast, voice_names
from fullcast.casting.characters import CHARACTERS_FILE, Character
from fullcast.casting.nuances import NUANCES_FILE
from fullcast.project import Project
from fullcast.review.remarks import RemarkLog
from fullcast.spoilers import FullcastError, volume_number
from fullcast.ui import voices_api
from fullcast.ui.routing import Request, route

# the states of a voice: those of the Voices tab, and a character's voice cast.json lacks
MISSING = "missing"
# a name with one qualifier after it: "Ilse (child)"
_VARIANT = re.compile(r"(\S.*?)\s*\([^()]+\)")


@dataclass
class WorkVoice:
    name: str
    volume: str | None  # the volume whose cast is shown: the last one read that has the voice
    speaks: bool  # it reads a line there: that volume's Voices tab shows it
    state: str
    required: bool = False
    approval: dict[str, Any] | None = None
    changed: list[str] = field(default_factory=list)
    blocked: list[dict[str, Any]] = field(default_factory=list)
    same_as: str | None = None
    timbre_only: bool = False
    lora: bool = False
    fallbacks: list[dict[str, str]] = field(default_factory=list)
    refs: list[voices_api.RefInfo] = field(default_factory=list)
    elsewhere: list[dict[str, Any]] = field(default_factory=list)
    refusal: dict[str, str] | None = None


@dataclass
class WorkVoices:
    voices: dict[str, WorkVoice] = field(default_factory=dict)
    # ``{"name", "narrator", "narrates", "main", "members", "voices"}``: ``voices`` gives, by
    # voice name, whom it reads: ``[{"character", "spans"}, ...]``
    characters: list[dict[str, Any]] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    hidden: int = 0
    hidden_characters: int = 0
    error: str | None = None  # the casting files cannot be read: lot 1's message
    stamps: dict[Path, tuple[int, ...] | None] = field(default_factory=dict)


def _sorted_by(name: str) -> tuple[str, str]:
    """Names in the order a reader looks for them: accents and capitals aside."""
    plain = unicodedata.normalize("NFD", name)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold(), name


def _names_by_volume(project: Project) -> dict[str, dict[str, bool]]:
    """Who the annotations of each volume **read** name (``annotated_names``). The one place
    where the boundary chooses volumes: nothing after it looks at another."""
    from fullcast.casting.commands import annotated_names

    return {volume: annotated_names(project, volume)
            for volume in project.volumes() if not project.is_restricted(volume)}  # fmt: skip


def _with_block(project: Project, named: dict[str, dict[str, bool]],
                written: dict[str | None, set[str]]) -> list[str]:  # fmt: skip
    """The volumes whose block of cast.json is read: those read that have one, and without a
    boundary those of no text yet as well (a voice may be written there alone)."""
    volumes = {volume_number(volume): volume for volume in named}
    found = []
    for name, voices in written.items():
        if name is None or not voices:
            continue
        volume = volumes.get(volume_number(name))
        if volume is not None:
            found.append(volume)
        elif project.read_up_to is None:
            found.append(name)
    return found


def _together(
    shown: list[Character], narrator: str | None, finder: _Finder
) -> list[dict[str, Any]]:
    """The characters ``shown``, those whose names differ by one qualifier in brackets at the
    end put together under the name they share; a qualified name alone of its kind is kept
    whole. Made of the characters shown and nothing else: a hidden variant changes nothing."""
    families: dict[str, list[Character]] = {}
    for character in shown:
        variant = _VARIANT.fullmatch(character.name)
        families.setdefault(variant[1] if variant else character.name, []).append(character)
    out = []
    for base, members in families.items():
        members.sort(key=lambda c: (c.name != base, _sorted_by(c.name)))
        voices: dict[str, list[dict[str, Any]]] = {}
        for character in members:
            for voice, spans in finder.spans_of(character):
                voices.setdefault(voice, []).append({"character": character.name, "spans": spans})
        out.append({
            "name": base if len(members) > 1 else members[0].name,
            "narrator": False,
            "narrates": any(c.name == narrator for c in members),
            "main": any(c.main for c in members),
            "members": [c.name for c in members],
            "voices": voices,
        })  # fmt: skip
    out.sort(key=lambda one: (not one["narrates"], not one["main"], _sorted_by(one["name"])))
    return out


class _Finder:
    """The voices of the work, from its casts by volume."""

    def __init__(
        self,
        project: Project,
        named: dict[str, dict[str, bool]],
        written: dict[str | None, set[str]],
    ) -> None:
        self.project = project
        self.bounded = project.read_up_to is not None
        self.shared = Cast.load(project)
        # a volume whose block changes nothing plays the shared part: read once for them all
        self.casts: dict[str | None, Cast] = {None: self.shared}
        for volume in named:
            self.casts[volume] = dataclasses.replace(
                self.shared, volume=volume, refused=RemarkLog(project).refusals(volume)
            )
        for volume in _with_block(project, named, written):
            self.casts[volume] = Cast.load(project, volume)
        self.readers: dict[str, list[str]] = {}  # character -> the volumes read naming them
        self.seen: dict[str, list[str]] = {}  # voice -> the volumes read that need it
        self.speaks: dict[str, list[str]] = {}  # voice -> those where it reads a line
        for volume, names in named.items():
            cast = self.casts[volume]
            for name, read in names.items():
                voice = cast.voice_name(name)
                if voice is None:
                    continue  # no voice given to them there: that volume's Voices tab says so
                self.readers.setdefault(name, []).append(volume)
                self._add(self.seen, voice, volume)
                if read:
                    self._add(self.speaks, voice, volume)
                lender = cast.voices[voice].same_as if voice in cast.voices else None
                if lender is not None:
                    self._add(self.seen, lender, volume)

    @staticmethod
    def _add(table: dict[str, list[str]], voice: str, volume: str) -> None:
        volumes = table.setdefault(voice, [])
        if volume not in volumes:
            volumes.append(volume)

    def may_name(self, voice: str) -> bool:
        return not self.bounded or voice == NARRATOR or voice in self.seen

    def spans_of(self, character: Character) -> list[tuple[str, list[dict[str, int | None]]]]:
        """The voices of a character in the order of the volumes they read, each with its
        spans; with a boundary, those of the volumes read where the character is named."""
        numbers = [volume_number(v) or 0 for v in self.readers.get(character.name, ())]
        last = volume_number(self.project.read_up_to) if self.bounded else None
        found: dict[str, list[dict[str, int | None]]] = {}
        for span in sorted(character.voices, key=lambda s: s.start or 0):
            if self.bounded and not any(span.covers(n) for n in numbers):
                continue
            end = span.end
            if self.bounded and (last is None or end is None or end >= last):
                end = None
            found.setdefault(span.voice, []).append({"from": span.start, "to": end})
        return list(found.items())

    def _home(self, name: str) -> str | None:
        """The volume whose cast is shown for a voice: the last one read where it speaks and
        that has it, else the last one that needs it, else where it is written."""
        for table in (self.speaks, self.seen):
            for volume in reversed(table.get(name, ())):
                if name in self.casts[volume].voices:
                    return volume
        if name in self.shared.voices or self.bounded:
            return None
        return next((v for v, cast in self.casts.items() if name in cast.voices), None)

    def voice(self, name: str, hashes: Any, heard: dict[str, Any], out: WorkVoices,
              paths: list[Path]) -> WorkVoice:  # fmt: skip
        from fullcast.casting.audition import approval_scope

        home = self._home(name)
        cast = self.casts[home]
        speaking = self.speaks.get(name, [])
        if name not in cast.voices:
            return WorkVoice(name, home, False, MISSING, required=cast.requires_approval(name))
        plays = voices_api.played_of(cast, name, hashes, heard, out.stamps)
        paths += plays.paths
        voice = cast.voices[name]
        played = cast.voices[voice.same_as or name]
        found = WorkVoice(
            name, home, home in speaking, plays.state, cast.requires_approval(name),
            plays.approval, list(voice.approval_stale), plays.blocked, voice.same_as,
            played.timbre_only, played.lora is not None,
            [{"from": key, "to": to} for key, to in sorted(played.fallbacks.items())],
            plays.refs, refusal=plays.refusal,
        )  # fmt: skip
        # the parts of cast.json it plays from: the shared one, or a volume's own block
        shown = approval_scope(cast, name, home) if home is not None else None
        parts = {shown}
        for volume in reversed(speaking):
            other = self.casts[volume]
            scope = approval_scope(other, name, volume)
            refused = name in other.refused and volume != home
            if name not in other.voices or (scope in parts and not refused):
                continue
            parts.add(scope)
            there = voices_api.played_of(other, name, hashes, heard, out.stamps)
            paths += there.paths
            if scope == shown and found.refusal is None:  # the same recordings, refused there
                found.state, found.refusal = there.state, there.refusal
            found.elsewhere.append({"volume": volume, "state": there.state})
        return found


def gather(project: Project, named: dict[str, dict[str, bool]]) -> WorkVoices:
    """Every voice that may be named, under its characters; the others counted."""
    before: dict[Path, tuple[int, ...] | None] = {}
    try:
        written = voice_names(project)
        for volume in (None, *_with_block(project, named, written)):
            before = voices_api.played_stamps(project, volume) | before
        finder = _Finder(project, named, written)
        characters = finder.shared.characters
        shown = [c for c in characters.characters.values()
                 if not finder.bounded or c.name in finder.readers]  # fmt: skip
        out = WorkVoices()
        every = [{"character": NARRATOR, "spans": [{"from": None, "to": None}]}]
        out.characters.append({"name": NARRATOR, "narrator": True, "narrates": False,
                               "main": True, "members": [NARRATOR],
                               "voices": {NARRATOR: every}})  # fmt: skip
        out.characters += _together(shown, characters.narrator, finder)
        if finder.bounded:
            # one a volume read names with no voice there is not hidden: its Voices tab says so
            met = set().union(*named.values())
            out.hidden_characters = len(set(characters.characters) - met)
        known = set().union(*written.values())
        read = {voice for c in out.characters for voice in c["voices"]}
        out.others = sorted((v for v in known - read if finder.may_name(v)), key=_sorted_by)
        out.hidden = len(known - read - set(out.others))
        hashes = approval._hashes(project)
        heard = approval._read_auditions(project)["voices"]
        paths: list[Path] = []
        for name in dict.fromkeys([v for c in out.characters for v in c["voices"]]
                                  + out.others):  # fmt: skip
            out.voices[name] = finder.voice(name, hashes, heard, out, paths)
        hashes.save()
    except FullcastError as error:
        return WorkVoices(error=error.render())
    except (ValueError, OSError) as error:  # its words may be the work's: its kind alone
        return WorkVoices(error=type(error).__name__)
    out.stamps.update((p, before.get(p)) for p in paths)
    return out


def work_voices(project: Project) -> WorkVoices:
    """``gather``, kept while nothing it read changes (``voices_api.kept``)."""
    root = Path(project.root)
    try:
        named = _names_by_volume(project)
    except FullcastError as error:
        return WorkVoices(error=error.render())

    def first() -> tuple[Any, ...]:
        files = (CAST_FILE, CHARACTERS_FILE, NUANCES_FILE, approval.AUDITIONS_FILE)
        refused = {volume: RemarkLog(project).refusals(volume) for volume in named}
        return (
            project,
            str(bank_refs.folder()),
            tuple(voices_api._stat(root / f) for f in files),
            named,
            refused,
        )

    return voices_api.kept((str(root), "every voice"), first, lambda: gather(project, named))


def _voice_view(request: Request, voice: WorkVoice, lent: list[str]) -> dict[str, Any]:
    return {
        "id": voices_api.voice_id(voice.name),
        "name": voice.name,
        "narrator": voice.name == NARRATOR,
        "volume": voice.volume if voice.speaks else None,
        "state": voice.state,
        "required": voice.required,
        "approval": voice.approval,
        "refusal": voice.refusal,
        "changed": voice.changed,
        "blocked": voice.blocked,
        "same_as": voice.same_as,
        "lent": lent,
        "timbre_only": voice.timbre_only,
        "bank": any(ref.bank for ref in voice.refs),
        "lora": voice.lora,
        "fallbacks": voice.fallbacks,
        "refs": [voices_api.ref_view(request, ref, voice.volume) for ref in voice.refs],
        "elsewhere": voice.elsewhere,
    }


@route("GET", "/api/voices")
def get_all_voices(request: Request) -> dict[str, Any]:
    project = request.project
    found = work_voices(project)
    lent: dict[str, list[str]] = {}
    for voice in found.voices.values():
        if voice.same_as is not None:
            lent.setdefault(voice.same_as, []).append(voice.name)
    ident = voices_api.voice_id
    return {
        "cast": "ok" if found.error is None else "unreadable",
        "message": found.error,
        "bounded": project.read_up_to is not None,
        "characters": [
            {
                **c,
                "voices": [
                    {"id": ident(name), "reads": reads} for name, reads in c["voices"].items()
                ],
            }
            for c in found.characters
        ],
        "others": [ident(name) for name in found.others],
        "voices": {
            ident(name): _voice_view(request, voice, lent.get(name, []))
            for name, voice in found.voices.items()
        },
        "hidden": found.hidden,
        "hidden_characters": found.hidden_characters,
    }
