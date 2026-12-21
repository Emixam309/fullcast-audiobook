"""The checks of the view in ``vault check`` and its lines in ``vault status``."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
from collections.abc import Iterator

import pytest
from vault_builder import assert_absent, force_merged, four_volumes, tok, view_dump

import fullcast.vault.view as view_module
from fullcast.project import Project
from fullcast.vault import VaultError
from fullcast.vault.store import VaultBusy, VaultLock, state_path
from fullcast.vault.view import MANIFEST

BUSY = "view: not checked while a merge runs"
BROKEN = "view: not checked: an input file does not read"

HOLDER = """
import sys
from fullcast.project import Project
from fullcast.vault.store import VaultLock
with VaultLock(Project.load(sys.argv[1])).held(wait=5.0):
    print("held", flush=True)
    sys.stdin.readline()
"""


@contextlib.contextmanager
def holding(project: Project) -> Iterator[subprocess.Popen]:
    """A child process that holds the lock until the block ends."""
    with subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(project.root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        try:
            assert holder.stdout.readline().startswith("held")
            yield holder
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.wait(10)


def _held_file(work):
    return work.root / "build" / "private" / "vault" / "held.json"


def _ok(work, *args, code=0):
    run = work.run("vault", *args)
    assert run.code == code, run.out + run.err
    return run


def _codes(run):
    return [line.split()[-2] if line.split()[-1].isdigit() else line.split()[-1]
            for line in run.out.splitlines() if ": " in line]  # fmt: skip


def test_lock_without_waiting(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    with VaultLock(project).held(wait=0.0):
        pass
    with holding(project):
        with pytest.raises(VaultBusy):
            with VaultLock(project).held(wait=0.0):
                pass
    with pytest.raises(VaultError) as caught:  # the system may release the lock a little later
        with VaultLock(project).held(wait=5.0):
            raise VaultError("inside")
    assert not isinstance(caught.value, VaultBusy)


def test_status_while_the_lock_is_held_writes_no_held_file_and_says_so(tmp_path):
    work = four_volumes(tmp_path)
    free = _ok(work, "status").out.splitlines()
    before = _held_file(work).read_bytes()
    _held_file(work).write_bytes(before + b" ")
    with holding(work.project):
        busy = _ok(work, "status").out.splitlines()
    assert _held_file(work).read_bytes() == before + b" "
    assert BUSY in busy
    assert not [line for line in busy if line.startswith(("held out of the view", "view: "))
                and line != BUSY]  # fmt: skip
    kept = [
        line for line in free if not line.startswith(("held out", "  vault-store/vol", "view:"))
    ]
    assert [line for line in busy if line != BUSY] == kept
    assert _ok(work, "status").out.splitlines() == free


def test_check_while_the_lock_is_held_gives_no_view_problem_and_says_so(tmp_path):
    work = four_volumes(tmp_path)
    work.boundary("vol02")
    _ok(work, "view")
    work.boundary("vol01")  # stale and ahead, once checked
    free = work.run("vault", "check")
    assert {"view_stale", "view_ahead", "view_held"} <= set(_codes(free))
    with holding(work.project):
        busy = _ok(work, "check")
    lines = busy.out.splitlines()
    assert lines[-2] == BUSY and re.fullmatch(r"[0-9]+ errors, [0-9]+ warnings", lines[-1])
    view_codes = {"view_stale", "view_held", "view_ahead"}
    assert not view_codes & set(_codes(busy))
    others = [line for line in free.out.splitlines()[:-1] if not view_codes & set(line.split())]
    assert lines[:-2] == others
    assert work.run("vault", "check").out == free.out


def test_status_computes_without_the_lock_and_drops_what_a_merge_overtook(tmp_path, monkeypatch):
    work = four_volumes(tmp_path)
    real, calls = view_module.plan_view, []

    def double(project):
        calls.append(1)
        with VaultLock(project).held(wait=1.0):  # free: status does not hold it
            pass
        plan = real(project)
        state = state_path(project, "vol01")
        found = state.stat()
        state.write_bytes(state.read_bytes())
        os.utime(state, ns=(found.st_atime_ns, found.st_mtime_ns + 10**9))
        return plan

    monkeypatch.setattr(view_module, "plan_view", double)
    run = _ok(work, "status")
    assert calls and BUSY in run.out.splitlines()
    assert not _held_file(work).exists()


def test_an_error_under_the_lock_is_not_taken_for_a_busy_vault(tmp_path, monkeypatch):
    work = four_volumes(tmp_path)

    def failing(project, details):
        raise VaultError("cannot write")

    monkeypatch.setattr(view_module, "write_details", failing)
    run = work.run("vault", "status")
    assert run.code == 1 and BUSY not in run.out


def test_status_and_check_skip_the_view_when_an_input_does_not_read(tmp_path):
    work = four_volumes(tmp_path)
    _ok(work, "status")
    before = _held_file(work).read_bytes()
    (work.root / "annotations" / "vol01" / "01.json").write_text("{", encoding="utf-8")
    for args in (("status",), ("check",)):
        run = work.run("vault", *args)
        assert BROKEN in run.out.splitlines(), run.out
        assert not [line for line in (run.out + run.err).splitlines() if line.startswith("error:")]
        assert "Traceback" not in run.err
    assert _held_file(work).read_bytes() == before


def test_view_stale_after_the_boundary_or_the_copies_changed(tmp_path):
    work = four_volumes(tmp_path)
    assert "view: none" in _ok(work, "status").out
    _ok(work, "view")
    assert "view: fresh" in _ok(work, "status").out
    assert "view_stale" not in _codes(work.run("vault", "check"))
    work.boundary("vol01")
    assert "view: stale" in _ok(work, "status").out
    work.boundary("vol02")
    assert "view: fresh" in _ok(work, "status").out
    index = work.root / "vault" / "Index.md"
    original = index.read_bytes()
    index.write_bytes(original + b"mine\n")
    assert "view_stale" in _codes(work.run("vault", "check"))
    index.write_bytes(original)
    work.extract("vol02", "02", f"## {tok('vol02', '02', 'ford')} | place\n"
                 f"- identity: {tok('vol02', '02', 'cross')} a ford, wide\n")  # fmt: skip
    force_merged(work, "vol02")
    assert "view: stale" in _ok(work, "status").out


def test_view_ahead_is_an_error_with_a_count_only(tmp_path):
    work = four_volumes(tmp_path)
    _ok(work, "view")
    work.boundary("vol01")
    run = work.run("vault", "check")
    assert run.code == 1
    ahead = [line for line in run.out.splitlines() if "view_ahead" in line]
    assert len(ahead) == 1 and re.fullmatch(r"vault: error view_ahead [1-9][0-9]*", ahead[0])
    assert_absent(["vol02", "vol04", "vol05"], run.out, run.err)


def test_view_in_place_showing_a_held_line_is_reported_without_quoting_it(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    for volume in ("vol01", "vol02"):
        _ok(work, "merge", volume)
    _ok(work, "view")
    charter = work.plants[1].token  # P2: a title of vol04, in a fact of vol01
    assert charter in view_dump(work)
    assert "view_held" not in _codes(work.run("vault", "check"))
    _ok(work, "merge", "vol04")
    run = work.run("vault", "check")
    assert {"view_stale", "view_held"} <= set(_codes(run))
    assert "vault-store/vol01: warning view_held 1" in run.out.splitlines()
    assert_absent(["vol04", "vol05"], run.out, run.err)
    _ok(work, "view")
    assert_absent(["vol04"], view_dump(work))  # vol05, not merged, is not stopped yet
    assert "view_stale" not in _codes(work.run("vault", "check"))


def test_status_names_the_read_volumes_with_held_lines(tmp_path):
    work = four_volumes(tmp_path)
    run = _ok(work, "status")
    lines = run.out.splitlines()
    at = lines.index("held out of the view: 2")
    assert lines[at + 1 : at + 4] == ["  vault-store/vol01", "  vault-store/vol02", "view: none"]
    assert lines[-1].startswith("past the boundary: ")
    assert _held_file(work).is_file()


def test_store_opened(tmp_path):
    work = four_volumes(tmp_path)
    for folder, line in (
        (work.root / "vault-store" / ".obsidian", "vault-store/.obsidian: error store_opened"),
        (work.root / ".obsidian", ".obsidian: error store_opened"),
        (work.root / "vault" / ".obsidian", None),
    ):
        folder.mkdir(parents=True)
        run = work.run("vault", "check")
        if line is None:
            assert "store_opened" not in run.out
        else:
            assert line in run.out.splitlines() and run.code == 1
        folder.rmdir()


def test_without_a_manifest_a_marked_file_about_to_change_is_saved_first(tmp_path):
    work = four_volumes(tmp_path)
    _ok(work, "view")
    (work.root / "vault" / MANIFEST).unlink()
    index = work.root / "vault" / "Index.md"
    edited = index.read_bytes() + b"my own line\n"
    index.write_bytes(edited)
    work.boundary("vol01")
    run = _ok(work, "view")
    assert re.search(r"^[1-9][0-9]* edited files saved under ", run.out, re.MULTILINE)
    saved = work.root / "build" / "private" / "vault" / "edited"
    assert edited in [p.read_bytes() for p in saved.iterdir()]
