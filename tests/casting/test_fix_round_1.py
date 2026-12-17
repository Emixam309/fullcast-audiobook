"""Fix round 1 of the casting review: volume names, file checks, paths, hints, LoRA."""

import json

import pytest
from test_cast_commands import CHARACTERS as CMD_CHARACTERS
from test_cast_commands import VOICES as CMD_VOICES
from test_cast_commands import run

from cast_builder import annotation, seg, setup_cast, write_annotation, write_ref
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import missing_needs
from fullcast.casting.resolve import resolve

CHARACTERS = {
    "narrator": "Ilse",
    "characters": [
        {"name": "Ilse", "voices": "Ilse"},
        {"name": "Guard", "voices": "Guard"},
        {"name": "Ferryman", "voices": "Ferryman"},
    ],
}
CALM = {"calm": "voices/i/calm.wav"}


# -- volume names ----------------------------------------------------------------------


def test_exceptions_written_under_another_spelling_of_the_volume_apply(project):
    setup_cast(
        project,
        {"Ilse": {"refs": CALM}},
        characters=CHARACTERS,
        volumes={"vol5": {"Ilse": {"refs": {"calm": "voices/i/calm5.wav"}}}},
    )
    assert Cast.load(project, "vol05").voices["Ilse"].refs["calm"] == "voices/i/calm5.wav"
    assert Cast.load(project, "vol005").voices["Ilse"].refs["calm"] == "voices/i/calm5.wav"
    assert Cast.load(project, "vol04").voices["Ilse"].refs["calm"] == "voices/i/calm.wav"


def test_two_exception_blocks_for_one_volume_are_refused(project):
    setup_cast(project, {}, volumes={"vol5": {}, "vol05": {}})
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_check_warns_about_blocks_for_volumes_the_project_does_not_have(project, capsys):
    setup_cast(
        project,
        CMD_VOICES,
        characters=CMD_CHARACTERS,
        volumes={"vol09": {"Velkra": {"approved": True}}, "vol1": {}},
    )
    write_annotation(project, "vol01", "01", seg("0001", voice="narrator", kind="narr"))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert "1 exception block(s) for a volume with no text or annotations: vol09" in out
    assert "Velkra" not in out


def test_check_validates_every_volume_block_and_hides_restricted_ones(project, capsys):
    setup_cast(
        project,
        CMD_VOICES,
        characters=CMD_CHARACTERS,
        volumes={"vol07": {"Velkra": {"refs": {"calm": "/Velkra/abs.wav"}}}},
        refs=False,
    )
    write_annotation(project, "vol01", "01", seg("0001", voice="narrator", kind="narr"))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "Velkra" not in out and "build/private/" in out


def test_merge_error_about_a_shared_voice_is_not_told_for_the_volume(project):
    setup_cast(
        project,
        {"Ilse": {"refs": CALM}, "Guard": {"refs": CALM}, "Ferryman": {"same_as": "Guard"}},
        volumes={"vol02": {"Guard": {"same_as": "Ilse"}}},
        refs=False,
    )
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol02")
    # the error is on Ferryman (shared), whose lender now borrows: not in vol02's block
    assert caught.value.volume is None
    assert "Ferryman" in json.dumps(caught.value.details)


# -- paths -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "./voices/a.wav",
        "voices/./a.wav",
        "~/a.wav",
        "voices/~a.wav",
        "voices/a:b.wav",
        "a//b.wav",
        "voices/",
    ],
)
def test_odd_path_parts_are_refused(project, path):
    setup_cast(project, {"Ilse": {"refs": {"calm": path}}}, refs=False)
    with pytest.raises(CastingError):
        Cast.load(project, "vol01")


def test_letter_case_differing_from_the_disk_is_a_need(project):
    setup_cast(
        project,
        {"Ilse": {"refs": {"calm": "voices/i/Calm.wav"}, "approved": True}},
        characters=CHARACTERS,
        refs=False,
    )
    write_ref(project.root, "voices/i/calm.wav")
    cast = Cast.load(project, "vol01")
    needs = missing_needs([annotation("vol01", "01", seg())], cast)
    assert [(n.kind, n.key) for n in needs] == [("ref_file", "calm")]
    assert "case" in needs[0].hint


# -- file checks and approval ------------------------------------------------------------


def test_one_reference_shared_by_a_timbre_only_voice_and_a_normal_one(project):
    shared = {"calm": "voices/shared/calm.wav"}
    for first, second in (("Guard", "Ilse"), ("Ilse", "Guard")):
        setup_cast(
            project,
            {
                "Ilse": {"refs": shared, "approved": True},
                "Guard": {"refs": shared, "timbre_only": True},
            },
            characters=CHARACTERS,
        )
        (project.root / "voices/shared/calm.txt").unlink()
        notes = annotation("vol01", "01", seg("0001", voice=first), seg("0002", voice=second))
        needs = missing_needs([notes], Cast.load(project, "vol01"))
        assert [(n.kind, n.voice) for n in needs] == [("transcript", "Ilse")]


def test_approval_is_listed_even_when_the_line_fails_for_another_reason(project):
    setup_cast(project, {"Ilse": {"refs": CALM}}, characters=CHARACTERS)
    notes = annotation("vol01", "01", seg("0001", family="fear"))
    kinds = {n.kind for n in missing_needs([notes], Cast.load(project, "vol01"))}
    assert kinds == {"family", "approval"}


# -- hints ---------------------------------------------------------------------------------


def test_grouped_lines_show_every_distinct_hint(project):
    setup_cast(project, {"Ilse": {"refs": CALM, "approved": True}}, characters=CHARACTERS)
    notes = annotation(
        "vol01", "01", seg("0001", family="fear"), seg("0002", family="fear", register="shout")
    )
    (need,) = missing_needs([notes], Cast.load(project, "vol01"))
    assert need.count == 2
    assert "worry" in need.hint and "shouted" in need.hint


# -- fallbacks ---------------------------------------------------------------------------


def test_fallback_reached_through_same_as_is_flagged(project):
    setup_cast(
        project,
        {"Guard": {"refs": CALM, "fallbacks": {"fear": "calm"}}, "Ferryman": {"same_as": "Guard"}},
        characters=CHARACTERS,
    )
    r = resolve(seg(voice="Ferryman", family="fear"), Cast.load(project, "vol01"))
    assert (r.voice, r.key, r.fallback) == ("Guard", "calm", True)


def test_check_counts_lines_using_a_written_fallback(project, capsys):
    voices = {**CMD_VOICES, "Ilse": {**CMD_VOICES["Ilse"], "fallbacks": {"fear": "calm"}}}
    setup_cast(project, voices, characters=CMD_CHARACTERS)
    write_annotation(
        project,
        "vol01",
        "01",
        seg("0001", voice="Ilse", family="fear"),
        seg("0002", voice="Ilse", family="fear"),
    )
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert "2 line(s) use a written fallback" in out
    assert "Ilse: 2" in out


# -- LoRA ----------------------------------------------------------------------------------


def test_lora_is_a_usable_path_and_a_missing_one_is_a_need(project, tmp_path):
    outside = tmp_path / "loras" / "abs"
    outside.mkdir(parents=True)
    (outside / "lora_config.json").write_text("{}", encoding="utf-8")
    setup_cast(
        project,
        {
            "Ilse": {"refs": CALM, "lora": "loras/ilse", "approved": True},
            "Guard": {"refs": {"calm": "voices/g/calm.wav"}, "lora": str(outside)},
        },
        characters=CHARACTERS,
    )
    cast = Cast.load(project, "vol01")
    assert resolve(seg(), cast).lora == project.root / "loras" / "ilse"
    assert resolve(seg(voice="Guard"), cast).lora == outside
    notes = annotation("vol01", "01", seg("0001"), seg("0002", voice="Guard"))
    needs = missing_needs([notes], cast)
    assert [(n.kind, n.voice, n.path) for n in needs] == [("lora", "Ilse", "loras/ilse")]


# -- show ------------------------------------------------------------------------------------


def test_show_a_restricted_volume_writes_the_private_file(project, capsys):
    setup_cast(project, CMD_VOICES, characters=CMD_CHARACTERS)
    code, out = run(capsys, "cast", "show", "--volume", "vol05", "--project", str(project.root))
    assert code == 0, out
    assert "build/private/" in out
    assert "Ilse" not in out and "Velkra" not in out and "voices/" not in out
    private = "".join(p.read_text("utf-8") for p in project.private_dir.iterdir())
    assert "Velkra" in private and "velkra-calm" in private
