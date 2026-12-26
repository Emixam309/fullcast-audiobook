"""``fullcast scout speakers``: the listing, --volume, --set, --add, and the reading boundary."""

from __future__ import annotations

import json
import shutil

from fullcast import cli
from fullcast.media import paths
from fullcast.scout import store
from fullcast.scout.census import names_path
from fullcast.scout.speakers import Row, load_table, read_rows, table_path
from scout_builder import SOURCE, scout_project, write_by_hand, write_cast, write_cues

PLANTED = "Zorvath"  # a speaker heard only in e02 (vol02, past read_up_to)
LATER = "Brannick"  # a near spelling of Brann heard only in e02


def run(project, capsys, *words):
    code = cli.main(["scout", "speakers", SOURCE, *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def setup(tmp_path):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse", "Morwen"], heard=["Ilse"])
    write_cues(project, "e01", [(1.0, 3.0, "Ilse", "a"), (4.0, 5.0, "Brann", "b")])
    write_cues(project, "e02", [(1.0, 2.0, "Brann", "c"), (3.0, 4.0, "Brann", "d"),
                                (5.0, 6.0, PLANTED, "e"), (7.0, 8.0, LATER, "f")])  # fmt: skip
    write_cues(project, "e03", [(1.0, 2.0, "Wrenna", "g")])
    return project


def outside_private(project) -> str:
    skipped = (paths.store_dir(project), project.private_dir)
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in project.root.rglob("*")
        if p.is_file() and not any(p.is_relative_to(s) for s in skipped)
    )


def test_the_listing_speaks_of_the_read_media_items_only(tmp_path, capsys):
    project = setup(tmp_path)
    code, out = run(project, capsys)
    assert code == 0
    assert "Ilse: 1 line(s), 2.0 s" in out
    assert "Brann: 1 line(s), 1.0 s, 0 shared, in serie-s1:e01" in out  # nothing of e02
    for hidden in (PLANTED, LATER, "Wrenna"):
        assert hidden not in out and hidden not in outside_private(project)
    assert "e02" not in out and "e03" not in out
    assert "3 more speaker(s), 3 line(s) in media items not read yet" in out
    assert out.strip().splitlines()[-1].startswith("next: ")
    names = {r.speaker for r in load_table(project).rows}
    assert names == {"Ilse", "Brann", PLANTED, LATER, "Wrenna"}
    assert len(read_rows(table_path(project))[0]) == 5  # the hidden ones under their id


def test_volume_writes_the_admitted_table_privately(tmp_path, capsys):
    project = setup(tmp_path)
    code, out = run(project, capsys, "--volume", "vol02")
    assert code == 0 and "4 speaker(s), 6 line(s) for vol02" in out
    assert PLANTED not in out and "Brann" not in out
    path = paths.private_media_dir(project) / "speakers" / f"{SOURCE}-vol02.tsv"
    text = path.read_text(encoding="utf-8")
    assert PLANTED in text and "Wrenna" not in text  # e03 is admitted for no volume
    assert "Brann\t3\t" in text


def test_set_writes_a_readable_line_or_the_store(tmp_path, capsys):
    project = setup(tmp_path)
    run(project, capsys)
    ilse = load_table(project).find(SOURCE, "Ilse")[0].id
    code, out = run(project, capsys, "--set", ilse, "voice=Ilse")
    assert code == 0 and "written to media/speakers.tsv" in out
    assert read_rows(table_path(project))[0][0].voice == "Ilse"
    brann = load_table(project).find(SOURCE, "Brann")[0].id
    code, out = run(project, capsys, "--set", brann, "voice=Morwen", "note=gruff")
    assert code == 0 and "media-store/" in out and "Morwen" not in out and "Brann" not in out
    assert "Morwen" not in table_path(project).read_text(encoding="utf-8")
    assert load_table(project).row(brann).voice == "Morwen"


def test_add_makes_a_hidden_line_for_a_volume(tmp_path, capsys):
    project = setup(tmp_path)
    code, out = run(project, capsys, "--add", "Ilse", "--volume", "vol02")
    assert code == 0 and "media-store/" in out
    added = [r for r in load_table(project).rows if r.volume == "vol02"]
    assert [r.speaker for r in added] == ["Ilse"]
    assert run(project, capsys, "--add", "Ilse")[0] == 1  # --add needs --volume


def test_an_unknown_column_or_id_is_refused(tmp_path, capsys):
    project = setup(tmp_path)
    run(project, capsys)
    ilse = load_table(project).find(SOURCE, "Ilse")[0].id
    code, out = run(project, capsys, "--set", ilse, "colour=red")
    assert code == 1 and "column" in out
    assert run(project, capsys, "--set", "spk-0999", "voice=Ilse")[0] == 1


def test_build_removed_the_table_and_store_stay_and_names_come_back(tmp_path, capsys):
    project = setup(tmp_path)
    run(project, capsys)
    table_before = table_path(project).read_text(encoding="utf-8")
    store_before = store.store_speakers_path(project, SOURCE).read_text(encoding="utf-8")
    hidden_id = load_table(project).find(SOURCE, PLANTED)[0].id
    cues = {
        code: (paths.private_media_item_dir(project, ref) / "cues.json").read_text("utf-8")
        for code, ref in (("e01", _ref("e01")), ("e02", _ref("e02")), ("e03", _ref("e03")))
    }
    shutil.rmtree(project.build_dir)
    for code, text in cues.items():  # the cues come back with media prepare
        target = paths.private_media_item_dir(project, _ref(code)) / "cues.json"
        target.parent.mkdir(parents=True)
        target.write_text(text, encoding="utf-8")
    assert run(project, capsys)[0] == 0
    assert table_path(project).read_text(encoding="utf-8") == table_before
    assert store.store_speakers_path(project, SOURCE).read_text(encoding="utf-8") == store_before
    names = json.loads(names_path(project, SOURCE).read_text(encoding="utf-8"))
    assert names["speakers"][hidden_id]["name"] == PLANTED


def test_lines_the_owner_filled_are_left_as_they_are(tmp_path, capsys):
    project = setup(tmp_path)
    table_path(project).parent.mkdir(parents=True, exist_ok=True)
    mine = Row("spk-0100", SOURCE, "Ilse", voice="Ilse", note="mine", aliases=("Ilsa",))
    write_by_hand(project, mine)
    run(project, capsys)
    assert read_rows(table_path(project))[0][0] == mine
    assert len(load_table(project).find(SOURCE, "Ilse")) == 1


def _ref(code):
    from fullcast.media.config import MediaItemRef

    return MediaItemRef(SOURCE, code)
