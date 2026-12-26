"""A volume of assembled chapters, a mix of one of them and a finished book, for what goes from
an instant of the book to a take (``assembly.book_time``)."""

from __future__ import annotations

import struct
from types import SimpleNamespace

from fullcast.assembly import m4b
from fullcast.assembly.chapter import assemble_chapter
from fullcast.engine.plan import build_plan
from fullcast.music import mixes
from music_builder import cue, plan_data, write_plan, write_settings
from plan_builder import english_work, narr, quote, tag, write_chapter
from take_builder import store, tone

SEGMENTS = (
    narr("0001", 0, "Zq heading."),
    narr("0002", 1, "The Zq orchard was white."),
    quote("0003", 2, '"You are Zq late," '),
    tag("0004", 2, "said Ilse."),
    narr("0005", 3, "Zq night fell.", scene=True),
    quote("0006", 4, '"Then we Zq wait."', voice="Brann"),
)


def assembled(project, volume="vol01", chapter="01", seconds=1.0):
    """A chapter of six takes of ``seconds`` each, assembled; returns its timeline."""
    write_chapter(project, *SEGMENTS, volume=volume, chapter=chapter)
    plan = build_plan(project, volume, chapter)
    for take in plan:
        store(project.root, take.key, tone(seconds))
    return assemble_chapter(plan, project.root).timeline


def book_work(tmp_path, chapters=("01", "02", "03"), volumes=("vol01", "vol03")):
    """A work read up to vol02, the same chapters assembled in each volume."""
    project = english_work(tmp_path, read_up_to="vol02")
    for volume in volumes:
        for chapter in chapters:
            assembled(project, volume, chapter)
    return project


def mixed(project, timeline, lead=5.0, tail=3.0):
    """The chapter of ``timeline`` given a music plan and a mix: ``lead`` seconds of music,
    the voice, ``tail`` seconds more. Returns the length of the mix in seconds."""
    volume, chapter = timeline.volume, timeline.chapter
    write_settings(project)
    write_plan(project, plan_data(cue(), volume=volume, chapter=chapter), volume, chapter)
    seconds = lead + timeline.samples / timeline.rate + tail
    mixes.part_path(project, volume, chapter).write_bytes(b"a mix")
    rendered = SimpleNamespace(samples=round(seconds * 48000), voice_offset=round(lead * 48000),
                               tail=round(tail * 48000), cues=(), coverage=1.0,
                               warnings=())  # fmt: skip
    mixes.write_mix(project, volume, chapter, rendered, "a print")
    return seconds


def finished(project, seconds, volume="vol01"):
    """A book of that length, as far as its header says."""
    header = struct.pack(">I4s", 108, b"mvhd") + bytes(12)
    header += struct.pack(">II", 1000, round(seconds * 1000)) + bytes(80)
    path = m4b.book_path(project, volume)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack(">I4s", len(header) + 8, b"moov") + header)
    return path
