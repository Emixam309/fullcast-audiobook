"""What never leaks from the view: at each boundary, nothing of a volume not read in the view,
its file names, its manifest, nor in what ``view``, ``check`` and ``status`` print."""

from __future__ import annotations

import json

import pytest
from vault_builder import (
    assert_absent,
    found_tokens,
    four_volumes,
    path_dump,
    tok,
    view_dump,
)

from fullcast.vault.merge import write_chain
from fullcast.vault.view import MANIFEST

VOLUMES = ("vol01", "vol02", "vol03", "vol04", "vol05")
BOUNDARIES = ("vol00", "vol01", "vol02", "vol04", "vol05", None)


def _unread(boundary):
    if boundary is None:
        return []
    return [v for v in VOLUMES if int(v[3:]) > int(boundary[3:])]


def _run(work, *args):
    run = work.run("vault", *args)
    assert "Traceback" not in run.err
    return run


def _outputs(work):
    return [_run(work, step) for step in ("view", "check", "status")]


@pytest.mark.parametrize("boundary", BOUNDARIES)
def test_view_holds_no_token_of_an_unread_volume(tmp_path, boundary):
    work = four_volumes(tmp_path, read_up_to=boundary)
    _run(work, "view")
    assert_absent(_unread(boundary), view_dump(work), path_dump(work, "vault"))


@pytest.mark.parametrize("boundary", BOUNDARIES)
def test_manifest_reflects_read_volumes_only(tmp_path, boundary):
    work = four_volumes(tmp_path, read_up_to=boundary)
    _run(work, "view")
    text = (work.root / "vault" / MANIFEST).read_text(encoding="utf-8")
    manifest = json.loads(text)
    assert manifest["boundary"] == boundary
    assert not set(manifest["sources"]) & set(_unread(boundary))
    assert_absent(_unread(boundary), text)
    for volume in _unread(boundary):
        assert volume not in text


@pytest.mark.parametrize("boundary", BOUNDARIES)
def test_outputs_of_view_check_and_status_hold_no_token_of_an_unread_volume(tmp_path, boundary):
    work = four_volumes(tmp_path, read_up_to=boundary)
    for run in _outputs(work) + _outputs(work):
        assert_absent(_unread(boundary), run.out, run.err)
        for volume in _unread(boundary):
            assert volume not in run.out + run.err


def test_a_held_line_shows_only_as_numbers_and_paths(tmp_path):
    work = four_volumes(tmp_path)
    for run in _outputs(work) + _outputs(work):
        assert not found_tokens(run.out, run.err), run.out
    assert_absent(["vol04", "vol05"], view_dump(work))


def test_merging_an_unread_volume_changes_no_file_name_of_the_view(tmp_path):
    # vol05 brings a homonym of a vol01 place, and a term that differs from a vol01 term by case
    work = four_volumes(tmp_path, merged=False)
    for volume in ("vol01", "vol02"):
        assert _run(work, "merge", volume).code == 0
    _run(work, "view")
    before = path_dump(work, "vault")
    for volume in ("vol04", "vol05"):
        assert _run(work, "merge", volume).code == 0
    _run(work, "view")
    assert path_dump(work, "vault") == before


def _seen(work):
    runs = [(r.code, r.out, r.err) for r in _outputs(work)]
    return runs, view_dump(work)


def test_held_count_is_the_same_whatever_unread_volume_broke(tmp_path):
    # the handles' salt differs between two works: one work, vol05 broken, then vol04 too
    work = four_volumes(tmp_path)
    _run(work, "view")
    write_chain(work.project, "vol05", chain="0" * 64)  # no longer passes
    last = _seen(work)
    write_chain(work.project, "vol04", chain="0" * 64)  # vol04, hence vol04 and vol05
    both = _seen(work)
    assert both == last
    status = both[0][2][1]
    assert "held out of the view: 2" in status and "view: fresh" in status


def test_merging_an_unread_volume_changes_no_byte_of_the_view_and_no_output(tmp_path):
    work = four_volumes(tmp_path)
    isle = tok("vol05", "02", "isle")
    work.extract("vol05", "02", f"## {isle} | place\n- identity: {tok('vol05', '02', 'green')} "
                 "green and wide\n")  # fmt: skip  # pending from start to end
    _run(work, "view")
    dump = view_dump(work)
    before = [(r.code, r.out) for r in (_run(work, "status"), _run(work, "check"))]
    gate = tok("vol04", "01", "gate")
    text = (work.root / "text" / "vol04" / "01.txt").read_text(encoding="utf-8")
    work.chapter("vol04", "01", text + f" The {gate} creaked in the wind.")
    path = work.root / "vault-store" / "vol04" / "01.md"
    path.write_text(
        path.read_text(encoding="utf-8")
        + f"\n## {gate} | term object\n- identity: {tok('vol04', '01', 'creak')} creaks\n"
        f"  quote: The {gate} creaked in the wind\n",
        encoding="utf-8",
    )
    merged = _run(work, "merge", "vol04")
    assert merged.code == 0, merged.out
    _run(work, "view")
    assert view_dump(work) == dump
    after = [(r.code, r.out) for r in (_run(work, "status"), _run(work, "check"))]
    assert after == before
    assert "view: fresh" in after[0][1]
