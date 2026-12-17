"""Casting errors reach the console through render(): never a crash, never a name past the
boundary."""

import json

import pytest
from test_cast import MALFORMED_CAST
from test_cast_commands import run
from test_characters import MALFORMED_CHARACTERS

from cast_builder import seg, setup_cast, write_annotation
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError

NUANCES = ["dry reproach\n", "a\tb\tc\n", "a\tb\na\tc\n", "\tb\n", "a\t\n"]


def render_load_error(project):
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol01")
    return caught.value.render()


@pytest.mark.parametrize("data", MALFORMED_CHARACTERS)
def test_characters_errors_render(project, data):
    (project.root / "characters.json").write_text(json.dumps(data), encoding="utf-8")
    assert "characters.json" in render_load_error(project)


@pytest.mark.parametrize("voices", MALFORMED_CAST)
def test_cast_errors_render(project, voices):
    setup_cast(project, voices, refs=False)
    assert "cast.json" in render_load_error(project)


@pytest.mark.parametrize("text", NUANCES)
def test_nuances_errors_render(project, text):
    setup_cast(project, {}, nuances=text)
    assert "nuances.tsv" in render_load_error(project)


def test_typo_in_cast_json_is_reported_by_the_command(project, capsys):
    (project.root / "cast.json").write_text(json.dumps({"voices": {}, "volume": {}}), "utf-8")
    write_annotation(project, "vol01", "01", seg("0001", voice="narrator", kind="narr"))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "did you mean 'volumes'" in out
    assert "Traceback" not in out


def test_old_shape_of_characters_json_is_reported_by_the_command(project, capsys):
    (project.root / "characters.json").write_text(
        json.dumps({"characters": [{"name": "Velkra", "voice": "Velkra"}]}), "utf-8"
    )
    write_annotation(project, "vol01", "01", seg("0001", voice="narrator", kind="narr"))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "did you mean 'voices'" in out
    assert "Traceback" not in out


def test_characters_errors_are_hidden_even_for_a_volume_read(project, capsys):
    # characters.json covers every volume: a malformed entry may be a later character
    (project.root / "characters.json").write_text(
        json.dumps({"characters": [{"name": "Velkra", "voices": "Velkra", "mian": True}]}),
        "utf-8",
    )
    setup_cast(project, {}, nuances="Velkra's grief\tgrave\nVelkra's grief\tsad\n")
    write_annotation(project, "vol01", "01", seg("0001", voice="narrator", kind="narr"))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1 and "Velkra" not in out and "build/private/" in out
    private = "".join(p.read_text("utf-8") for p in project.private_dir.iterdir())
    assert "Velkra" in private
    (project.root / "characters.json").unlink()
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1 and "Velkra" not in out and "build/private/" in out
