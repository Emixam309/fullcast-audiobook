import json

import pytest

from cast_builder import setup_cast
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError

ILSE = {"refs": {"calm": "voices/ilse/calm.wav", "joy": "voices/ilse/joy.wav"}, "approved": True}


def test_load_reads_voices(project):
    setup_cast(project, {"Ilse": ILSE, "narrator": {"refs": {"calm": "voices/n/calm.wav"}}})
    cast = Cast.load(project, "vol01")
    assert set(cast.voices) == {"Ilse", "narrator"}
    assert cast.voices["Ilse"].refs["joy"] == "voices/ilse/joy.wav"
    assert cast.voices["Ilse"].approved is True
    assert cast.ref_path("voices/ilse/joy.wav") == project.root / "voices" / "ilse" / "joy.wav"


def test_missing_files_mean_an_empty_cast(project):
    cast = Cast.load(project, "vol01")
    assert cast.voices == {}
    assert cast.nuances == {}


def one_volume_approval(project):
    return Cast.load(project, "vol01").voices["Ilse"].approved


def test_volume_exceptions_merge_key_by_key_for_that_volume_only(project):
    setup_cast(
        project,
        {"Ilse": {**ILSE, "fallbacks": {"fear": "calm"}}},
        volumes={
            "vol02": {
                "Ilse": {"refs": {"joy": "voices/ilse/joy2.wav"}, "fallbacks": {"anger": "calm"}},
                "Marta": {"refs": {"calm": "voices/marta/calm.wav"}},
            }
        },
    )
    two = Cast.load(project, "vol02")
    assert two.voices["Ilse"].refs == {
        "calm": "voices/ilse/calm.wav",
        "joy": "voices/ilse/joy2.wav",
    }
    assert two.voices["Ilse"].fallbacks == {"fear": "calm", "anger": "calm"}
    # the block changed the recordings: the shared approval does not cover them
    assert two.voices["Ilse"].approved is False
    assert one_volume_approval(project) is True
    assert "Marta" in two.voices
    one = Cast.load(project, "vol01")
    assert one.voices["Ilse"].refs["joy"] == "voices/ilse/joy.wav"
    assert "Marta" not in one.voices
    assert set(Cast.load(project, None).voices) == {"Ilse"}


def test_same_as_borrows_another_voice(project):
    setup_cast(project, {"Ilse": ILSE, "Guard": {"same_as": "Ilse"}})
    cast = Cast.load(project, "vol01")
    name, entry = cast.entry("Guard")
    assert name == "Ilse"
    assert entry.refs["joy"] == "voices/ilse/joy.wav"


MALFORMED_CAST = [
    {"Ilse": {**ILSE, "refz": {}}},
    {"Ilse": {"refs": {"calm": "/abs/calm.wav"}}},
    {"Ilse": {"refs": {"calm": "C:/abs/calm.wav"}}},
    {"Ilse": {"refs": {"calm": "../outside/calm.wav"}}},
    {"Ilse": {"refs": {"calm": ""}}},
    {"Ilse": {"refs": {"register:yelling": "voices/a.wav"}}},
    {"Ilse": {"refs": {"": "voices/a.wav"}}},
    {"Ilse": {**ILSE, "fallbacks": {"fear": "anger"}}},  # target is not a ref
    {"Ilse": {**ILSE, "approved": "yes"}},
    {"Ilse": {**ILSE, "timbre_only": 1}},
    {"Ilse": {**ILSE, "lora": ""}},
    {"Guard": {"same_as": "Nobody"}},
    {"Ilse": ILSE, "Guard": {"same_as": "Ilse", "refs": {"calm": "voices/g.wav"}}},
    {"Ilse": ILSE, "A": {"same_as": "Ilse"}, "B": {"same_as": "A"}},  # chain
    {"A": {"same_as": "B"}, "B": {"same_as": "A"}},  # loop
    {"A": {"same_as": "A"}},
]


@pytest.mark.parametrize("voices", MALFORMED_CAST)
def test_malformed_cast_is_refused(project, voices):
    setup_cast(project, voices, refs=False)
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_malformed_volume_exception_is_refused_for_that_volume(project):
    setup_cast(
        project,
        {"Ilse": ILSE},
        volumes={"vol03": {"Ilse": {"refs": {"joy": "/abs.wav"}}}},
        refs=False,
    )
    Cast.load(project, "vol02")
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol03")
    assert caught.value.volume == "vol03"


def test_bad_volume_name_in_exceptions_is_refused(project):
    setup_cast(project, {"Ilse": ILSE}, volumes={"third": {}})
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_cast_errors_keep_voice_and_file_names_out_of_the_message(project):
    setup_cast(project, {"Ilse": {"refs": {"calm": "/Ilse/secret-calm.wav"}}}, refs=False)
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol01")
    message = str(caught.value)
    assert "Ilse" not in message and "secret" not in message
    assert "Ilse" in json.dumps(caught.value.details)


def test_not_json_is_refused(project):
    (project.root / "cast.json").write_text("{", encoding="utf-8")
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_nuances_are_loaded_with_the_cast(project):
    setup_cast(project, {}, nuances="# nuance\tkey\ndry reproach\tanger\n\nquiet grief\tgrave\n")
    assert Cast.load(project, "vol01").nuances == {"dry reproach": "anger", "quiet grief": "grave"}


@pytest.mark.parametrize("text", ["dry reproach\n", "a\tb\tc\n", "a\tb\na\tc\n", "\tb\n", "a\t\n"])
def test_malformed_nuances_are_refused(project, text):
    setup_cast(project, {}, nuances=text)
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_requires_approval_for_narrator_main_characters_and_the_narrating_character(project):
    characters = {
        "narrator": "Ilse",
        "characters": [
            {"name": "Ilse", "voices": "Ilse"},
            {"name": "Marta", "main": True, "voices": "Marta"},
            {"name": "Guard", "voices": "Guard"},
        ],
    }
    setup_cast(project, {}, characters=characters)
    cast = Cast.load(project, "vol01")
    assert cast.requires_approval("narrator")
    assert cast.requires_approval("Ilse")
    assert cast.requires_approval("Marta")
    assert not cast.requires_approval("Guard")


def test_cast_file_is_plain_json_with_voices_and_volumes(project):
    (project.root / "cast.json").write_text(json.dumps({"voices": {}, "volume": {}}), "utf-8")
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol01")
    assert "did you mean 'volumes'" in str(caught.value)


def test_new_project_starting_files_load_empty(project):
    # created by `fullcast new`: cast.json and a commented nuances.tsv; characters.json is
    # left to the user, so that annotations are not checked against an empty list
    assert (project.root / "cast.json").is_file()
    assert (project.root / "nuances.tsv").read_text("utf-8").startswith("#")
    assert not (project.root / "characters.json").exists()
    cast = Cast.load(project, "vol01")
    assert cast.voices == {} and cast.nuances == {}
