"""cast add and cast add-many take a clip of a media item only for a destination that admits it.

Where each criterion of the slice V2b (spec section 11, "Done when" and "Boundary, done when")
is tested (Tasks 17 to 20):
- the table of a proposal of three parts gives, through cast add-many, a reference whose record
  names each part: tests/scout/test_scout_end_to_end.py::
  test_from_named_subtitles_to_the_table_of_a_voice (and its media item),
  test_cast_composite.py::test_three_parts_make_one_reference;
- parts of 1 to 4 s pass, the last included: test_cast_parts.py::
  test_parts_of_one_to_four_seconds_pass;
- a part of another voice is told by its rank: test_cast_composite.py::
  test_a_part_of_another_voice_is_told_by_its_rank;
- cast add and the simple references of cast add-many do not change: tests/casting/test_cast_add.py
  and test_cast_add_many.py, unchanged; test_cast_table_parts.py::
  test_without_the_new_columns_nothing_changes;
- the new codes are in the docs and the page: test_casting_doc.py, tests/ui/test_voices_api.py
  (REF_CODES), tests/ui/test_static.py (strings);
- a part refused by scout table, the table edited by hand (the clip's path, or a copy of the clip
  elsewhere), is refused by cast add-many: tests/scout/test_scout_end_to_end.py::
  test_a_hidden_part_put_back_by_hand_is_refused_by_add_many, and here
  test_a_copy_of_a_clip_is_known_by_its_content; the same part passes for its own volume:
  test_admitted_for_its_own_volume_only; a part of an "other" source passes everywhere:
  test_admitted_for_its_own_volume_only;
- the warning afterwards: test_cast_check_past_volume.py (cast check; fullcast check and the
  check step of produce: see that file).
"""

from __future__ import annotations

import json
import shutil

import pytest
from fake_reference_session import Sessions, spoken, write_recording

from cast_builder import seg, write_annotation
from fullcast import cli
from fullcast.casting import media_item_check, prepare
from fullcast.casting.prepare import PrepareError, add_reference, reference_record
from fullcast.media.config import MediaItemRef, config_path
from fullcast.scout.clips import CLIPS_NAME, clip_path
from fullcast.scout.proposals import Proposal, save_proposal, store_proposals_dir
from media_builder import add_source, media_project

SOURCE, OTHER = "serie-s1", "other-s1"
LONG = "One two three four five six seven eight nine ten eleven twelve."
SECRET = "Zorvath"  # a word heard in a clip of a hidden media item: never on screen


def clip(project, source, code, *, said=LONG, start=100):
    """A clip of a media item, and its line in the media item's ``clips.tsv``."""
    ref = MediaItemRef(source, code)
    clip_id = f"{source}_{code}_{start:07d}"
    path = clip_path(project, clip_id)
    write_recording(path, **spoken(*[said] * 10))
    tsv = path.parent.parent / CLIPS_NAME
    header = "id\tunit\tbytes\tsha256\n"
    old = tsv.read_text(encoding="utf-8") if tsv.is_file() else header
    line = f"{clip_id}\tu\t{path.stat().st_size}\t{prepare.file_sha(path)}\n"
    tsv.write_text(old + line, encoding="utf-8")
    assert media_item_check.media_item_of(project, path) == ref
    return path


@pytest.fixture
def work(tmp_path):
    """Read up to vol01; e01 tied to vol01, e02 to vol02 (hidden), e03 to none; an "other"
    source with one unattached media item."""
    project = media_project(tmp_path, "vol01")
    add_source(project, SOURCE, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", None))
    add_source(project, OTHER, codes=("e01",), volumes=(None,), story="other")
    return project


def admitted(project, path, volume):
    try:
        media_item_check.check_admitted(project, path, volume)
    except PrepareError as error:
        assert error.codes == ["media_item_past_volume"]
        return False
    return True


def test_admitted_for_its_own_volume_only(work):
    read, hidden, loose = (clip(work, SOURCE, c) for c in ("e01", "e02", "e03"))
    other = clip(work, OTHER, "e01")
    for volume in (None, "vol01", "vol02", "vol03"):
        assert admitted(work, read, volume)
        assert admitted(work, other, volume)
        assert not admitted(work, loose, volume)
        assert admitted(work, hidden, volume) == (volume in ("vol02", "vol03"))


def test_a_copy_of_a_clip_is_known_by_its_content(work, tmp_path, monkeypatch):
    hidden = clip(work, SOURCE, "e02")
    copy = tmp_path / "elsewhere" / "take.wav"
    copy.parent.mkdir()
    shutil.copyfile(hidden, copy)
    assert not admitted(work, copy, "vol01")
    # the same size, another content: an ordinary recording
    same_size = tmp_path / "same.wav"
    data = bytearray(hidden.read_bytes())
    data[-2] = ord("0") if data[-2] != ord("0") else ord("1")
    same_size.write_bytes(bytes(data))
    assert media_item_check.media_item_of(work, same_size) is None and admitted(
        work, same_size, None
    )
    # another size: never hashed
    hashed = []
    monkeypatch.setattr(media_item_check, "file_sha", lambda p: hashed.append(p) or "x")
    other = tmp_path / "other.wav"
    other.write_bytes(b"something else")
    assert media_item_check.media_item_of(work, other) is None and hashed == []


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cast_add_refuses_a_hidden_clip_without_a_name_or_a_text(work, capsys, monkeypatch):
    hidden = clip(work, SOURCE, "e02", said=f"{SECRET} rides at dawn and so on and on.")
    sessions = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    for volume in ([], ["--volume", "vol01"]):
        code, out = run(work, capsys, "cast", "add", "Ilse", "calm", str(hidden), *volume)
        assert code != 0 and "not admitted" in out
        assert SECRET not in out and "Ilse" not in out and "e02" not in out
    assert sessions.made == [] and not list((work.root / "voices").rglob("*.wav"))


def test_the_same_clip_passes_for_its_volume_and_its_record_names_the_media_item(work):
    hidden = clip(work, SOURCE, "e02")
    result = add_reference(work, "Ilse", "calm", hidden, volume="vol02", session=Sessions())
    record = reference_record(result.path)
    assert record["destination"] == "vol02"
    assert record["media_item"] == {"source": SOURCE, "code": "e02"}


def test_add_many_refuses_the_row_and_writes_nothing_for_it(work, tmp_path, capsys, monkeypatch):
    hidden = clip(work, SOURCE, "e02", said=f"{SECRET} rides at dawn and so on and on.")
    table = tmp_path / "table.tsv"
    table.write_text(f"voice\tkey\trecording\nIlse\tcalm\t{hidden}\n", encoding="utf-8")
    sessions = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    code, out = run(work, capsys, "cast", "add-many", str(table), "--volume", "vol01")
    assert code == 1 and "0 written, 1 refused" in out and SECRET not in out
    assert not list((work.root / "voices").rglob("*.wav"))


def test_a_broken_media_toml_stops_only_a_clip(work, tmp_path, capsys, monkeypatch):
    read = clip(work, SOURCE, "e01")
    config_path(work).write_text("not [valid", encoding="utf-8")
    sessions = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    ordinary = write_recording(tmp_path / "raw" / "minute.json", **spoken(*[LONG] * 9))
    code, out = run(work, capsys, "cast", "add", "Ilse", "calm", str(ordinary))
    assert code == 0, out
    code, out = run(work, capsys, "cast", "add", "Ilse", "anger", str(read))
    assert code != 0 and "media.toml" in out
    cast = json.loads((work.root / "cast.json").read_text(encoding="utf-8"))
    assert "anger" not in cast["voices"]["Ilse"]["refs"]


# -- add-many without --volume on a table meant for a volume not read yet ----------------------

HIDDEN_VOICE = "Velkra"  # a voice of vol02 only (read up to vol01): never on screen


def table_of(tmp_path, name, voice):
    recording = write_recording(tmp_path / "raw" / "minute.json", **spoken(*[LONG] * 9))
    table = tmp_path / name
    table.write_text(f"voice\tkey\trecording\n{voice}\tcalm\t{recording}\n", encoding="utf-8")
    return table


def hidden_voice_cast(project):
    data = {"voices": {}, "volumes": {"vol02": {HIDDEN_VOICE: {"refs": {}}}}}
    (project.root / "cast.json").write_text(json.dumps(data), encoding="utf-8")


def voice_of_vol02_only(project, kind):
    """A table naming a voice known only by vol02 (read up to vol01), three ways."""
    if kind == "block":
        hidden_voice_cast(project)
        return "table.tsv", HIDDEN_VOICE
    if kind == "annotations":
        write_annotation(project, "vol02", "01", seg("0001", voice=HIDDEN_VOICE))
        return "table.tsv", HIDDEN_VOICE
    # the table of a proposal made for vol02 (in the store, as scout draft writes it)
    path = store_proposals_dir(project) / "prop-0001.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    save_proposal(path, Proposal(HIDDEN_VOICE, SOURCE, "vol02", False, {}, {}))
    return "prop-0001.tsv", HIDDEN_VOICE


@pytest.mark.parametrize("kind", ["block", "annotations", "proposal"])
def test_add_many_without_volume_refuses_a_voice_of_an_unread_volume(
    work, tmp_path, capsys, monkeypatch, kind
):
    name, voice = voice_of_vol02_only(work, kind)
    cast = work.root / "cast.json"
    before = cast.read_text(encoding="utf-8") if cast.is_file() else None
    sessions = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    table = table_of(tmp_path, name, voice)
    code, out = run(work, capsys, "cast", "add-many", str(table))
    assert code != 0 and "--volume" in out and len(out.strip().splitlines()) == 1, out
    assert HIDDEN_VOICE not in out
    assert sessions.made == [] and not list((work.root / "voices").rglob("*.wav"))
    assert (cast.read_text(encoding="utf-8") if cast.is_file() else None) == before
    # with the volume its proposal was made for, the same table passes
    code, out = run(work, capsys, "cast", "add-many", str(table), "--volume", "vol02")
    assert code == 0 and HIDDEN_VOICE not in out, out


def test_a_recurring_character_goes_to_the_shared_part(work, tmp_path, capsys, monkeypatch):
    """Named by vol01 (read) and vol02 (not read), not yet in cast.json: its first table passes
    without --volume and the voice lands in the shared part."""
    write_annotation(work, "vol01", "01", seg("0001", voice="Brann"))
    write_annotation(work, "vol02", "01", seg("0001", voice="Brann"))
    monkeypatch.setattr(prepare, "default_session", lambda: Sessions())
    code, out = run(work, capsys, "cast", "add-many", str(table_of(tmp_path, "t.tsv", "Brann")))
    assert code == 0 and "1 written" in out, out
    cast = json.loads((work.root / "cast.json").read_text(encoding="utf-8"))
    assert "calm" in cast["voices"]["Brann"]["refs"]


def test_an_ordinary_table_without_media_passes_as_before(tmp_path, capsys, monkeypatch):
    project = media_project(tmp_path, "vol01")
    monkeypatch.setattr(prepare, "default_session", lambda: Sessions())
    code, out = run(project, capsys, "cast", "add-many", str(table_of(tmp_path, "t.tsv", "Ilse")))
    assert code == 0 and "1 written" in out, out


def hidden_proposal_for_vol01(project):
    """A proposal for vol01 (read) kept hidden: its voice is known only by vol02 (not read)."""
    write_annotation(project, "vol02", "01", seg("0001", voice=HIDDEN_VOICE))
    path = store_proposals_dir(project) / "prop-0002.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    save_proposal(path, Proposal(HIDDEN_VOICE, SOURCE, "vol01", False, {}, {}))


def test_a_hidden_proposal_of_a_read_volume_without_volume_is_refused(
    work, tmp_path, capsys, monkeypatch
):
    hidden_proposal_for_vol01(work)
    sessions = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    table = table_of(tmp_path, "prop-0002.tsv", HIDDEN_VOICE)
    code, out = run(work, capsys, "cast", "add-many", str(table))
    assert code != 0 and len(out.strip().splitlines()) == 1 and HIDDEN_VOICE not in out, out
    assert sessions.made == [] and not list((work.root / "voices").rglob("*.wav"))


def test_with_a_read_volume_a_voice_not_showable_stays_private(work, tmp_path, capsys, monkeypatch):
    hidden_proposal_for_vol01(work)
    monkeypatch.setattr(prepare, "default_session", lambda: Sessions())
    table = table_of(tmp_path, "prop-0002.tsv", HIDDEN_VOICE)
    code, out = run(work, capsys, "cast", "add-many", str(table), "--volume", "vol01")
    assert code == 0 and "1 written" in out and HIDDEN_VOICE not in out, out
    assert "voices/" not in out


def test_an_unreadable_unread_annotation_refuses_in_doubt(work, tmp_path, capsys, monkeypatch):
    broken = work.annotations_dir / "vol02" / "01.json"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(prepare, "default_session", lambda: Sessions())
    code, out = run(work, capsys, "cast", "add-many", str(table_of(tmp_path, "t.tsv", "Odo")))
    assert code != 0 and len(out.strip().splitlines()) == 1 and "--volume" in out, out
    assert "vol02" not in out and "01.json" not in out and "Traceback" not in out
