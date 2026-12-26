"""The files of a source: fingerprints, codes read in the names, the private map, refresh."""

from __future__ import annotations

import json
import os

import pytest

from fullcast.media import files
from fullcast.media.config import MediaItemRef, load_config
from fullcast.media.errors import MediaError
from fullcast.media.files import FileEntry
from media_builder import add_source, media_item_description, media_project


def test_the_fingerprint_ignores_the_date_and_sees_a_changed_first_byte(tmp_path):
    path = tmp_path / "a.mkv"
    path.write_bytes(b"x" * 3_000_000)
    first = files.fingerprint(path)
    assert first.startswith("3000000:") and len(first.split(":")[1]) == 32
    os.utime(path, (1_000_000, 1_000_000))
    assert files.fingerprint(path) == first
    path.write_bytes(b"y" + b"x" * 2_999_999)
    assert files.fingerprint(path) != first


def test_the_fingerprint_of_a_small_file_is_its_size_and_its_hash(tmp_path):
    path = tmp_path / "a.mkv"
    path.write_bytes(b"abc")
    assert files.fingerprint(path).startswith("3:")


@pytest.mark.parametrize(
    ("names", "codes"),
    [
        (
            ["Serie 2019 S01E05 1080p.mkv", "Serie 2019 S01E06 1080p.mkv"],
            ["s01e05", "s01e06"],
        ),
        (
            ["Serie 1080p - 05.mkv", "Serie 1080p - 12.mkv", "Serie 1080p - 07.mkv"],
            ["e05", "e12", "e07"],
        ),  # fmt: skip
        (["The start.mkv", "A middle.mkv", "Coda.mkv"], ["e03", "e01", "e02"]),
    ],
    ids=["season-episode", "one-varying-number", "no-number"],
)
def test_media_item_codes(names, codes):
    assert files.media_item_codes(names) == codes


def test_codes_fall_back_to_the_order_when_a_name_has_two_season_numbers():
    names = ["S01E01 S01E02.mkv", "S01E03.mkv"]
    assert files.media_item_codes(names) == ["e01", "e02"]


def test_the_media_item_files_of_the_builder_have_distinct_fingerprints_and_scan_finds_only_them(
    tmp_path,
):
    project = media_project(tmp_path)
    config = add_source(project, codes=("e01", "e02", "e03"), volumes=(None, None, None))
    source = config.source("serie-s1")
    prints = [media_item.fingerprint for media_item in source.media_items]
    assert len(set(prints)) == 3
    found = files.scan(source.folder, None)
    assert [path.name for path in found] == ["e01.mkv", "e02.mkv", "e03.mkv"]
    assert [files.fingerprint(path) for path in found] == prints


def test_scan_keeps_the_files_of_the_pattern_sorted_by_name(tmp_path):
    for name in ("b.mkv", "a.mkv", "notes.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    (tmp_path / "sub.mkv").mkdir()
    assert [p.name for p in files.scan(tmp_path, "*.mkv")] == ["a.mkv", "b.mkv"]
    assert len(files.scan(tmp_path, None)) == 3


def test_the_file_map_round_trips(tmp_path):
    project = media_project(tmp_path)
    entries = {"e01": FileEntry("one.mkv", 10, "10:abc")}
    files.save_files(project, "serie-s1", entries)
    path = project.build_dir / "private" / "media" / "sources" / "serie-s1" / "files.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "format": 1,
        "files": {"e01": {"name": "one.mkv", "bytes": 10, "fingerprint": "10:abc"}},
    }
    assert files.load_files(project, "serie-s1") == entries
    assert files.load_files(project, "other") == {}


def test_locate_finds_a_renamed_file_by_its_fingerprint(tmp_path):
    project = media_project(tmp_path)
    config = add_source(project, codes=("e01", "e02"), volumes=(None, None))
    source = config.source("serie-s1")
    ref = MediaItemRef("serie-s1", "e02")
    files.save_files(project, "serie-s1", {})
    assert files.locate(project, config, ref) == source.folder / "e02.mkv"
    (source.folder / "e02.mkv").rename(source.folder / "renamed.mkv")
    assert files.locate(project, config, ref) == source.folder / "renamed.mkv"
    assert files.load_files(project, "serie-s1")["e02"].name == "renamed.mkv"
    (source.folder / "renamed.mkv").unlink()
    assert files.locate(project, config, ref) is None


def test_refresh_finds_a_new_file_and_keeps_the_media_item_of_a_file_gone(tmp_path):
    project = media_project(tmp_path)
    config = add_source(project, codes=("e01", "e02"), volumes=("vol01", None))
    folder = config.source("serie-s1").folder
    (folder / "e03.mkv").write_text(json.dumps(media_item_description("e03")), encoding="utf-8")
    (folder / "e01.mkv").unlink()
    refreshed, new, gone = files.refresh(project, config, "serie-s1")
    assert new == ["e03"] and gone == ["e01"]
    codes = [e.code for e in refreshed.source("serie-s1").media_items]
    assert codes == ["e01", "e02", "e03"]
    assert refreshed.media_item(MediaItemRef("serie-s1", "e01")).volume == "vol01"
    assert refreshed.media_item(MediaItemRef("serie-s1", "e03")).volume is None
    assert sorted(files.load_files(project, "serie-s1")) == ["e02", "e03"]
    assert load_config(project) != refreshed  # the caller saves the config


def test_refresh_gives_a_free_code_when_the_name_gives_a_code_already_taken(tmp_path):
    project = media_project(tmp_path)
    config = add_source(project, codes=("e01",), volumes=(None,))
    folder = config.source("serie-s1").folder
    (folder / "e01.mkv").rename(folder / "e01 old.mkv")
    (folder / "e01.mkv").write_text(json.dumps(media_item_description("x")), encoding="utf-8")
    refreshed, new, gone = files.refresh(project, config, "serie-s1")
    assert new == ["e02"] and gone == []


def test_a_fingerprint_that_fails_in_refresh_is_told_by_code_only(tmp_path, monkeypatch):
    project = media_project(tmp_path, read_up_to="vol02")
    config = add_source(project, codes=("e01",), volumes=(None,))
    folder = config.source("serie-s1").folder
    secret = "e02 The Hidden Duel.mkv"
    (folder / secret).write_text(json.dumps(media_item_description("e02")), encoding="utf-8")
    real = files.fingerprint

    def failing(path):
        if path.name == secret:
            raise OSError(f"cannot read {path}")
        return real(path)

    monkeypatch.setattr(files, "fingerprint", failing)
    with pytest.raises(MediaError) as caught:
        files.refresh(project, config, "serie-s1")
    assert caught.value.code == "fingerprint_failed"
    assert "Hidden Duel" not in caught.value.render()
