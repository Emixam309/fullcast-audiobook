"""The store on disk: paths, creation, settings, handles, lock, re-check queue."""

from __future__ import annotations

import contextlib
import subprocess
import sys
import time
from collections.abc import Iterator

import pytest

from fullcast.project import Project
from fullcast.vault import VaultError, store
from fullcast.vault.store import RecheckRow, Settings, VaultLock


def with_boundary(project: Project, read_up_to: str | None) -> Project:
    """The same work with another ``read_up_to`` line (or none)."""
    config = project.config_path
    lines = [
        line
        for line in config.read_text(encoding="utf-8").splitlines()
        if not line.startswith("read_up_to")
    ]
    if read_up_to is not None:
        at = lines.index("[project]") + 1
        lines.insert(at, f'read_up_to = "{read_up_to}"')
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Project.load(project.root)


# --- paths --------------------------------------------------------------------------------------


def test_paths_of_the_store(project):
    root = project.root
    assert store.store_dir(project) == root / "vault-store"
    assert store.view_dir(project) == root / "vault"
    assert store.private_dir(project) == root / "build" / "private" / "vault"
    assert store.volume_dir(project, "vol03") == root / "vault-store" / "vol03"
    assert store.extract_path(project, "vol03", "07") == root / "vault-store" / "vol03" / "07.md"
    assert store.merged_path(project, "vol03", "07") == (
        root / "vault-store" / "vol03" / "merged" / "07.md"
    )
    assert store.state_path(project, "vol03") == root / "vault-store" / "vol03" / "merged.json"
    assert store.lock_path(project) == root / "build" / "vault" / "lock"


def test_rel_is_from_the_root_with_forward_slashes(project):
    assert store.rel(project, store.merged_path(project, "vol03", "07")) == (
        "vault-store/vol03/merged/07.md"
    )


# --- creation -----------------------------------------------------------------------------------


def test_no_vault_before_init(project):
    assert not store.has_vault(project)
    with pytest.raises(VaultError):
        store.require_vault(project)


def test_init_creates_the_store(project):
    assert store.init_store(project) is True
    assert store.has_vault(project)
    store.require_vault(project)
    folder = store.store_dir(project)
    assert sorted(p.name for p in folder.iterdir()) == ["handles.key", "recheck.tsv", "vault.toml"]
    assert (folder / "recheck.tsv").read_text(encoding="utf-8") == ""
    key = (folder / "handles.key").read_text(encoding="utf-8").strip()
    assert len(key) == 32 and int(key, 16) >= 0
    assert len(store.handle_key(project)) == 16


def test_init_twice_changes_nothing(project):
    assert store.init_store(project) is True
    folder = store.store_dir(project)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert store.init_store(project) is False
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_init_never_rewrites_an_existing_salt(project):
    folder = store.store_dir(project)
    folder.mkdir()
    (folder / "handles.key").write_text("ab" * 16 + "\n", encoding="utf-8")
    assert store.init_store(project) is True  # no vault.toml yet: the vault is made
    assert (folder / "handles.key").read_text(encoding="utf-8") == "ab" * 16 + "\n"


def test_each_vault_gets_its_own_salt(tmp_path, project):
    from fullcast.project import write_new_project

    other_root = tmp_path / "other"
    write_new_project(other_root, title="Other Work", language="en", author="Someone")
    other = Project.load(other_root)
    store.init_store(project)
    store.init_store(other)
    assert store.handle_key(project) != store.handle_key(other)


def test_init_adds_nothing_at_the_root_but_the_store(project):
    names = {p.name for p in project.root.iterdir()}
    files = {p: p.read_bytes() for p in project.root.rglob("*") if p.is_file()}
    store.init_store(project)
    assert {p.name for p in project.root.iterdir()} - names == {"vault-store"}
    assert {p: p.read_bytes() for p in files} == files  # .gitignore and the rest untouched
    outside = [p for p in project.root.rglob("*") if p.is_file() and p not in files]
    assert all(store.store_dir(project) in p.parents for p in outside)
    assert not list(store.store_dir(project).rglob(".gitignore"))


# --- settings -----------------------------------------------------------------------------------


def test_settings_default_without_any_line(project):
    store.init_store(project)
    assert store.load_settings(project) == Settings()
    assert Settings().max_chars == 12000
    assert Settings().catch_up_max_characters == 150000


def test_settings_written_by_init_are_the_defaults_once_uncommented(project):
    store.init_store(project)
    path = store.store_dir(project) / store.SETTINGS_FILE
    text = path.read_text(encoding="utf-8")
    uncommented = [line[2:] for line in text.splitlines() if line.startswith("# ") and (
        line.startswith("# [") or " = " in line
    )]  # fmt: skip
    assert len([line for line in uncommented if " = " in line]) == 11
    path.write_text("\n".join(uncommented) + "\n", encoding="utf-8")
    assert store.load_settings(project) == Settings()


def test_settings_read_a_value_of_each_table(project):
    store.init_store(project)
    path = store.store_dir(project) / store.SETTINGS_FILE
    path.write_text(
        "[context]\nmax_chars = 5000\nrecent_lines = 4\n"
        "[view]\nsummaries = false\n"
        "[catch_up]\nmax_characters = 90000\n",
        encoding="utf-8",
    )
    settings = store.load_settings(project)
    assert settings.max_chars == 5000
    assert settings.recent_lines == 4
    assert settings.summaries is False
    assert settings.catch_up_max_characters == 90000
    assert settings.reviewer_max_chars == 20000


@pytest.mark.parametrize(
    "text",
    [
        "[context]\nmax_char = 5000\n",  # unknown key
        "[view]\nmax_chars = 5000\n",  # a key of another table
        "[catch_up]\ncatch_up_max_characters = 1\n",  # the field's name is not the key
        "[viewing]\nsummaries = true\n",  # unknown table
        "max_chars = 5000\n",  # a key outside any table
        '[context]\nmax_chars = "5000"\n',  # another type
        "[context]\nmax_chars = true\n",  # a boolean is not a number
        "[context]\nmax_chars = 1.5\n",
        "[view]\nsummaries = 1\n",
        "context = 3\n",  # a table name given a value
        "[context\n",  # not TOML
    ],
)
def test_settings_refuse_what_they_do_not_know(project, text):
    store.init_store(project)
    (store.store_dir(project) / store.SETTINGS_FILE).write_text(text, encoding="utf-8")
    with pytest.raises(VaultError):
        store.load_settings(project)


# --- handles ------------------------------------------------------------------------------------


def test_same_input_same_handle():
    key = bytes(range(16))
    assert store.make_handle(key, "character", "Varn") == store.make_handle(
        key, "character", "Varn"
    )


def test_name_is_normalised_nfc():
    key = bytes(range(16))
    composed = "\u00c9lsa"
    decomposed = "E\u0301lsa"
    assert store.make_handle(key, "character", composed) == store.make_handle(
        key, "character", decomposed
    )


def test_another_salt_or_type_gives_another_handle():
    key = bytes(range(16))
    base = store.make_handle(key, "character", "Varn")
    assert store.make_handle(bytes(16), "character", "Varn") != base
    assert store.make_handle(key, "place", "Varn") != base
    assert store.make_handle(key, "character", "Varna") != base


def test_handle_is_hex_of_the_length_asked_and_hides_the_name():
    key = bytes(range(16))
    handle = store.make_handle(key, "character", "Qadebf")
    assert len(handle) == 8
    assert all(c in "0123456789abcdef" for c in handle)
    assert "qadebf" not in handle.lower()
    assert len(store.make_handle(key, "character", "Qadebf", length=12)) == 12
    assert store.make_handle(key, "character", "Qadebf", length=12).startswith(handle)


def test_handle_key_without_a_vault_is_an_error(project):
    with pytest.raises(VaultError):
        store.handle_key(project)


@pytest.mark.parametrize("text", ["", "\n", "ab" * 15 + "\n", "ab" * 17 + "\n", "zz" * 16 + "\n"])
def test_an_empty_short_long_or_bad_salt_is_refused(project, text):
    store.init_store(project)
    (store.store_dir(project) / store.KEY_FILE).write_text(text, encoding="utf-8")
    with pytest.raises(VaultError) as caught:
        store.handle_key(project)
    assert "not a hexadecimal salt" in str(caught.value)


# --- re-check queue -----------------------------------------------------------------------------


def test_read_recheck_without_a_file(project):
    assert store.read_recheck(project) == ([], [])


def test_read_recheck_keeps_valid_rows_and_numbers_the_others(project):
    store.init_store(project)
    (store.store_dir(project) / store.RECHECK_FILE).write_bytes(
        b"vol03\t07\tvol05\n"
        b"vol03\t07\tvol05\textra\n"  # four columns
        b"a word\n"
        b"vol01\t2\tvol02\r\n"
        b"vol1x\t02\tvol02\n"
        b"vol01\tch02\tvol02\n"
    )
    rows, bad = store.read_recheck(project)
    assert rows == [
        RecheckRow(volume="vol03", chapter="07", requested_by="vol05", line=1),
        RecheckRow(volume="vol01", chapter="2", requested_by="vol02", line=4),
    ]
    assert bad == [2, 3, 5, 6]


# --- private files ------------------------------------------------------------------------------


def test_write_private_goes_under_build_private_vault(project):
    path = store.write_private(project, "pack-vol03-07.md", "text\n")
    assert path == project.root / "build" / "private" / "vault" / "pack-vol03-07.md"
    assert path.read_text(encoding="utf-8") == "text\n"


@pytest.mark.parametrize("name", ["../x", "a/../b", "", "a b.md"])
def test_write_private_refuses_a_name_that_is_not_plain(project, name):
    with pytest.raises(ValueError):
        store.write_private(project, name, "text\n")
    assert not store.private_dir(project).exists()


# --- the boundary -------------------------------------------------------------------------------


def test_split_without_a_boundary_reads_everything(project):
    project = with_boundary(project, None)
    assert store.split_by_boundary(project, ["vol01", "vol05"]) == (["vol01", "vol05"], [])


def test_split_at_vol00_puts_everything_beyond(project):
    project = with_boundary(project, "vol00")
    assert store.split_by_boundary(project, ["vol01", "vol02"]) == ([], ["vol01", "vol02"])


def test_split_at_a_boundary(project):
    project = with_boundary(project, "vol02")
    assert store.split_by_boundary(project, ["vol01", "vol02", "vol03"]) == (
        ["vol01", "vol02"],
        ["vol03"],
    )


def test_a_name_that_does_not_compare_is_beyond(project):
    assert store.split_by_boundary(with_boundary(project, "vol02"), ["volX", "vol01"]) == (
        ["vol01"],
        ["volX"],
    )
    assert store.split_by_boundary(with_boundary(project, None), ["extra"]) == ([], ["extra"])


# --- the lock -----------------------------------------------------------------------------------

HOLDER = """
import sys
from fullcast.project import Project
from fullcast.vault.store import VaultLock
with VaultLock(Project.load(sys.argv[1])).held(wait=5.0):
    print("held", flush=True)
    sys.stdin.readline()   # hold until the test closes stdin or kills the process
"""


@contextlib.contextmanager
def holding(project: Project) -> Iterator[subprocess.Popen]:
    """A child process that holds the lock; killed if still alive, its pipes always closed."""
    with subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(project.root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:  # leaving closes stdin and stdout, then waits
        try:
            assert holder.stdout.readline().startswith("held")
            yield holder
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.wait(10)


def test_lock_taken_then_given_back(project):
    lock = VaultLock(project)
    with lock.held(wait=1.0):
        assert store.lock_path(project).exists()
    with lock.held(wait=1.0):
        pass
    assert store.lock_path(project).read_bytes() == b""


def test_a_second_taker_waits_then_refuses(project):
    with holding(project):
        started = time.monotonic()
        with pytest.raises(VaultError) as caught:
            with VaultLock(project).held(wait=0.3):
                pass
        assert time.monotonic() - started >= 0.3
        assert "merge" in str(caught.value)
    with VaultLock(project).held(wait=5.0):
        pass


def test_a_waiting_taker_gets_the_lock_when_it_is_given_back(project):
    with holding(project) as holder:
        holder.stdin.close()
        with VaultLock(project).held(wait=10.0):
            pass


def test_lock_falls_with_the_process(project):
    with holding(project) as holder:
        holder.kill()
        holder.wait(10)
        with VaultLock(project).held(wait=5.0):
            pass
