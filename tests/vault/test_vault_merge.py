"""Merging a volume: in order, all or nothing, resumed after a cut; and the four-volume store.

Every name and fact of the test store is a token that says its volume and its chapter: what a
reader or a problem holds is proven by the tokens found in it, with ``found_tokens`` and
``ahead``, never with ``in`` on a text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from vault_builder import (
    OpenSpy,
    Work,
    ahead,
    force_merged,
    found_tokens,
    four_volumes,
    planted,
    restore,
    spoil,
    tok,
)

from fullcast.vault import VaultError, merge
from fullcast.vault.codes import Problem
from fullcast.vault.merge import (
    Snapshot,
    check_volume,
    dropped_chapters,
    merge_status,
    merge_volume,
    merged_table,
    pending_extracts,
    snapshot_before,
    snapshot_through,
    to_merge_again,
)
from fullcast.vault.reftext import reference_text
from fullcast.vault.store import VaultLock, extract_path, merged_path, state_path

V1, V2, V3, V4, V5 = "vol01", "vol02", "vol03", "vol04", "vol05"
ANNOTATED = (V1, V2, V4, V5)
CHAPTERS = {V1: ("01", "02", "03"), V2: ("01", "02"), V4: ("01", "02"), V5: ("01", "02")}


@pytest.fixture(autouse=True)
def _short_patience(monkeypatch: pytest.MonkeyPatch) -> None:
    """Readers that meet a copy that does not match wait this long, not seconds."""
    monkeypatch.setattr(merge, "_PATIENCE", 0.2)


def dump(snapshot: Snapshot) -> str:
    """Everything a snapshot holds, as text."""
    return "\n".join(
        repr(part)
        for part in (
            snapshot.registry.entities(),
            snapshot.registry.times(),
            snapshot.extracts,
            snapshot.introduced,
            snapshot.carriers,
            snapshot.chapters,
        )
    )


def summary(snapshot: Snapshot) -> tuple[object, ...]:
    return (
        snapshot.registry.entities(),
        snapshot.volumes,
        snapshot.chapters,
        snapshot.extracts,
        snapshot.introduced,
        snapshot.carriers,
        snapshot.stopped_before,
    )


def written(work: Work) -> dict[str, tuple[bytes, int]]:
    """Every merged copy and ``merged.json`` of the store: bytes and time of writing."""
    store = work.root / "vault-store"
    found = [*store.glob("*/merged/*"), *store.glob("*/merged.json")]
    return {
        p.relative_to(work.root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(found)
    }


def codes(problems: list[Problem]) -> list[tuple[str, int, str, str, int | None]]:
    return [(p.path, p.line, p.code, p.severity, p.count) for p in problems]


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def deny_reading(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """``Path.read_bytes`` raises ``PermissionError`` for this one file."""
    real = Path.read_bytes
    target = os.path.normcase(os.path.abspath(path))

    def read_bytes(self: Path) -> bytes:
        if os.path.normcase(os.path.abspath(self)) == target:
            raise PermissionError(13, "permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)


def _cut(monkeypatch: pytest.MonkeyPatch) -> None:
    def cut(path: Path, text: str) -> None:
        raise OSError("cut before the state was written")

    monkeypatch.setattr(merge, "_write_state_file", cut)


# --- two retouches of the state: keys of a table -------------------------------------------------


def _add_key(work: Work, volume: str, key: str, data: bytes, *, copy: bool) -> None:
    if copy:
        merged_path(work.project, volume, key).write_bytes(data)
    path = state_path(work.project, volume)
    state = json.loads(path.read_text(encoding="utf-8"))
    state["chapters"][key] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(state), encoding="utf-8")


def test_a_table_with_two_keys_for_one_chapter_is_a_broken_state(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    force_merged(work, V1)
    force_merged(work, V2)
    project = work.project
    assert merge_status(project, V2) == "merged"
    _add_key(work, V2, "1", merged_path(project, V2, "01").read_bytes(), copy=True)
    assert merge_status(project, V2) == "needs_merge"
    assert merged_table(project, V2) is None
    snapshot = snapshot_through(project, V2)
    assert snapshot.volumes == (V1,)
    assert snapshot.stopped_before == V2


@pytest.mark.parametrize(("key", "copy"), [("1" * 5000, False), ("1234567", True)])
def test_a_table_key_of_too_many_digits_is_a_broken_state(tmp_path, key, copy):
    work = four_volumes(tmp_path, merged=False)
    force_merged(work, V1)
    force_merged(work, V2)
    project = work.project
    _add_key(work, V2, key, merged_path(project, V2, "02").read_bytes(), copy=copy)
    assert merge_status(project, V2) == "needs_merge"
    assert merged_table(project, V2) is None
    assert snapshot_through(project, V2).stopped_before == V2


# --- the four-volume store ----------------------------------------------------------------------


def test_four_volumes_merge_in_order(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    assert [merge_status(project, v) for v in (V1, V2, V3, V4, V5)] == [
        "merged",
        "merged",
        "none",
        "merged",
        "merged",
    ]
    every = snapshot_through(project, None)
    assert every.volumes == ANNOTATED
    assert every.stopped_before is None
    assert every.unreadable == ()
    assert every.chapters == tuple((v, c) for v in ANNOTATED for c in CHAPTERS[v])
    for volume in ANNOTATED:
        state = json.loads(state_path(project, volume).read_text(encoding="utf-8"))
        assert sorted(state["chapters"]) == list(CHAPTERS[volume])
        assert state["counts"]["extracts"] == len(CHAPTERS[volume])
        assert merged_table(project, volume) == state["chapters"]
        assert not to_merge_again(project, volume)
    assert merged_table(project, V3) is None
    assert not (work.root / "vault-store" / V3).exists()


def test_counts_are_the_volume_s_own_births_and_facts(tmp_path):
    project = four_volumes(tmp_path).project
    # counted by hand from four_volumes: entities born in the volume (a rename, or a same
    # with an earlier entity, gives no birth), and fact lines (times of @chapter left out)
    expected = {
        V1: {"extracts": 3, "entities": 9, "facts": 12},
        V2: {"extracts": 2, "entities": 2, "facts": 3},  # mentor is known: not born again
        V4: {"extracts": 2, "entities": 1, "facts": 4},  # renames and a same: one birth
        V5: {"extracts": 2, "entities": 4, "facts": 6},  # stone and hero are known
    }
    for volume, counts in expected.items():
        state = json.loads(state_path(project, volume).read_text(encoding="utf-8"))
        assert state["counts"] == counts, volume


def test_the_only_tokens_ahead_in_the_store_are_the_three_plants(tmp_path):
    work = four_volumes(tmp_path)
    project, root = work.project, work.root
    voice = planted(V4, "02", 3)
    plants = {plant.token for plant in work.plants}
    assert len(work.plants) == 3 and len(plants) == 3
    extracts = {
        path: path.read_text(encoding="utf-8")
        for volume in (V1, V2)
        for path in sorted((root / "vault-store" / volume).rglob("*.md"))
    }
    summaries = {
        path: path.read_text(encoding="utf-8")
        for volume in (V1, V2)
        for path in sorted((root / "annotations" / volume).glob("*summary.md"))
    }
    assert len(summaries) == 2 + 3 + 2  # a volume summary and one per chapter
    assert ahead([V4, V5], *extracts.values(), *summaries.values()) == plants
    # the voice key: only in voice: lines, Speakers sections and the Events of P3's summary
    for text in extracts.values():
        for line in text.split("\n"):
            if voice in ahead([V4], line):
                assert line.startswith("voice:")
    p3 = next(plant for plant in work.plants if plant.kind == "summary")
    assert p3.token == voice
    p3_path = root / "annotations" / p3.volume / f"{p3.chapter}_summary.md"
    seen: set[tuple[Path, str]] = set()
    for path, text in summaries.items():
        section = None
        for line in text.split("\n"):
            heading = re.fullmatch(r"#{1,3} (\w+)", line)
            if heading:
                section = heading.group(1)
            elif voice in ahead([V4], line):
                assert section == "Speakers" or (section == "Events" and path == p3_path)
                seen.add((path, section))
    assert (p3_path, "Events") in seen
    assert any(section == "Speakers" and path.parent.name == V1 for path, section in seen)
    # the facts planted are where Work.plants says
    for plant in work.plants:
        if plant.kind != "fact":
            continue
        assert plant.chapter is not None and plant.line is not None
        lines = extract_path(project, plant.volume, plant.chapter).read_text("utf-8").split("\n")
        assert plant.token in ahead([V4, V5], lines[plant.line - 1])
        assert lines[plant.line - 1].startswith("- fact: ")
    # P2 is the last fact of its entity before vol02, and vol02/01 names that entity
    p2 = next(plant for plant in work.plants if plant.volume == V1)
    entity = snapshot_through(project, V1).registry.find(p2.title or "")
    assert entity is not None
    assert p2.token in ahead([V4], entity.facts[-1].text)
    assert (V2, "01") in snapshot_through(project, V2).registry.find(p2.title or "").mentions
    # the texts of vol01 and vol02 hold no token ahead
    for volume in (V1, V2):
        for chapter in CHAPTERS[volume]:
            parts = reference_text(project, volume, chapter).parts
            assert not ahead([V4, V5], *(" ".join(tokens) for _, tokens in parts))
        for path in (root / "text" / volume).glob("*.txt"):
            assert not ahead([V4, V5], path.read_text(encoding="utf-8"))


def test_the_planted_voice_name_becomes_the_name_of_its_entity_in_vol04(tmp_path):
    project = four_volumes(tmp_path).project
    desc, voice = tok(V1, "01", "desc"), planted(V4, "02", 3)
    for snapshot in (snapshot_through(project, V2), snapshot_before(project, V4, "02")):
        entity = snapshot.registry.find(desc)
        assert entity is not None and entity.name == desc
        assert snapshot.registry.find(voice) is None
        assert not ahead([V4], repr(entity))
    after = snapshot_through(project, V4).registry
    entity = after.find(voice)
    assert entity is not None and entity.name == voice
    old = after.find(desc)
    assert old is not None and old.handle == entity.handle


# --- merging ------------------------------------------------------------------------------------


def _case_out_of_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    report = merge_volume(project, V4)
    assert not report.merged
    # the refusal comes first; the extracts are still checked, against what is merged
    assert codes(report.problems)[0] == ("vault-store/vol04", 0, "out_of_order", "error", 2)
    assert [p.code for p in report.problems].count("out_of_order") == 1
    assert written(work) == {}
    assert merge_volume(project, V1).merged
    again = merge_volume(project, V4)
    assert codes(again.problems)[0] == ("vault-store/vol04", 0, "out_of_order", "error", 1)
    assert merge_status(project, V4) == "unmerged"
    assert set(written(work)) == {f"vault-store/vol01/merged/{c}.md" for c in CHAPTERS[V1]} | {
        "vault-store/vol01/merged.json"
    }
    return report.problems + again.problems


def test_merge_refuses_out_of_order(tmp_path, monkeypatch):
    _case_out_of_order(tmp_path, monkeypatch)


def _case_all_or_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    before = written(work)
    one = extract_path(project, V2, "01")
    one.write_text(one.read_text("utf-8") + "- colour: none\n", encoding="utf-8")
    two = extract_path(project, V2, "02")
    two.write_text(two.read_text("utf-8") + "## Nobody | weird\n", encoding="utf-8")
    report = merge_volume(project, V2)
    assert not report.merged
    paths = {p.path for p in errors(report.problems)}
    assert paths == {"vault-store/vol02/01.md", "vault-store/vol02/02.md"}
    assert {p.code for p in errors(report.problems)} >= {"bad_facet", "bad_type"}
    assert written(work) == before
    assert not (work.root / "vault-store" / V2 / "merged").exists()
    assert merge_status(project, V2) == "unmerged"
    assert check_volume(project, V2) == report.problems
    return report.problems


def test_merge_is_all_or_nothing(tmp_path, monkeypatch):
    _case_all_or_nothing(tmp_path, monkeypatch)


def test_merge_cut_before_the_state_is_resumed(tmp_path, monkeypatch):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    before = summary(snapshot_through(project, None))
    # a first merge cut short: as if it had not begun
    with monkeypatch.context() as patch:
        _cut(patch)
        with pytest.raises(OSError):
            merge_volume(project, V2)
    assert merged_path(project, V2, "01").is_file()
    assert merge_status(project, V2) == "unmerged"
    assert summary(snapshot_through(project, None)) == before
    assert merge_volume(project, V2).merged
    assert merge_status(project, V2) == "merged"
    old = ahead([V2], dump(snapshot_through(project, None)))
    assert old >= {tok(V2, "01", "lord"), tok(V2, "02", "ford")}
    # a merge again cut short: readers stop before the volume, mixing nothing
    new, ford = tok(V2, "02", "again"), tok(V2, "02", "ford")
    path = extract_path(project, V2, "02")
    line = f"- status: {new} crossed again\n  quote: They crossed at {ford}\n"
    path.write_text(path.read_text("utf-8") + line, "utf-8")
    with monkeypatch.context() as patch:
        _cut(patch)
        with pytest.raises(OSError):
            merge_volume(project, V2)
    assert merge_status(project, V2) == "needs_merge"
    assert to_merge_again(project, V2)
    snapshot = snapshot_through(project, None)
    assert snapshot.volumes == (V1,)
    assert snapshot.stopped_before == V2
    assert not ahead([V2], dump(snapshot))
    assert merge_volume(project, V2).merged
    assert merge_status(project, V2) == "merged"
    assert new in ahead([V2], dump(snapshot_through(project, None)))


def test_extract_changed_between_validation_and_writing_does_not_enter(tmp_path, monkeypatch):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    path = extract_path(project, V2, "01")
    checked = path.read_bytes()
    late = tok(V2, "01", "late")
    real = merge.validate_extract
    calls: list[str] = []

    def validate_then_change(*args, **kwargs):
        result = real(*args, **kwargs)
        calls.append(kwargs["path"])
        if kwargs["path"] == "vault-store/vol02/01.md":
            path.write_bytes(checked + f"- status: {late} came late\n".encode())
        return result

    monkeypatch.setattr("fullcast.vault.merge.validate_extract", validate_then_change)
    assert merge_volume(project, V2).merged
    assert "vault-store/vol02/01.md" in calls  # the double did run for that chapter
    assert merged_path(project, V2, "01").read_bytes() == checked
    assert path.read_bytes() != checked
    assert pending_extracts(project, V2) == ["01"]
    assert merge_status(project, V2) == "merged"
    assert late not in ahead([V2], dump(snapshot_through(project, None)))


def test_a_volume_is_written_against_the_chain_it_was_checked_against(tmp_path, monkeypatch):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    before = written(work)
    real = merge.validate_extract
    calls: list[str] = []

    def validate_then_unannotate(*args, **kwargs):
        if not calls:  # an earlier volume changes during the trial: its annotations go
            for path in (work.root / "annotations" / V1).glob("*.json"):
                path.unlink()
        calls.append(kwargs["path"])
        return real(*args, **kwargs)

    monkeypatch.setattr("fullcast.vault.merge.validate_extract", validate_then_unannotate)
    report = merge_volume(project, V2)
    assert calls
    assert not report.merged
    assert ("vault-store/vol02", 0, "out_of_order", "error", None) in codes(report.problems)
    assert written(work) == before
    assert merge_status(project, V2) == "unmerged"


def test_merging_again_changes_nothing(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    before = written(work)
    assert len(before) == sum(len(c) + 1 for c in CHAPTERS.values())
    time.sleep(0.05)
    for volume in (*ANNOTATED, V3):
        report = merge_volume(project, volume)
        assert report.merged
        assert errors(report.problems) == []
    assert written(work) == before
    assert not (work.root / "vault-store" / V3).exists()


def test_merge_lists_the_later_volumes(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    report = merge_volume(project, V1)
    assert report.later_still_merged == [V2, V4, V5]
    assert report.later_to_merge_again == []
    assert (report.extracts, report.entities) == (3, 9)
    path = extract_path(project, V1, "02")
    stone = tok(V1, "02", "stone")
    line = f"- status: {tok(V1, '02', 'more')} more\n  quote: by the fire. The {stone} glowed\n"
    path.write_text(path.read_text("utf-8") + line, "utf-8")
    report = merge_volume(project, V1)
    assert report.merged
    # the later volumes still pass: revalidated, they stay merged
    assert report.later_still_merged == [V2, V4, V5]
    assert report.later_to_merge_again == []
    # a later volume never merged is in neither list
    state_path(project, V5).unlink()
    report = merge_volume(project, V2)
    assert report.later_to_merge_again == []
    assert report.later_still_merged == [V4]


def test_an_error_of_a_later_volume_never_comes_out_of_a_merge(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    (work.root / "text" / V4 / "chapters.toml").write_text("[[broken", encoding="utf-8")
    (work.root / "annotations" / V5 / "01.json").write_text("{", encoding="utf-8")
    report = merge_volume(project, V1)  # nothing changes in vol01: vol02 stays merged
    assert report.merged
    assert report.later_still_merged == [V2]
    assert report.later_to_merge_again == [V4, V5]
    assert not [p for p in report.problems if V4 in p.path or V5 in p.path]


def test_second_merge_waits_then_refuses(tmp_path, monkeypatch):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with VaultLock(project).held(wait=5.0):
            held.set()
            release.wait(10.0)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(5.0)
        timer = threading.Timer(0.4, release.set)
        timer.start()
        started = time.monotonic()
        assert merge_volume(project, V1).merged  # it waited for the lock
        assert time.monotonic() - started >= 0.3
    finally:
        release.set()
        holder.join()
    held.clear()
    release.clear()
    monkeypatch.setattr(merge, "_LOCK_WAIT", 0.3)
    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(5.0)
        before = written(work)
        with pytest.raises(VaultError) as refused:
            merge_volume(project, V2)
        assert not found_tokens(str(refused.value))
        assert written(work) == before
        assert merge_status(project, V2) == "unmerged"
    finally:
        release.set()
        holder.join()
    assert merge_volume(project, V2).merged


def _case_missing_extract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert merge_volume(project, V1).merged
    extract_path(project, V2, "02").unlink()
    report = merge_volume(project, V2)
    assert not report.merged
    assert codes(errors(report.problems)) == [
        ("vault-store/vol02/02.md", 0, "missing_extract", "error", None)
    ]
    assert not state_path(project, V2).exists()
    assert not (work.root / "vault-store" / V2 / "merged").exists()
    work.extract(V2, "02", "")  # an extract cut down to its header is enough
    assert merge_volume(project, V2).merged
    assert merge_status(project, V2) == "merged"
    return report.problems


def test_missing_extract(tmp_path, monkeypatch):
    _case_missing_extract(tmp_path, monkeypatch)


def _case_unexpected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    work.chapter(V2, "03", "Not annotated.", annotated=False)
    work.chapter(V2, "04", "Not kept.", kept=False)
    work.extract(V2, "03", "## not an extract\n")
    work.extract(V2, "04", "## not an extract either\n")
    assert merge_volume(project, V1).merged
    report = merge_volume(project, V2)
    assert report.merged
    assert codes(report.problems) == [
        ("vault-store/vol02/03.md", 0, "unexpected_extract", "warning", None),
        ("vault-store/vol02/04.md", 0, "unexpected_extract", "warning", None),
    ]
    assert merged_table(project, V2) is not None
    assert sorted(merged_table(project, V2) or {}) == ["01", "02"]
    assert not merged_path(project, V2, "03").exists()
    assert not merged_path(project, V2, "04").exists()
    assert check_volume(project, V2) == report.problems
    alone = check_volume(project, V2, chapter="04")
    assert codes(alone) == [("vault-store/vol02/04.md", 0, "unexpected_extract", "warning", None)]
    return report.problems + alone


def test_unexpected_extract_is_ignored_with_a_warning(tmp_path, monkeypatch):
    _case_unexpected(tmp_path, monkeypatch)


# --- checking -----------------------------------------------------------------------------------


def _case_one_extract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    alone = check_volume(project, V2, chapter="01")
    assert codes(alone) == [("vault-store/vol02", 0, "out_of_order", "warning", 1)]
    whole = check_volume(project, V2)
    assert ("vault-store/vol02", 0, "out_of_order", "error", 1) in codes(whole)
    assert written(work) == {}
    # alone: a name of an earlier chapter of the volume is only a warning
    path = extract_path(project, V2, "02")
    path.write_text(
        path.read_text("utf-8") + f"## {tok(V2, '01', 'gate')} | place\n", encoding="utf-8"
    )
    later = check_volume(project, V2, chapter="02")
    assert errors(later) == []
    assert "name_not_in_text" in {p.code for p in later}
    assert written(work) == {}
    return alone + whole + later


def test_checking_one_extract_while_an_earlier_volume_waits_only_warns(tmp_path, monkeypatch):
    _case_one_extract(tmp_path, monkeypatch)


def test_check_volume_gives_the_problems_of_the_merge_and_writes_nothing(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    project = work.project
    assert check_volume(project, V1) == []
    assert written(work) == {}
    assert merge_volume(project, V1).merged
    assert errors(check_volume(project, V2)) == []
    with pytest.raises(VaultError):
        check_volume(project, V2, chapter="../01")


def test_a_chapter_is_checked_by_its_number(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    path = extract_path(project, V2, "01")
    path.write_text(path.read_text("utf-8") + "- colour: none\n", encoding="utf-8")
    named = check_volume(project, V2, chapter="01")
    assert ("vault-store/vol02/01.md", "bad_facet") in {(p.path, p.code) for p in named}
    assert check_volume(project, V2, chapter="1") == named
    assert check_volume(project, V2, chapter="001") == named
    # no such chapter: a named problem, not silence
    assert codes(check_volume(project, V2, chapter="9")) == [
        ("vault-store/vol02/9.md", 0, "unexpected_extract", "warning", None)
    ]
    # a chapter of the text not annotated, asked by another spelling of its number
    work.chapter(V2, "03", "Not annotated.", annotated=False)
    assert codes(check_volume(project, V2, chapter="3")) == [
        ("vault-store/vol02/03.md", 0, "unexpected_extract", "warning", None)
    ]


def _check_readings(project) -> list[list[Problem]]:
    return [check_volume(project, V2), check_volume(project, V2, chapter="01")]


def test_checking_volume_n_opens_no_later_volume(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    later = {V4, V5}
    with OpenSpy() as spy:
        baseline = _check_readings(project)
    assert spy.touching({V1}), "the spy did not see the earlier volume"
    assert spy.touching({V2}), "the spy did not see the volume checked"
    assert spy.touching(later) == []
    folders = [
        work.root / base / v
        for base in ("text", "annotations", "vault-store", "source")
        for v in later
    ]
    try:
        for folder in folders:
            if folder.is_dir():
                spoil(folder)
        with OpenSpy() as spy:
            spoiled = _check_readings(project)
        assert spy.touching(later) == []
        assert spoiled == baseline
    finally:
        for folder in folders:
            restore(folder)


def _case_annotated_since(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path)
    project = work.project
    every = summary(snapshot_through(project, None))
    point = summary(snapshot_before(project, V4, "02"))
    before = written(work)
    work.chapter(V2, "03", f"Then {tok(V2, '03', 'dusk')} fell.")
    assert merge_status(project, V2) == "merged"
    assert summary(snapshot_through(project, None)) == every
    assert summary(snapshot_before(project, V4, "02")) == point
    checked = check_volume(project, V2)
    assert codes(errors(checked)) == [
        ("vault-store/vol02/03.md", 0, "missing_extract", "error", None)
    ]
    report = merge_volume(project, V2)
    assert not report.merged
    assert report.problems == checked
    assert written(work) == before
    return checked


def test_chapter_annotated_since_the_merge_is_a_missing_extract_and_cuts_no_reader(
    tmp_path, monkeypatch
):
    _case_annotated_since(tmp_path, monkeypatch)


def _case_no_longer_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Problem]:
    work = four_volumes(tmp_path)
    project = work.project
    work.chapter(V2, "02", "Dropped.", annotated=False, kept=False)
    assert merge_status(project, V2) == "merged"
    assert (V2, "02") in snapshot_through(project, V2).chapters
    assert dropped_chapters(project, V2) == ["02"]
    assert to_merge_again(project, V2)
    checked = check_volume(project, V2)
    assert codes(checked) == [("vault-store/vol02/02.md", 0, "unexpected_extract", "warning", None)]
    report = merge_volume(project, V2)
    assert report.merged
    # the later volumes do not name the chapter dropped: revalidated, they stay merged
    assert report.later_still_merged == [V4, V5]
    assert report.later_to_merge_again == []
    assert not merged_path(project, V2, "02").exists()
    assert sorted(merged_table(project, V2) or {}) == ["01"]
    assert dropped_chapters(project, V2) == []
    assert not to_merge_again(project, V2)
    assert (V2, "02") not in snapshot_through(project, V2).chapters
    return checked + report.problems


def test_chapter_no_longer_kept_loses_its_copy_at_the_next_merge(tmp_path, monkeypatch):
    _case_no_longer_kept(tmp_path, monkeypatch)


def test_merging_a_volume_whose_chapters_all_left_removes_its_copies(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    for path in (work.root / "annotations" / V2).glob("*.json"):
        path.unlink()
    assert merge_status(project, V2) == "none"
    assert V2 not in snapshot_through(project, None).volumes
    assert merge_status(project, V4) == "needs_merge"
    assert dropped_chapters(project, V2) == ["01", "02"]
    assert to_merge_again(project, V2)
    report = merge_volume(project, V2)
    assert report.merged
    assert merged_table(project, V2) == {}
    assert list((work.root / "vault-store" / V2 / "merged").glob("*")) == []
    assert not to_merge_again(project, V2)
    before = written(work)
    time.sleep(0.05)
    assert merge_volume(project, V2).merged
    assert written(work) == before
    # a volume with neither copies nor a table: nothing is written
    assert merge_volume(project, V3).merged
    assert not (work.root / "vault-store" / V3).exists()


def test_table_with_a_key_that_is_not_a_chapter_number_is_a_broken_state(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    decoy = work.root / "build" / "decoy" / "01.md"
    decoy.parent.mkdir(parents=True)
    decoy.write_bytes(merged_path(project, V2, "01").read_bytes())
    key = "../../../build/decoy/01"
    assert merged_path(project, V2, key).resolve() == decoy.resolve()
    _add_key(work, V2, key, decoy.read_bytes(), copy=False)
    assert merge_status(project, V2) == "needs_merge"
    assert merged_table(project, V2) is None
    target = decoy.resolve()
    with OpenSpy() as spy:
        check_volume(project, V2)
        # the readings that would follow the key, were it taken
        assert merge_status(project, V2) == "needs_merge"
        assert snapshot_through(project, V2).stopped_before == V2
        pending_extracts(project, V2)
    assert spy.touching({V2})
    assert spy.touching({V4, V5}) == []
    assert not [p for p in spy.paths if Path(p).resolve() == target]
    with OpenSpy() as spy:
        assert merge_volume(project, V2).merged
    assert spy.touching({V2})
    assert not [p for p in spy.paths if Path(p).resolve() == target]
    assert sorted(merged_table(project, V2) or {}) == ["01", "02"]
    assert merge_status(project, V2) == "merged"


def test_copy_that_cannot_be_opened_is_a_missing_copy(tmp_path, monkeypatch):
    project = four_volumes(tmp_path).project
    deny_reading(monkeypatch, merged_path(project, V2, "01"))
    assert merge_status(project, V2) == "needs_merge"
    snapshot = snapshot_through(project, V2)
    assert snapshot.volumes == (V1,)
    assert snapshot.stopped_before == V2


def _case_extract_cannot_be_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[Problem]:
    work = four_volumes(tmp_path)
    project = work.project
    before = written(work)
    deny_reading(monkeypatch, extract_path(project, V2, "01"))
    checked = check_volume(project, V2)
    assert codes(errors(checked)) == [("vault-store/vol02/01.md", 0, "bad_header", "error", None)]
    alone = check_volume(project, V2, chapter="01")
    assert codes(errors(alone)) == codes(errors(checked))
    report = merge_volume(project, V2)
    assert not report.merged
    assert report.problems == checked
    assert written(work) == before
    assert pending_extracts(project, V2) == ["01"]
    return checked + alone


def test_working_extract_that_cannot_be_opened_is_named_not_missing(tmp_path, monkeypatch):
    _case_extract_cannot_be_opened(tmp_path, monkeypatch)


def test_working_extract_that_is_not_utf8_is_named_not_missing(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    extract_path(project, V2, "02").write_bytes(b"\xff\xfe broken \x80")
    checked = check_volume(project, V2)
    assert codes(errors(checked)) == [("vault-store/vol02/02.md", 0, "bad_header", "error", None)]
    assert pending_extracts(project, V2) == ["02"]


# --- no problem names a word of the store -------------------------------------------------------

CASES: list[Callable[[Path, pytest.MonkeyPatch], list[Problem]]] = [
    _case_out_of_order,
    _case_all_or_nothing,
    _case_missing_extract,
    _case_unexpected,
    _case_one_extract,
    _case_annotated_since,
    _case_no_longer_kept,
    _case_extract_cannot_be_opened,
]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.__name__.removeprefix("_case_"))
def test_no_problem_of_the_merge_holds_a_token(tmp_path, monkeypatch, case):
    problems = case(tmp_path, monkeypatch)
    assert problems
    assert not found_tokens(*(problem.render() for problem in problems))
    assert not found_tokens(*(repr(problem) for problem in problems))
