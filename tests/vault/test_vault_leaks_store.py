"""What ``vault check``, ``merge`` and ``status`` print of the volumes past the boundary: no
token, no path, and of upkeep one bit only (boundary rules R1 to R4)."""

from __future__ import annotations

import json
import re

import pytest
from vault_builder import Work, assert_absent, four_volumes, path_dump, tok

LATE = ("vol04", "vol05")


def _public(work: Work) -> str:
    """The paths of ``build/`` outside ``build/private/``."""
    return "\n".join(
        line for line in path_dump(work, "build").splitlines() if "build/private/" not in line
    )


def _no_late(work: Work, *runs) -> None:
    texts = [text for run in runs for text in (run.out, run.err)]
    assert_absent(LATE, *texts, _public(work))
    for text in texts:
        assert not re.search(r"vol0[45]", text), text


def _retype(work: Work, volume: str, chapter: str, old: str, new: str) -> None:
    path = work.root / "vault-store" / volume / f"{chapter}.md"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def _break_vol04(work: Work) -> None:
    # vol04/02 joins the stranger of vol01 with a character: a place can not be joined
    _retype(work, "vol01", "03", f"## {tok('vol01', '03', 'stra')} | character", "")
    _retype(
        work, "vol01", "03", "- identity: " + tok("vol01", "03", "far"),
        f"## {tok('vol01', '03', 'stra')} | place\n- identity: " + tok("vol01", "03", "far"),
    )  # fmt: skip


def _break_vol05(work: Work) -> None:
    # vol05 calls the stone of vol01, a place here, a ``term object``
    _retype(work, "vol01", "02", f"## {tok('vol01', '02', 'stone')} | term object", "")
    _retype(
        work, "vol01", "02", "- identity: " + tok("vol01", "02", "glow"),
        f"## {tok('vol01', '02', 'stone')} | place\n- identity: " + tok("vol01", "02", "glow"),
    )  # fmt: skip


def _outputs(work: Work) -> list[str]:
    runs = [work.run("vault", "merge", "vol01"), work.run("vault", "status")]
    runs.append(work.run("vault", "check"))
    _no_late(work, *runs)
    return [run.out + run.err for run in runs]


def test_late_merge_of_a_read_volume_shows_nothing_of_the_unread_ones(tmp_path):
    work = four_volumes(tmp_path)
    _break_vol04(work)
    run = work.run("vault", "merge", "vol01")
    assert run.code == 0, run.out
    assert "later volumes: 1 still merged, 0 to merge again" in run.out
    _no_late(work, run)


def test_upkeep_bit_is_the_same_text_whatever_volume_broke(tmp_path):
    first = four_volumes(tmp_path / "a")
    _break_vol04(first)
    second = four_volumes(tmp_path / "b")
    _break_vol05(second)
    one, two = _outputs(first), _outputs(second)
    assert one == two
    assert "past the boundary: upkeep needed" in one[1]
    assert "vault-store: info upkeep" in one[2].splitlines()


def _queue(work: Work, *rows: str) -> None:
    text = "".join(row + "\n" for row in rows)
    (work.root / "vault-store" / "recheck.tsv").write_text(text, encoding="utf-8")


def test_recheck_from_an_unread_volume_is_counted_nowhere(tmp_path):
    work = four_volumes(tmp_path)
    before = [work.run("vault", "status").out, work.run("vault", "check").out]
    _queue(work, "vol01\t01\tvol04")
    after = [work.run("vault", "status").out, work.run("vault", "check").out]
    assert after == before
    work.boundary("vol04")
    status = work.run("vault", "status").out
    assert "recheck: 1\n  vault-store/vol01/01.md" in status


def test_status_lists_the_extracts_of_the_requests_that_can_be_treated_and_no_other(tmp_path):
    work = four_volumes(tmp_path)
    _queue(work, "vol01\t02\tvol02", "vol01\t01\tvol04", "vol05\t01\tvol01")
    run = work.run("vault", "status")
    assert "recheck: 1\n  vault-store/vol01/02.md\nheld out of the view: " in run.out
    assert run.out.splitlines()[-1] == "past the boundary: upkeep needed"
    _no_late(work, run)


def test_recheck_file_with_a_word_is_an_error_without_the_word(tmp_path):
    work = four_volumes(tmp_path)
    _queue(work, f"vol01\t01\t{tok('vol05', '01', 'word')}")
    run = work.run("vault", "check")
    assert run.code == 1
    assert "vault-store/recheck.tsv:1: error bad_line" in run.out.splitlines()
    _no_late(work, run)


def test_outputs_for_a_volume_past_the_boundary_hold_no_token(tmp_path):
    work = four_volumes(tmp_path)
    runs = [work.run("vault", "check", "vol04"), work.run("vault", "merge", "vol04")]
    assert [run.code for run in runs] == [0, 0]
    path = work.root / "vault-store" / "vol04" / "01.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text + f"- fact: see [[{tok('vol04', '01', 'nowhere')}]]\n", encoding="utf-8")
    refused = work.run("vault", "merge", "vol04")
    assert refused.code == 1
    checked = work.run("vault", "check", "vol04", "01")
    for run in (*runs, refused, checked):
        assert_absent(LATE, run.out, run.err, _public(work))


@pytest.mark.parametrize("late", LATE)
def test_unreadable_input_past_the_boundary_is_only_the_upkeep_bit(tmp_path, late):
    work = four_volumes(tmp_path)
    (work.root / "text" / late / "chapters.toml").write_text("[[[", encoding="utf-8")
    status, check = work.run("vault", "status"), work.run("vault", "check")
    _no_late(work, status, check)
    assert "unreadable inputs" not in status.out
    assert status.out.splitlines()[-1] == "past the boundary: upkeep needed"
    assert (status.code, check.code) == (0, 0)
    upkeep = json.loads((work.root / "build/private/vault/upkeep.json").read_text("utf-8"))
    assert upkeep["volumes"][-1] == {"volume": late, "reasons": ["input"]}
    # the same text whichever volume broke
    clean = four_volumes(tmp_path / "other")
    other = "vol05" if late == "vol04" else "vol04"
    (clean.root / "text" / other / "chapters.toml").write_text("[[[", encoding="utf-8")
    assert clean.run("vault", "status").out == status.out
    assert clean.run("vault", "check").out == check.out
    if late == "vol04":
        asked = work.run("vault", "check", "vol05")
        assert asked.out.splitlines()[0] == "vault-store/vol05: error bad_line 1"
        assert "vol04" not in asked.out + asked.err
