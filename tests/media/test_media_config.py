"""media/media.toml: the sources, their media items, the settings tables and the identifiers."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from fullcast.media import config as media_config
from fullcast.media.config import (
    FORMAT,
    ClipSettings,
    EmotionSettings,
    MediaConfig,
    MediaItem,
    MediaItemRef,
    ReferenceSettings,
    Selector,
    Source,
    SubtitleTrack,
    clip_id,
    config_path,
    load_config,
    parse_clip_id,
    parse_ref,
    provisional_values,
    save_config,
)
from fullcast.media.errors import MediaError
from fullcast.spoilers import FullcastError
from media_builder import media_project


def two_sources(tmp_path: Path) -> MediaConfig:
    first = Source(
        name="serie-s1",
        folder=tmp_path / "media_items" / "s1",
        pattern="*.mkv",
        access="auto",
        dub="serie",
        language="en",
        story="book",
        separate=True,
        speaker=None,
        audio=Selector(language="en", title_excludes=("commentary",)),
        subtitles=(
            SubtitleTrack(role="speakers", selector=Selector(language="en")),
            SubtitleTrack(
                role="dub_text",
                selector=Selector(title_includes=("full",)),
                speaker_separators=(";",),
            ),
        ),
        media_items=(
            MediaItem(code="e01", fingerprint="10:ab", volume="vol01"),
            MediaItem(code="e02", fingerprint="11:cd", audio_stream=2, subtitle_streams=(3, 4)),
        ),
    )
    second = Source(
        name="other-show",
        folder=tmp_path / "media_items" / "other",
        pattern=None,
        access="copy",
        dub="other-show",
        language="fr",
        story="other",
        separate=False,
        speaker="Ilse",
        audio=Selector(),
        subtitles=(),
        media_items=(MediaItem(code="s01e05", fingerprint="12:ef"),),
    )
    return MediaConfig(
        sources=(first, second),
        prepare=media_config.PrepareSettings(),
        clips=ClipSettings(),
        groups=media_config.GroupSettings(),
        reference=ReferenceSettings(),
        emotion=EmotionSettings(),
        lora=media_config.LoraSettings(),
    )


def write(project, text: str) -> None:
    path = config_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def config_error(project) -> MediaError:
    with pytest.raises(MediaError) as caught:
        load_config(project)
    assert caught.value.code == "config"
    return caught.value


def problems(error: MediaError) -> str:
    return " | ".join(error.details["problems"])


MINIMAL = 'format = 1\n\n[[source]]\nname = "serie-s1"\nfolder = "{folder}"\n'


def minimal(tmp_path: Path, extra: str = "") -> str:
    return MINIMAL.format(folder=(tmp_path / "eps").as_posix()) + extra


# -- the file ---------------------------------------------------------------------------------


def test_the_file_is_media_toml_in_the_media_folder(tmp_path):
    project = media_project(tmp_path)
    assert config_path(project) == project.root / "media" / "media.toml"


def test_a_config_of_two_sources_survives_a_round_trip(tmp_path):
    project = media_project(tmp_path)
    original = two_sources(tmp_path)
    save_config(project, original)
    text = config_path(project).read_text(encoding="utf-8")
    assert text.startswith(f"format = {FORMAT}\n")
    assert load_config(project) == original


def test_no_file_is_an_empty_config_with_the_default_settings(tmp_path):
    project = media_project(tmp_path)
    loaded = load_config(project)
    assert loaded.sources == ()
    for key, value in provisional_values().items():
        table, name = key.split(".")
        actual = getattr(getattr(loaded, table), name)
        if key == "emotion.keys":
            actual = dict(actual)
        elif key in ("reference.target_seconds", "reference.draft_clip_seconds"):
            actual = list(actual)
        assert actual == value, key
    assert loaded.prepare.keep_mix is False


def test_dub_and_language_have_their_defaults(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path))
    source = load_config(project).source("serie-s1")
    assert source.dub == "serie-s1"
    assert source.language == project.language
    assert (source.access, source.story, source.separate) == ("auto", "book", True)
    assert source.audio == Selector()
    assert source.subtitles == () and source.media_items == ()


def test_a_relative_folder_is_read_from_the_project(tmp_path):
    project = media_project(tmp_path)
    write(project, 'format = 1\n[[source]]\nname = "serie-s1"\nfolder = "../eps"\n')
    assert load_config(project).source("serie-s1").folder == tmp_path / "eps"


def test_the_subtitle_separators_default_to_slash_and_ampersand(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, '[[source.subtitles]]\nrole = "speakers"\nlanguage = "en"\n'))
    (track,) = load_config(project).source("serie-s1").subtitles
    assert track == SubtitleTrack(role="speakers", selector=Selector(language="en"))
    assert track.speaker_separators == ("/", "&")


# -- refusals ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra, where",
    [
        ("colour = 1\n", "top level"),
        ('[source.audio]\nlanguage = "en"\nrank = 1\n', "[source.audio]"),
        ('[[source.subtitles]]\nrole = "speakers"\nlang = "en"\n', "[source.subtitles]"),
        (
            '[[source.media_item]]\ncode = "e01"\nfingerprint = "1:a"\nvolumes = "vol01"\n',
            "media_item",
        ),
        ("[clips]\nagreemnt = 0.85\n", "[clips]"),
        ("[lora]\nepochs = 3\n", "[lora]"),
        ('[emotion]\nkey = "x"\n', "[emotion]"),
    ],
)
def test_an_unknown_key_is_refused_at_every_level(tmp_path, extra, where):
    project = media_project(tmp_path)
    text = minimal(tmp_path, extra)
    if extra.startswith("colour"):
        text = "colour = 1\n" + minimal(tmp_path)
    write(project, text)
    error = config_error(project)
    assert where in problems(error)
    assert "unknown key" in problems(error)


def test_an_unknown_key_of_a_source_is_refused(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, 'title = "x"\n'))
    assert "unknown key" in problems(config_error(project))


@pytest.mark.parametrize("key", ["file", "filename", "name", "path"])
def test_no_file_name_key_is_allowed_for_an_media_item(tmp_path, key):
    project = media_project(tmp_path)
    write(
        project,
        minimal(
            tmp_path, f'[[source.media_item]]\ncode = "e01"\nfingerprint = "1:a"\n{key} = "x"\n'
        ),
    )
    assert "unknown key" in problems(config_error(project))


def test_every_problem_is_named_in_one_error(tmp_path):
    project = media_project(tmp_path)
    write(
        project,
        "format = 1\n[clips]\nagreemnt = 0.85\n[lora]\nepochs = 3\n"
        '[[source]]\nname = "Bad Name"\nfolder = "x"\naccess = "ftp"\n',
    )
    error = config_error(project)
    assert len(error.details["problems"]) >= 4
    assert isinstance(error, FullcastError)
    # the message is a template of numbers and paths: names and values stay in the details
    assert "Bad Name" not in str(error)
    assert "ftp" not in str(error)


@pytest.mark.parametrize(
    "field, value",
    [
        ("name", "Serie"),
        ("name", "-serie"),
        ("name", "a" * 25),
        ("dub", "dub_1"),
        ("dub", ""),
    ],
)
def test_a_name_or_dub_out_of_form_is_refused(tmp_path, field, value):
    project = media_project(tmp_path)
    if field == "name":
        text = f'format = 1\n[[source]]\nname = "{value}"\nfolder = "x"\n'
    else:
        text = minimal(tmp_path, f'dub = "{value}"\n')
    write(project, text)
    assert field in problems(config_error(project))


@pytest.mark.parametrize("code", ["E01", "e-01", "e" * 13, ""])
def test_an_media_item_code_out_of_form_is_refused(tmp_path, code):
    project = media_project(tmp_path)
    write(
        project, minimal(tmp_path, f'[[source.media_item]]\ncode = "{code}"\nfingerprint = "1:a"\n')
    )
    assert "code" in problems(config_error(project))


def test_two_media_items_of_one_code_in_a_source_are_refused(tmp_path):
    project = media_project(tmp_path)
    media_item = '[[source.media_item]]\ncode = "e01"\nfingerprint = "1:a"\n'
    write(project, minimal(tmp_path, media_item + media_item.replace("1:a", "2:b")))
    assert "e01" not in str(config_error(project))
    assert "twice" in problems(config_error(project))


def test_two_sources_of_one_name_are_refused(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path) + minimal(tmp_path).replace("format = 1\n", ""))
    assert "twice" in problems(config_error(project))


def test_the_same_code_in_two_sources_is_allowed(tmp_path):
    project = media_project(tmp_path)
    media_item = '[[source.media_item]]\ncode = "e01"\nfingerprint = "1:a"\n'
    second = minimal(tmp_path).replace("format = 1\n", "").replace("serie-s1", "serie-sp")
    write(project, minimal(tmp_path, media_item) + second + media_item)
    loaded = load_config(project)
    assert loaded.refs() == [MediaItemRef("serie-s1", "e01"), MediaItemRef("serie-sp", "e01")]


@pytest.mark.parametrize("value", ["2", "0", '"1"'])
def test_a_format_other_than_1_is_refused(tmp_path, value):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path).replace("format = 1", f"format = {value}"))
    assert "format" in problems(config_error(project))


@pytest.mark.parametrize(
    "extra",
    [
        'access = "ftp"\n',
        'story = "novel"\n',
        'separate = "yes"\n',
        '[[source.media_item]]\ncode = "e01"\nfingerprint = "1:a"\nvolume = "three"\n',
        '[[source.subtitles]]\nrole = "lyrics"\n',
    ],
)
def test_a_value_out_of_its_set_is_refused(tmp_path, extra):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, extra))
    config_error(project)


def test_an_invalid_toml_file_is_a_config_error(tmp_path):
    project = media_project(tmp_path)
    write(project, "format = = 1\n")
    config_error(project)


# -- settings ---------------------------------------------------------------------------------


def test_settings_written_in_the_file_replace_the_defaults_and_survive_a_round_trip(tmp_path):
    project = media_project(tmp_path)
    write(
        project,
        minimal(tmp_path)
        + "[clips]\nagreement = 0.85\n"
        + "[reference]\npart_min_seconds = 1\ntarget_seconds = [6, 18.5]\n",
    )
    loaded = load_config(project)
    assert loaded.clips.agreement == 0.85
    assert loaded.reference.part_min_seconds == 1.0
    assert isinstance(loaded.reference.part_min_seconds, float)
    assert loaded.reference.target_seconds == (6.0, 18.5)
    # the rest keeps its defaults
    assert loaded.clips.margin == ClipSettings().margin
    assert loaded.emotion == EmotionSettings()
    save_config(project, loaded)
    assert load_config(project) == loaded


def test_an_emotion_key_written_is_added_to_the_four_defaults(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, '[emotion.keys]\nfear = "fea"\n'))
    loaded = load_config(project)
    assert loaded.emotion.keys == (*EmotionSettings().keys, ("fear", "fea"))
    assert loaded.emotion.label("fear") == "fea"
    assert loaded.emotion.label("anger") == "ang"
    save_config(project, loaded)
    assert '[emotion.keys]\nfear = "fea"\n' in config_path(project).read_text(encoding="utf-8")
    assert load_config(project) == loaded


def test_an_emotion_key_of_a_default_name_replaces_only_its_label(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, '[emotion.keys]\nanger = "angry"\nfear = "fea"\n'))
    loaded = load_config(project)
    assert [key for key, _ in loaded.emotion.keys] == ["anger", "joy", "sadness", "calm", "fear"]
    assert loaded.emotion.label("anger") == "angry"
    assert loaded.emotion.label("joy") == "hap"
    save_config(project, loaded)
    assert load_config(project) == loaded


def test_an_emotion_key_alone_leaves_four_keys(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, '[emotion.keys]\nanger = "angry"\n'))
    loaded = load_config(project)
    assert len(loaded.emotion.keys) == 4
    assert loaded.emotion.label("anger") == "angry"
    save_config(project, loaded)
    assert load_config(project) == loaded


def test_only_settings_that_differ_from_the_defaults_are_written(tmp_path):
    project = media_project(tmp_path)
    loaded = load_config(project)
    changed = dataclasses.replace(loaded, clips=dataclasses.replace(loaded.clips, batch=8))
    save_config(project, changed)
    text = config_path(project).read_text(encoding="utf-8")
    assert "[clips]\nbatch = 8\n" in text
    assert "[prepare]" not in text and "margin" not in text
    assert load_config(project) == changed


def test_an_unknown_setting_is_refused(tmp_path):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, "[groups]\nlinks = 0.4\n"))
    assert "[groups]" in problems(config_error(project))


@pytest.mark.parametrize(
    "extra",
    [
        "[clips]\nbatch = 2.5\n",
        "[clips]\nagreement = true\n",
        '[clips]\nmargin = "wide"\n',
        "[prepare]\nkeep_mix = 1\n",
        "[reference]\ntarget_seconds = [8]\n",
        "[emotion.keys]\nfear = 3\n",
    ],
)
def test_a_setting_of_the_wrong_type_is_refused(tmp_path, extra):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, extra))
    config_error(project)


def test_the_settings_of_the_grouping_are_read(tmp_path):
    project = media_project(tmp_path)
    assert (load_config(project).groups.min_unit_seconds, load_config(project).groups.link) == (
        2.0,
        0.55,
    )
    write(
        project,
        minimal(tmp_path, "[groups]\nloose_link = 0.8\nmin_group_units = 5\ncentre_link = 0.3\n"),
    )
    found = load_config(project).groups
    assert (found.loose_link, found.min_group_units, found.centre_link) == (0.8, 5, 0.3)


@pytest.mark.parametrize(
    "line",
    [
        "link = 0",
        "centre_link = 0",
        "loose_link = 0.0",
        "loose_link = -0.2",
        'loose_link = "far"',
        "min_group_units = 0",
        "min_group_units = 2.5",
    ],
)
def test_a_setting_of_the_grouping_out_of_range_is_refused(tmp_path, line):
    project = media_project(tmp_path)
    write(project, minimal(tmp_path, f"[groups]\n{line}\n"))
    assert "[groups]" in problems(config_error(project))


def test_the_emotion_label_of_the_defaults():
    assert EmotionSettings().label("anger") == "ang"
    assert EmotionSettings().label("calm") == "neu"
    assert EmotionSettings().label("fear") is None


def test_provisional_values_name_every_setting_but_keep_mix():
    values = provisional_values()
    assert "prepare.keep_mix" not in values
    assert values["clips.agreement"] == 0.9
    assert values["reference.gap"] == 0.35
    assert values["reference.target_seconds"] == [8.0, 20.0]
    assert values["emotion.keys"] == {"anger": "ang", "joy": "hap", "sadness": "sad", "calm": "neu"}
    assert values["lora.learning_rate"] == 1e-4
    assert len(values) == 11 - 1 + 22 + 12 + 12 + 6 + 1 + 21


# -- queries and changes ----------------------------------------------------------------------


def test_queries_of_a_config(tmp_path):
    config = two_sources(tmp_path)
    assert config.source("other-show").story == "other"
    assert config.media_item(MediaItemRef("serie-s1", "e02")).audio_stream == 2
    assert config.refs() == [
        MediaItemRef("serie-s1", "e01"),
        MediaItemRef("serie-s1", "e02"),
        MediaItemRef("other-show", "s01e05"),
    ]
    assert config.refs("serie") == [
        MediaItemRef("serie-s1", "e01"),
        MediaItemRef("serie-s1", "e02"),
    ]
    assert config.dubs() == ["serie", "other-show"]


def test_an_unknown_source_or_media_item_is_a_media_error(tmp_path):
    config = two_sources(tmp_path)
    with pytest.raises(MediaError):
        config.source("nope")
    with pytest.raises(MediaError):
        config.media_item(MediaItemRef("serie-s1", "e09"))


def test_with_source_adds_or_replaces(tmp_path):
    config = two_sources(tmp_path)
    renamed = dataclasses.replace(config.source("serie-s1"), dub="other-dub")
    replaced = config.with_source(renamed)
    assert [s.name for s in replaced.sources] == ["serie-s1", "other-show"]
    assert replaced.source("serie-s1").dub == "other-dub"
    added = config.with_source(dataclasses.replace(renamed, name="serie-sp"))
    assert [s.name for s in added.sources] == ["serie-s1", "other-show", "serie-sp"]


def test_with_media_item_adds_or_replaces(tmp_path):
    config = two_sources(tmp_path)
    ref = MediaItemRef("serie-s1", "e02")
    changed = config.with_media_item(
        ref, MediaItem(code="e02", fingerprint="11:cd", volume="vol02")
    )
    assert changed.media_item(ref).volume == "vol02"
    assert [e.code for e in changed.source("serie-s1").media_items] == ["e01", "e02"]
    new = MediaItemRef("serie-s1", "e03")
    added = config.with_media_item(new, MediaItem(code="e03", fingerprint="13:aa"))
    assert added.refs("serie")[-1] == new


# -- identifiers ------------------------------------------------------------------------------


def test_an_media_item_ref_reads_as_source_and_code():
    ref = MediaItemRef("serie-s1", "e05")
    assert str(ref) == "serie-s1:e05"
    assert parse_ref("serie-s1:e05") == ref


@pytest.mark.parametrize("text", ["serie-s1", "serie-s1:", ":e05", "Serie:e05", "a:b:c", "s:E05"])
def test_a_malformed_ref_is_refused(text):
    with pytest.raises(MediaError):
        parse_ref(text)


@pytest.mark.parametrize("start", [0.0, 1.234, 83.5, 99999.99])
def test_clip_id_and_parse_clip_id_are_inverse(start):
    ref = MediaItemRef("serie-s1", "e05")
    text = clip_id(ref, start)
    assert parse_clip_id(text) == (ref, round(start * 100))
    back, hundredths = parse_clip_id(text)
    assert clip_id(back, hundredths / 100) == text


def test_a_clip_id_has_seven_digits():
    assert clip_id(MediaItemRef("serie-s1", "e05"), 83.5) == "serie-s1_e05_0008350"


@pytest.mark.parametrize("text", ["serie-s1_e05_835", "serie-s1_e05", "serie-s1_E05_0008350"])
def test_a_malformed_clip_id_is_refused(text):
    with pytest.raises(MediaError):
        parse_clip_id(text)
