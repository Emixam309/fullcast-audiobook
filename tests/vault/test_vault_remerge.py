"""A merged extract that changes, and the later volumes after a late merge.

A line added or changed in an extract already merged must carry its ``quote:``
(``missing_quote``); a line that only follows a change of title is not changed. Once a volume
is merged, the later merged volumes are checked again in silence, from their merged copies:
those that pass keep their state, only their chain is rewritten; at the first that no longer
passes, it and those after it are to merge again.

Every name and fact of the test store is a token that says its volume and its chapter: what
comes out is searched with ``found_tokens`` and ``ahead``, never with ``in`` on a text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import pytest
from vault_builder import (
    OpenSpy,
    Work,
    ahead,
    assert_absent,
    found_tokens,
    four_volumes,
    planted,
    tok,
)

from fullcast.project import ConfigError
from fullcast.text import chapters as chapters_module
from fullcast.vault import VaultError, merge
from fullcast.vault.codes import Problem
from fullcast.vault.extract import Extract, parse_extract
from fullcast.vault.merge import (
    changed_lines,
    check_volume,
    dropped_chapters,
    merge_status,
    merge_volume,
    pending_extracts,
    snapshot_through,
    to_merge_again,
    write_chain,
)
from fullcast.vault.store import extract_path, merged_path, state_path

V1, V2, V3, V4, V5 = "vol01", "vol02", "vol03", "vol04", "vol05"
CHAPTERS = {V1: ("01", "02", "03"), V2: ("01", "02"), V4: ("01", "02"), V5: ("01", "02")}


@pytest.fixture(autouse=True)
def _short_patience(monkeypatch: pytest.MonkeyPatch) -> None:
    """Readers that meet a copy that does not match wait this long, not seconds."""
    monkeypatch.setattr(merge, "_PATIENCE", 0.2)


def codes(problems: list[Problem]) -> list[tuple[str, int, str, str]]:
    return [(p.path, p.line, p.code, p.severity) for p in problems]


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def stored(work: Work, volume: str) -> dict[str, tuple[bytes, int]]:
    """The merged copies and ``merged.json`` of a volume: bytes and time of writing."""
    folder = work.root / "vault-store" / volume
    found = [*folder.glob("merged/*"), *folder.glob("merged.json")]
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(found)}


def chain_of(work: Work, volume: str) -> str:
    return json.loads(state_path(work.project, volume).read_text(encoding="utf-8"))["chain"]


def store_at(tmp_path: Path, name: str, **kwargs: object) -> Work:
    """The four-volume store in a folder of its own (two stores in one test)."""
    folder = tmp_path / name
    folder.mkdir()
    return four_volumes(folder, **kwargs)  # type: ignore[arg-type]


def correct_vol01(work: Work) -> None:
    """A correction of vol01 that every later volume still passes: a line added, quoted."""
    stone = tok(V1, "02", "stone")
    path = extract_path(work.project, V1, "02")
    path.write_text(
        path.read_text("utf-8")
        + f"- status: {tok(V1, '02', 'lit')} it glowed\n"
        + f"  quote: by the fire. The {stone} glowed\n",
        encoding="utf-8",
    )


def retitle_stranger(work: Work, *, in_text: bool = True) -> None:
    """vol01/03 retitles the stranger (the lines that follow are the same); vol04 joins the
    stranger to another entity by its old name, so vol04 no longer passes."""
    stranger, wanderer = tok(V1, "03", "stra"), tok(V1, "03", "wand")
    hill, case, flood = tok(V1, "03", "hill"), tok(V1, "03", "case"), tok(V1, "03", "flood")
    if in_text:
        work.chapter(
            V1,
            "03",
            f"{stranger}, the {wanderer}, reached {hill} after the {flood}. A {case} was "
            "carved there. The crowd shouted.",
            voices=(tok(V1, "03", "crowd"),),
        )
    path = extract_path(work.project, V1, "03")
    path.write_text(path.read_text("utf-8").replace(stranger, wanderer), encoding="utf-8")


# --- the lines changed --------------------------------------------------------------------------

HEADER = '---\nformat: 1\nvolume: vol01\nchapter: "01"\nmode: review\n---\n'  # lines 1 to 6


def ex(body: str) -> Extract:
    extract, problems = parse_extract(HEADER + body, path="x.md", volume=V1, chapter="01")
    assert extract is not None, problems
    return extract


def test_changed_lines_of_an_extract_left_as_it_was():
    body = (
        "## Ash | character\n"  # 7
        "aliases: the smith\n"  # 8
        "  quote: the smith of the town\n"  # 9
        "- identity: a smith\n"  # 10
        "- relation > [[Birch]]: friend of [[Birch|the elder]]\n"  # 11
        "\n"
        "## Birch | character\n"  # 13
        "\n"
        "## @chapter\n"  # 15
        "- time: at dawn\n"  # 16
        "\n"
        "## @identity\n"  # 18
        "- rename: [[Old]] > [[Birch]]\n"  # 19
    )
    assert changed_lines(ex(body), ex(body)) == []
    # a quote added or taken away changes no line
    assert changed_lines(ex(body.replace("  quote: the smith of the town\n", "")), ex(body)) == []


def test_changed_lines_of_each_kind_of_line():
    merged = ex(
        "## Ash | character\n"  # 7
        "aliases: the smith\n"  # 8
        "- identity: a smith\n"  # 9
        "- speech: short\n"  # 10
        "- relation > [[Birch]]: friend of [[Birch|the elder]]\n"  # 11
        "\n"
        "## Birch | character\n"  # 13
        "\n"
        "## @chapter\n"  # 15
        "- time: at dawn\n"  # 16
        "\n"
        "## @identity\n"  # 18
        "- rename: [[Old]] > [[Birch]]\n"  # 19
    )
    working = ex(
        "## Ash | character\n"  # 7
        "aliases: the smith; the tall one\n"  # 8: an alias added
        "- status: a smith\n"  # 9: another facet
        "- speech (deduced): short\n"  # 10: now deduced
        "- relation > [[Birch]]: friend of [[Birch|the old one]]\n"  # 11: shown text
        "\n"
        "## Birch | character\n"  # 13
        "\n"
        "## @chapter\n"  # 15
        "- time: at dusk\n"  # 16: another text
        "\n"
        "## @identity\n"  # 18
        "- rename: [[Older]] > [[Birch]]\n"  # 19: another old name
    )
    assert changed_lines(working, merged) == [8, 9, 10, 11, 16, 19]


def test_a_retitled_section_and_the_links_to_it_are_not_changed():
    merged = ex(
        "## Ash | character\n"  # 7
        "- relation > [[Birch]]: friend of [[Birch|the elder]] and [[Birch]]\n"  # 8
        "\n"
        "## Birch | character\n"  # 10
        "aliases: the elder\n"  # 11
        "- age: old\n"  # 12
        "\n"
        "## @identity\n"  # 14
        "- rename: [[Old]] > [[Birch]]\n"  # 15
    )
    working = ex(
        "## Ash | character\n"  # 7
        "- relation > [[Cedar]]: friend of [[Cedar|the elder]] and [[Cedar]]\n"  # 8
        "\n"
        "## Cedar | character\n"  # 10
        "aliases: the elder\n"  # 11
        "- age: old\n"  # 12
        "\n"
        "## @identity\n"  # 14
        "- rename: [[Old]] > [[Cedar]]\n"  # 15
    )
    assert changed_lines(working, merged) == []


def test_a_link_moved_to_a_title_still_there_is_changed():
    merged = ex(
        "## Ash | character\n"  # 7
        "- relation > [[Birch]]: friend\n"  # 8
        "- fact: met [[Birch]]\n"  # 9
        "\n"
        "## Birch | character\n"  # 11
        "\n"
        "## Cedar | character\n"  # 13
    )
    working = ex(
        "## Ash | character\n"  # 7
        "- relation > [[Cedar]]: friend\n"  # 8
        "- fact: met [[Cedar]]\n"  # 9
        "\n"
        "## Birch | character\n"  # 11
        "\n"
        "## Cedar | character\n"  # 13
    )
    assert changed_lines(working, merged) == [8, 9]


def test_a_line_of_a_section_gone_is_not_changed_anywhere():
    merged = ex(
        "## Ash | character\n"  # 7
        "- identity: a smith\n"  # 8
        "\n"
        "## Birch | character\n"  # 10
        "aliases: the elder\n"  # 11
        "- status: lost at sea\n"  # 12
    )
    # the section gone: its lines are removed, which asks nothing
    assert changed_lines(ex("## Ash | character\n- identity: a smith\n"), merged) == []
    # its line found again in a section still there: not changed (two names made one)
    working = ex(
        "## Ash | character\n"  # 7
        "aliases: the elder\n"  # 8
        "- identity: a smith\n"  # 9
        "- status: lost at sea\n"  # 10
    )
    assert changed_lines(working, merged) == []


def test_a_line_moved_between_two_sections_still_there_is_changed():
    merged = ex(
        "## Ash | character\n"  # 7
        "- identity: a smith\n"  # 8
        "- status: tired\n"  # 9
        "\n"
        "## Birch | character\n"  # 11
        "- identity: a sailor\n"  # 12
    )
    working = ex(
        "## Ash | character\n"  # 7
        "- identity: a smith\n"  # 8
        "\n"
        "## Birch | character\n"  # 10
        "- identity: a sailor\n"  # 11
        "- status: tired\n"  # 12
    )
    assert changed_lines(working, merged) == [12]


def test_two_lines_alike_of_which_one_is_new():
    merged = ex("## Ash | character\n- status: tired\n\n## Birch | character\n")
    working = ex(
        "## Ash | character\n"  # 7
        "- status: tired\n"  # 8
        "- status: tired\n"  # 9
        "\n"
        "## Birch | character\n"  # 11
        "- status: tired\n"  # 12
    )
    assert changed_lines(working, merged) == [9, 12]


def test_a_line_added_or_removed():
    merged = ex("## Ash | character\n- identity: a smith\n- status: tired\n")
    working = ex(
        "## Ash | character\n"  # 7
        "aliases: the smith\n"  # 8
        "- identity: a smith\n"  # 9
        "- age: young\n"  # 10
        "\n"
        "## @chapter\n"  # 12
        "- time: at dawn\n"  # 13
        "\n"
        "## @identity\n"  # 15
        "- rename: [[Old]] > [[Ash]]\n"  # 16
    )
    assert changed_lines(working, merged) == [8, 10, 13, 16]


# --- missing_quote ------------------------------------------------------------------------------


def _vol01_01(work: Work, *, quoted: bool, stray: bool) -> None:
    """vol01/01 corrected: a line added (10), a line changed (13), a line added with its quote
    (17), a line removed (the fact of the old maps); ``stray``: a line whose quote is not in
    the text (19, its quote 20)."""
    desc, hero, mentor = tok(V1, "01", "desc"), tok(V1, "01", "hero"), tok(V1, "01", "ment")
    wait = "  quote: watched the road at dawn\n" if quoted else ""
    first = f"  quote: {hero} rode in front\n" if quoted else ""
    body = (
        f"## {desc} | character\n"  # 7
        f"voice: {planted(V4, '02', 3)}\n"  # 8 (the planted voice key)
        f"- identity: {tok(V1, '01', 'watch')} watches the road\n"  # 9
        f"- status: {tok(V1, '01', 'wait')} waits at dawn\n"  # 10
        f"{wait}"
        "\n"
        f"## {hero} | character\n"
        f"- identity: {tok(V1, '01', 'front')} rides first\n"  # 13 when not quoted
        f"{first}"
        "\n"
        f"## {mentor} | character\n"
        f"- identity: {tok(V1, '01', 'teach')} teaches the rider\n"
        f"- status: {tok(V1, '01', 'follow')} follows the rider\n"  # 17 when not quoted
        f"  quote: rode in front, and {mentor} followed them\n"
    )
    if stray:
        body += (
            f"- status: {tok(V1, '01', 'stray')} strays\n  quote: nothing of this is in the text\n"
        )
    work.extract(V1, "01", body)


def _case_missing_quote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path)
    project = work.project
    before = {volume: stored(work, volume) for volume in CHAPTERS}
    _vol01_01(work, quoted=False, stray=True)
    path = "vault-store/vol01/01.md"
    checked = check_volume(project, V1)
    assert codes(checked) == [
        (path, 10, "missing_quote", "error"),
        (path, 13, "missing_quote", "error"),
        (path, 20, "bad_quote", "error"),
    ]
    report = merge_volume(project, V1)
    assert not report.merged
    assert report.problems == checked
    assert {volume: stored(work, volume) for volume in CHAPTERS} == before
    # quoted, and the stray line taken away: it merges, and the line removed asks nothing
    _vol01_01(work, quoted=True, stray=False)
    assert check_volume(project, V1) == []
    report = merge_volume(project, V1)
    assert report.merged
    assert merge_status(project, V1) == "merged"
    return checked


def test_changed_line_in_a_merged_extract_needs_a_quote(tmp_path, monkeypatch):
    _case_missing_quote(tmp_path, monkeypatch)


def test_an_extract_written_for_the_first_time_asks_no_quote(tmp_path):
    # a volume never merged
    work = store_at(tmp_path, "never", merged=False)
    _vol01_01(work, quoted=False, stray=False)
    assert check_volume(work.project, V1) == []
    assert merge_volume(work.project, V1).merged
    # a chapter annotated since its volume was merged: it has no copy
    work = store_at(tmp_path, "since")
    project = work.project
    dusk = tok(V2, "03", "dusk")
    work.chapter(V2, "03", f"Then {dusk} fell.")
    work.extract(V2, "03", f"## {dusk} | event\n- identity: {tok(V2, '03', 'fall')} night fell\n")
    assert check_volume(project, V2) == []
    assert check_volume(project, V2, chapter="03") == []
    assert merge_volume(project, V2).merged


def test_retitled_section_asks_no_quote_of_the_lines_that_follow(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    path = "vault-store/vol01/03.md"
    # the new title is a name the extract introduces: it passes the check of names
    retitle_stranger(work, in_text=False)
    assert codes(errors(check_volume(project, V1))) == [(path, 7, "name_not_in_text", "error")]
    retitle_stranger(work)
    checked = check_volume(project, V1)
    assert errors(checked) == []
    assert "missing_quote" not in {p.code for p in checked}
    report = merge_volume(project, V1)
    assert report.merged
    assert merge_status(project, V1) == "merged"


def test_checking_one_merged_extract_asks_for_the_quote_too(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    ford = tok(V2, "02", "ford")
    path = extract_path(project, V2, "02")
    merged_text = path.read_text("utf-8")
    path.write_text(merged_text + f"- status: {tok(V2, '02', 'deep')} is deep\n", "utf-8")
    expected = ("vault-store/vol02/02.md", 9, "missing_quote", "error")
    for asked in ("02", "2"):
        assert expected in codes(check_volume(project, V2, chapter=asked))
    assert codes(errors(check_volume(project, V2, chapter="01"))) == []
    # quoted from the text corrected in review
    path.write_text(
        merged_text
        + f"- status: {tok(V2, '02', 'deep')} is deep\n  quote: They crossed at {ford}\n",
        "utf-8",
    )
    assert errors(check_volume(project, V2, chapter="02")) == []


def _copy_missing(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    merged_path(work.project, V2, "01").unlink()


def _copy_cannot_be_opened(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    real = Path.read_bytes
    target = os.path.normcase(os.path.abspath(merged_path(work.project, V2, "01")))

    def read_bytes(self: Path) -> bytes:
        if os.path.normcase(os.path.abspath(self)) == target:
            raise PermissionError(13, "permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)


def _copy_not_utf8(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    merged_path(work.project, V2, "01").write_bytes(b"\xff\xfe not text \x80")


def _copy_not_an_extract(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    merged_path(work.project, V2, "01").write_text("## Nobody | weird\n", encoding="utf-8")


@pytest.mark.parametrize(
    "spoil_copy",
    [_copy_missing, _copy_cannot_be_opened, _copy_not_utf8, _copy_not_an_extract],
    ids=["missing", "cannot_be_opened", "not_utf8", "not_an_extract"],
)
def test_a_copy_that_does_not_read_asks_every_quote(tmp_path, monkeypatch, spoil_copy):
    work = four_volumes(tmp_path)
    project = work.project
    spoil_copy(work, monkeypatch)
    # vol02/01 unchanged: its alias line (10) and its two facts (11, 12) all count as changed
    path = "vault-store/vol02/01.md"
    expected = [(path, line, "missing_quote", "error") for line in (10, 11, 12)]
    for checked in (check_volume(project, V2), check_volume(project, V2, chapter="01")):
        assert [c for c in codes(checked) if c[2] == "missing_quote"] == expected
    report = merge_volume(project, V2)
    assert not report.merged


def test_a_chapter_absent_from_the_table_asks_no_quote_even_with_a_copy(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    dusk = tok(V2, "03", "dusk")
    work.chapter(V2, "03", f"Then {dusk} fell.")
    work.extract(V2, "03", f"## {dusk} | event\n- identity: {tok(V2, '03', 'fall')} night fell\n")
    # a stray copy, left by hand, that reads as an extract: the table does not name it
    stray = merged_path(project, V2, "03")
    stray.write_text('---\nformat: 1\nvolume: vol02\nchapter: "03"\nmode: review\n---\n', "utf-8")
    assert check_volume(project, V2, chapter="03") == []
    assert check_volume(project, V2) == []


# --- two retouches of the merge -----------------------------------------------------------------


def test_a_volume_is_written_with_the_chain_of_its_trial(tmp_path, monkeypatch):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    checked_against = merge._chain(project, V2)
    real = merge.write_state
    given: dict[str, object] = {}

    def unannotate_then_write(project, volume, **kwargs):
        # an earlier volume changes after the last comparison of the chain
        given.update(kwargs)
        for path in (work.root / "annotations" / V1).glob("*.json"):
            path.unlink()
        return real(project, volume, **kwargs)

    monkeypatch.setattr(merge, "write_state", unannotate_then_write)
    assert merge_volume(project, V2).merged
    assert given["chain"] == checked_against
    assert chain_of(work, V2) == checked_against
    assert merge._chain(project, V2) != checked_against
    assert merge_status(project, V2) == "needs_merge"


def test_a_chapter_asked_by_another_spelling_is_named_as_its_extract(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    work.chapter(V2, "04", "Not kept.", kept=False)  # annotated, no longer kept
    work.extract(V2, "04", "")
    work.extract(V2, "07", "")  # an extract on the disk only
    assert codes(check_volume(project, V2, chapter="4")) == [
        ("vault-store/vol02/04.md", 0, "unexpected_extract", "warning")
    ]
    assert codes(check_volume(project, V2, chapter="7")) == [
        ("vault-store/vol02/07.md", 0, "unexpected_extract", "warning")
    ]
    assert codes(check_volume(project, V2, chapter="9")) == [
        ("vault-store/vol02/9.md", 0, "unexpected_extract", "warning")
    ]


# --- the revalidation of the later volumes ------------------------------------------------------


class _Cut(BaseException):
    """An interruption: a BaseException, like KeyboardInterrupt, that the guard never catches."""


def _cut_at(monkeypatch: pytest.MonkeyPatch, path: Path, error: BaseException) -> None:
    real = merge._write_state_file
    target = os.path.normcase(os.path.abspath(path))

    def write(where: Path, text: str) -> None:
        if os.path.normcase(os.path.abspath(where)) == target:
            raise error
        real(where, text)

    monkeypatch.setattr(merge, "_write_state_file", write)


def test_late_merge_revalidates_later_volumes_in_silence(tmp_path, monkeypatch):
    work = four_volumes(tmp_path)
    project = work.project
    before = {volume: stored(work, volume) for volume in CHAPTERS}
    old_chain = chain_of(work, V2)
    retitle_stranger(work)
    report = merge_volume(project, V1)
    assert report.merged
    assert errors(report.problems) == []
    assert all(p.path.startswith("vault-store/vol01/") for p in report.problems)
    assert [merge_status(project, v) for v in (V1, V2, V4, V5)] == [
        "merged",
        "merged",
        "needs_merge",
        "needs_merge",
    ]
    assert report.later_still_merged == [V2]
    assert report.later_to_merge_again == [V4, V5]
    # vol02 passes: a new chain, and the rest of its state to the byte
    after = stored(work, V2)
    new_chain = chain_of(work, V2)
    assert new_chain != old_chain
    old_state = before[V2]["merged.json"][0]
    assert after["merged.json"][0] == old_state.replace(old_chain.encode(), new_chain.encode())
    assert {k: v for k, v in after.items() if k != "merged.json"} == {
        k: v for k, v in before[V2].items() if k != "merged.json"
    }
    # vol04 does not pass: nothing of it nor of vol05 is written
    assert stored(work, V4) == before[V4]
    assert stored(work, V5) == before[V5]


@pytest.mark.parametrize("error", [_Cut("cut"), OSError("disk full")], ids=["cut", "disk_full"])
def test_a_cut_revalidation_is_resumed_by_merging_again(tmp_path, monkeypatch, error):
    work = four_volumes(tmp_path)
    project = work.project
    before = {volume: stored(work, volume) for volume in (V4, V5)}
    correct_vol01(work)
    with monkeypatch.context() as patch:
        _cut_at(patch, state_path(project, V4), error)
        if isinstance(error, OSError):  # a guarded error: the revalidation stops in silence
            report = merge_volume(project, V1)
            assert report.merged
            assert report.later_still_merged == [V2]
            assert report.later_to_merge_again == [V4, V5]
        else:
            with pytest.raises(_Cut):
                merge_volume(project, V1)
    assert [merge_status(project, v) for v in (V1, V2, V4, V5)] == [
        "merged",
        "merged",
        "needs_merge",
        "needs_merge",
    ]
    assert {volume: stored(work, volume) for volume in (V4, V5)} == before
    report = merge_volume(project, V1)
    assert report.merged
    assert report.later_still_merged == [V2, V4, V5]
    assert report.later_to_merge_again == []
    assert [merge_status(project, v) for v in (V1, V2, V4, V5)] == ["merged"] * 4
    for volume in (V4, V5):
        assert {k: v for k, v in stored(work, volume).items() if k != "merged.json"} == {
            k: v for k, v in before[volume].items() if k != "merged.json"
        }


def test_revalidation_never_merges_a_pending_extract(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    late = tok(V4, "01", "late")
    path = extract_path(project, V4, "01")
    path.write_text(
        path.read_text("utf-8").replace(
            "gives the true name\n", f"gives the true name\n- status: {late} came late\n"
        ),
        encoding="utf-8",
    )
    missing = ("vault-store/vol04/01.md", 9, "missing_quote", "error")
    assert missing in codes(check_volume(project, V4))
    copies = {k: v for k, v in stored(work, V4).items() if k != "merged.json"}
    correct_vol01(work)
    report = merge_volume(project, V1)
    assert report.merged
    assert report.later_still_merged == [V2, V4, V5]
    assert {k: v for k, v in stored(work, V4).items() if k != "merged.json"} == copies
    assert pending_extracts(project, V4) == ["01"]
    assert merge_status(project, V4) == "merged"
    assert late not in ahead([V4], repr(snapshot_through(project, None).extracts))
    assert missing in codes(check_volume(project, V4))


def _later_working_extracts(paths: list[str], volumes: set[str]) -> list[str]:
    """The paths of working extracts of these volumes: ``vault-store/<vol>/<CC>.md``."""
    found = []
    for raw in paths:
        parts = Path(raw).parts
        for i, part in enumerate(parts[:-2]):
            if (
                part == "vault-store"
                and parts[i + 1] in volumes
                and len(parts) == i + 3
                and parts[i + 2].endswith(".md")
            ):
                found.append(raw)
    return found


def test_merging_volume_n_opens_no_later_working_extract(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    later = {V4, V5}
    correct_vol01(work)
    work.extract(V1, "09", "")  # a warning, so that the problems are not empty
    checked = check_volume(project, V1)
    assert codes(checked) == [("vault-store/vol01/09.md", 0, "unexpected_extract", "warning")]
    for volume in later:
        for chapter in CHAPTERS[volume]:
            extract_path(project, volume, chapter).write_bytes(b"\xff\xfe not an extract \x00")
    with OpenSpy() as spy:
        assert check_volume(project, V1) == checked
    assert spy.touching({V1}), "the spy did not see the volume checked"
    assert spy.touching(later) == []
    with OpenSpy() as spy:
        report = merge_volume(project, V1)
    assert report.merged
    assert report.problems == checked
    assert report.later_still_merged == [V2, V4, V5]
    assert report.later_to_merge_again == []
    copies = [p for p in spy.touching(later) if "merged" in Path(p).parts]
    assert copies, "the spy did not see the merged copies of the later volumes"
    assert spy.touching({V1}), "the spy did not see the volume merged"
    assert _later_working_extracts(spy.paths, later) == []
    # the filter does find a working extract, and not a copy nor a state
    seen = [
        str(extract_path(project, V4, "01")),
        str(merged_path(project, V4, "01")),
        str(state_path(project, V4)),
    ]
    assert _later_working_extracts(seen, later) == seen[:1]


def _break_chapters(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    (work.root / "text" / V5 / "chapters.toml").write_text("[[broken", encoding="utf-8")


def _break_annotation(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    (work.root / "annotations" / V5 / "01.json").write_text("{", encoding="utf-8")


def _deny_chapters(work: Work, monkeypatch: pytest.MonkeyPatch) -> None:
    real = chapters_module.load_chapters

    def load(project, volume):
        if volume == V5:
            raise PermissionError(13, "permission denied", str(project.text_dir / V5))
        return real(project, volume)

    monkeypatch.setattr(chapters_module, "load_chapters", load)


@pytest.mark.parametrize(
    "spoil_input",
    [_break_chapters, _break_annotation, _deny_chapters],
    ids=["chapters_toml", "annotation", "permission"],
)
def test_unreadable_input_of_a_later_volume_stops_the_revalidation_in_silence(
    tmp_path, monkeypatch, spoil_input
):
    work = four_volumes(tmp_path)
    project = work.project
    correct_vol01(work)
    spoil_input(work, monkeypatch)
    report = merge_volume(project, V1)
    assert report.merged
    assert merge_status(project, V4) == "merged"
    assert report.later_still_merged == [V2, V4]
    assert report.later_to_merge_again == [V5]
    assert not [p for p in report.problems if V5 in Path(p.path).parts]


def _annotation_segment(work: Work, **fields: object) -> None:
    """A segment added to the annotation of vol04/01, with these fields of the wrong type."""
    path = work.root / "annotations" / V4 / "01.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    segment = {"id": "0002", "para": 2, "kind": "narr", "text": "x", "voice": "narrator"}
    segment.update(fields)
    data["segments"].append(segment)
    path.write_text(json.dumps(data), encoding="utf-8")


def _text_not_a_string(work: Work) -> set[str]:
    token = tok(V4, "01", "texty")
    _annotation_segment(work, text=5, voice=token)
    return {token}


def _voice_not_a_string(work: Work) -> set[str]:
    token = tok(V4, "01", "voicy")
    _annotation_segment(work, text=token, voice=7)
    return {token}


_DEEP = "[" * 100000 + "]" * 100000


def _annotation_too_deep(work: Work) -> set[str]:
    token = tok(V4, "01", "deep")
    path = work.root / "annotations" / V4 / "01.json"
    path.write_text(f'{{"note": "{token}", "segments": {_DEEP}}}', encoding="utf-8")
    return {token}


def _chapters_too_deep(work: Work) -> set[str]:
    token = tok(V4, "01", "deeper")
    path = work.root / "text" / V4 / "chapters.toml"
    path.write_text(f'note = "{token}"\nsection = {_DEEP}\n', encoding="utf-8")
    return {token}


@pytest.mark.parametrize(
    "spoil_file",
    [_text_not_a_string, _voice_not_a_string, _annotation_too_deep, _chapters_too_deep],
    ids=["text_5", "voice_7", "annotation_deep", "chapters_deep"],
)
def test_any_error_of_a_later_volume_s_file_stays_inside_the_merge(
    tmp_path, monkeypatch, capsys, caplog, spoil_file
):
    caplog.set_level(logging.DEBUG)
    work = four_volumes(tmp_path)
    project = work.project
    planted_tokens = spoil_file(work)
    assert planted_tokens <= ahead([V4], *planted_tokens)
    before = {volume: stored(work, volume) for volume in (V4, V5)}
    correct_vol01(work)
    reports = [merge_volume(project, V1), merge_volume(project, V1)]  # a second merge works too
    for report in reports:
        assert report.merged
        assert report.later_still_merged == [V2]
        assert report.later_to_merge_again == [V4, V5]
        assert all(Path(p.path).parts[:2] == ("vault-store", V1) for p in report.problems)
    assert {volume: stored(work, volume) for volume in (V4, V5)} == before
    out, err = capsys.readouterr()
    shown = [out, err, caplog.text, *map(repr, reports)]
    shown += [p.render() for report in reports for p in report.problems]
    assert not found_tokens(*shown)

    # an interruption met while reading the later volume is never caught
    real = merge.volume_chapters

    def interrupted(project, name, **kwargs):
        if name == V4:
            raise KeyboardInterrupt
        return real(project, name, **kwargs)

    monkeypatch.setattr(merge, "volume_chapters", interrupted)
    with pytest.raises(KeyboardInterrupt):
        merge_volume(project, V1)


def test_revalidation_stops_at_a_later_volume_that_was_never_merged(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    state_path(project, V4).unlink()
    before = stored(work, V5)
    correct_vol01(work)
    report = merge_volume(project, V1)
    assert report.merged
    assert stored(work, V5) == before
    assert report.later_still_merged == [V2]
    assert report.later_to_merge_again == [V5]
    assert merge_status(project, V4) == "unmerged"


def test_later_volume_with_a_dropped_chapter_is_to_merge_again(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    path = work.root / "text" / V4 / "chapters.toml"
    head, mark, tail = path.read_text(encoding="utf-8").partition('number = "02"')
    path.write_text(head + mark + tail.replace("kept = true", "kept = false", 1), "utf-8")
    assert dropped_chapters(project, V4) == ["02"]
    correct_vol01(work)
    report = merge_volume(project, V1)
    assert report.merged
    assert merge_status(project, V4) == "merged"  # revalidated from the chapters of its table
    assert to_merge_again(project, V4)
    assert V4 in report.later_to_merge_again
    assert V4 not in report.later_still_merged
    assert report.later_still_merged == [V2, V5]


def test_write_chain_rewrites_the_chain_alone(tmp_path, monkeypatch):
    work = four_volumes(tmp_path)
    project = work.project
    before = stored(work, V4)
    assert write_chain(project, V4) is False  # already this chain: nothing written
    assert stored(work, V4) == before
    correct_vol01(work)
    with monkeypatch.context() as patch:  # the merge without its revalidation
        patch.setattr(merge, "_revalidate", lambda project, volume: None)
        assert merge_volume(project, V1).merged
    assert merge_status(project, V4) == "needs_merge"
    old = chain_of(work, V4)
    assert write_chain(project, V4) is True
    new = chain_of(work, V4)
    assert new != old
    after = stored(work, V4)
    assert after["merged.json"][0] == before["merged.json"][0].replace(old.encode(), new.encode())
    assert {k: v for k, v in after.items() if k != "merged.json"} == {
        k: v for k, v in before.items() if k != "merged.json"
    }
    with pytest.raises(VaultError):
        write_chain(project, V3)  # no merged state


# --- nothing of a later volume comes out --------------------------------------------------------


def _forge_copy(work: Work, volume: str, chapter: str, data: bytes) -> None:
    """A merged copy changed by hand, its table made to match: a store forced by hand."""
    project = work.project
    merged_path(project, volume, chapter).write_bytes(data)
    path = state_path(project, volume)
    state = json.loads(path.read_text(encoding="utf-8"))
    state["chapters"][chapter] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _leak_in_a_copy(work: Work, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """A copy of vol05 with a name its text does not have, and a fact: vol05 fails."""
    name, fact = tok(V5, "02", "hidden"), tok(V5, "02", "secret")
    data = merged_path(work.project, V5, "02").read_bytes()
    _forge_copy(work, V5, "02", data + f"\n## {name} | place\n- identity: {fact} x\n".encode())
    return {name, fact}


def _leak_in_an_error(kind: str):
    def leak(work: Work, monkeypatch: pytest.MonkeyPatch) -> set[str]:
        token = tok(V4, "01", "boom")
        path = work.root / "text" / V4 / f"{token}.txt"
        error: Exception = {
            "vault": VaultError(f"{token} unreadable", details=token),
            "config": ConfigError(f"{path}: {token} unreadable"),
            "os": OSError(13, f"{token} denied", str(path)),
        }[kind]
        real = merge.chapter_inputs

        def inputs(project, volume, chapter, *args, **kwargs):
            if volume == V4:
                raise error
            return real(project, volume, chapter, *args, **kwargs)

        monkeypatch.setattr(merge, "chapter_inputs", inputs)
        return {token}

    leak.__name__ = f"_leak_in_a_{kind}_error"
    return leak


LEAKS = [
    _leak_in_a_copy,
    _leak_in_an_error("vault"),
    _leak_in_an_error("config"),
    _leak_in_an_error("os"),
]


def _case_leak(leak):
    def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
        work = four_volumes(tmp_path)
        project = work.project
        planted_tokens = leak(work, monkeypatch)
        correct_vol01(work)
        _vol01_01(work, quoted=False, stray=False)
        refused = merge_volume(project, V1)  # missing_quote: refused, nothing revalidated
        assert not refused.merged
        _vol01_01(work, quoted=True, stray=False)
        report = merge_volume(project, V1)
        assert report.merged
        assert V5 in report.later_to_merge_again
        assert all(p.path.startswith("vault-store/vol01/") for p in report.problems)
        everything = [repr(refused), repr(report)]
        everything += [p.render() for p in refused.problems + report.problems]
        assert planted_tokens <= ahead([V4, V5], " ".join(sorted(planted_tokens)))
        assert_absent([V4, V5], *everything)
        assert not found_tokens(*everything)
        return refused.problems + report.problems

    case.__name__ = leak.__name__.replace("_leak_in", "_case_leak_in")
    return case


CASES = [_case_missing_quote, *(_case_leak(leak) for leak in LEAKS)]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.__name__.removeprefix("_case_"))
def test_no_problem_of_a_remerge_holds_a_token(tmp_path, monkeypatch, capsys, caplog, case):
    caplog.set_level(logging.DEBUG)
    problems = case(tmp_path, monkeypatch)
    assert problems
    assert not found_tokens(*(problem.render() for problem in problems))
    assert not found_tokens(*(repr(problem) for problem in problems))
    out, err = capsys.readouterr()
    assert not found_tokens(out, err, caplog.text)
