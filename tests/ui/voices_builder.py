"""Builders for the Voices tab's tests: an invented work whose cast has a narrator approved by
hand, a main character to approve, a minor one with a fallback written, and a voice that reads
no line. References are real (short) WAV files with their transcripts.

The work reads up to vol02: vol01 is read, vol03 is restricted. Every word of the story and of
the references is marked ``Zq`` so that a test can look for it in any answer.
"""

from __future__ import annotations

import json
import math
import struct
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plan_builder import english_work, narr, quote, write_chapter  # noqa: E402

VOICES = {
    "narrator": {"refs": {"calm": "voices/narrator/calm.wav"}, "approved": True},
    "Ilse": {"refs": {"calm": "voices/ilse/calm.wav", "anger": "voices/ilse/anger.wav"}},
    "Brann": {"refs": {"calm": "voices/brann/calm.wav"}, "fallbacks": {"anger": "calm"}},
    "Gate guard": {"refs": {"calm": "voices/guard/calm.wav"}},
}
SEGMENTS = (
    narr("0001", 0, "Zq the orchard was white."),
    quote("0002", 1, '"Zq you are late," '),
    quote("0003", 2, '"Zq get out!" ', family="anger"),
    quote("0004", 3, '"Zq never again," ', voice="Brann", family="anger"),
    quote("0005", 4, '"Zq what was that?" ', family="fear"),
    narr("0006", 5, "Zq night fell."),
)
# what may never come back for a restricted volume
SECRETS = ("Zq", "Ilse", "Brann", "narrator", "calm", "anger", "/media/", "voices/", "Words of")


def write_wav(path: Path, seconds: float = 0.3, hz: float = 220.0, rate: int = 8000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / rate)))
        for i in range(int(seconds * rate))
    )
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames)


def work(tmp_path: Path):
    """The test work (read up to vol02), its vol01 and vol03 annotated alike."""
    project = english_work(tmp_path, read_up_to="vol02", voices=VOICES)
    for entry in VOICES.values():
        for relative in entry["refs"].values():
            write_wav(project.root / relative)
            name = relative.rsplit("/", 1)[1].removesuffix(".wav")
            (project.root / relative).with_suffix(".txt").write_text(
                f"Zq words of the {name} reference.", encoding="utf-8"
            )
    for volume in ("vol01", "vol03"):
        write_chapter(project, *SEGMENTS, volume=volume, chapter="01")
    return project


def cast_data(project) -> dict:
    return json.loads((project.root / "cast.json").read_text(encoding="utf-8"))


def write_cast(project, data: dict) -> None:
    (project.root / "cast.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def audition_files(project, volume="vol01", voice="Ilse", keys=("calm", "anger"), fallback=(),
                   via=(), record=True) -> Path:  # fmt: skip
    """An audition folder as ``fullcast audition`` leaves it, written by lot 1's own writer
    (``casting.audition``: its folder and file names, ``listen.txt`` by ``_write_listing``,
    the record of what was heard): one folder per voice, for each key the reference copied as
    the engine would hear it (the original file: not prepared in these tests) and an example.
    ``fallback``: keys that are a fallback written in cast.json; ``via``: ``(from, key)`` pairs,
    the example of a fallback (``--fallbacks``)."""
    from fullcast.casting import audition
    from fullcast.casting.approval import record_audition
    from fullcast.casting.cast import Cast

    cast = Cast.load(project, volume)
    played = cast.voices[cast.voices[voice].same_as or voice]
    hidden = project.is_restricted(volume)
    previous = audition._previous(project, volume) if hidden else None

    def example(key, source=None):
        return audition.Example(voice=voice, key=key, take=None, line="01/0002",
                                text="Zq words", lines=1, families=[source or key],
                                fallback=key in fallback, via=source)  # fmt: skip

    examples = [example(key) for key in keys] + [example(key, source) for source, key in via]
    folders, stems = audition._names(examples, hidden, previous)
    folder = project.root / "build" / "audition" / volume
    result = audition.AuditionResult(volume, folder, hidden=hidden)
    numbers: dict[str, int] = {}
    for item in examples:
        target = folder / folders[voice]
        target.mkdir(parents=True, exist_ok=True)
        stem = stems[(voice, item.key)]
        reference = target / f"{stem}.reference.wav"
        audition._copy(cast.ref_path(played.refs[item.key]), reference)
        if item.via is not None:
            numbers[voice] = numbers.get(voice, 0) + 1
        sample = target / audition._sample_name(item, stem, hidden, numbers.get(voice, 0))
        write_wav(sample, hz=330.0)
        result.heard.append(audition.Heard(item, reference, sample, prepared=False))
        if record:
            record_audition(project, volume, voice, item.key, cast)
    result.commands[voice] = audition.approve_command(
        voice, audition.approval_scope(cast, voice, volume)
    )
    result.labels = {folders[v]: v for v in folders} if hidden else {}
    audition._write_listing(project, result, folders, previous, stems)
    return folder
