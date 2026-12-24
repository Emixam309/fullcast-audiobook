import dataclasses
import json

import pytest

from cast_builder import seg, setup_cast
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.resolve import Resolution, resolve

CHARACTERS = {
    "characters": [
        {"name": "Ilse", "voices": "Ilse"},
        {"name": "Guard", "voices": "Guard"},
        {"name": "Odd", "voices": [{"voice": "Odd (young)", "to": "vol01"}]},
    ]
}
FULL = {
    "refs": {
        "calm": "voices/ilse/calm.wav",
        "anger": "voices/ilse/anger.wav",
        "grave": "voices/ilse/grave.wav",
        "dry reproach": "voices/ilse/dry.wav",
        "register:shout": "voices/ilse/shout.wav",
        "whisper-soft": "voices/ilse/soft.wav",
    },
    "lora": "loras/ilse",
    "approved": True,
}


@pytest.fixture
def cast(project):
    setup_cast(
        project,
        {
            "Ilse": FULL,
            "Guard": {"refs": {"fear": "voices/guard/fear.wav"}, "timbre_only": True},
            "narrator": {"refs": {"calm": "voices/n/calm.wav"}, "approved": True},
        },
        characters=CHARACTERS,
        nuances="quiet grief\tgrave\n",
    )
    return Cast.load(project, "vol02")


def test_forced_ref_comes_first(cast):
    r = resolve(seg(family="anger", register="shout", ref="whisper-soft"), cast)
    assert (r.key, r.fallback) == ("whisper-soft", False)


def test_forced_ref_missing_is_an_error_never_ignored(cast):
    with pytest.raises(CastingError) as caught:
        resolve(seg(family="calm", ref="sobbing"), cast)
    assert caught.value.need == "ref"


def test_register_comes_before_nuance_and_family(cast):
    r = resolve(seg(family="anger", nuance="dry reproach", register="shout"), cast)
    assert r.key == "register:shout"


def test_exact_nuance_comes_before_translated_nuance_and_family(cast):
    r = resolve(seg(family="anger", nuance="dry reproach"), cast)
    assert r.key == "dry reproach"


def test_translated_nuance_comes_before_family(cast):
    r = resolve(seg(family="anger", nuance="quiet grief"), cast)
    assert r.key == "grave"


def test_family_when_nothing_more_precise(cast):
    r = resolve(seg(family="anger", nuance="something else"), cast)
    assert r == Resolution(
        voice="Ilse",
        key="anger",
        ref=cast.project.root / "voices" / "ilse" / "anger.wav",
        lora=cast.project.root / "loras" / "ilse",
        timbre_only=False,
        fallback=False,
    )
    assert r.transcript == r.ref.with_suffix(".txt")


def test_nuances_argument_overrides_the_cast_table(cast):
    r = resolve(seg(family="anger", nuance="other words"), cast, {"other words": "grave"})
    assert r.key == "grave"


def test_what_a_cast_resolved_does_not_follow_into_a_changed_one(cast):
    line = seg(family="anger")
    assert resolve(line, cast) == resolve(line, cast)
    voice = cast.voices["Ilse"]
    refs = {**voice.refs, "anger": "voices/ilse/other.wav"}
    voices = {**cast.voices, "Ilse": dataclasses.replace(voice, refs=refs)}
    changed = dataclasses.replace(cast, voices=voices)
    assert resolve(line, changed).ref.name == "other.wav"
    assert resolve(line, cast).ref.name == "anger.wav"


def test_no_fallback_without_a_written_one(cast):
    # Ilse has calm and anger, the old neighbours of fear and of tension: none may be used.
    for family in ("fear", "tension", "worry", "joy", "solemn", "surprise"):
        with pytest.raises(CastingError) as caught:
            resolve(seg(family=family), cast)
        assert caught.value.need == "family"


def test_shout_register_without_ref_does_not_fall_back(cast):
    with pytest.raises(CastingError):
        resolve(seg(voice="Guard", family="anger", register="shout"), cast)


def test_written_fallback_is_used_and_flagged(project):
    setup_cast(
        project,
        {"Ilse": {**FULL, "fallbacks": {"fear": "anger", "register:whisper": "whisper-soft"}}},
        characters=CHARACTERS,
    )
    cast = Cast.load(project, "vol02")
    r = resolve(seg(family="fear"), cast)
    assert (r.key, r.fallback) == ("anger", True)
    # an exact family wins over a written fallback of the register
    r = resolve(seg(family="calm", register="whisper"), cast)
    assert (r.key, r.fallback) == ("calm", False)
    r = resolve(seg(family="joy", register="whisper"), cast)
    assert (r.key, r.fallback) == ("whisper-soft", True)


def test_fallback_written_for_another_voice_does_not_apply(project):
    setup_cast(
        project,
        {
            "Ilse": FULL,
            "Guard": {"refs": {"calm": "voices/g/calm.wav"}, "fallbacks": {"fear": "calm"}},
        },
        characters=CHARACTERS,
    )
    cast = Cast.load(project, "vol02")
    assert resolve(seg(voice="Guard", family="fear"), cast).fallback is True
    with pytest.raises(CastingError):
        resolve(seg(voice="Ilse", family="fear"), cast)


def test_unknown_character_is_an_error_not_the_narrator(cast):
    with pytest.raises(CastingError) as caught:
        resolve(seg(voice="Stranger"), cast)
    assert caught.value.need == "voice"


def test_character_without_a_voice_for_this_volume_is_an_error(cast):
    with pytest.raises(CastingError) as caught:
        resolve(seg(voice="Odd"), cast)
    assert caught.value.need == "voice"


def test_character_whose_voice_has_no_cast_entry_is_an_error(project):
    setup_cast(project, {}, characters=CHARACTERS)
    with pytest.raises(CastingError) as caught:
        resolve(seg(voice="Ilse"), Cast.load(project, "vol02"))
    assert caught.value.need == "voice"


def test_narrator_voice(cast):
    r = resolve(seg(voice="narrator", kind="narr", text="It rained. "), cast)
    assert (r.voice, r.key) == ("narrator", "calm")


def test_timbre_only_and_same_as(project):
    setup_cast(
        project,
        {
            "Guard": {"refs": {"fear": "voices/g/fear.wav"}, "timbre_only": True},
            "Ilse": {"same_as": "Guard"},
        },
        characters=CHARACTERS,
    )
    r = resolve(seg(family="fear"), Cast.load(project, "vol02"))
    assert (r.voice, r.timbre_only, r.lora) == ("Guard", True, None)


def test_volume_exception_ref_is_used_in_that_volume(project):
    setup_cast(
        project,
        {"Ilse": FULL},
        characters=CHARACTERS,
        volumes={"vol05": {"Ilse": {"refs": {"anger": "voices/ilse/anger5.wav"}}}},
    )
    assert resolve(seg(family="anger"), Cast.load(project, "vol05")).ref.name == "anger5.wav"
    assert resolve(seg(family="anger"), Cast.load(project, "vol04")).ref.name == "anger.wav"


@pytest.mark.parametrize(
    "segment",
    [
        seg(kind="silent", text="…"),
        seg(kind="break", text="***", voice=None, family=None),
        seg(ignore=True),
    ],
)
def test_segments_that_are_not_read_are_refused(cast, segment):
    with pytest.raises(CastingError):
        resolve(segment, cast)


def test_error_message_hides_names_and_suggests_neighbours_in_details(project, cast):
    with pytest.raises(CastingError) as caught:
        resolve(seg(family="fear", text='"Run, Ilse!" '), cast)
    error = caught.value
    assert "Ilse" not in str(error)
    details = json.dumps(error.details)
    assert "Ilse" in details and "worry" in details  # old neighbours, as advice only
    assert error.volume == "vol02" and error.project is cast.project
