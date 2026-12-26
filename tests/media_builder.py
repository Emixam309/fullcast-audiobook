"""Builders for the media tests: a project, invented media items and a source of them.

A media item file of the tests is the JSON description of the media item (its tracks, the sound of
each audio track, the text of each subtitle track): every file has its own content, so its own
fingerprint, and the folder of a source holds nothing but its media items.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fullcast.media.config import MediaConfig, MediaItem, Selector, Source, load_config, save_config
from fullcast.media.files import fingerprint
from fullcast.project import Project, write_new_project

LANGUAGE = "en"


def media_project(tmp_path: Path, read_up_to: str | None = None) -> Project:
    """A fresh project in ``tmp_path/work``, with ``read_up_to`` when given."""
    root = tmp_path / "work"
    write_new_project(root, title="Test Work", language=LANGUAGE, author="Someone")
    if read_up_to is not None:
        config = root / "project.toml"
        text = config.read_text(encoding="utf-8")
        line = f'read_up_to = "{read_up_to}"'
        config.write_text(text.replace('# read_up_to = "vol03"', line), encoding="utf-8")
    project = Project.load(root)
    assert project.read_up_to == read_up_to  # the template changed: the line was not replaced
    return project


def _track(index: int, kind: str, codec: str, language: str | None, channels: int, seconds):
    return {
        "index": index,
        "kind": kind,
        "codec": codec,
        "language": language,
        "title": "",
        "channels": channels,
        "seconds": seconds,
    }


def media_item_description(
    code: str,
    *,
    seconds: float = 60.0,
    audio: Mapping[str, Any] | None = None,
    subtitles: Mapping[int, str] | None = None,
    tracks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The JSON description of a media item.

    ``audio``: the sound of its audio track (default: silence, no words); ``subtitles``: the
    text of each subtitle track by its index; ``tracks``: default one video track, one audio
    track in the project's language and one track per subtitle given.
    """
    subtitles = dict(subtitles or {})
    sound = dict(audio) if audio is not None else {"seconds": seconds, "words": [], "loud": []}
    sound.setdefault("voices", [])
    if tracks is None:
        tracks = [
            _track(0, "video", "h264", None, 0, seconds),
            _track(1, "audio", "aac", LANGUAGE, 2, seconds),
            *(_track(i, "subtitle", "ass", LANGUAGE, 0, seconds) for i in sorted(subtitles)),
        ]
    audio_index = next((t["index"] for t in tracks if t["kind"] == "audio"), 1)
    return {
        "media_item": code,
        "seconds": seconds,
        "tracks": tracks,
        "audio": {str(audio_index): sound},
        "subtitles": {str(i): text for i, text in subtitles.items()},
    }


def audiobook_description(
    name: str, *, sound: Mapping[str, Any], chapters: tuple[tuple[float, float], ...] = ()
) -> dict[str, Any]:
    """An audio file of an audiobook: a cover picture, one audio track, chapter times."""
    seconds = float(sound["seconds"])
    tracks = [
        _track(0, "video", "mjpeg", None, 0, seconds),
        _track(1, "audio", "aac", LANGUAGE, 1, seconds),
    ]
    description = media_item_description(name, seconds=seconds, audio=sound, tracks=tracks)
    return {**description, "chapters": [list(chapter) for chapter in chapters]}


def add_source(
    project: Project,
    name: str = "serie-s1",
    codes: tuple[str, ...] = ("e01", "e02"),
    volumes: tuple[str | None, ...] = ("vol01", None),
    media_items: Mapping[str, Mapping[str, Any]] | None = None,
    **fields: Any,
) -> MediaConfig:
    """Write one media item file per code in a folder outside the project, and the source in
    ``media/media.toml``; return the config saved. ``media_items``: a description by code (default
    ``media_item_description(code)``); ``fields``: any other field of ``Source``."""
    if len(volumes) != len(codes):
        raise ValueError("one volume (or None) per code")
    folder = project.root.parent / "media-media_items" / name
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for code, volume in zip(codes, volumes, strict=True):
        description = (media_items or {}).get(code) or media_item_description(code)
        path = folder / f"{code}.mkv"
        path.write_text(json.dumps(description), encoding="utf-8")
        made.append(MediaItem(code=code, fingerprint=fingerprint(path), volume=volume))
    values: dict[str, Any] = {
        "name": name,
        "folder": folder,
        "pattern": None,
        "access": "auto",
        "dub": name,
        "language": project.language,
        "story": "book",
        "separate": True,
        "speaker": None,
        "audio": Selector(),
        "subtitles": (),
        "media_items": tuple(made),
    }
    values.update(fields)
    config = load_config(project).with_source(Source(**values))
    save_config(project, config)
    return config
