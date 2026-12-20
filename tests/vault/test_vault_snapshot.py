"""The merged state of a volume, its merged copies, and reading the vault as of a point.

Every name and fact of these extracts is a token that says its volume and its chapter: what a
snapshot holds is proven by the tokens found in it, with ``found_tokens`` and ``ahead``.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import pytest
from vault_builder import OpenSpy, Work, ahead, force_merged, found_tokens, restore, spoil, tok

from fullcast.languages import get_language
from fullcast.vault import merge
from fullcast.vault.merge import (
    Snapshot,
    annotated_volumes,
    merge_status,
    merged_prefix,
    pending_extracts,
    read_copies,
    snapshot_before,
    snapshot_through,
    write_state,
)
from fullcast.vault.store import extract_path, merged_path, state_path
from fullcast.vault.validate import chapter_inputs, chapter_voices

V1, V2, V3, V4 = "vol01", "vol02", "vol03", "vol04"
CHAPTERS = ("01", "02", "03")


@pytest.fixture(autouse=True)
def _short_patience(monkeypatch: pytest.MonkeyPatch) -> None:
    """Readers that meet a copy that does not match wait this long, not seconds."""
    monkeypatch.setattr(merge, "_PATIENCE", 0.2)


def body(volume: str, chapter: str, tag: str = "a") -> str:
    """One character section: its name and its fact are tokens of this chapter."""
    return (
        f"## {tok(volume, chapter, tag)} | character\n"
        f"- identity: {tok(volume, chapter, tag + 'f')} stands here\n"
    )


def fonds(
    tmp_path: Path,
    volumes: tuple[str, ...] = (V1, V2, V3),
    *,
    bare: tuple[str, ...] = (V2,),
    merged: tuple[str, ...] = (),
) -> Work:
    """Three chapters per volume; the volumes of ``bare`` have text and no annotation."""
    work = Work(tmp_path, read_up_to=None)
    work.init()
    for volume in volumes:
        for chapter in CHAPTERS:
            annotated = volume not in bare
            work.chapter(volume, chapter, f"Text {tok(volume, chapter, 't')}.", annotated=annotated)
            if annotated:
                work.extract(volume, chapter, body(volume, chapter))
    for volume in merged:
        force_merged(work, volume)
    return work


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


def names_in(snapshot: Snapshot) -> set[tuple[str, str]]:
    """(volume, chapter) of every token the snapshot holds."""
    return {(volume, chapter) for volume, chapter, _ in found_tokens(dump(snapshot))}


# --- the state of a volume ----------------------------------------------------------------------


def test_copy_is_the_extract_byte_for_byte(tmp_path):
    work = fonds(tmp_path)
    raw = '\ufeff---\nformat: 1\nvolume: vol01\nchapter: "01"\nmode: review\n---\n' + body(V1, "01")
    data = raw.replace("\n", "\r\n").encode("utf-8")
    extract_path(work.project, V1, "01").write_bytes(data)
    force_merged(work, V1)
    project = work.project
    assert merged_path(project, V1, "01").read_bytes() == data
    for chapter in CHAPTERS[1:]:
        assert (
            merged_path(project, V1, chapter).read_bytes()
            == extract_path(project, V1, chapter).read_bytes()
        )
    state = json.loads(state_path(project, V1).read_text(encoding="utf-8"))
    assert state["format"] == 1
    assert sorted(state["chapters"]) == list(CHAPTERS)
    assert state["counts"] == {"extracts": 0, "entities": 0, "facts": 0}
    assert set(state) == {"format", "merged_at", "chapters", "counts", "chain"}
    assert merge_status(project, V1) == "merged"
    copies = read_copies(project, V1)
    assert copies is not None
    assert [chapter for chapter, _ in copies] == list(CHAPTERS)


def test_writing_the_same_state_twice_rewrites_nothing(tmp_path):
    work = fonds(tmp_path)
    project = work.project
    assert write_state(project, V1, counts={"extracts": 3, "entities": 3, "facts": 3}) is True
    files = [state_path(project, V1), *(merged_path(project, V1, c) for c in CHAPTERS)]
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
    time.sleep(0.05)
    assert write_state(project, V1, counts={"extracts": 3, "entities": 3, "facts": 3}) is False
    assert write_state(project, V1) is False  # counts alone never make a rewrite
    assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in files] == before


def test_write_state_copies_the_bytes_it_is_given_not_the_disk(tmp_path):
    work = fonds(tmp_path)
    project = work.project
    given = {c: extract_path(project, V1, c).read_bytes() for c in CHAPTERS}
    work.extract(V1, "02", body(V1, "02", "late"))  # changed after the check, before the write
    assert write_state(project, V1, contents=given) is True
    assert merged_path(project, V1, "02").read_bytes() == given["02"]
    assert pending_extracts(project, V1) == ["02"]
    assert merge_status(project, V1) == "merged"
    assert not ahead([V1], dump(snapshot_through(project, V1))) & {tok(V1, "02", "late")}


def test_a_chapter_no_longer_kept_after_the_merge_is_still_read(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    before = summary(snapshot_through(project, None))
    work.chapter(V1, "03", "Gone.", kept=False)
    assert merge_status(project, V1) == "merged"
    assert merge_status(project, V3) == "merged"
    after = snapshot_through(project, None)
    assert summary(after) == before
    assert (V1, "03") in after.chapters
    # a new state follows the chapters of the moment, and removes the copy of the absent one
    assert write_state(project, V1) is True
    assert not merged_path(project, V1, "03").exists()
    state = json.loads(state_path(project, V1).read_text(encoding="utf-8"))
    assert sorted(state["chapters"]) == ["01", "02"]
    assert merge_status(project, V1) == "merged"
    assert (V1, "03") not in snapshot_through(project, None).chapters


def test_merge_status_none_unmerged_merged(tmp_path):
    work = fonds(tmp_path)
    project = work.project
    assert merge_status(project, V2) == "none"
    assert merge_status(project, V1) == "unmerged"
    assert merge_status(project, V3) == "unmerged"
    force_merged(work, V1)
    assert merge_status(project, V1) == "merged"
    assert merge_status(project, V3) == "unmerged"
    force_merged(work, V3)
    assert merge_status(project, V3) == "merged"
    assert merge_status(project, "vol09") == "none"


def test_needs_merge_when_a_copy_is_missing(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    merged_path(project, V3, "02").unlink()
    assert merge_status(project, V3) == "needs_merge"
    assert merge_status(project, V1) == "merged"


def test_a_chapter_annotated_after_the_merge_cuts_nothing(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    before = summary(snapshot_through(project, None))
    point = summary(snapshot_before(project, V3, "02"))
    work.chapter(V1, "04", "More.")
    work.extract(V1, "04", body(V1, "04"))
    assert merge_status(project, V1) == "merged"
    assert merge_status(project, V3) == "merged"
    assert pending_extracts(project, V1) == ["04"]
    assert summary(snapshot_through(project, None)) == before
    assert summary(snapshot_before(project, V3, "02")) == point
    assert not ahead([V1], dump(snapshot_through(project, None))) & {tok(V1, "04", "a")}
    assert write_state(project, V1) is True
    state = json.loads(state_path(project, V1).read_text(encoding="utf-8"))
    assert sorted(state["chapters"]) == ["01", "02", "03", "04"]
    assert (V1, "04") in snapshot_through(project, V1).chapters
    assert merge_status(project, V3) == "needs_merge"  # merged against the old table of V1


def test_needs_merge_when_a_copy_changed(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    path = merged_path(project, V3, "01")
    path.write_bytes(path.read_bytes() + b"\n")
    assert merge_status(project, V3) == "needs_merge"


def test_needs_merge_when_the_chain_changed(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    work.extract(V1, "02", body(V1, "02", "b"))
    force_merged(work, V1)  # V1 is merged again, with another table
    assert merge_status(project, V1) == "merged"
    assert merge_status(project, V3) == "needs_merge"
    force_merged(work, V3)
    assert merge_status(project, V3) == "merged"


def test_needs_merge_when_an_earlier_volume_is_annotated_later(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    work.chapter(V2, "01", "Now annotated.")
    work.extract(V2, "01", body(V2, "01"))
    project = work.project
    assert merge_status(project, V2) == "unmerged"
    assert merge_status(project, V3) == "needs_merge"
    assert merged_prefix(project) == [V1]


def test_needs_merge_when_an_earlier_volume_is_not_merged(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    path = merged_path(project, V1, "03")
    path.write_bytes(b"edited by hand\n")
    assert merge_status(project, V1) == "needs_merge"
    assert merge_status(project, V3) == "needs_merge"  # its own copies and chain still match
    path.unlink()
    state_path(project, V1).unlink()
    assert merge_status(project, V1) == "unmerged"
    assert merge_status(project, V3) == "needs_merge"


def test_an_unreadable_state_needs_a_merge(tmp_path):
    work = fonds(tmp_path, merged=(V1,))
    state_path(work.project, V1).write_text("{not json", encoding="utf-8")
    assert merge_status(work.project, V1) == "needs_merge"
    assert read_copies(work.project, V1, patience=0.0) is None


def test_merged_prefix(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4))
    project = work.project
    assert merged_prefix(project) == []
    force_merged(work, V1)
    assert merged_prefix(project) == [V1]
    force_merged(work, V4)  # out of order: written, but not reached
    assert merged_prefix(project) == [V1]
    force_merged(work, V3)
    assert merge_status(project, V4) == "needs_merge"  # merged against a chain without V3
    assert merged_prefix(project) == [V1, V3]
    force_merged(work, V4)
    assert merged_prefix(project) == [V1, V3, V4]


def test_pending_extracts(tmp_path):
    work = fonds(tmp_path)
    project = work.project
    assert pending_extracts(project, V1) == []  # no merged.json: nothing is pending
    force_merged(work, V1)
    assert pending_extracts(project, V1) == []
    work.extract(V1, "03", body(V1, "03", "c"))
    assert pending_extracts(project, V1) == ["03"]
    assert pending_extracts(project, V2) == []


def test_volume_without_annotation_is_skipped(tmp_path):
    work = fonds(tmp_path)
    work.extract(V2, "01", body(V2, "01"))  # an extract without annotation counts for nothing
    force_merged(work, V1)
    force_merged(work, V3)
    project = work.project
    assert annotated_volumes(project) == [V1, V3]
    assert merge_status(project, V2) == "none"
    assert merge_status(project, V3) == "merged"
    assert merged_prefix(project) == [V1, V3]
    snapshot = snapshot_through(project, None)
    assert snapshot.volumes == (V1, V3)
    assert snapshot.stopped_before is None
    assert not ahead([V2], dump(snapshot))
    assert snapshot_through(project, V2).volumes == (V1,)
    assert snapshot_before(project, V3).volumes == (V1,)


def _cut(monkeypatch: pytest.MonkeyPatch) -> None:
    def cut(path: Path, text: str) -> None:
        raise OSError("cut before the state was written")

    monkeypatch.setattr(merge, "_write_state_file", cut)


def test_state_cut_before_its_last_write(tmp_path, monkeypatch):
    work = fonds(tmp_path, merged=(V1,))
    project = work.project
    # a first write cut short: as if it had not begun
    with monkeypatch.context() as patch:
        _cut(patch)
        with pytest.raises(OSError):
            force_merged(work, V3)
    assert merged_path(project, V3, "01").is_file()
    assert merge_status(project, V3) == "unmerged"
    assert snapshot_through(project, None).stopped_before == V3
    force_merged(work, V3)
    assert merge_status(project, V3) == "merged"
    old = {tok(V3, c, "a") for c in CHAPTERS}
    assert ahead([V3], dump(snapshot_through(project, None))) >= old
    # a rewrite cut short: new copies under the old state; readers stop before the volume
    for chapter in CHAPTERS:
        work.extract(V3, chapter, body(V3, chapter, "n"))
    new = {tok(V3, c, "n") for c in CHAPTERS}
    with monkeypatch.context() as patch:
        _cut(patch)
        with pytest.raises(OSError):
            force_merged(work, V3)
    assert merge_status(project, V3) == "needs_merge"
    snapshot = snapshot_through(project, None)
    assert snapshot.stopped_before == V3
    assert snapshot.volumes == (V1,)
    assert not ahead([V3], dump(snapshot))  # neither old copies nor new ones
    assert read_copies(project, V3, patience=0.0) is None
    force_merged(work, V3)
    assert merge_status(project, V3) == "merged"
    found = ahead([V3], dump(snapshot_through(project, None)))
    assert found >= new
    assert not found & old


# --- readers ------------------------------------------------------------------------------------


def test_extract_edited_after_merge_reaches_no_reader(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    before = summary(snapshot_through(project, None))
    point = summary(snapshot_before(project, V3, "03"))
    work.extract(V3, "02", body(V3, "02", "late"))
    work.extract(V1, "01", "## broken\n")  # even an extract that does not read
    assert pending_extracts(project, V3) == ["02"]
    assert pending_extracts(project, V1) == ["01"]
    assert merge_status(project, V3) == "merged"
    after = snapshot_through(project, None)
    assert summary(after) == before
    assert not ahead([V3], dump(after)) & {tok(V3, "02", "late")}
    assert summary(snapshot_before(project, V3, "03")) == point


def test_hand_edited_merged_copy_makes_the_volume_unmerged(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    path = merged_path(project, V3, "02")
    path.write_bytes(path.read_bytes().replace(b"stands", b"waits"))
    assert merge_status(project, V3) == "needs_merge"
    started = time.monotonic()
    assert read_copies(project, V3, patience=0.3) is None
    assert time.monotonic() - started >= 0.3  # it read again before giving up
    snapshot = snapshot_through(project, None)
    assert snapshot.volumes == (V1,)
    assert snapshot.stopped_before == V3
    assert not ahead([V3], dump(snapshot))
    assert snapshot_before(project, V3, "03").stopped_before == V3


def test_reader_during_a_merge_gets_a_whole_state(tmp_path):
    work = fonds(tmp_path, merged=(V1, V3))
    project = work.project
    old = {tok(V3, c, "a") for c in CHAPTERS}
    new_bytes = {}
    for chapter in CHAPTERS:
        work.extract(V3, chapter, body(V3, chapter, "n"))
        new_bytes[chapter] = extract_path(project, V3, chapter).read_bytes()
    new = {tok(V3, c, "n") for c in CHAPTERS}
    # a merge has written one copy and not yet its state
    merged_path(project, V3, "01").write_bytes(new_bytes["01"])
    started = time.monotonic()
    assert read_copies(project, V3, patience=0.3) is None
    assert time.monotonic() - started >= 0.3
    # the merge ends while the reader reads again: the reader gets the new state, whole
    finisher = threading.Timer(0.3, lambda: write_state(project, V3, contents=new_bytes))
    finisher.start()
    try:
        copies = read_copies(project, V3, patience=10.0)
    finally:
        finisher.join()
    assert copies is not None
    found = ahead([V3], repr(copies))
    assert found >= new
    assert not found & old


def test_read_copies_never_reads_a_working_extract(tmp_path):
    work = fonds(tmp_path, merged=(V1,))
    project = work.project
    opened = OpenSpy()
    with opened:
        assert read_copies(project, V1) is not None
        snapshot_through(project, None)
    working = {os.path.normcase(str(extract_path(project, V1, c))) for c in CHAPTERS}
    assert not working & {os.path.normcase(p) for p in opened.paths}


def test_a_copy_that_does_not_read_is_left_out_and_named(tmp_path):
    work = fonds(tmp_path, merged=(V1,))
    work.extract(V3, "02", "## not a section\n")
    force_merged(work, V3)
    project = work.project
    assert merge_status(project, V3) == "merged"
    snapshot = snapshot_through(project, None)
    assert snapshot.unreadable == ((V3, "02"),)
    assert snapshot.volumes == (V1, V3)
    assert (V3, "02") not in snapshot.chapters
    assert names_in(snapshot) >= {(V3, "01"), (V3, "03")}
    copies = read_copies(project, V3)
    assert copies is not None and [c for c, _ in copies] == ["01", "03"]
    assert snapshot_before(project, V3, "02").unreadable == ()


def test_chapter_inputs_and_chapter_voices_give_the_same_voices(tmp_path):
    work = Work(tmp_path, read_up_to=None)
    one, two = tok(V1, "01", "v"), tok(V1, "01", "w")
    work.chapter(V1, "01", f"Text {one} {two}.", voices=(one, two, "narrator"))
    work.chapter(V1, "02", "No annotation.", annotated=False)
    project = work.project
    inputs = chapter_inputs(project, V1, "01", get_language(project.language))
    assert chapter_voices(project, V1, "01") == inputs.voices == frozenset({one, two})
    assert chapter_voices(project, V1, "02") == frozenset()


def test_a_snapshot_reads_neither_text_nor_comparison(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=(), merged=(V1, V2, V3))
    work.comparison(V1, "01", "en", "Other text.")
    project = work.project
    with OpenSpy() as spy:
        snapshot_through(project, None)
        snapshot_before(project, V3, "02")
    text, source = (os.path.normcase(str(work.root / base)) for base in ("text", "source"))
    read = [os.path.normcase(p) for p in spy.paths]
    assert [p for p in read if p.startswith(text + os.sep)], "the spy saw no list of chapters"
    # the list of kept chapters (text/<vol>/chapters.toml) is read; no text of a chapter is
    assert not [p for p in read if p.startswith(text + os.sep) and p.endswith(".txt")]
    assert not [p for p in read if p == source or p.startswith(source + os.sep)]


def test_an_unreadable_comparison_text_changes_no_snapshot(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=(), merged=(V1, V2, V3))
    project = work.project
    before = summary(snapshot_through(project, None))
    point = summary(snapshot_before(project, V3, "02"))
    work.comparison(V1, "01", "en", "x")
    (work.root / "source" / V1 / "01_en.txt").write_bytes(b"\xff\xfe broken \x80")
    (work.root / "text" / V2 / "02.txt").write_bytes(b"\xff\xfe broken \x80")
    assert summary(snapshot_through(project, None)) == before
    assert summary(snapshot_before(project, V3, "02")) == point


def test_snapshot_before_a_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    project = work.project
    snapshot = snapshot_before(project, V3)
    assert snapshot.volumes == (V1, V2)
    assert snapshot.stopped_before is None
    assert names_in(snapshot) == {(v, c) for v in (V1, V2) for c in CHAPTERS}
    assert snapshot.chapters == tuple((v, c) for v in (V1, V2) for c in CHAPTERS)
    assert set(snapshot.extracts) == set(snapshot.chapters)
    assert set(snapshot.introduced) == set(snapshot.chapters)
    assert set(snapshot.carriers) == set(snapshot.chapters)
    assert snapshot_before(project, V1).volumes == ()
    assert names_in(snapshot_before(project, V1)) == set()


def test_snapshot_before_a_chapter_takes_the_earlier_chapters_of_a_merged_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=(), merged=(V1, V2, V3))
    project = work.project
    snapshot = snapshot_before(project, V3, "03")
    assert snapshot.volumes == (V1, V2, V3)
    assert names_in(snapshot) == {(v, c) for v in (V1, V2) for c in CHAPTERS} | {
        (V3, "01"),
        (V3, "02"),
    }
    assert (V3, "03") not in snapshot.chapters
    first = snapshot_before(project, V3, "01")
    assert first.volumes == (V1, V2)
    assert not ahead([V3], dump(first))
    assert first.stopped_before is None


def test_snapshot_before_a_chapter_of_an_unmerged_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=(), merged=(V1, V2))
    project = work.project
    snapshot = snapshot_before(project, V3, "02")
    assert snapshot.volumes == (V1, V2)
    assert snapshot.stopped_before == V3
    assert not ahead([V3], dump(snapshot))
    assert snapshot_before(project, V3, "01").stopped_before is None  # nothing of V3 was due
    assert snapshot_before(project, V3).stopped_before is None


def test_snapshot_before_stops_at_an_earlier_volume_that_waits(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=(), merged=(V1, V3))
    project = work.project
    snapshot = snapshot_before(project, V3, "02")
    assert snapshot.volumes == (V1,)
    assert snapshot.stopped_before == V2
    assert not ahead([V2, V3], dump(snapshot))
    assert snapshot_before(project, V2).stopped_before is None
    assert snapshot_before(project, V2, "02").stopped_before == V2


def test_snapshot_through(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    project = work.project
    assert snapshot_through(project, V1).volumes == (V1,)
    through = snapshot_through(project, V3)
    assert through.volumes == (V1, V2, V3)
    assert not ahead([V4], dump(through))
    assert names_in(through) == {(v, c) for v in (V1, V2, V3) for c in CHAPTERS}
    every = snapshot_through(project, None)
    assert every.volumes == (V1, V2, V3, V4)
    assert every.stopped_before is None
    assert names_in(every) == {(v, c) for v in (V1, V2, V3, V4) for c in CHAPTERS}


def test_snapshot_feeds_the_voices_of_the_annotation(tmp_path):
    work = Work(tmp_path, read_up_to=None)
    work.init()
    voice = tok(V1, "01", "v")
    work.chapter(V1, "01", f"Text {voice}.", voices=(voice,))
    work.extract(V1, "01", f"## {voice} | character\n- identity: {tok(V1, '01', 'f')} here\n")
    force_merged(work, V1)
    snapshot = snapshot_through(work.project, None)
    carriers = snapshot.carriers[(V1, "01")]
    assert set(carriers) == {voice}
    entity = snapshot.registry.get(carriers[voice])
    assert entity is not None and entity.name == voice


def test_a_same_joins_only_from_its_own_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3), bare=())
    left, right = tok(V1, "01", "a"), tok(V2, "01", "a")
    work.extract(
        V3,
        "01",
        f"## {right} | character\n- identity: {tok(V3, '01', 'j')} is one\n\n"
        f"## @identity\n- same: [[{left}]] = [[{right}]]\n",
    )
    for volume in (V1, V2, V3):
        force_merged(work, volume)
    project = work.project
    for before in (snapshot_before(project, V3), snapshot_through(project, V2)):
        one, other = before.registry.find(left), before.registry.find(right)
        assert one is not None and other is not None and one.handle != other.handle
        assert ahead([V2], repr(one)) == set()
        assert ahead([V1], repr(other)) == set()
        assert not ahead([V3], dump(before))
    joined = snapshot_through(project, V3).registry
    one, other = joined.find(left), joined.find(right)
    assert one is not None and other is not None and one.handle == other.handle
    found = found_tokens(repr(one))
    assert {(V1, "01", "a"), (V2, "01", "a"), (V3, "01", "j")} <= found
    assert snapshot_before(project, V3, "02").registry.find(left) == one


# --- R2: reading as of volume N opens no later volume -------------------------------------------


def test_the_spy_matches_any_part_named_after_a_volume():
    spy = OpenSpy()
    spy.paths[:] = ["w/vault-store/VOL03/01.md", "w/x/vol03.json", "w/vol03_notes.md", "w/vol030/a"]
    spy.paths += ["w/vol02/vol3x", "w/text/vol01/03.txt"]
    assert spy.touching({V3}) == spy.paths[:3]


def _readings(project, volume: str) -> list[tuple[object, ...]]:
    return [
        summary(snapshot_before(project, volume)),
        summary(snapshot_before(project, volume, "02")),
        summary(snapshot_through(project, volume)),
        (merge_status(project, volume), pending_extracts(project, volume)),
        (repr(read_copies(project, volume)),),
    ]


def test_reading_as_of_volume_n_opens_no_later_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    work.comparison(V3, "01", "en", f"Other {tok(V3, '01', 'x')}.")
    work.summary(V4, None, f"Events {tok(V4, '01', 'y')}.")
    project = work.project
    later = {V3, V4}
    with OpenSpy() as spy:
        baseline = _readings(project, V2)
    assert spy.paths, "the spy saw nothing: it would not see a later volume either"
    assert spy.touching({V1, V2}), "the spy did not see the volumes that were read"
    assert spy.touching(later) == []
    assert not ahead(later, *(repr(r) for r in baseline))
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
            spoiled = _readings(project, V2)
        assert spy.touching(later) == []
        assert spoiled == baseline
    finally:
        for folder in folders:
            restore(folder)


def test_reading_past_an_earlier_volume_that_waits_opens_no_later_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    project = work.project
    path = merged_path(project, V1, "02")
    path.write_bytes(path.read_bytes() + b"\n")
    with OpenSpy() as spy:
        readings = _readings(project, V2)
    assert merge_status(project, V2) == "needs_merge"
    assert spy.touching({V1}), "the spy did not see the volume that waits"
    assert spy.touching({V3, V4}) == []
    assert not ahead([V2, V3, V4], *(repr(r) for r in readings[:3]))


def test_writing_the_state_of_volume_n_opens_no_later_volume(tmp_path):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V3, V4))
    project = work.project
    with OpenSpy() as spy:
        assert write_state(project, V2) is True
        assert write_state(project, V2) is False
    assert spy.touching({V2})
    assert spy.touching({V3, V4}) == []


def test_the_spy_sees_a_reading_that_goes_too_far(tmp_path):
    """The R2 test would fail: a reading through V4 is seen touching V3 and V4."""
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    with OpenSpy() as spy:
        snapshot_through(work.project, V4)
    touched = spy.touching({V3, V4})
    assert any(V3 in Path(p).parts for p in touched)
    assert any(V4 in Path(p).parts for p in touched)


@pytest.mark.parametrize("key", ["../../vol04/merged/01", "01a", "prologue", "-1", ""])
def test_a_table_names_chapters_by_number_only(tmp_path, key):
    work = fonds(tmp_path, (V1, V2, V3, V4), bare=(), merged=(V1, V2, V3, V4))
    project = work.project
    target = merged_path(project, V4, "01")
    if not key.startswith(".."):  # a copy of the volume itself, under a name not a number
        target = merged_path(project, V2, key)
        target.write_bytes(merged_path(project, V2, "01").read_bytes())
    path = state_path(project, V2)
    state = json.loads(path.read_text(encoding="utf-8"))
    # the key reaches a copy of a later volume, with the right hash: only its form refuses it
    state["chapters"][key] = hashlib.sha256(target.read_bytes()).hexdigest()
    path.write_text(json.dumps(state), encoding="utf-8")
    with OpenSpy() as spy:
        assert merge_status(project, V2) == "needs_merge"
        assert read_copies(project, V2, patience=0.0) is None
        through = snapshot_through(project, V3)
        before = snapshot_before(project, V3, "02")
    assert spy.touching({V4}) == []  # V3 is within the point; V4, which the key aims at, is not
    for snapshot in (through, before):
        assert snapshot.volumes == (V1,)
        assert snapshot.stopped_before == V2
        assert not ahead([V2, V3, V4], dump(snapshot))
