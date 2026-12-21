"""``fullcast vault view``: the reading view on disk, its manifest, the owner's files."""

from __future__ import annotations

import json
import re

from vault_builder import (
    OpenSpy,
    assert_absent,
    found_tokens,
    four_volumes,
    view_dump,
)

from fullcast.vault.merge import write_chain
from fullcast.vault.store import state_path
from fullcast.vault.view import MANIFEST, plan_view, write_view


def _view(work, code=0):
    run = work.run("vault", "view")
    assert run.code == code, run.out + run.err
    return run


def _files(work):
    folder = work.root / "vault"
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def _manifest(work):
    return json.loads((work.root / "vault" / MANIFEST).read_text(encoding="utf-8"))


def test_two_runs_give_the_same_bytes(tmp_path):
    work = four_volumes(tmp_path)
    first = _view(work)
    dump = view_dump(work)
    second = _view(work)
    assert view_dump(work) == dump
    assert "0 files written, 0 removed" in second.out
    assert first.out.splitlines()[:2] == ["view: vault", f"through vol02: {_notes(work)} notes"]
    manifest = _manifest(work)
    assert manifest["boundary"] == "vol02" and manifest["through"] == "vol02"
    assert set(manifest["sources"]) == {"vol01", "vol02"}
    assert set(manifest["files"]) == set(_files(work)) - {MANIFEST}


def _notes(work):
    return len(_files(work)) - 1


def test_owner_files_and_the_obsidian_folder_survive(tmp_path):
    work = four_volumes(tmp_path)
    folder = work.root / "vault"
    owned = {
        folder / ".obsidian" / "workspace.json": '{"open": "Characters/x.md"}',
        folder / "My notes.md": "---\ntitle: mine\n---\nmine\n",
        folder / "Characters" / "Mine.md": "mine too\n",
    }
    for path, text in owned.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _view(work)
    work.boundary("vol01")
    _view(work)
    (folder / MANIFEST).unlink()
    work.boundary("vol00")
    _view(work)
    for path, text in owned.items():
        assert path.read_text(encoding="utf-8") == text


def test_edited_generated_file_is_saved_under_a_neutral_name_before_rewrite(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    index = work.root / "vault" / "Index.md"
    original = index.read_bytes()
    index.write_bytes(original + b"my own line\n")
    run = _view(work)
    assert "1 edited files saved under build/private/vault/edited" in run.out
    assert index.read_bytes() == original
    saved = list((work.root / "build" / "private" / "vault" / "edited").iterdir())
    assert len(saved) == 1 and re.fullmatch(r"[0-9a-f]{16}\.md", saved[0].name)
    assert saved[0].read_bytes() == original + b"my own line\n"


def test_owner_file_in_the_way_stops_everything(tmp_path):
    work = four_volumes(tmp_path)
    index = work.root / "vault" / "Index.md"
    index.parent.mkdir(parents=True)
    index.write_text("my index\n", encoding="utf-8")
    run = _view(work, code=1)
    assert "vault/Index.md" in run.err
    assert _files(work) == ["Index.md"]
    assert index.read_text(encoding="utf-8") == "my index\n"


def test_moving_the_boundary_forward_adds(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol01")
    _view(work)
    before = set(_files(work))
    assert not {v for v, _, _ in found_tokens(view_dump(work))} - {"vol01"}
    work.boundary("vol02")
    run = _view(work)
    after = set(_files(work))
    assert before < after and "Volumes/vol02.md" in after
    assert ", 0 removed" in run.out


def test_moving_the_boundary_back_removes_and_names_no_removed_file(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    before = set(_files(work))
    work.boundary("vol01")
    run = _view(work)
    assert_absent(["vol02", "vol04", "vol05"], view_dump(work))
    removed = len(before - set(_files(work)))
    assert removed and f", {removed} removed" in run.out
    assert_absent(["vol02", "vol04", "vol05"], run.out, run.err)


def test_boundary_moved_back_without_manifest_removes_every_generated_file(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    (work.root / "vault" / MANIFEST).unlink()
    work.boundary("vol01")
    _view(work)
    assert_absent(["vol02", "vol04", "vol05"], view_dump(work))


def test_view_without_boundary_says_so(tmp_path):
    work = four_volumes(tmp_path, read_up_to=None)
    run = _view(work)
    assert f"no boundary: everything merged is shown, {_notes(work)} notes" in run.out
    assert _manifest(work)["through"] == "vol05"


def test_vol00_gives_the_index_only(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol00")
    run = _view(work)
    assert "nothing is readable yet: read_up_to is vol00" in run.out
    assert _files(work) == [MANIFEST, "Index.md"]
    assert _manifest(work)["sources"] == {} and _manifest(work)["through"] is None


def test_view_does_not_shrink_while_a_read_volume_waits_for_its_merge(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    dump = view_dump(work)
    write_chain(work.project, "vol01", chain="0" * 64)
    run = _view(work)
    assert view_dump(work) == dump
    assert "view kept as it is: 2 read volumes wait for their merge" in run.out
    assert "  vault-store/vol01" in run.out.splitlines()
    # it shrinks when the boundary moves back
    work.boundary("vol01")
    run = _view(work)
    assert "the vault is merged through none only" in run.out
    assert _files(work) == [MANIFEST, "Index.md"]


def test_view_stops_where_the_merge_stops_and_says_so(tmp_path):
    work = four_volumes(tmp_path)
    state_path(work.project, "vol02").unlink()
    run = _view(work)
    assert "the vault is merged through vol01 only" in run.out
    assert "Volumes/vol02.md" not in _files(work)


def test_the_view_written_at_vol02_holds_none_of_the_planted_tokens(tmp_path):
    work = four_volumes(tmp_path)
    run = _view(work)
    assert_absent(["vol04", "vol05"], view_dump(work), run.out, run.err)
    assert "2 lines held, 1 summaries left out" in run.out


def test_view_writes_the_private_details(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    text = (work.root / "build" / "private" / "vault" / "held.json").read_text(encoding="utf-8")
    data = json.loads(text)
    assert len(data["lines"]) == 2 and len(data["summaries"]) == 1
    assert not found_tokens(text)


def test_the_view_opens_only_the_merged_copies_of_unread_volumes(tmp_path):
    work = four_volumes(tmp_path)
    with OpenSpy() as spy:
        plan_view(work.project)
        write_view(work.project)
    assert any(p.replace("\\", "/").endswith("vault-store/vol01/merged/01.md") for p in spy.paths)
    later = spy.touching({"vol04", "vol05"})
    assert any(p.replace("\\", "/").endswith("vol05/merged/01.md") for p in later)
    for path in later:
        parts = path.replace("\\", "/").split("/")
        at = max(i for i, p in enumerate(parts) if p in ("vol04", "vol05"))
        assert parts[at - 1] == "vault-store" and parts[at + 1 :][:1] == ["merged"], path


def test_volume_that_left_the_work_keeps_the_view_until_it_is_merged_again(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    dump = view_dump(work)
    for path in (work.root / "annotations" / "vol02").glob("*.json"):
        path.unlink()
    run = _view(work)
    assert view_dump(work) == dump
    assert run.out.splitlines()[1:] == [
        "view kept as it is: 1 read volumes wait for their merge",
        "  vault-store/vol02",
    ]
    merged = work.run("vault", "merge", "vol02")
    assert merged.code == 0, merged.out + merged.err
    _view(work)
    assert "Volumes/vol02.md" not in _files(work)
    assert_absent(["vol02"], view_dump(work))


def test_manifest_with_a_path_outside_the_view_is_a_damaged_manifest(tmp_path):
    work = four_volumes(tmp_path)
    _view(work)
    outside = work.root / "text" / "vol01" / "01.txt"
    text = outside.read_bytes()
    manifest = _manifest(work)
    manifest["files"]["../text/vol01/01.txt"] = "0" * 64
    (work.root / "vault" / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    work.boundary("vol01")
    _view(work)
    assert outside.read_bytes() == text
    assert_absent(["vol02"], view_dump(work))
    assert "../text" not in json.dumps(_manifest(work))
