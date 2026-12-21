"""Helpers of the Music tab's tests: a sheet, an open transition request, a POST. Invented
content only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ui_client import call

from fullcast.music import paths
from fullcast.review.requests import RequestStore

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from transition_builder import transition_spec  # noqa: E402


def post(server, path: str, body: dict) -> object:
    return call(server, path, "POST", headers={"Content-Type": "application/json"},
                body=json.dumps(body).encode())  # fmt: skip


def sheet(project, track: str, **fields) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, **fields}), encoding="utf-8")


def open_request(project, track: str, sounds: list[str]) -> str:
    spec = transition_spec(project.root, sound=sounds[0])
    spec["title"] = f"Transitions of {track}"
    first = spec["items"][0]
    spec["items"] = []
    for sound in sounds:
        transition_spec(project.root, sound=sound)
        item = json.loads(json.dumps(first))
        item.update(id=sound, transition=sound)
        item["variants"][0].update(label=track, audio=f"build/music/listen/{sound}.flac")
        spec["items"].append(item)
    return RequestStore(project).create(spec)
