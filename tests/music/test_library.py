"""``music/library.json``: tracks known by their content, ids never reused, one writer at a time."""

from __future__ import annotations

import json
import threading
import time

import pytest

from fullcast.music import paths
from fullcast.music.library import (
    AUDIO_SUFFIXES,
    Decoded,
    Library,
    Track,
    TrackFile,
    add_file,
    group,
    load_library,
    update_library,
)
from fullcast.music.paths import MusicError
from music_builder import write_settings

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


def found(path: str, sha: str, size: int = 100) -> TrackFile:
    return TrackFile(path=path, sha256=sha, size=size)


def everything_exists(path: str) -> bool:
    return True


def nothing_exists(path: str) -> bool:
    return False


def add(library: Library, *files: TrackFile, exists=everything_exists) -> Library:
    for file in files:
        library, _ = add_file(library, file, exists=exists)
    return library


def test_an_empty_library_without_a_file(project):
    write_settings(project)
    assert load_library(project) == Library(tracks=(), next=1)


def test_reading_a_project_without_music_is_refused_and_nothing_is_made(project):
    with pytest.raises(MusicError, match="fullcast music init") as caught:
        load_library(project)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert not paths.music_dir(project).exists()


def test_ids_follow_the_import_order_and_are_never_reused(project):
    library = add(
        Library((), 1),
        found("D:/music/invented-album/one.flac", SHA_A),
        found("D:/music/invented-album/two.flac", SHA_B),
    )
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert library.next == 3
    first = library.tracks[0]
    assert (first.name, first.folder) == ("one.flac", "invented-album")
    # a track dropped by hand: its id stays used
    library = Library(library.tracks[:1], library.next)
    library = add(library, found("D:/music/invented-album/three.flac", SHA_C))
    assert [t.id for t in library.tracks] == ["t0001", "t0003"]


def test_the_same_content_elsewhere_joins_the_known_track(project):
    library = add(
        Library((), 1),
        found("D:/music/invented-album/one.flac", SHA_A),
        found("E:/other-edition/one.flac", SHA_A),
    )
    (track,) = library.tracks
    assert [f.path for f in track.files] == [
        "D:/music/invented-album/one.flac",
        "E:/other-edition/one.flac",
    ]
    assert library.next == 2
    assert library.by_sha256(SHA_A) is track
    assert library.by_sha256(SHA_B) is None


def test_a_moved_file_is_found_by_its_content_and_keeps_its_id(project):
    library = add(Library((), 1), found("D:/music/old-place/one.flac", SHA_A))
    library, outcome = add_file(
        library, found("D:/music/new-place/one.flac", SHA_A), exists=nothing_exists
    )
    (track,) = library.tracks
    assert track.id == "t0001" and outcome.kind == "moved" and outcome.track == "t0001"
    assert [f.path for f in track.files] == ["D:/music/new-place/one.flac"]
    assert track.name == "one.flac"  # the name at import stays


def test_a_known_file_adds_nothing(project):
    library = add(Library((), 1), found("D:/music/a/one.flac", SHA_A))
    again, outcome = add_file(
        library, found("D:/music/a/one.flac", SHA_A), exists=everything_exists
    )
    assert again == library and outcome.kind == "known"


def test_other_content_at_the_same_path_is_a_new_track_and_the_old_one_is_missing(project):
    library = add(Library((), 1), found("D:/music/a/one.flac", SHA_A))
    library, outcome = add_file(
        library, found("D:/music/a/one.flac", SHA_B), exists=everything_exists
    )
    old, new = library.tracks
    assert outcome.kind == "new" and outcome.track == "t0002" and outcome.displaced == "t0001"
    assert old.files[0] == found("D:/music/a/one.flac", SHA_A)  # never changed in silence
    assert new.files[0].sha256 == SHA_B


def test_group_follows_same_as_both_ways_step_by_step():
    def track(number: int, same_as: str | None = None) -> Track:
        file = found(f"D:/m/{number}.flac", str(number) * 64)
        return Track(f"t000{number}", f"{number}.flac", "m", (file,), same_as=same_as)

    library = Library(
        (track(1), track(2, "t0001"), track(3, "t0002"), track(4), track(5, "t0004")), 6
    )
    assert group(library, "t0001") == {"t0001", "t0002", "t0003"}
    assert group(library, "t0003") == {"t0001", "t0002", "t0003"}
    assert group(library, "t0005") == {"t0004", "t0005"}
    with pytest.raises(MusicError):
        group(library, "t0009")


def write(project, data) -> None:
    path = paths.library_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_project_without_music_is_refused_and_nothing_is_made(project):
    with pytest.raises(MusicError, match="fullcast music init"):
        update_library(project, lambda library: add(library, found("D:/m/one.flac", SHA_A)))
    assert not paths.music_dir(project).exists()


@pytest.mark.parametrize("value", [1.0, True, "1"])
def test_the_format_is_the_integer_1(project, value):
    write(project, {"format": value, "next": 1, "tracks": []})
    with pytest.raises(MusicError) as caught:
        load_library(project)
    assert any("format" in p for p in caught.value.problems)


def test_the_file_round_trips_and_leaves_unknown_fields_out(project):
    track = Track(
        "t0001",
        "one.flac",
        "invented-album",
        (found("D:/music/invented-album/one.flac", SHA_A, 2048),),
        title="The Mill on the Hill",
        seconds=61.5,
        codec="flac",
        decoded=Decoded(48000, 2, 16, 2952000, SHA_C),
    )
    write_settings(project)
    update_library(project, lambda library: Library((track,), 2))
    data = json.loads(paths.library_path(project).read_text(encoding="utf-8"))
    assert data["format"] == 1 and data["next"] == 2
    (written,) = data["tracks"]
    assert "album" not in written and "same_as" not in written
    assert written["files"] == [
        {"path": "D:/music/invented-album/one.flac", "sha256": SHA_A, "size": 2048}
    ]
    assert load_library(project) == Library((track,), 2)


def test_every_fault_is_named_and_unknown_keys_are_refused(project):
    write(
        project,
        {
            "format": 2,
            "next": 2,
            "extra": 1,
            "tracks": [
                {
                    "id": "x1",
                    "name": "one.flac",
                    "folder": "a",
                    "files": [{"path": "D:/a/one.flac", "sha256": SHA_A, "size": 1, "more": 0}],
                    "colour": "red",
                }
            ],
        },
    )
    with pytest.raises(MusicError) as caught:
        load_library(project)
    problems = "\n".join(caught.value.problems)
    for fault in ("format", "extra", "x1", "more", "colour"):
        assert fault in problems
    assert len(caught.value.problems) >= 5


def test_same_as_must_name_a_known_track(project):
    file = {"path": "D:/a/one.flac", "sha256": SHA_A, "size": 1}
    track = {"id": "t0001", "name": "one.flac", "folder": "a", "files": [file], "same_as": "t0009"}
    write(project, {"format": 1, "next": 2, "tracks": [track]})
    with pytest.raises(MusicError) as caught:
        load_library(project)
    assert any("t0009" in p for p in caught.value.problems)


def test_get_names_an_unknown_track():
    with pytest.raises(MusicError, match="t0004"):
        Library((), 1).get("t0004")


def test_the_audio_suffixes():
    assert AUDIO_SUFFIXES == (
        ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aiff", ".wma",
    )  # fmt: skip


def test_two_writers_one_at_a_time_and_the_second_reads_again(project):
    write_settings(project)
    entered = threading.Event()

    def slow(library: Library) -> Library:
        entered.set()
        time.sleep(0.4)
        return add(library, found("D:/m/one.flac", SHA_A))

    first = threading.Thread(target=update_library, args=(project, slow))
    first.start()
    assert entered.wait(5)
    update_library(project, lambda library: add(library, found("D:/m/two.flac", SHA_B)))
    first.join()
    library = load_library(project)
    assert [(t.id, t.name) for t in library.tracks] == [
        ("t0001", "one.flac"),
        ("t0002", "two.flac"),
    ]
