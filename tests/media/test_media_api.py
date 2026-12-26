"""fullcast.media: the module the other parts of fullcast call (skills/reference/media.md).

Criteria of slice V1 (spec section 11) and the tests that cover them:

Done when:
- a made-up source of two media items goes to the end:
  test_media_prepare.py::test_a_source_of_two_media_items_goes_to_the_end
- a cut in the middle of a media item resumes at its last slice:
  test_media_prepare.py::test_a_stop_in_the_separation_resumes_at_its_first_slice_not_made,
  test_media_prepare.py::test_a_stop_between_a_slice_and_the_state_makes_that_slice_again
- an ambiguous media item is refused with its tracks:
  test_media_prepare.py::test_an_ambiguous_media_item_fails_and_the_other_goes_on,
  test_media_tracks.py::test_zero_or_two_tracks_name_the_problem
- a hidden media item shows numbers only, a failed extraction does not show its file:
  test_media_prepare_boundary.py::test_nothing_of_a_hidden_media_item_leaves_but_codes_and_numbers
- media.toml holds no file name:
  test_media_config.py::test_no_file_name_key_is_allowed_for_an_media_item
- a source the fake launcher cannot mount is prepared through copies, none of its paths is
  mounted, the copy is gone after the extraction and after a failure, room and time are told:
  test_media_prepare_copy.py::test_a_source_read_through_copies_goes_to_the_end,
  test_media_prepare_copy.py::test_the_copy_is_removed_after_a_failed_extraction,
  test_media_commands_access.py::test_a_folder_the_container_cannot_mount_is_copied_once
- the module of section 7 gives paths, cues and words: this file.

Boundary, done when:
- a made-up file name never shows for media add and media tracks:
  test_media_commands_add.py::test_with_a_boundary_no_file_name_shows_in_any_output_or_file_outside_private
- nor for media status (and prepare, clean):
  test_media_prepare_boundary.py::test_nothing_of_a_hidden_media_item_leaves_but_codes_and_numbers
- nor for a failed access detection:
  test_media_commands_access.py::test_a_folder_unreadable_both_ways_shows_only_the_code_and_the_media_item
- nor for a failed copy:
  test_media_access.py::test_a_copy_that_fails_shows_only_its_code_the_source_and_the_media_item
- nor for a failed fingerprint:
  test_media_commands_add.py::test_a_fingerprint_that_fails_shows_only_its_code_the_source_and_the_media_item
- nor for a faulty subtitle:
  test_media_subtitles.py::test_an_unreadable_hour_of_a_hidden_media_item_shows_nothing_of_the_work
- no text file outside build/private/:
  test_media_prepare_boundary.py::test_nothing_of_a_hidden_media_item_leaves_but_codes_and_numbers
- state.json keeps only an error code: test_media_state.py::test_a_failure_keeps_only_a_code
- the ordinary functions of this module give no text of a hidden media item:
  test_ordinary_functions_give_no_text_of_a_hidden_media_item (this file)
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys

import pytest

import fake_media_session
import fullcast.media
from fake_media_session import speech
from fullcast import cli
from fullcast.media import access, api
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack, load_config, save_config
from fullcast.media.errors import MediaError
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

PLANTED = "Wolfsbane"
E01 = MediaItemRef("serie-s1", "e01")
E02 = MediaItemRef("serie-s1", "e02")


def prepared(tmp_path, monkeypatch, read_up_to=None, volumes=("vol01", "vol01")):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path, read_up_to=read_up_to)
    described = {
        code: media_item_description(
            code,
            seconds=150.0,
            audio=speech(150.0, said=f"we ride {PLANTED}"),
            subtitles={2: ass_text([(1.0, 2.4, "Ilse", f"We ride {PLANTED}")])},
        )
        for code in ("e01", "e02")
    }
    add_source(
        project, codes=("e01", "e02"), volumes=volumes, media_items=described,
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, keep_mix=True)))  # fmt: skip
    assert cli.main(["media", "prepare", "serie-s1", "--project", str(project.root)]) == 0
    return project


def test_sources_and_media_items_give_code_volume_dub_and_steps(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    assert [s.name for s in fullcast.media.sources(project)] == ["serie-s1"]
    found = fullcast.media.media_items(project, "serie-s1")
    assert [e.ref for e in found] == [E01, E02]
    first = found[0]
    assert (first.volume, first.dub, first.language) == ("vol01", "serie-s1", project.language)
    assert first.steps["separate"] == "done" and first.steps["transcribe"] == "done"
    assert first.alerts == ()
    assert fullcast.media.media_items(project) == found


def test_audio_gives_each_track_and_the_separator_that_made_it(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    rest = fullcast.media.audio(project, E01, "rest")
    assert rest is not None and rest.path.is_file() and rest.current
    assert rest.separator == "htdemucs"
    mix = fullcast.media.audio(project, E01, "mix")
    assert mix is not None and mix.current and mix.separator == ""
    voice = fullcast.media.audio(project, E01, "voice")
    assert voice is not None and voice.current and voice.separator == "htdemucs"


def test_audio_is_no_longer_current_after_a_separator_change(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, separator="roformer")))  # fmt: skip
    rest = fullcast.media.audio(project, E01, "rest")
    assert rest is not None and not rest.current and rest.separator == "htdemucs"


def test_audio_is_no_longer_current_after_a_change_of_slice_size(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    config = load_config(project)
    smaller = dataclasses.replace(config.prepare, separate_slice_seconds=30.0)
    save_config(project, dataclasses.replace(config, prepare=smaller))
    assert not fullcast.media.audio(project, E01, "rest").current
    assert not fullcast.media.audio(project, E01, "voice").current
    assert fullcast.media.audio(project, E01, "mix").current


def test_the_package_gives_the_types_other_parts_use():
    assert fullcast.media.MediaItemRef("serie-s1", "e01") == E01
    assert fullcast.media.MediaError is MediaError
    assert fullcast.media.Cue.__name__ == "Cue" and fullcast.media.Word.__name__ == "Word"


def test_audio_is_no_longer_current_after_a_force_not_finished(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    errors = {("separate", "e01-0005800"): ("failed", "engine stopped")}
    fake_media_session.install(monkeypatch, item_errors=errors)
    cli.main(["media", "prepare", "serie-s1", "--steps", "separate", "--force",
              "--project", str(project.root)])  # fmt: skip
    rest = fullcast.media.audio(project, E01, "rest")
    assert rest is not None and not rest.current
    assert fullcast.media.audio(project, E02, "rest").current


def test_a_track_not_made_or_cleaned_is_absent(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch)
    assert cli.main(["media", "clean", "serie-s1", "e01", "--all",
                     "--project", str(project.root)]) == 0  # fmt: skip
    for kind in ("voice", "rest", "mix"):
        assert fullcast.media.audio(project, E01, kind) is None
    assert fullcast.media.audio(project, E02, "rest") is not None
    fresh = media_project(tmp_path / "other")
    add_source(fresh)
    assert fullcast.media.audio(fresh, E01, "rest") is None


def test_ordinary_functions_give_no_text_of_a_hidden_media_item(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch, read_up_to="vol01", volumes=("vol01", "vol05"))
    shown = [fullcast.media.sources(project), fullcast.media.media_items(project)]
    for ref in (E01, E02):
        shown += [fullcast.media.audio(project, ref, kind) for kind in ("voice", "rest", "mix")]
        shown += [fullcast.media.is_readable(project, ref),
                  fullcast.media.is_admitted(project, ref, None),
                  fullcast.media.is_admitted(project, ref, "vol05"),
                  fullcast.media.media_item_volume(project, ref)]  # fmt: skip
    assert PLANTED not in repr(shown)
    assert fullcast.media.is_readable(project, E01) and not fullcast.media.is_readable(project, E02)
    assert fullcast.media.media_item_volume(project, E02) == "vol05"


def test_cues_and_words_of_a_hidden_media_item_only_for_its_own_volume(tmp_path, monkeypatch):
    project = prepared(tmp_path, monkeypatch, read_up_to="vol01", volumes=("vol01", "vol05"))
    for read in (fullcast.media.cues, fullcast.media.words):
        for volume in (None, "vol01"):
            with pytest.raises(MediaError) as raised:
                read(project, E02, for_volume=volume)
            assert raised.value.code == "media_item_not_admitted"
            assert PLANTED not in str(raised.value)
    cues = fullcast.media.cues(project, E02, for_volume="vol05")
    assert cues and PLANTED in cues[0].text and cues[0].speakers == ("Ilse",)
    words = fullcast.media.words(project, E02, for_volume="vol05")
    assert any(PLANTED in w.text for w in words) and words[0].end > words[0].start
    assert fullcast.media.cues(project, E01, for_volume=None)


def test_container_can_read_is_false_on_a_network_path(tmp_path, monkeypatch):
    assert fullcast.media.container_can_read(tmp_path)
    monkeypatch.setattr(access, "is_network_path", lambda path: True)
    assert not fullcast.media.container_can_read(tmp_path)


def test_passing_copy_leaves_nothing_even_after_an_exception(tmp_path):
    project = media_project(tmp_path)
    original = tmp_path / "Theme.FLAC"
    original.write_bytes(b"sound")
    with fullcast.media.passing_copy(project, original, "piece") as copy:
        assert copy == project.build_dir / "media" / api.TMP_DIR / "piece.flac"
        assert copy.read_bytes() == b"sound"
    assert not copy.exists()
    with pytest.raises(RuntimeError), fullcast.media.passing_copy(project, original, "piece"):
        raise RuntimeError("stop")
    assert not copy.exists() and original.exists()


def test_importing_fullcast_media_loads_no_numpy_and_only_the_worker_protocol():
    code = (
        "import json, sys, fullcast.media; "
        "print(json.dumps(sorted(m for m in sys.modules "
        "if m == 'numpy' or m.startswith('fullcast.worker'))))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert set(json.loads(out.stdout)) <= {"fullcast.worker", "fullcast.worker.protocol"}
