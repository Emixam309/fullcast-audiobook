"""The reading boundary of media: readable, hidden, admitted for a volume or the common part."""

from __future__ import annotations

import pytest

from fullcast.media.boundary import (
    admitted_refs,
    is_admitted,
    is_readable,
    media_item_volume,
    readable_refs,
    redaction_volume,
)
from fullcast.media.config import MediaItemRef
from media_builder import add_source, media_project

READ = MediaItemRef("serie-s1", "e01")  # vol01
LATER = MediaItemRef("serie-s1", "e02")  # vol03
LOOSE = MediaItemRef("serie-s1", "e03")  # no volume
OTHER = MediaItemRef("other-show", "e01")  # story = "other", no volume


def setup(tmp_path, read_up_to):
    project = media_project(tmp_path, read_up_to=read_up_to)
    add_source(project, codes=("e01", "e02", "e03"), volumes=("vol01", "vol03", None))
    config = add_source(
        project, name="other-show", codes=("e01",), volumes=(None,), story="other", dub="other"
    )
    return project, config


def test_without_a_boundary_everything_is_readable_and_admitted(tmp_path):
    project, config = setup(tmp_path, None)
    for ref in (READ, LATER, LOOSE, OTHER):
        assert is_readable(project, config, ref)
        assert is_admitted(project, config, ref, None)
        assert is_admitted(project, config, ref, "vol01")
    assert readable_refs(project, config) == [READ, LATER, LOOSE, OTHER]


def test_an_media_item_of_a_volume_read_is_readable(tmp_path):
    project, config = setup(tmp_path, "vol02")
    assert media_item_volume(config, READ) == "vol01"
    assert is_readable(project, config, READ)
    assert is_admitted(project, config, READ, None)
    assert is_admitted(project, config, READ, "vol01")
    assert is_admitted(project, config, READ, "vol05")
    assert redaction_volume(project, config, READ) == "vol01"


def test_the_volume_read_up_to_is_readable(tmp_path):
    project, config = setup(tmp_path, "vol03")
    assert is_readable(project, config, LATER)


def test_an_media_item_past_the_boundary_is_hidden_and_admitted_from_its_volume_on(tmp_path):
    project, config = setup(tmp_path, "vol02")
    assert not is_readable(project, config, LATER)
    assert is_admitted(project, config, LATER, "vol03")
    assert is_admitted(project, config, LATER, "vol04")
    assert not is_admitted(project, config, LATER, "vol02")
    assert not is_admitted(project, config, LATER, "vol01")
    assert not is_admitted(project, config, LATER, None)
    assert redaction_volume(project, config, LATER) == "vol03"


def test_an_unattached_media_item_of_a_book_source_is_hidden_and_admitted_nowhere(tmp_path):
    project, config = setup(tmp_path, "vol02")
    assert media_item_volume(config, LOOSE) is None
    assert not is_readable(project, config, LOOSE)
    for volume in (None, "vol01", "vol03", "vol99"):
        assert not is_admitted(project, config, LOOSE, volume)
    assert redaction_volume(project, config, LOOSE) is None


@pytest.mark.parametrize("read_up_to", ["vol00", "vol02"])
def test_a_source_of_another_story_is_readable_and_admitted_everywhere(tmp_path, read_up_to):
    project, config = setup(tmp_path, read_up_to)
    assert is_readable(project, config, OTHER)
    for volume in (None, "vol01", "vol03"):
        assert is_admitted(project, config, OTHER, volume)
    assert redaction_volume(project, config, OTHER) == "vol00"


def test_readable_and_admitted_lists_follow_the_config_order(tmp_path):
    project, config = setup(tmp_path, "vol02")
    assert readable_refs(project, config) == [READ, OTHER]
    assert readable_refs(project, config, dub="other") == [OTHER]
    assert admitted_refs(project, config, "vol03") == [READ, LATER, OTHER]
    assert admitted_refs(project, config, "vol03", dub="serie-s1") == [READ, LATER]
    assert admitted_refs(project, config, None) == [READ, OTHER]
