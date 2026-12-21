"""``fullcast.music.pins``: the owner's pinned choices, and ``fullcast music pin``."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.pins import add_pin, load_pins
from music_builder import EVEN_IDS, write_annotation, write_settings, write_tracks

S = 48000


def ready(project, volume="vol01"):
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S))
    write_annotation(project, EVEN_IDS, volume, "07", text="Hidden words of the mill.")
    return project


def test_no_file_no_pin(project):
    write_settings(project)
    assert load_pins(project) == []


def test_pins_are_numbered_and_written(project):
    ready(project)
    first = add_pin(project, "vol01", "07", "0003", "t0001", note="the storm")
    second = add_pin(project, "vol01", "07", "0010", "t0002")
    assert (first.id, second.id) == ("p001", "p002")
    assert [p.segment for p in load_pins(project)] == ["0003", "0010"]
    data = json.loads(paths.pins_path(project).read_text("utf-8"))
    assert data["format"] == 1 and data["pins"][0]["note"] == "the storm"


def test_a_pin_is_written_under_the_lock(project, monkeypatch):
    import contextlib

    from fullcast.music import pins

    ready(project)
    held = []

    @contextlib.contextmanager
    def lock(project):
        held.append(True)
        yield
        assert paths.pins_path(project).exists()  # written while held
        held.append(False)

    monkeypatch.setattr(pins, "music_lock", lock)
    add_pin(project, "vol01", "07", "0003", "t0001")
    assert held == [True, False]


@pytest.mark.parametrize("segment, track", [("9999", "t0001"), ("0003", "t0099")])
def test_an_unknown_segment_or_track_is_refused(project, segment, track):
    ready(project)
    with pytest.raises(MusicError):
        add_pin(project, "vol01", "07", segment, track)
    assert not paths.pins_path(project).exists()


def test_an_unknown_key_is_refused(project):
    write_settings(project)
    paths.pins_path(project).write_text(json.dumps({"format": 1, "pins": [
        {"id": "p001", "volume": "vol01", "chapter": "07", "segment": "0001",
         "track": "t0001", "note": "", "date": "2026-12-21",
         "colour": "red"}]}), "utf-8")  # fmt: skip
    with pytest.raises(MusicError) as refused:
        load_pins(project)
    assert any("colour" in p for p in refused.value.problems)


def test_the_command_prints_ids_only(project, capsys):
    ready(project, "vol05")  # past the boundary (read_up_to = vol02)
    code = cli.main(["music", "pin", "--volume", "vol05", "--chapter", "07", "--segment",
                     "0004", "--track", "t0002", "--note", "Hidden note of the owner",
                     "--project", str(project.root)])  # fmt: skip
    said = capsys.readouterr()
    out = said.out + said.err
    assert code == 0, out
    assert "p001" in out and "t0002" in out and "0004" in out
    assert "Hidden" not in out
