"""A work with one source without names, for the page's routes of the voices found in media.

``serie-s1`` (its own dub): ``e01`` tied to vol01 and ``e02`` to vol02 (read, with the shared
project's ``read_up_to = vol02``), ``e03`` to vol05 (not read). Three groups:
``group-0001`` (e01, e02), ``group-0002`` (e01 and e03: mixed), ``group-0003`` (e03 only).
Each clip is a small valid WAV written here, as the page serves it.
"""

from __future__ import annotations

import math
import struct
import wave

from fullcast.media.config import MediaItemRef, load_config
from fullcast.media.state import MediaItemState, StepState, write_state
from fullcast.project import Project
from fullcast.scout import groups
from fullcast.scout.clips import Clip, clip_path, write_clips
from fullcast.scout.speakers import Row, load_table, save_table
from media_builder import add_source
from scout_builder import write_cast

SOURCE = "serie-s1"
SHOWN = ("Ilvane", "Corrick")
NOT_SHOWN = "Zorvath"  # a voice only a volume not read plays
GROUPS = {
    "group-0001": {"e01": (100, 300), "e02": (100,)},
    "group-0002": {"e01": (500,), "e03": (100, 300, 500)},
    "group-0003": {"e03": (700, 900)},
}
SECONDS = 1.5


def clip_name(code: str, start: int) -> str:
    return f"{SOURCE}_{code}_{start * 100:07d}"


def _wav(path, seconds: float = 0.1, rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(
        struct.pack("<h", int(3000 * math.sin(i / 8))) for i in range(int(seconds * rate))
    )
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames)


def _clip(ident: str, start: float) -> Clip:
    numbers = dict.fromkeys(
        ("lead", "tail", "edge_db", "db", "f0", "f0_high", "voiced", "centroid", "flatness",
         "clipping", "floor_db", "overlap", "word_prob_min", "agreement", "lang_prob"),
        0.0,
    )  # fmt: skip
    return Clip(id=ident, unit=f"u{int(start)}", bytes=1000, sha256="0" * 64, start=start,
                seconds=SECONDS, text_source="heard", **numbers)  # fmt: skip


def media_voices_project(project: Project) -> Project:
    """The source, its clips and their sounds, ``groups.json``, one line per group, the cast
    and the state of the media items."""
    add_source(project, SOURCE, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", "vol05"))
    write_cast(project, (*SHOWN, NOT_SHOWN), heard=SHOWN)
    by_media_item: dict[str, list[Clip]] = {}
    for members in GROUPS.values():
        for code, starts in members.items():
            for start in starts:
                ident = clip_name(code, start)
                by_media_item.setdefault(code, []).append(_clip(ident, float(start)))
                _wav(clip_path(project, ident))
    for code, clips in by_media_item.items():
        write_clips(project, MediaItemRef(SOURCE, code), sorted(clips, key=lambda c: c.start))
    found = []
    for rank, (ident, members) in enumerate(GROUPS.items()):
        clips = tuple(clip_name(code, s) for code, starts in members.items() for s in starts)
        found.append(
            groups.Group(
                id=ident,
                centre=(float(rank), 1.0, 0.0),
                clips=clips,
                media_items={f"{SOURCE}:{code}": len(s) for code, s in members.items()},
                seconds=SECONDS * len(clips),
                representatives=clips,  # e03's too: the boundary may have moved since
            )
        )
    groups.write_groups(project, SOURCE, found)
    config = load_config(project)
    table = load_table(project)
    for ident in GROUPS:
        table = table.with_row(Row(id=ident, dub=SOURCE, speaker=ident))
    save_table(project, config, table, expect=table.stamp)
    done = {"transcribe": StepState(state="done")}
    write_state(project, MediaItemRef(SOURCE, "e01"), MediaItemState(steps=done, alerts=("loud",)))
    write_state(project, MediaItemRef(SOURCE, "e02"), MediaItemState(steps=done))
    return project
