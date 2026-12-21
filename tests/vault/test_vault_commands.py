"""``fullcast vault check``, ``merge`` and ``status``: what they print, and their exit codes."""

from __future__ import annotations

import json

import pytest
from vault_builder import Work, force_merged, four_volumes, tok

from fullcast.text import chapters as text_chapters
from fullcast.vault.merge import merge_status, snapshot_through
from fullcast.vault.store import state_path


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _section(out: str, title: str) -> list[str]:
    """The path lines under ``<title>: <n>``."""
    lines = _lines(out)
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{title}: "))
    found = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        found.append(line.strip())
    assert lines[start] == f"{title}: {len(found)}"
    return found


@pytest.mark.parametrize("step", [("check",), ("merge", "vol01"), ("status",)])
def test_without_a_vault_the_commands_refuse(tmp_path, step):
    work = Work(tmp_path)
    run = work.run("vault", *step)
    assert run.code == 1
    assert run.err.strip() == "error: no vault in this project: run fullcast vault init"


def test_check_of_a_clean_store_is_zero_errors(tmp_path):
    work = four_volumes(tmp_path)
    for args in (("check",), ("check", "vol02"), ("check", "vol02", "01")):
        run = work.run("vault", *args)
        # the test store holds two lines out of the view: one view_held warning per volume read
        counts = "0 errors, 2 warnings" if args == ("check",) else "0 errors, 0 warnings"
        assert (run.code, _lines(run.out)[-1]) == (0, counts)


def test_check_names_a_bad_line_by_path_line_and_code(tmp_path):
    work = four_volumes(tmp_path)
    path = work.extract("vol02", "02", f"just a paragraph {tok('vol02', '02', 'bad')}\n")
    run = work.run("vault", "check", "vol02", "02")
    assert run.code == 1
    assert "vault-store/vol02/02.md:7: error bad_line" in _lines(run.out)
    assert _lines(run.out)[-1].startswith("1 errors")
    assert path.is_file()
    assert "Zq" not in run.out + run.err


def test_merge_in_order_and_refused_out_of_order(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    refused = work.run("vault", "merge", "vol02")
    assert refused.code == 1
    assert _lines(refused.out)[0] == "vault-store/vol02: error out_of_order 1"
    assert "  vault-store/vol01" in _lines(refused.out)
    assert not state_path(work.project, "vol02").exists()

    first = work.run("vault", "merge", "vol01")
    assert first.code == 0
    assert _lines(first.out)[0].startswith("merged vol01: 3 extracts, ")
    assert "later volumes: 0 still merged, 0 to merge again" in _lines(first.out)
    second = work.run("vault", "merge", "vol02")
    assert second.code == 0
    assert merge_status(work.project, "vol02") == "merged"


def test_status_of_a_store_in_several_states(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol05", merged=False)
    work.run("vault", "merge", "vol01")
    work.run("vault", "merge", "vol02")
    work.run("vault", "merge", "vol04")
    # vol01: a pending extract; vol02: a chapter annotated since, without an extract
    path = work.root / "vault-store" / "vol01" / "02.md"
    path.write_text(path.read_text(encoding="utf-8") + "- status: more\n", encoding="utf-8")
    work.chapter("vol02", "03", "A new chapter.")
    run = work.run("vault", "status")
    assert run.code == 0
    lines = _lines(run.out)
    assert lines[:3] == ["vault: vault-store", "boundary: vol05", "merged: 3 volumes"]
    assert _section(run.out, "not merged yet") == ["vault-store/vol05"]
    assert _section(run.out, "to merge again") == []
    assert _section(run.out, "pending extracts") == ["vault-store/vol01/02.md"]
    assert _section(run.out, "chapters without extract") == ["vault-store/vol02/03.md"]
    assert lines[-1] == "past the boundary: nothing to do"


def test_status_says_what_changed_since_the_merge_and_cuts_no_reader(tmp_path):
    work = four_volumes(tmp_path)
    work.chapter("vol02", "03", "A new chapter.")
    run = work.run("vault", "status")
    assert _section(run.out, "chapters without extract") == ["vault-store/vol02/03.md"]
    work.extract("vol02", "03", "")
    run = work.run("vault", "status")
    assert _section(run.out, "pending extracts") == ["vault-store/vol02/03.md"]
    assert _section(run.out, "chapters without extract") == []
    # a chapter of the table no longer kept
    work.chapter("vol01", "03", "gone", kept=False, annotated=False)
    assert merge_status(work.project, "vol01") == "merged"
    run = work.run("vault", "status")
    assert _section(run.out, "to merge again") == ["vault-store/vol01/merged.json"]
    assert "merged: 2 volumes" in _lines(run.out)


def test_check_names_a_merged_copy_that_does_not_read(tmp_path):
    work = four_volumes(tmp_path)
    work.extract("vol02", "02", "not an extract\n")
    force_merged(work, "vol02")
    assert ("vol02", "02") in snapshot_through(work.project, "vol02").unreadable
    for args in (("check",), ("check", "vol02")):
        run = work.run("vault", *args)
        assert run.code == 1
        assert "vault-store/vol02/merged/02.md: error needs_merge" in _lines(run.out)


def _break_table(work: Work) -> str:
    (work.root / "text" / "vol01" / "chapters.toml").write_text("[[[", encoding="utf-8")
    return "text/vol01/chapters.toml"


def _break_annotation(work: Work) -> str:
    (work.root / "annotations" / "vol02" / "01.json").write_text("{", encoding="utf-8")
    return "annotations/vol02/01.json"


def _deny_table(work: Work, monkeypatch) -> str:
    real = text_chapters.load_chapters

    def load(project, volume):
        if volume == "vol01":
            raise PermissionError("denied")
        return real(project, volume)

    monkeypatch.setattr(text_chapters, "load_chapters", load)
    return "text/vol01/chapters.toml"


@pytest.mark.parametrize("case", ["table", "annotation", "denied"])
def test_status_and_check_name_an_unreadable_input_and_go_on(tmp_path, monkeypatch, case):
    work = four_volumes(tmp_path)
    if case == "table":
        broken = _break_table(work)
    elif case == "annotation":
        broken = _break_annotation(work)
    else:
        broken = _deny_table(work, monkeypatch)
    before = sorted(p for p in (work.root / "vault-store").rglob("*"))
    status = work.run("vault", "status")
    assert status.code == 0, status.err
    assert _section(status.out, "unreadable inputs") == [broken]
    assert "error:" not in status.out + status.err and "Traceback" not in status.err
    merged = 1 if case == "annotation" else 0
    assert f"merged: {merged} volumes" in _lines(status.out)
    assert _lines(status.out)[-1] == "past the boundary: upkeep needed"
    for args in (("check",), ("check", "vol02"), ("check", "vol02", "01"), ("merge", "vol02")):
        run = work.run("vault", *args)
        assert run.code == 1, args
        assert f"{broken}: error bad_line" in _lines(run.out), args
        assert "Traceback" not in run.err
    assert sorted(p for p in (work.root / "vault-store").rglob("*")) == before
    work.boundary("vol05")
    assert _lines(work.run("vault", "status").out)[-1] == "past the boundary: nothing to do"


def test_volume_whose_chapters_all_left_is_listed_to_merge_again(tmp_path):
    work = four_volumes(tmp_path)
    for path in (work.root / "annotations" / "vol01").glob("*.json"):
        path.unlink()
    run = work.run("vault", "status")
    assert _section(run.out, "to merge again") == [
        "vault-store/vol01/merged.json",
        "vault-store/vol02/merged.json",
    ]
    check = work.run("vault", "check")
    assert "vault-store/vol01: info needs_merge" in _lines(check.out)
    assert work.run("vault", "merge", "vol01").code == 0
    run = work.run("vault", "status")
    assert "vault-store/vol01/merged.json" not in _section(run.out, "to merge again")


def test_status_writes_the_private_upkeep_file(tmp_path):
    work = four_volumes(tmp_path)
    work.extract("vol05", "02", "")
    work.run("vault", "status")
    path = work.root / "build" / "private" / "vault" / "upkeep.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"format": 1, "volumes": [{"volume": "vol05", "reasons": ["pending"]}]}


def test_a_chapter_annotated_past_the_boundary_without_extract_is_upkeep(tmp_path):
    work = four_volumes(tmp_path)
    assert _lines(work.run("vault", "status").out)[-1] == "past the boundary: nothing to do"
    work.chapter("vol05", "03", f"The ship came back {tok('vol05', '03', 'back')}.")
    run = work.run("vault", "status")
    assert _lines(run.out)[-1] == "past the boundary: upkeep needed"
    assert "Zq" not in run.out + run.err and "vol05" not in run.out + run.err
    path = work.root / "build" / "private" / "vault" / "upkeep.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"format": 1, "volumes": [{"volume": "vol05", "reasons": ["missing"]}]}
