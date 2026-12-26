"""A project with a media source of three media items and two tracks, for the recognize tests."""

from __future__ import annotations

import hashlib
import json

import pytest

import fake_media_session
from fullcast import cli
from fullcast.music import paths
from media_builder import add_source, media_project
from music_builder import write_settings

PLANTED = "Wolfsbane"


def project_with_media_items(tmp_path):
    """Media items e01 (vol01, read), e02 (vol02, hidden) prepared, e03 (vol02) not prepared;
    two tracks whose titles and file names hold the planted word."""
    project = media_project(tmp_path, read_up_to="vol01")
    add_source(project, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", "vol02"))
    folder = project.root.parent / "media-media_items" / "serie-s1"
    (folder / "e02.mkv").rename(folder / f"e02 {PLANTED}.mkv")
    with pytest.MonkeyPatch.context() as patch:
        fake_media_session.install(patch)
        assert cli.main(["media", "prepare", "serie-s1", "e01-e02",
                         "--project", str(project.root)]) == 0  # fmt: skip
    write_settings(project)
    tracks = tmp_path / "tracks"
    tracks.mkdir()
    entries = []
    for number in (1, 2):
        path = tracks / f"{PLANTED} theme {number}.flac"
        path.write_bytes(b"fLaC" + bytes([number]))
        entries.append({
            "id": f"t000{number}", "name": path.name, "folder": "tracks",
            "title": f"{PLANTED} Theme {number}",
            "files": [{"path": path.as_posix(), "size": path.stat().st_size,
                       "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}],
        })  # fmt: skip
    paths.library_path(project).write_text(
        json.dumps({"format": 1, "next": 3, "tracks": entries}), encoding="utf-8"
    )
    return project
