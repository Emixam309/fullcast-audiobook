"""The context pack of a chapter: its content, its budget, and ``fullcast vault context``.

The pack holds what the vault knew just before its chapter, and nothing learnt in that chapter
or after it; the screen shows only counts, a size and a path. The tokens of the test store say
their volume and chapter: a leak is a token found where it should not be.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from vault_builder import (
    OpenSpy,
    Work,
    assert_only_planted,
    force_merged,
    found_tokens,
    four_volumes,
    path_dump,
    planted,
    restore,
    spoil,
)

from fullcast.languages import get_language
from fullcast.vault.context import TITLES, Candidate, Chosen, _fit, build_pack, render_pack
from fullcast.vault.entities import Registry
from fullcast.vault.extract import parse_extract
from fullcast.vault.merge import Snapshot, snapshot_before
from fullcast.vault.store import Settings, merged_path

KEY = bytes(range(32))
CHAPTERS = [
    ("vol01", "01"),
    ("vol01", "02"),
    ("vol01", "03"),
    ("vol02", "01"),
    ("vol02", "02"),
    ("vol04", "01"),
    ("vol04", "02"),
    ("vol05", "01"),
    ("vol05", "02"),
]
SCREEN = re.compile(
    r"context: build/private/vault/context/vol\d\d-\d\d(-reviewer)?\.md\n"
    r"entities: \d+ characters, \d+ places, \d+ terms; left out: \d+; size: \d+; "
    r"merged through: (vol\d\d|none)\n"
)


def _key(volume: str, chapter: str) -> tuple[int, int]:
    return int(volume[3:]), int(chapter)


def registry(*chapters: tuple[str, str, str]) -> Registry:
    """A registry fed with these (volume, chapter, body) extracts, in order."""
    reg = Registry(KEY, get_language("en"))
    for volume, chapter, body in chapters:
        head = f'---\nformat: 1\nvolume: {volume}\nchapter: "{chapter}"\nmode: review\n---\n'
        path = f"vault-store/{volume}/{chapter}.md"
        extract, problems = parse_extract(head + body, path=path, volume=volume, chapter=chapter)
        assert extract is not None, [p.render() for p in problems]
        reg.add(extract, path=path)
    return reg


def kept(reg: Registry, *names: str) -> list[Candidate]:
    found = []
    for name in names:
        entity = reg.find(name)
        assert entity is not None
        found.append(Candidate(entity, 2, False))
    return found


ANN_BOB = [
    (
        "vol01",
        "01",
        "## Ann | character\n- identity: a ferrywoman\n- status: status one\n"
        "- address > [[Bob]]: sir\n- relation > [[Bob]]: his tenant\n- speech: speech one\n"
        "- fact: fact one\n\n"
        "## Bob | character\n- identity: the miller\n\n## Mill | place\n- identity: a mill\n"
        "- status: burnt\n\n## Bell | term object\n- identity: a bell\n\n"
        "## Fair | event\n- identity: the spring fair\n\n## @chapter\n- time: in spring\n",
    ),
    (
        "vol01",
        "02",
        "## Ann | character\n- address > [[Bob]]: sir\n- status: status two\n\n"
        "## Bob | character\n",
    ),
    (
        "vol01",
        "03",
        "## Ann | character\n- address > [[Bob]]: Bobby\n- status: status three\n"
        "- status: status four\n- identity: identity two\n- identity: identity three\n"
        "- identity: identity four\n- age: twenty\n- place: at the mill\n\n## Bob | character\n",
    ),
]


def test_render_pack_sections_and_lines() -> None:
    reg = registry(*ANN_BOB)
    snapshot = Snapshot(reg, volumes=("vol01",), chapters=(("vol01", "01"),))
    ann, bob, mill, bell = kept(reg, "Ann", "Bob", "Mill", "Bell")
    chosen = Chosen([ann, bob, mill, bell], [], [(ann.entity.handle, bob.entity.handle)])
    text = render_pack(snapshot, chosen, Settings(), reviewer=False)
    lines = text.splitlines()
    assert [line for line in lines if line.startswith("## ")] == list(TITLES)
    assert f"### Ann · character · handle `{ann.entity.handle}`" in lines
    assert f"### Bell · term, object · handle `{bell.entity.handle}`" in lines
    assert "- merged through: vol01 (1 volumes, 1 chapters read)" in lines
    # status_lines (3) latest status; first identity and the identity_lines (2) latest
    assert "- **vol01 ch01** status: status one" not in lines
    assert "- **vol01 ch03** status: status four" in lines
    assert "- **vol01 ch01** identity: a ferrywoman" in lines
    assert "- **vol01 ch03** identity: identity two" not in lines
    assert "- **vol01 ch03** identity: identity four" in lines
    assert "- **vol01 ch03** age: twenty" in lines
    assert "- **vol01 ch03** place: at the mill" in lines
    assert "- **vol01 ch01** speech: speech one" in lines
    assert "- **vol01 ch01** fact: fact one" not in lines  # facts: the reviewer's pack only
    # places and terms: first identity and last fact
    assert "- **vol01 ch01** identity: a mill" in lines
    assert "- **vol01 ch01** status: burnt" in lines
    assert "- **vol01 ch01** time: in spring" in lines
    assert any(
        line.endswith(
            "Fair · event · handle `" + reg.find("Fair").handle + "`, identity: the spring fair"
        )
        for line in lines
    )
    # the form of address of the moment, since when, and the one before
    assert "- **vol01 ch03** Ann to Bob, address: Bobby (before, **vol01 ch02**: sir)" in lines
    assert "- **vol01 ch01** Ann to Bob, relation: his tenant" in lines


def test_reviewer_pack_doubles_lines_and_adds_facts() -> None:
    reg = registry(*ANN_BOB)
    snapshot = Snapshot(reg)
    chosen = Chosen(kept(reg, "Ann"))
    annotator = render_pack(snapshot, chosen, Settings(), reviewer=False)
    reviewer = render_pack(snapshot, chosen, Settings(), reviewer=True)
    lines = reviewer.splitlines()
    assert len(reviewer) > len(annotator)
    assert "- **vol01 ch01** status: status one" in lines
    assert "- **vol01 ch03** identity: identity two" in lines
    assert "- **vol01 ch01** fact: fact one" in lines
    assert "for a reviewer" in reviewer


def test_left_out_entities_are_listed_with_name_type_kind_and_handle() -> None:
    reg = registry(*ANN_BOB)
    left = kept(reg, "Ann", "Bob", "Bell")
    chosen = Chosen([], left)
    text = render_pack(Snapshot(reg), chosen, Settings(not_included_max=2), reviewer=False)
    section = text.split("## Not included\n\n")[1].splitlines()
    ann, bob = left[0].entity, left[1].entity
    assert section == [
        f"- Ann · character · handle `{ann.handle}`",
        f"- Bob · character · handle `{bob.handle}`",
        "- and 1 more",
    ]


def test_pack_respects_the_budget_pairs_included() -> None:
    reg = registry(*ANN_BOB)
    found = kept(reg, "Ann", "Bob", "Mill", "Bell")
    whole, everything = _fit(Snapshot(reg), found, Settings(), reviewer=False)
    assert not everything.left_out and everything.pairs
    for budget in (len(whole) - 1, len(whole) - 200, 900):
        text, chosen = _fit(Snapshot(reg), found, Settings(max_chars=budget), reviewer=False)
        assert len(text) <= budget
        assert chosen.left_out
        assert len(chosen.kept) + len(chosen.left_out) == 4
        for candidate in chosen.left_out:
            assert f"handle `{candidate.entity.handle}`" in text.split("## Not included")[1]


# --- the test store and the command ---------------------------------------------------------------


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Work:
    return four_volumes(tmp_path_factory.mktemp("four"))


def pack(work: Work, volume: str, chapter: str, *, reviewer: bool = False) -> str:
    report = build_pack(work.project, volume, chapter, reviewer=reviewer)
    assert report.path is not None
    return report.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("reviewer", [False, True])
def test_pack_holds_no_token_of_its_chapter_or_of_what_follows(store: Work, reviewer) -> None:
    for volume, chapter in CHAPTERS:
        text = pack(store, volume, chapter, reviewer=reviewer)
        point = _key(volume, chapter)
        allowed = set()
        for plant in store.plants:
            if plant.kind == "fact" and plant.chapter and _key(plant.volume, plant.chapter) < point:
                allowed |= found_tokens(plant.token)
        late = {t for t in found_tokens(text) if _key(t[0], t[1]) >= point} - allowed
        assert not late, (volume, chapter, sorted(late))


def test_the_planted_voice_name_reaches_a_pack_only_once_it_is_the_entity_name(store) -> None:
    voice = planted("vol04", "02", 3)
    token = found_tokens(voice)
    for volume, chapter in CHAPTERS[:7]:
        for reviewer in (False, True):
            assert not found_tokens(pack(store, volume, chapter, reviewer=reviewer)) & token
    text = pack(store, "vol05", "01", reviewer=True)
    assert any(line.startswith(f"### {voice} · character") for line in text.splitlines())


def test_a_planted_fact_before_the_chapter_comes_through_the_pack(store: Work) -> None:
    text = pack(store, "vol02", "01", reviewer=True)
    assert_only_planted(["vol04", "vol05"], [planted("vol04", "01", 2)], text)


def test_two_runs_give_the_same_bytes(store: Work) -> None:
    for reviewer in (False, True):
        first = build_pack(store.project, "vol05", "01", reviewer=reviewer)
        assert first.path is not None
        before = first.path.read_bytes()
        second = build_pack(store.project, "vol05", "01", reviewer=reviewer)
        assert second.path == first.path and second.path.read_bytes() == before


def test_main_and_voices_never_reach_a_pack(store: Work) -> None:
    for volume, chapter in CHAPTERS:
        text = pack(store, volume, chapter, reviewer=True)
        assert "voice" not in text.casefold() and "main" not in text.casefold()


def test_first_pass_pack_reflects_the_end_of_the_previous_volume(tmp_path: Path) -> None:
    work = four_volumes(tmp_path, merged=False)
    from fullcast.vault.merge import merge_volume

    assert merge_volume(work.project, "vol01").merged
    # vol02 is not merged: its pack of chapter 02 knows vol01 to its end, nothing of vol02/01
    text = pack(work, "vol02", "02")
    assert "- merged through: vol01 (1 volumes, 3 chapters read)" in text
    assert merge_volume(work.project, "vol02").merged
    text = pack(work, "vol02", "02")
    assert "- merged through: vol02 (2 volumes, 4 chapters read)" in text  # vol02/01, not 02
    assert not {t for t in found_tokens(text) if t[:2] == ("vol02", "02")}


def test_pack_says_how_far_the_vault_is_merged(tmp_path: Path) -> None:
    work = four_volumes(tmp_path, merged=False)
    from fullcast.vault.merge import merge_volume

    assert merge_volume(work.project, "vol01").merged
    run = work.run("vault", "context", "vol04", "01")
    assert run.code == 0, run.err
    assert run.out.endswith("merged through: vol01\n")
    text = (work.root / "build/private/vault/context/vol04-01.md").read_text(encoding="utf-8")
    assert "- the reading stopped before vol02, which waits for its merge" in text


def test_pack_sources_name_a_merged_copy_that_does_not_read(tmp_path: Path) -> None:
    work = four_volumes(tmp_path)
    work.extract("vol01", "02", "## broken\nnot an extract\n")
    force_merged(work, "vol01")
    assert ("vol01", "02") in snapshot_before(work.project, "vol02", "01").unreadable
    text = pack(work, "vol02", "01")
    assert "- merged copies left out, they do not read: 1" in text
    assert "  - vol01 ch02" in text
    assert "vault-store" not in text


def test_pack_opens_no_volume_after_its_chapter(tmp_path: Path) -> None:
    work = four_volumes(tmp_path)
    with OpenSpy() as spy:
        build_pack(work.project, "vol02", "01")
    assert spy.touching({"vol01", "vol02"})
    assert not spy.touching({"vol04", "vol05"})
    # an annotation of vol04 that does not read: vol05 refuses, without a path of vol04
    folder = work.root / "annotations" / "vol04"
    try:
        spoil(folder)
        run = work.run("vault", "context", "vol05", "01")
    finally:
        restore(folder)
    assert run.code == 1
    assert run.err == "an input file does not read: run fullcast vault check\n"
    assert "vol04" not in run.out + run.err
    assert not (work.root / "build/private/vault/context/vol05-01.md").exists()


def test_command_prints_only_numbers_and_paths(store: Work) -> None:
    for volume, chapter in CHAPTERS:
        for extra in ((), ("--for", "reviewer")):
            run = store.run("vault", "context", volume, chapter, *extra)
            assert run.code == 0 and run.err == ""
            assert SCREEN.fullmatch(run.out), run.out
            assert not found_tokens(run.out)


def test_pack_file_name_holds_no_token(store: Work) -> None:
    store.run("vault", "context", "vol05", "01", "--for", "reviewer")
    names = path_dump(store, "build")
    assert "build/private/vault/context/vol05-01-reviewer.md" in names
    assert not found_tokens(names)


def test_no_vault_prints_one_line_and_writes_nothing(tmp_path: Path) -> None:
    work = Work(tmp_path)
    work.chapter("vol01", "01", "Some text.")
    run = work.run("vault", "context", "vol01", "01")
    assert (run.code, run.out, run.err) == (0, "no vault in this project\n", "")
    assert not (work.root / "build" / "private" / "vault").exists()


def test_unknown_chapter_is_refused(store: Work) -> None:
    run = store.run("vault", "context", "vol02", "09")
    assert (run.code, run.out, run.err) == (1, "", "no such chapter in this volume\n")


def test_merged_copy_path_is_never_in_the_pack(store: Work) -> None:
    text = pack(store, "vol05", "01", reviewer=True)
    copy = merged_path(store.project, "vol01", "01").relative_to(store.root).as_posix()
    assert copy not in text
