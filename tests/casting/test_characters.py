import json

import pytest

from fullcast.casting.characters import Characters, parse_characters
from fullcast.casting.errors import CastingError


def parse(data):
    return parse_characters(data)


def test_one_voice_for_every_volume():
    chars = parse({"characters": [{"name": "Ilse", "voices": "Ilse"}]})
    assert chars.voice_for("Ilse", "vol01") == "Ilse"
    assert chars.voice_for("Ilse", "vol40") == "Ilse"
    assert chars.voice_for("Marta", "vol01") is None


def test_ranged_voices_follow_the_volume():
    chars = parse(
        {
            "narrator": "Ilse",
            "characters": [
                {
                    "name": "Ilse",
                    "aliases": ["the girl"],
                    "main": True,
                    "voices": [
                        {"voice": "Ilse (child)", "from": "vol01", "to": "vol03"},
                        {"voice": "Ilse", "from": "vol04"},
                    ],
                }
            ],
        }
    )
    assert chars.voice_for("Ilse", "vol02") == "Ilse (child)"
    assert chars.voice_for("Ilse", "vol04") == "Ilse"
    assert chars.voice_for("Ilse", "vol09") == "Ilse"
    assert chars.narrator == "Ilse"
    assert chars.characters["Ilse"].aliases == ("the girl",)
    assert chars.main_voices("vol02") == {"Ilse (child)"}


def test_volume_outside_every_range_has_no_voice():
    chars = parse({"characters": [{"name": "Ilse", "voices": [{"voice": "A", "from": "vol03"}]}]})
    assert chars.voice_for("Ilse", "vol02") is None


def test_narrator_voice_is_reserved():
    chars = parse({"characters": []})
    assert chars.voice_for("narrator", "vol01") == "narrator"


MALFORMED_CHARACTERS = [
    {"characters": [{"name": "Ilse", "voices": "Ilse", "mian": True}]},  # typo
    {"charcters": []},
    {"characters": [{"name": "Ilse"}]},  # no voices
    {"characters": [{"name": "Ilse", "voices": ""}]},
    {"characters": [{"name": "Ilse", "voices": "A"}, {"name": "Ilse", "voices": "B"}]},
    {
        "characters": [
            {"name": "Ilse", "voices": "A", "aliases": ["Marta"]},
            {"name": "Marta", "voices": "B"},
        ]
    },
    {"characters": [{"name": "narrator", "voices": "A"}]},
    {"narrator": "Nobody", "characters": [{"name": "Ilse", "voices": "A"}]},
    {"characters": [{"name": "Ilse", "voices": "A", "main": "yes"}]},
    {"characters": [{"name": "Ilse", "voices": [{"voice": "A", "from": "vol04", "to": "vol02"}]}]},
    {"characters": [{"name": "Ilse", "voices": [{"voice": "A", "from": "volume4"}]}]},
    {
        "characters": [
            {
                "name": "Ilse",
                "voices": [{"voice": "A", "to": "vol04"}, {"voice": "B", "from": "vol04"}],
            }
        ]
    },
    {"characters": [{"name": "Ilse", "voices": [{"voice": "A", "form": "vol04"}]}]},
    {"characters": [{"name": "Ilse", "voices": []}]},
    [],
]


@pytest.mark.parametrize("data", MALFORMED_CHARACTERS)
def test_malformed_characters_are_refused(data):
    with pytest.raises(CastingError):
        parse(data)


def test_unknown_key_suggests_the_right_one_and_keeps_names_out_of_the_message():
    with pytest.raises(CastingError) as caught:
        parse({"characters": [{"name": "Ilse", "voices": "Ilse", "mian": True}]})
    assert "did you mean 'main'" in str(caught.value)
    assert "Ilse" not in str(caught.value)
    assert "Ilse" in json.dumps(caught.value.details)


def test_missing_file_means_no_characters(project):
    chars = Characters.load(project)
    assert chars.characters == {}
    assert chars.voice_for("narrator", "vol01") == "narrator"


def test_load_reads_the_project_file(project):
    (project.root / "characters.json").write_text(
        json.dumps({"characters": [{"name": "Ilse", "voices": "Ilse"}]}), encoding="utf-8"
    )
    assert Characters.load(project).voice_for("Ilse", "vol01") == "Ilse"


def test_gender_is_optional_and_may_be_any():
    chars = parse(
        {
            "characters": [
                {"name": "Ilse", "gender": "f", "voices": "Ilse"},
                {"name": "Brann", "gender": "m", "voices": "Brann"},
                {"name": "Masked rider", "gender": "any", "voices": "Rider"},
                {"name": "Marta", "voices": "Marta"},
            ]
        }
    )
    genders = {name: c.gender for name, c in chars.characters.items()}
    assert genders == {"Ilse": "f", "Brann": "m", "Masked rider": "any", "Marta": None}


@pytest.mark.parametrize("value", ["female", "F", "", 1, None])
def test_an_unknown_gender_is_refused(value):
    with pytest.raises(CastingError, match="gender"):
        parse({"characters": [{"name": "Ilse", "gender": value, "voices": "Ilse"}]})


def test_relatives_may_share_an_alias():
    chars = parse(
        {
            "characters": [
                {"name": "Ilse", "aliases": ["Valcourt"], "voices": "Ilse"},
                {"name": "Brann", "aliases": ["Valcourt"], "voices": "Brann"},
            ]
        }
    )
    assert chars.characters["Brann"].aliases == ("Valcourt",)


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "Ilse", "aliases": ["Valcourt", "Valcourt"], "voices": "Ilse"},
        {"name": "Ilse", "aliases": ["Ilse"], "voices": "Ilse"},
    ],
)
def test_the_same_alias_twice_on_one_character_is_refused(entry):
    with pytest.raises(CastingError, match="twice"):
        parse({"characters": [entry]})
