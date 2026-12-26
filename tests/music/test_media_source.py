"""fullcast.music.media_source: the media items of the media work, as the music reads them."""

from __future__ import annotations

import dataclasses

import pytest

import fake_media_session
from fullcast import cli
from fullcast.media.config import load_config, save_config
from fullcast.media.errors import MediaError
from fullcast.music import media_source
from media_builder import add_source, media_project


def prepared(tmp_path, codes=("e01", "e02"), volumes=("vol01", None), only=None, read_up_to=None):
    """A media project whose source ``serie-s1`` is prepared (``only``: those codes only)."""
    project = media_project(tmp_path, read_up_to=read_up_to)
    add_source(project, codes=codes, volumes=volumes)
    with pytest.MonkeyPatch.context() as patch:
        fake_media_session.install(patch)
        args = ["media", "prepare", "serie-s1", *([only] if only else [])]
        assert cli.main([*args, "--project", str(project.root)]) == 0
    return project


def test_media_items_give_their_volume_and_language(tmp_path):
    project = prepared(tmp_path)
    found = media_source.media_items(project, "serie-s1")
    assert [(e.source, e.code, e.volume) for e in found] == [
        ("serie-s1", "e01", "vol01"),
        ("serie-s1", "e02", None),
    ]
    assert {e.language for e in found} == {project.language}
    assert media_source.media_items(project) == found


def test_the_rest_track_is_there_only_when_up_to_date(tmp_path):
    project = prepared(tmp_path, only="e01")
    first, second = media_source.media_items(project)
    assert media_source.rest_track(project, first).is_file()
    assert media_source.rest_track(project, second) is None  # not prepared
    assert media_source.available(project)
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, separator="roformer")))  # fmt: skip
    assert media_source.rest_track(project, first) is None  # stale
    assert not media_source.available(project)


def test_lines_and_words_are_refused_for_a_volume_the_media_item_is_not_admitted_for(tmp_path):
    project = prepared(tmp_path, volumes=("vol02", None), read_up_to="vol01")
    first = media_source.media_items(project)[0]
    assert not media_source.admitted(project, first, "vol01")
    with pytest.raises(MediaError) as caught:
        media_source.lines(project, first, for_volume="vol01")
    assert caught.value.code == "media_item_not_admitted"
    assert media_source.admitted(project, first, "vol02")
    assert media_source.words(project, first, for_volume="vol02") == []
