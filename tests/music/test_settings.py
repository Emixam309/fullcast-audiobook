"""``music/music.toml``: its defaults, what it refuses, and the digest of its rendering part."""

from __future__ import annotations

import dataclasses

import pytest

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.settings import (
    COPY_MODES,
    DEFAULT_SETTINGS,
    Book,
    Levels,
    Listen,
    Placing,
    TrackSource,
    load_settings,
    settings_digest,
)
from music_builder import light, with_tracks, write_settings


def test_the_default_file_loads_with_the_values_of_the_design(project):
    settings = load_settings(write_settings(project))
    assert settings.tracks == ()
    assert settings.titles_shown == frozenset()
    assert settings.levels == Levels(
        under_voice_lu=16.0,
        pause_lift_db=5.0,
        pause_min_s=1.5,
        levelling_db=(-8.0, 3.0),
        song_gain_db=-6.0,
        bookend_level_lu=0.0,
        bookend_duck_db=-10.0,
    )
    assert settings.placing == Placing(
        anchor_tolerance_s=3.0,
        min_gap_s=2.5,
        relaunch_pause_s=3.0,
        intro_max_s=10.0,
        outro_max_s=10.0,
        coverage_target=(0.60, 0.75),
        coverage_warn_below=0.50,
        max_loop_repeats=1,
    )
    assert settings.listen == Listen(before_s=10.0, after_s=10.0)
    assert settings.book == Book(bitrate_k=128)
    assert type(settings.placing.max_loop_repeats) is int
    assert type(settings.book.bitrate_k) is int


def test_the_default_text_has_no_track_table():
    assert "\n[[tracks]]" not in DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS.startswith("format = 1")


def test_tracks_and_shown_titles_are_read(project):
    text = with_tracks(("D:/music/invented-album", "auto"), ("//share/songs", "always"))
    text = text.replace("shown = []", 'shown = ["t0012", "t0003"]')
    settings = load_settings(write_settings(project, text))
    assert settings.tracks == (
        TrackSource(path="D:/music/invented-album", copy="auto"),
        TrackSource(path="//share/songs", copy="always"),
    )
    assert settings.titles_shown == frozenset({"t0012", "t0003"})
    assert COPY_MODES == ("auto", "always", "never")


def test_copy_defaults_to_auto(project):
    text = DEFAULT_SETTINGS + '\n[[tracks]]\npath = "D:/music/invented-album"\n'
    assert load_settings(write_settings(project, text)).tracks[0].copy == "auto"


def problems_of(project, text: str) -> list[str]:
    write_settings(project, text)
    with pytest.raises(MusicError) as caught:
        load_settings(project)
    return caught.value.problems


def test_an_unknown_key_is_refused(project):
    problems = problems_of(project, DEFAULT_SETTINGS.replace("[levels]", "[levels]\nvolume = 3"))
    assert len(problems) == 1
    assert "volume" in problems[0]


def test_an_unknown_table_is_refused(project):
    problems = problems_of(project, DEFAULT_SETTINGS + "\n[mood]\nbright = true\n")
    assert len(problems) == 1
    assert "mood" in problems[0]


def test_two_faults_are_both_named(project):
    text = DEFAULT_SETTINGS.replace("min_gap_s = 2.5", 'min_gap_s = "long"').replace(
        "bitrate_k = 128", "bitrate_k = 0"
    )
    problems = problems_of(project, text)
    assert len(problems) == 2
    assert any("min_gap_s" in p for p in problems)
    assert any("bitrate_k" in p for p in problems)


def test_a_copy_mode_outside_the_three_words_is_refused(project):
    problems = problems_of(project, with_tracks(("D:/music/invented-album", "sometimes")))
    assert len(problems) == 1
    assert "copy" in problems[0]


def test_a_track_without_a_path_is_refused(project):
    problems = problems_of(project, DEFAULT_SETTINGS + '\n[[tracks]]\ncopy = "never"\n')
    assert len(problems) == 1
    assert "path" in problems[0]


@pytest.mark.parametrize(
    "line", ["format = 2", 'format = "1"', "", "format = 1.0", "format = true"]
)
def test_a_format_other_than_1_is_refused(project, line):
    problems = problems_of(project, DEFAULT_SETTINGS.replace("format = 1", line, 1))
    assert len(problems) == 1
    assert "format" in problems[0]


def test_a_float_format_is_named_with_the_other_faults(project):
    text = DEFAULT_SETTINGS.replace("format = 1", "format = 1.0", 1).replace(
        "bitrate_k = 128", "bitrate_k = 0"
    )
    problems = problems_of(project, text)
    assert len(problems) == 2
    assert any("format" in p for p in problems)
    assert any("bitrate_k" in p for p in problems)


def test_a_pair_out_of_order_is_refused(project):
    text = DEFAULT_SETTINGS.replace(
        "coverage_target = [0.60, 0.75]", "coverage_target = [0.9, 0.2]"
    )
    problems = problems_of(project, text)
    assert len(problems) == 1
    assert "coverage_target" in problems[0]


def test_text_that_is_not_toml_is_refused(project):
    problems = problems_of(project, "format = = 1\n")
    assert len(problems) == 1


def test_a_project_without_the_file_is_told_to_run_init(project):
    assert not paths.has_music(project)
    with pytest.raises(MusicError) as caught:
        load_settings(project)
    assert "fullcast music init" in str(caught.value)
    write_settings(project)
    assert paths.has_music(project)


def test_the_refusal_of_a_project_without_music_hides_the_missing_file_error(project):
    with pytest.raises(MusicError) as caught:
        load_settings(project)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_problems_are_hidden_past_the_boundary(project):
    # the conftest project reads up to vol02: settings are tied to no volume, so hidden
    write_settings(project, DEFAULT_SETTINGS.replace("[levels]", "[levels]\nvolume = 3"))
    with pytest.raises(MusicError) as caught:
        load_settings(project)
    rendered = caught.value.render()
    assert caught.value.problems[0] not in rendered
    assert "build/private/" in rendered


def test_the_digest_ignores_tracks_and_titles_and_follows_a_level(project):
    base = settings_digest(load_settings(write_settings(project)))
    text = with_tracks(("D:/music/invented-album", "never")).replace(
        "shown = []", 'shown = ["t0001"]'
    )
    assert settings_digest(load_settings(write_settings(project, text))) == base
    louder = DEFAULT_SETTINGS.replace("under_voice_lu = 16.0", "under_voice_lu = 14.0")
    assert settings_digest(load_settings(write_settings(project, louder))) != base


def test_the_digest_is_a_sha256(project):
    settings = load_settings(write_settings(project))
    digest = settings_digest(settings)
    assert len(digest) == 64 and int(digest, 16) >= 0
    moved = dataclasses.replace(settings, book=Book(bitrate_k=192))
    assert settings_digest(moved) != digest


# -- the light path: who describes the tracks, and whether plans take transitions --------------


def test_the_owner_describes_and_plans_take_transitions_unless_said(project):
    settings = load_settings(write_settings(project, "format = 1\n"))  # a file from before
    assert (settings.sheets.described_by, settings.plans.transitions) == ("owner", True)
    assert load_settings(write_settings(project)) == settings


def test_the_two_keys_are_independent_and_change_no_mix(project):
    before = settings_digest(load_settings(write_settings(project)))
    settings = load_settings(write_settings(project, light()))
    assert (settings.sheets.described_by, settings.plans.transitions) == ("ai", False)
    assert settings_digest(settings) == before
    only = load_settings(write_settings(project, "format = 1\n[plans]\ntransitions = false\n"))
    assert (only.sheets.described_by, only.plans.transitions) == ("owner", False)


def test_a_wrong_value_of_the_two_keys_is_refused(project):
    text = 'format = 1\n[sheets]\ndescribed_by = "me"\n[plans]\ntransitions = 0\n'
    assert problems_of(project, text) == [
        "[sheets] described_by: expected one of owner, ai",
        "[plans] transitions: expected true or false",
    ]
