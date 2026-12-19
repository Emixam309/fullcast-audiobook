"""Builders for the Takes tab's tests: a work whose chapters are planned, stored and assembled
by lot 1 itself (``build_plan``, ``take_builder.store``, ``assemble_chapter``), so that the
timeline, the extracts to relisten and the take records are the real files, never a copy of
their format written by hand.

The work reads up to vol02: vol01 is read, vol03 is restricted. Every word of the story is
marked ``Zq`` so that a test can look for it in any answer.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from fullcast.assembly.chapter import assemble_chapter, chapter_path
from fullcast.engine import cache
from fullcast.engine.plan import build_plan
from fullcast.quality.verdict import Reason, Verdict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plan_builder import english_work, narr, quote, tag, write_chapter  # noqa: E402
from take_builder import RATE, store, tone  # noqa: E402

SEGMENTS = (
    narr("0001", 0, "Zq orchard heading."),
    narr("0002", 1, "The Zq orchard was white with blossom."),
    quote("0003", 2, '"You are Zq late," '),
    tag("0004", 2, "said Ilse."),
    narr("0005", 3, "Zq night fell over the hill.", scene=True),
    quote("0006", 4, '"Then we Zq wait," ', voice="Brann", family="anger", nuance="Zq dry"),
)
# what may never come back for a restricted volume
SECRETS = ("Zq", "Ilse", "Brann", "orchard", "anger", "narrator", "calm", "/media/")

BELOW = Verdict(0.5, (Reason("cut_end", 0.4),))
TAG_ALONE = Verdict(0.95, (Reason("tag_alone", 1.0),))


def work(tmp_path: Path):
    """The test work (read up to vol02)."""
    return english_work(tmp_path, read_up_to="vol02")


def assembled(project, volume="vol01", chapter="01", segments=SEGMENTS, verdicts=None,
              seconds=1.0, attempts=None):  # fmt: skip
    """A chapter annotated, its takes stored (``verdicts``: by segment id of the take's first
    segment, a ``Verdict``; ``attempts`` likewise), then assembled with its extracts.
    Returns the plan."""
    verdicts = verdicts or {}
    attempts = attempts or {}
    if volume != "vol01":  # other words, so that no take is shared with vol01
        segments = tuple(_other(s, volume) for s in segments)
    write_chapter(project, *segments, volume=volume, chapter=chapter)
    plan = build_plan(project, volume, chapter)
    for take in plan:
        first = take.segment_ids[0]
        path = store(project.root, take.key, tone(seconds), verdict=verdicts.get(first))
        if first in attempts:
            record = path.with_name(path.stem + ".transcript.json")
            data = json.loads(record.read_text(encoding="utf-8"))
            data["attempts"] = attempts[first]
            record.write_text(json.dumps(data), encoding="utf-8")
    assemble_chapter(plan, project.root)
    return plan


def annotated(project, volume="vol01", chapter="02", segments=SEGMENTS):
    """A chapter annotated but not assembled."""
    write_chapter(project, *segments, volume=volume, chapter=chapter)


def _other(segment, volume):
    import dataclasses

    return dataclasses.replace(segment, text=segment.text.replace("Zq", f"Zq{volume}"))


def timeline_file(project, volume="vol01", chapter="01") -> Path:
    return chapter_path(project.root, volume, chapter).with_name(f"{chapter}.timeline.json")


def read_timeline(project, volume="vol01", chapter="01") -> dict:
    return json.loads(timeline_file(project, volume, chapter).read_text(encoding="utf-8"))


def rewrite_timeline(project, data, volume="vol01", chapter="01") -> None:
    """The timeline replaced, still naming its audio's size and time (as lot 1 writes it)."""
    audio = chapter_path(project.root, volume, chapter)
    if isinstance(data, dict):
        stat = audio.stat()
        data.setdefault("audio_size", stat.st_size)
        data.setdefault("audio_mtime_ns", stat.st_mtime_ns)
    timeline_file(project, volume, chapter).write_text(json.dumps(data), encoding="utf-8")


def many_takes(project, count: int, volume="vol01", chapter="01", seconds=0.05) -> None:
    """A chapter of ``count`` takes of ``seconds`` each, written as lot 1 writes one (a WAV
    file and its timeline), without planning: the annotation has one segment per take."""
    from fullcast.annotation.model import Segment
    from fullcast.engine.wav import wav_header

    segments = tuple(
        Segment(f"{i + 1:04d}", i, "narr", f"Zq line {i + 1}.", voice="narrator", family="calm")
        for i in range(count)
    )
    write_chapter(project, *segments, volume=volume, chapter=chapter)
    per = int(RATE * seconds)
    total = per * count
    audio = chapter_path(project.root, volume, chapter)
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(wav_header(total, RATE) + bytes(4 * total))
    takes = []
    for i in range(count):
        key = f"{i:032x}"
        takes.append({"key": key, "mark": "m", "segment_ids": [f"{i + 1:04d}"], "pause": 0.0,
                      "start": i * seconds, "end": (i + 1) * seconds,
                      "start_sample": i * per, "end_sample": (i + 1) * per})  # fmt: skip
        if i % 50 == 0:
            store(project.root, key, tone(0.01), verdict=BELOW if i % 100 == 0 else None)
    stat = audio.stat()
    rewrite_timeline(project, {
        "format": 2, "volume": volume, "chapter": chapter, "rate": RATE,
        "audio": audio.name, "audio_size": stat.st_size, "audio_mtime_ns": stat.st_mtime_ns,
        "samples": total, "seconds": total / RATE, "takes": takes,
    }, volume, chapter)  # fmt: skip


def write_audit(project, volume, to_listen) -> Path:
    path = project.root / "build" / "audit" / f"{volume}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"volume": volume, "audited": 1, "not_made": 0, "without_words": 0,
            "chapters_without_places": [], "retakes": [], "warnings": [], "to_listen": to_listen,
            "by_word": {}, "by_kind": {}, "by_voice": {}}  # fmt: skip
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def record_path(project, key) -> Path:
    audio = cache.take_audio(project.root, key)
    return audio.with_name(audio.stem + ".transcript.json")


def close(a: float, b: float) -> bool:
    return math.isclose(a, b, abs_tol=1e-6)
