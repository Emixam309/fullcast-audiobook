"""Made-up sounds and request files for the tests of the review store. Invented content only."""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any


def write_wav(path: Path, seconds: float = 0.2, hz: float = 220.0, rate: int = 8000) -> Path:
    """A short 16-bit tone, made with the standard library."""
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
    return path


def write_flac(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC" + bytes(60))
    return path


def write_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes(60))
    return path


def write_m4a(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x18ftypM4A \x00\x00\x02\x00" + bytes(60))
    return path


def listen_spec(root: Path, *, blind: bool = True, volume: str | None = "vol01") -> dict[str, Any]:
    """A listening request on two lines, three takes each, made in ``root/build/takes``."""
    takes = root / "build" / "takes"
    for name in ("seed-42", "seed-7", "seed-3", "reading-old", "reading-new"):
        write_wav(takes / f"{name}.wav", hz=200 + len(name) * 10)
    spec: dict[str, Any] = {
        "kind": "listen",
        "title": "Which take of the line by the mill?",
        "anonymous": False,
        "blind": blind,
        "items": [
            {
                "id": "line-1",
                "question": "Which take sounds right?",
                "select": "one",
                "defects": ["noise", "wrong word"],
                "facts": [{"label": "Line", "value": "The miller counted his sacks twice."}],
                "variants": [
                    {"label": "seed 42", "audio": "build/takes/seed-42.wav"},
                    {"label": "seed 7", "audio": "build/takes/seed-7.wav"},
                    {"label": "seed 3", "audio": str(takes / "seed-3.wav")},
                ],
            },
            {
                "id": "line-2",
                "question": "Is the new reading better?",
                "select": "several",
                "variants": [
                    {"label": "before", "audio": "build/takes/reading-old.wav"},
                    {"label": "after", "audio": "build/takes/reading-new.wav"},
                ],
            },
        ],
    }
    if volume is not None:
        spec["volume"] = volume
    return spec


def choice_spec(volume: str | None = "vol01") -> dict[str, Any]:
    spec: dict[str, Any] = {
        "kind": "choice",
        "title": "How to say the name of the river?",
        "items": [
            {
                "id": "term-1",
                "question": "Which spelling should the voice read?",
                "facts": [
                    {"label": "Original", "value": "Velmarra"},
                    {"label": "Official translation", "value": "Velm Water"},
                ],
                "options": [
                    {"id": "keep", "text": "Velmarra"},
                    {"id": "translate", "text": "Velm Water"},
                ],
            }
        ],
    }
    if volume is not None:
        spec["volume"] = volume
    return spec


def choice_sounds_spec(root: Path, volume: str | None = "vol01") -> dict[str, Any]:
    """A choice on two tracks heard side by side: options to pick, sounds only played."""
    for name in ("t0001", "t0002"):
        write_wav(root / "build" / "extracts" / f"{name}.wav")
    spec: dict[str, Any] = {
        "kind": "choice",
        "title": "Same melody?",
        "items": [
            {
                "id": "t0001-t0002",
                "question": "Do these two play the same theme?",
                "other": False,
                "variants": [
                    {"label": name, "audio": f"build/extracts/{name}.wav"}
                    for name in ("t0001", "t0002")
                ],
                "options": [
                    {"id": "same_theme", "text": "Same theme"},
                    {"id": "different", "text": "Different"},
                ],
            }
        ],
    }
    if volume is not None:
        spec["volume"] = volume
    return spec


def voice_spec(volume: str = "vol01") -> dict[str, Any]:
    return {
        "kind": "voice",
        "title": "Approve the voice of the ferryman",
        "volume": volume,
        "voice": "Ferryman",
        "items": [],
    }


def write_spec(path: Path, spec: dict[str, Any]) -> Path:
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def made_before_the_boundary(project: Any, spec: dict[str, Any]) -> str:
    """A request made while ``read_up_to`` still let it show (before the owner set or lowered
    it): ``request new`` refuses to make one that the page would hide for good, but a boundary
    moved since leaves such requests behind."""
    import dataclasses

    from fullcast.review.requests import RequestStore

    return RequestStore(dataclasses.replace(project, read_up_to=None)).create(spec)
