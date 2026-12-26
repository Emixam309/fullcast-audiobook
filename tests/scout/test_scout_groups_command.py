"""``fullcast scout groups``: groups of voices nobody is named for, with stable numbers."""

from __future__ import annotations

import dataclasses
import shutil

from fake_media_session import install
from fullcast import cli
from fullcast.media import paths
from fullcast.media.config import load_config, save_config
from fullcast.scout import groups
from fullcast.scout.clips import read_clips, unit_row, units_of
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, heard_media_item, scout_project, write_cast

PRINTS = {"A": (1.0, 0.0, 0.0, 0.0), "B": (0.0, 1.0, 0.0, 0.0), "C": (0.0, 0.0, 1.0, 0.0)}
TURNS = ["A", "B", "A", "C", "B", "A"]  # A three times, B twice, C once: groups 1, 2, 3
LONG = "we ride at dawn and we ride again at night."  # over min_unit_seconds
SHORT = "we ride now."  # a sentence kept, under min_unit_seconds


def keep_groups_of(project, units: int):
    config = load_config(project)
    settings = dataclasses.replace(config.groups, min_group_units=units)
    save_config(project, dataclasses.replace(config, groups=settings))


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def group_rows(project):
    return {r.id: r for r in load_table(project).of_dub(SOURCE) if r.id.startswith("group-")}


def grouped(tmp_path, monkeypatch, capsys, prints=PRINTS, turns=TURNS):
    project = scout_project(tmp_path, read_up_to="vol02")
    keep_groups_of(project, 1)
    heard_media_item(project, "e01", turns, said=LONG)
    install(monkeypatch, voice_vectors=prints)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    return project, out


def test_three_voices_give_three_groups_each_with_clips_to_listen_to(tmp_path, monkeypatch, capsys):
    project, out = grouped(tmp_path, monkeypatch, capsys)
    assert sorted(group_rows(project)) == ["group-0001", "group-0002", "group-0003"]
    found = groups.read_groups(project, SOURCE)
    assert [len(g.clips) for g in found] == [3, 2, 1]
    for group in found:
        assert group.representatives
        folder = groups.listen_dir(project, SOURCE) / group.id
        assert sorted(p.stem for p in folder.iterdir()) == sorted(group.representatives)
        assert group.id in out


def test_run_again_after_an_media_item_is_added_it_keeps_the_numbers(tmp_path, monkeypatch, capsys):
    project, _ = grouped(tmp_path, monkeypatch, capsys)
    before = {g.id: set(g.clips) for g in groups.read_groups(project, SOURCE)}
    heard_media_item(project, "e02", ["C", "A", "B"], said=LONG)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    assert sorted(group_rows(project)) == ["group-0001", "group-0002", "group-0003"]
    for group in groups.read_groups(project, SOURCE):
        assert before[group.id] < set(group.clips)
        assert group.media_items == {f"{SOURCE}:e01": len(before[group.id]), f"{SOURCE}:e02": 1}


def _rebuild(project, monkeypatch, prints):
    shutil.rmtree(project.root / "build")
    heard_media_item(project, "e01", TURNS, said=LONG)
    install(monkeypatch, voice_vectors=prints)


def test_after_build_is_deleted_a_named_group_finds_its_number_again(tmp_path, monkeypatch, capsys):
    project, _ = grouped(tmp_path, monkeypatch, capsys)
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "label=the tall one")[0] == 0  # fmt: skip
    assert "group-0001" in groups.kept_centres(project, SOURCE)
    first = set(groups.read_groups(project, SOURCE)[0].clips)
    _rebuild(project, monkeypatch, PRINTS)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    found = {g.id: set(g.clips) for g in groups.read_groups(project, SOURCE)}
    assert found["group-0001"] == first
    assert group_rows(project)["group-0001"].label == "the tall one"


def test_a_named_group_found_again_nowhere_is_to_be_listened_to_again_never_renamed(
    tmp_path, monkeypatch, capsys
):
    project, _ = grouped(tmp_path, monkeypatch, capsys)
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "label=the tall one")[0] == 0  # fmt: skip
    _rebuild(project, monkeypatch, {**PRINTS, "A": (0.0, 0.0, 0.0, 1.0)})  # another voice
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    row = group_rows(project)["group-0001"]
    assert (row.recheck, row.label, row.use) == ("yes", "the tall one", "yes")
    assert "group-0001" not in {g.id for g in groups.read_groups(project, SOURCE)}
    config, table = load_config(project), load_table(project)
    ref = paths_ref()
    assert all(
        unit_row(project, config, table, ref, u) is None or unit_row(
            project, config, table, ref, u).id != "group-0001"
        for u in units_of(project, config, ref)
    )  # fmt: skip
    assert "group-0001" not in [r.id for r in groups.named_rows(table, SOURCE)]


def paths_ref():
    from fullcast.media.config import MediaItemRef

    return MediaItemRef(SOURCE, "e01")


def test_same_as_puts_the_units_of_a_group_with_the_other(tmp_path, monkeypatch, capsys):
    project, _ = grouped(tmp_path, monkeypatch, capsys)
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0002",
               "same_as=group-0001")[0] == 0  # fmt: skip
    config, table = load_config(project), load_table(project)
    ref = paths_ref()
    owners = [unit_row(project, config, table, ref, u) for u in units_of(project, config, ref)]
    assert sorted(r.id for r in owners if r is not None) == ["group-0001"] * 5 + ["group-0003"]


def test_split_cuts_a_group_again_tighter_its_pieces_take_new_numbers(
    tmp_path, monkeypatch, capsys
):
    near_a = (0.6, 0.0, 0.0, 0.8)  # 0.4 from A: one group under link, two under a tighter one
    project, _ = grouped(tmp_path, monkeypatch, capsys, {**PRINTS, "D": near_a},
                         ["A", "D", "A", "D", "B", "A"])  # fmt: skip
    assert len(groups.read_groups(project, SOURCE)[0].clips) == 5
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "split=yes")[0] == 0  # fmt: skip
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    rows = group_rows(project)
    assert sorted(rows) == ["group-0001", "group-0002", "group-0003", "group-0004"]
    assert (rows["group-0001"].use, rows["group-0001"].note) == (
        "no", "split into group-0003, group-0004"
    )  # fmt: skip
    pieces = {g.id: len(g.clips) for g in groups.read_groups(project, SOURCE)}
    assert (pieces["group-0003"], pieces["group-0004"]) == (3, 2)
    code, out = run(project, capsys, "scout", "groups", SOURCE)  # and again: nothing moves
    assert code == 0, out
    assert sorted(group_rows(project)) == sorted(rows)
    assert {g.id: len(g.clips) for g in groups.read_groups(project, SOURCE)} == pieces


def test_a_named_group_is_then_a_line_like_another_for_clips_and_candidates(
    tmp_path, monkeypatch, capsys
):
    project, _ = grouped(tmp_path, monkeypatch, capsys)
    write_cast(project, ["Hero"])
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "voice=Hero")[0] == 0  # fmt: skip
    cut = {c.id for c in read_clips(project, paths_ref())}
    code, out = run(project, capsys, "scout", "clips", SOURCE, "--voice", "Hero")
    assert code == 0, out
    assert {c.id for c in read_clips(project, paths_ref())} == cut  # cut once, by the groups
    row = load_table(project).row("group-0001")
    assert (paths.dub_dir(project, SOURCE) / "rows" / row.id / "row.tsv").is_file()
    code, out = run(project, capsys, "scout", "candidates", "Hero")
    assert code == 0, out
    assert groups.read_groups(project, SOURCE)[0].clips[0] in out


def test_a_named_piece_of_a_split_group_stays_confirmed_on_later_runs(
    tmp_path, monkeypatch, capsys
):
    near_a = (0.6, 0.0, 0.0, 0.8)
    project, _ = grouped(tmp_path, monkeypatch, capsys, {**PRINTS, "D": near_a},
                         ["A", "D", "A", "D", "B", "A"])  # fmt: skip
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "split=yes")[0] == 0  # fmt: skip
    assert run(project, capsys, "scout", "groups", SOURCE)[0] == 0
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0003",
               "label=the tall one")[0] == 0  # fmt: skip
    for _ in range(2):
        code, out = run(project, capsys, "scout", "groups", SOURCE)
        assert code == 0, out
        row = group_rows(project)["group-0003"]
        assert (row.recheck, row.label) == ("", "the tall one")
        assert "group-0003" in {g.id for g in groups.read_groups(project, SOURCE)}


def test_units_too_short_or_too_far_from_every_group_are_counted_and_get_no_line(
    tmp_path, monkeypatch, capsys
):
    project = scout_project(tmp_path, read_up_to="vol02")
    heard_media_item(project, "e01", ["A", "A", "A", "B", "B"], said=LONG)  # B: too small a group
    heard_media_item(project, "e02", ["A", "C"], said=SHORT)  # C is far from the group of A
    install(monkeypatch, voice_vectors=PRINTS)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    assert "3 unit(s) too short or too far from every group: left out" in out
    assert sorted(group_rows(project)) == ["group-0001"]
    [found] = groups.read_groups(project, SOURCE)
    assert len(found.clips) == 4  # three long units and the short one of A


def test_when_every_unit_is_short_they_are_all_left_out(tmp_path, monkeypatch, capsys):
    project = scout_project(tmp_path, read_up_to="vol02")
    heard_media_item(project, "e01", ["A", "A", "A"], said=SHORT)
    install(monkeypatch, voice_vectors=PRINTS)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    assert "3 unit(s) too short or too far from every group: left out" in out
    assert not group_rows(project)


def test_with_no_unit_left_out_no_count_is_shown(tmp_path, monkeypatch, capsys):
    _, out = grouped(tmp_path, monkeypatch, capsys)
    assert "left out" not in out


def test_the_grouping_and_the_split_take_the_values_of_the_settings(tmp_path, monkeypatch, capsys):
    project = scout_project(tmp_path, read_up_to="vol02")
    keep_groups_of(project, 1)
    heard_media_item(project, "e01", TURNS, said=LONG)
    fake = install(monkeypatch, voice_vectors=PRINTS)
    assert run(project, capsys, "scout", "groups", SOURCE)[0] == 0
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", "group-0001",
               "split=yes")[0] == 0  # fmt: skip
    assert run(project, capsys, "scout", "groups", SOURCE)[0] == 0
    sent = [item for item in fake.items("media_voices") if item.mode == "groups"]
    assert [(i.loose_link, i.min_group_units) for i in sent] == [(0.70, 1)] * 3
    assert [i.link for i in sent] == [0.55, 0.55, 0.55 * 0.7]
    assert [i.centre_link for i in sent] == [0.25, 0.25, 0.25 * 0.7]
