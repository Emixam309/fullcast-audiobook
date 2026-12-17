"""``characters.json``: who speaks in the work, and which voice reads them in each volume.

Format (every key but ``characters`` optional)::

    {
      "narrator": "Ilse",
      "characters": [
        {"name": "Ilse", "aliases": ["the girl"], "main": true,
         "voices": [{"voice": "Ilse (child)", "from": "vol01", "to": "vol03"},
                    {"voice": "Ilse", "from": "vol04"}]},
        {"name": "Brann", "gender": "m", "voices": "Brann"}
      ]
    }

``narrator`` names the character who tells the book (their voices need approval, like those
of ``main`` characters). An annotation's ``voice`` is ``narrator`` (the narration voice, named
``narrator`` in cast.json) or a character ``name``. ``voices`` is one voice name for every
volume, or ranges (``from`` and ``to`` inclusive, either may be left out) that must not
overlap. ``gender`` (``m``, ``f`` or ``any``) is optional: it wins over the gender learned
from the dialogue tags, and ``any`` keeps a disguised character out of the gender checks.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.annotation.model import NARRATOR
from fullcast.casting.errors import CastingError, Reader
from fullcast.spoilers import volume_number

CHARACTERS_FILE = "characters.json"
GENDERS = ("m", "f", "any")


@dataclass(frozen=True)
class VoiceSpan:
    """``voice`` reads the character from volume number ``start`` to ``end`` (None: open)."""

    voice: str
    start: int | None = None
    end: int | None = None

    def covers(self, number: int) -> bool:
        return (self.start is None or self.start <= number) and (
            self.end is None or number <= self.end
        )


@dataclass(frozen=True)
class Character:
    name: str
    voices: tuple[VoiceSpan, ...]
    aliases: tuple[str, ...] = ()
    main: bool = False
    # "m", "f", "any" (a disguised character: never judged by gender), or None: learned from
    # the dialogue tags of the project (see fullcast.annotation.attributions)
    gender: str | None = None

    def voice_for(self, volume: str | None) -> str | None:
        """The voice in ``volume``; with no volume, only a voice that never changes."""
        if volume is None:
            plain = [s for s in self.voices if s.start is None and s.end is None]
            return plain[0].voice if plain else None
        number = volume_number(volume)
        if number is None:
            return None
        return next((s.voice for s in self.voices if s.covers(number)), None)


@dataclass(frozen=True)
class Characters:
    narrator: str | None = None
    characters: Mapping[str, Character] = field(default_factory=dict)

    @classmethod
    def load(cls, project: Any, volume: str | None = None) -> Characters:
        """Read ``characters.json``; a missing file means no character is listed yet."""
        path = project.root / CHARACTERS_FILE
        if not path.is_file():
            return cls()
        reader = Reader(path, project, volume)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise reader.fail("not valid JSON") from None
        return parse_characters(data, reader)

    def voice_for(self, name: str, volume: str | None) -> str | None:
        """The voice reading ``name`` (``narrator`` or a character name) in ``volume``."""
        if name == NARRATOR:
            return NARRATOR
        character = self.characters.get(name)
        return character.voice_for(volume) if character else None

    def main_voices(self, volume: str | None) -> set[str]:
        """Voices that need approval in ``volume``: main characters and the narrating one."""
        out: set[str] = set()
        for character in self.characters.values():
            if character.main or character.name == self.narrator:
                if volume is None:
                    out.update(s.voice for s in character.voices)
                elif voice := character.voice_for(volume):
                    out.add(voice)
        return out


def _volume(reader: Reader, value: Any, where: str) -> int:
    number = volume_number(value) if isinstance(value, str) else None
    if number is None:
        raise reader.fail("expected a volume name like 'vol03'", where, value)
    return number


def _spans(reader: Reader, value: Any, where: str) -> tuple[VoiceSpan, ...]:
    if isinstance(value, str):
        return (VoiceSpan(reader.text(value, where, "a voice name")),)
    if not isinstance(value, list) or not value:
        raise reader.fail("voices: expected a voice name or a non-empty list of ranges", where)
    spans: list[VoiceSpan] = []
    for n, item in enumerate(value):
        spot = f"{where} > voices[{n}]"
        item = reader.object(item, spot)
        reader.keys(item, ("voice", "from", "to"), spot, required=("voice",))
        span = VoiceSpan(
            reader.text(item["voice"], spot, "a voice name"),
            _volume(reader, item["from"], spot) if "from" in item else None,
            _volume(reader, item["to"], spot) if "to" in item else None,
        )
        if span.start is not None and span.end is not None and span.start > span.end:
            raise reader.fail("'from' comes after 'to'", spot)
        spans.append(span)
    for n, one in enumerate(spans):
        for other in spans[n + 1 :]:
            low = max(one.start or 0, other.start or 0)
            high = min(
                one.end if one.end is not None else 10**9,
                other.end if other.end is not None else 10**9,
            )
            if low <= high:
                raise reader.fail("two voice ranges overlap", where)
    return tuple(spans)


def parse_characters(data: Any, reader: Reader | None = None) -> Characters:
    """Validate the content of ``characters.json``."""
    reader = reader or Reader(Path(CHARACTERS_FILE))
    top = reader.object(data, "top level")
    reader.keys(top, ("narrator", "characters"), "top level", required=("characters",))
    entries = top["characters"]
    if not isinstance(entries, list):
        raise reader.fail("characters: expected a list of objects", "characters")
    characters: dict[str, Character] = {}
    taken: set[str] = {NARRATOR}
    names: set[str] = set()
    for n, entry in enumerate(entries):
        spot = f"characters[{n}]"
        entry = reader.object(entry, spot)
        if isinstance(entry.get("name"), str):
            spot = f"{spot} ({entry['name']})"
        reader.keys(
            entry, ("name", "aliases", "main", "voices", "gender"), spot, ("name", "voices")
        )
        gender = entry.get("gender")
        if "gender" in entry and gender not in GENDERS:
            raise reader.fail("gender: expected one of " + ", ".join(GENDERS), spot, gender)
        name = reader.text(entry["name"], spot, "a name")
        aliases = entry.get("aliases", [])
        if not isinstance(aliases, list):
            raise reader.fail("aliases: expected a list of names", spot)
        aliases = [reader.text(a, spot, "an alias") for a in aliases]
        # names are unique; an alias may be shared by several characters (a family name),
        # never twice on one character, and never another character's name
        own = [name, *aliases]
        for word in own:
            if word == NARRATOR or own.count(word) > 1 or (word == name and word in taken):
                raise reader.fail(
                    "a name or alias is used twice, or is the reserved name 'narrator'", spot, word
                )
            if word != name and word in names:
                raise reader.fail("an alias is another character's name", spot, word)
        names.add(name)
        taken.update(own)
        characters[name] = Character(
            name=name,
            voices=_spans(reader, entry["voices"], spot),
            aliases=tuple(aliases),
            main=reader.flag(entry.get("main", False), spot, "main"),
            gender=gender,
        )
    for character in characters.values():  # an alias written before the name it repeats
        for alias in character.aliases:
            if alias in names:
                raise reader.fail("an alias is another character's name", character.name, alias)
    narrator = top.get("narrator")
    if narrator is not None and narrator not in characters:
        raise reader.fail("narrator: expected the name of a listed character", "narrator", narrator)
    return Characters(narrator=narrator, characters=characters)


__all__ = ["CHARACTERS_FILE", "Character", "Characters", "CastingError", "VoiceSpan"]
