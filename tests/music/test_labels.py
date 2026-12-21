"""How a track is named on screen: its title only when the reading boundary allows it."""

from __future__ import annotations

from fullcast.music.labels import detail_open, track_label
from fullcast.music.library import Track, TrackFile
from fullcast.music.settings import DEFAULT_SETTINGS, load_settings
from fullcast.project import Project
from music_builder import write_settings

FILE = TrackFile("D:/music/invented-album/mill.flac", "a" * 64, 10)
TITLED = Track("t0012", "mill.flac", "invented-album", (FILE,), title="The Mill on the Hill")
UNTITLED = Track("t0013", "mill.flac", "invented-album", (FILE,))


def without_boundary(project: Project) -> Project:
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    return Project.load(project.root)


def test_without_a_boundary_the_title_then_the_file_name(project):
    project = write_settings(without_boundary(project))
    settings = load_settings(project)
    assert track_label(project, settings, TITLED) == "The Mill on the Hill"
    assert track_label(project, settings, UNTITLED) == "mill.flac"
    assert detail_open(project, settings, "t0012")


def test_with_a_boundary_the_id(project):
    write_settings(project)
    settings = load_settings(project)
    assert track_label(project, settings, TITLED) == "t0012"
    assert track_label(project, settings, UNTITLED) == "t0013"
    assert not detail_open(project, settings, "t0012")


def test_with_a_boundary_a_track_the_owner_named_shows_its_title(project):
    write_settings(project, DEFAULT_SETTINGS.replace("shown = []", 'shown = ["t0012"]'))
    settings = load_settings(project)
    assert track_label(project, settings, TITLED) == "The Mill on the Hill"
    assert track_label(project, settings, UNTITLED) == "t0013"
    assert detail_open(project, settings, "t0012")
    assert not detail_open(project, settings, "t0013")


def test_with_a_boundary_shown_all_lets_every_title_show(project):
    write_settings(project, DEFAULT_SETTINGS.replace("shown = []", 'shown = "all"'))
    settings = load_settings(project)
    assert settings.titles_all and settings.titles_shown == frozenset()
    assert track_label(project, settings, TITLED) == "The Mill on the Hill"
    assert track_label(project, settings, UNTITLED) == "mill.flac"


def test_never_the_path(project):
    project = write_settings(without_boundary(project))
    settings = load_settings(project)
    for track in (TITLED, UNTITLED):
        label = track_label(project, settings, track)
        assert "D:/" not in label and "invented-album" not in label
