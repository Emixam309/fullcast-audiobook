"""Choosing the entities of a context pack, and keeping it within its budget.

The pack of a chapter only holds what the snapshot taken before that chapter knows: these
tests prove it with the tokens of the test store, each of which says its volume and chapter.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from vault_builder import Work, assert_absent, assert_only_planted, four_volumes, planted, tok

from fullcast.languages import get_language
from fullcast.vault.context import Candidate, candidates, choose, summary_section
from fullcast.vault.entities import Entity
from fullcast.vault.merge import merge_volume, snapshot_before, snapshot_through

LATER = ("vol02", "vol03", "vol04", "vol05")


def found(work: Work, volume: str, chapter: str, *, snapshot=None) -> list[Candidate]:
    project = work.project
    if snapshot is None:
        snapshot = snapshot_before(project, volume, chapter)
    return candidates(snapshot, project, volume, chapter, get_language(project.language))


def names(cands: list[Candidate]) -> list[tuple[str, int]]:
    return [(c.entity.name, c.rank) for c in cands]


def dump(cands: list[Candidate]) -> str:
    return "\n".join(repr(c) for c in cands)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Work:
    return four_volumes(tmp_path_factory.mktemp("four"))


# --- summary_section ------------------------------------------------------------------------------


@pytest.mark.parametrize("marks", ["#", "##", "###"])
def test_summary_section_at_any_level(marks: str) -> None:
    text = f"{marks} Events\n\nA thing.\n\n{marks} Speakers\n\n- Ann\n- Bob\n\n{marks} Notes\nx\n"
    assert summary_section(text, "Speakers") == "- Ann\n- Bob"


def test_summary_section_case_last_and_missing() -> None:
    text = "## Events\nA thing.\n\n## SPEAKERS\n- Ann\n"
    assert summary_section(text, "speakers") == "- Ann"
    assert summary_section(text, "Places") == ""


# --- candidates: the reading boundary -------------------------------------------------------------


def test_only_what_is_known_before_the_chapter(store: Work) -> None:
    # vol02/01 names the mentor (vol01) and the lord, born in this very chapter; its summary
    # holds the voice key planted from vol04 (P3)
    cands = found(store, "vol02", "01")
    assert names(cands) == [(tok("vol01", "01", "ment"), 2)]
    # the mentor's last fact names the planted title of vol04 (P2): only that one comes out
    assert_only_planted(LATER, {planted("vol04", "01", 2)}, dump(cands))


def test_alias_learned_later_brings_nobody(store: Work) -> None:
    # vol02/02 says a word that vol05 makes an alias of the hero; its place is born there
    assert found(store, "vol02", "02") == []
    # the same word with everything merged does bring the hero: the word is in the text
    everything = snapshot_through(store.project, None)
    late = found(store, "vol02", "02", snapshot=everything)
    assert tok("vol01", "01", "hero") in [c.entity.name for c in late]


def test_born_in_the_chapter_or_after_never_comes(store: Work) -> None:
    cands = found(store, "vol05", "01")
    assert_absent(("vol05",), dump(cands))  # the harbour and the word of vol05 are not there


# --- candidates: classes and order ----------------------------------------------------------------


def test_classes_in_order_and_case_ignored(store: Work) -> None:
    # vol05/01: the renamed watcher and the hero by name, the hill (a place), the stone and the
    # carved word (terms), the last one written in lower case
    cands = found(store, "vol05", "01")
    assert names(cands) == [
        (planted("vol04", "02", 3), 2),
        (tok("vol01", "01", "hero"), 2),
        (tok("vol01", "03", "hill"), 4),
        (tok("vol01", "02", "stone"), 5),
        (tok("vol01", "03", "case"), 5),
    ]
    assert not any(c.ambiguous for c in cands)


def test_carrier_of_a_voice_comes_first_unnamed(store: Work) -> None:
    # vol04/02: its voice was carried in vol01 by an entity the text does not call by its name
    cands = found(store, "vol04", "02")
    assert names(cands)[0] == (tok("vol01", "01", "desc"), 1)
    assert (tok("vol02", "01", "lord"), 2) in names(cands)
    assert (tok("vol01", "03", "stra"), 2) in names(cands)


def test_same_call_same_order(store: Work) -> None:
    assert dump(found(store, "vol05", "01")) == dump(found(store, "vol05", "01"))


def _small(tmp_path: Path) -> tuple[Work, dict[str, str]]:
    """vol01/01 brings six entities; vol02/01 touches them in every way, vol02/02 has a text
    only (no annotation, no summary)."""
    v1, v2 = "vol01", "vol02"
    n = {
        tag: tok(v1, "01", tag)
        for tag in ("ann", "bob", "cid", "dan", "harb", "rune", "war", "solo", "both")
    }
    work = Work(tmp_path)
    work.init()
    work.chapter(
        v1,
        "01",
        f"{n['ann']} ({n['solo']}, {n['both']}) met {n['bob']}, {n['cid']} ({n['both']}) and "
        f"{n['dan']} at {n['harb']} with the {n['rune']} after the {n['war']}.",
    )
    work.extract(
        v1,
        "01",
        f"## {n['ann']} | character\naliases: {n['solo']}; {n['both']}\n"
        f"## {n['bob']} | character\n"
        f"## {n['cid']} | character\naliases: {n['both']}\n"
        f"## {n['dan']} | character\n"
        f"## {n['harb']} | place\n"
        f"## {n['rune']} | term\n"
        f"## {n['war']} | event\n",
    )
    assert merge_volume(work.project, v1).merged
    work.chapter(
        v2,
        "01",
        f"The {n['war'].upper()} ended. {n['solo']} and {n['both']} sailed from "
        f"{n['harb']}'s quay with the {n['rune']}. {n['dan']} waved.",
    )
    work.summary(v2, "01", "They leave.", speakers=f"- {n['bob']}", level=3)
    work.chapter(v2, "02", f"{n['dan']} slept.", annotated=False)
    return work, n


def test_every_class(tmp_path: Path) -> None:
    work, n = _small(tmp_path)
    cands = found(work, "vol02", "01")
    assert names(cands) == [
        (n["bob"], 1),  # named in the Speakers of the summary only
        (n["dan"], 2),
        (n["ann"], 3),  # by the alias only it bears
        (n["harb"], 4),  # an elided possessive: tokens
        (n["rune"], 5),
        (n["cid"], 6),  # by the shared alias only
    ]
    assert [c.ambiguous for c in cands] == [False] * 5 + [True]


def test_text_alone_is_enough(tmp_path: Path) -> None:
    work, n = _small(tmp_path)
    assert names(found(work, "vol02", "02")) == [(n["dan"], 2)]


# --- choose ---------------------------------------------------------------------------------------


def _cand(handle: str, type_: str = "character", rank: int = 2) -> Candidate:
    entity = Entity(handle, type_, None, ("vol01", "01", 0), handle, (), (), (), ())
    return Candidate(entity, rank, False)


SIZES = {"a": 40, "b": 30, "c": 50, "d": 10, "p": 5}
PAIRS = {("a", "b"): 20, ("a", "d"): 5}


def _choose(found: list[Candidate], budget: int):
    return choose(
        found,
        budget=budget,
        size=lambda c: SIZES[c.entity.handle],
        pair_size=lambda x, y: PAIRS.get((x, y), PAIRS.get((y, x), 0)),
    )


def test_budget_pairs_and_what_falls() -> None:
    found = [_cand("a"), _cand("b"), _cand("c"), _cand("d"), _cand("p", "place", 4)]
    chosen = _choose(found, 100)
    # a 40; b 30 + pair 20 = 90; c 50 would go over; d 10 + pair (a, d) 5 = 105: over; p 5
    assert [c.entity.handle for c in chosen.kept] == ["a", "b", "p"]
    assert [c.entity.handle for c in chosen.left_out] == ["c", "d"]
    assert chosen.pairs == [("a", "b")]
    # without the pair, d would have entered: the pair is counted when its second member enters
    chosen = _choose(found, 105)
    assert [c.entity.handle for c in chosen.kept] == ["a", "b", "d"]
    assert chosen.pairs == [("a", "b"), ("a", "d")]
    assert [c.entity.handle for c in chosen.left_out] == ["c", "p"]


def test_budget_held_and_same_result() -> None:
    found = [_cand(h) for h in "abcd"]
    for budget in (0, 39, 60, 1000):
        chosen = _choose(found, budget)
        used = sum(SIZES[c.entity.handle] for c in chosen.kept)
        used += sum(PAIRS.get(p, 0) for p in chosen.pairs)
        assert used <= budget
        assert len(chosen.kept) + len(chosen.left_out) == 4
        assert _choose(found, budget) == chosen
