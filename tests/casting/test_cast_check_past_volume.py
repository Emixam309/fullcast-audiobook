"""cast check warns (reference_past_volume) about a reference no longer admitted where it plays,
and never about what the reading boundary allows; its exit code does not change."""

from __future__ import annotations

import json

import pytest
from fake_reference_session import Sessions, spoken, write_recording

from cast_builder import seg, write_annotation
from fullcast import cli
from fullcast.casting import prepare
from fullcast.casting.prepare import add_reference
from fullcast.media.config import MediaItemRef
from fullcast.scout.clips import CLIPS_NAME, clip_path
from media_builder import add_source, media_project
from scout_builder import move_boundary

SOURCE = "serie-s1"
LONG = "One two three four five six seven eight nine ten eleven twelve."


def clip(project, code, count):
    """A clip of ``code`` (``count`` sentences: each clip its own content)."""
    clip_id = f"{SOURCE}_{code}_0000100"
    path = clip_path(project, clip_id)
    write_recording(path, **spoken(*[LONG] * count))
    line = f"{clip_id}\tu\t{path.stat().st_size}\t{prepare.file_sha(path)}\n"
    (path.parent.parent / CLIPS_NAME).write_text("id\tunit\tbytes\tsha256\n" + line, "utf-8")
    assert clip_path(project, clip_id) == path and MediaItemRef(SOURCE, code)
    return path


@pytest.fixture
def work(tmp_path):
    """Read up to vol02; e01 tied to vol01, e02 to vol02, e03 to vol03 (hidden)."""
    project = media_project(tmp_path, "vol02")
    add_source(project, SOURCE, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", "vol03"))
    chars = {"characters": [{"name": "Ilse", "voices": "Ilse"}]}
    (project.root / "characters.json").write_text(json.dumps(chars), encoding="utf-8")
    for volume in ("vol01", "vol02", "vol03"):
        write_annotation(project, volume, "01", seg("0001", voice="Ilse"))
    return project


def checked(project, capsys, volume="vol01"):
    code = cli.main(["cast", "check", volume, "--project", str(project.root)])
    return code, capsys.readouterr().out


def test_a_shared_voice_made_on_read_media_items_plays_everywhere(work, capsys):
    add_reference(work, "Ilse", "calm", clip(work, "e02", 10), session=Sessions())
    for volume in ("vol01", "vol02"):
        code, out = checked(work, capsys, volume)
        assert code == 0 and "reference_past_volume" not in out, out


def test_the_boundary_moved_back_is_a_warning(work, capsys):
    add_reference(work, "Ilse", "calm", clip(work, "e02", 10), session=Sessions())
    before = checked(work, capsys)
    work = move_boundary(work, "vol01")
    code, out = checked(work, capsys)
    assert code == before[0] == 0 and "reference_past_volume" in out
    assert "e02" not in out


def test_an_media_item_tied_further_is_a_warning(work, capsys):
    add_reference(work, "Ilse", "calm", clip(work, "e02", 10), session=Sessions())
    root = ["--project", str(work.root)]
    assert cli.main(["media", "assign", SOURCE, "e02", "vol03", *root]) == 0
    capsys.readouterr()
    code, out = checked(work, capsys)
    assert code == 0 and "reference_past_volume" in out


def test_a_reference_of_a_hidden_block_played_by_another_volume_is_a_warning(work, capsys):
    result = add_reference(work, "Ilse", "calm", clip(work, "e03", 10), volume="vol03",
                           session=Sessions())  # fmt: skip
    assert checked(work, capsys, "vol03")[1].count("reference_past_volume") == 0
    cast_path = work.root / "cast.json"
    cast = json.loads(cast_path.read_text(encoding="utf-8"))
    shared = cast.setdefault("voices", {}).setdefault("Ilse", {}).setdefault("refs", {})
    shared["calm"] = result.path.relative_to(work.root).as_posix()
    cast_path.write_text(json.dumps(cast), encoding="utf-8")
    code, out = checked(work, capsys)
    assert code == 0 and "reference_past_volume" in out and "e03" not in out
