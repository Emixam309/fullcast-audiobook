"""Same recordings (``same_as`` links) and relations proposed between tracks."""

from __future__ import annotations

import json

from fullcast.music import paths
from fullcast.music.check import check_library
from fullcast.music.duplicates import apply, load_similar, relation
from fullcast.music.library import group, load_library
from fullcast.music.sheets import load_sheets, parse_sheet
from fullcast.worker.protocol import MusicChromaMatch, MusicMatch
from music_builder import cue, plan_data, write_plan, write_settings, write_tracks

SAME = 0.20  # the default [library] same_share


def sheet(project, track: str, **fields) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, **fields}), encoding="utf-8")


def library_of(project, *tracks) -> None:
    write_settings(project)
    write_tracks(project, *tracks)


# -- relation -------------------------------------------------------------------------------


def test_the_same_recording_needs_the_share():
    assert relation(0.05, 0.0, 60.0, 60.0) == "same"
    assert relation(0.04, 0.0, 60.0, 60.0) is None


def test_the_same_recording_needs_a_small_offset():
    assert relation(0.9, 0.4, 60.0, 60.0) == "same"
    assert relation(0.9, 0.5, 60.0, 60.0) == "excerpt"


def test_the_same_recording_needs_lengths_within_two_seconds():
    assert relation(0.9, 0.0, 60.0, 62.0) == "same"
    assert relation(0.9, 0.0, 60.0, 62.5) == "excerpt"


def test_a_short_version_is_an_excerpt():
    assert relation(0.6, 21.3, 30.0, 90.0) == "excerpt"


# -- apply ----------------------------------------------------------------------------------


def test_a_high_share_links_the_two_tracks_and_each_keeps_its_id(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.5, None))
    counts = apply(project, {"t0002": [MusicMatch("t0001", 0.9, 0.0)]}, same_share=SAME)
    library = load_library(project)
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert library.get("t0002").same_as == "t0001" and library.get("t0001").same_as is None
    assert counts["linked"] == 1
    assert group(library, "t0001") == {"t0001", "t0002"}


def test_a_share_below_the_setting_is_a_same_as_proposal_without_effect(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    counts = apply(project, {"t0002": [MusicMatch("t0001", 0.10, 0.0)]}, same_share=SAME)
    library = load_library(project)
    assert all(t.same_as is None for t in library.tracks) and counts["linked"] == 0
    assert group(library, "t0002", load_sheets(project)) == {"t0002"}
    (proposed,) = load_similar(project)
    assert (proposed["kind"], proposed["track"], proposed["of"]) == ("same_as", "t0002", "t0001")
    assert counts["pending"] == 1


def test_the_link_joins_the_tracks_compared_and_distinct_from_splits_a_chain(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None), ("t0003", 60.0, None))
    apply(project, {"t0002": [MusicMatch("t0001", 0.9, 0.0)]}, same_share=SAME)
    apply(project, {"t0003": [MusicMatch("t0002", 0.9, 0.0)]}, same_share=SAME)
    library = load_library(project)
    assert library.get("t0003").same_as == "t0002"  # the track compared, not a root
    assert group(library, "t0003") == {"t0001", "t0002", "t0003"}
    sheet(project, "t0002", distinct_from=["t0003"])
    assert group(library, "t0003", load_sheets(project)) == {"t0003"}
    assert apply(project, {}, same_share=SAME)["unlinked"] == 1
    library = load_library(project)
    assert group(library, "t0003") == {"t0003"}
    assert group(library, "t0001") == {"t0001", "t0002"}


def test_close_but_different_is_only_proposed_and_has_no_effect(project):
    library_of(project, ("t0001", 90.0, None), ("t0002", 30.0, None))
    counts = apply(project, {"t0002": [MusicMatch("t0001", 0.6, 21.3)]}, same_share=SAME)
    library = load_library(project)
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert all(t.same_as is None for t in library.tracks)
    assert group(library, "t0002", load_sheets(project)) == {"t0002"}
    (proposed,) = load_similar(project)
    assert proposed == {"kind": "excerpt_of", "track": "t0002", "of": "t0001",
                        "measure": "fingerprint", "share": 0.6, "offset_s": 21.3}  # fmt: skip
    assert counts["proposed"] == 1 and counts["pending"] == 1
    assert not list(paths.music_dir(project).rglob("similar.json"))


def test_distinct_from_withdraws_a_proposal_for_good(project):
    library_of(project, ("t0001", 90.0, None), ("t0002", 30.0, None))
    match = {"t0002": [MusicMatch("t0001", 0.6, 21.3)]}
    apply(project, match, same_share=SAME)
    sheet(project, "t0001", distinct_from=["t0002"])
    assert apply(project, {}, same_share=SAME)["pending"] == 0
    assert load_similar(project) == []
    assert apply(project, match, same_share=SAME)["pending"] == 0  # never proposed again


def test_distinct_from_removes_a_wrong_link_and_prevents_it(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    match = {"t0002": [MusicMatch("t0001", 0.9, 0.0)]}
    apply(project, match, same_share=SAME)
    sheet(project, "t0002", distinct_from=["t0001"])
    assert apply(project, {}, same_share=SAME)["unlinked"] == 1
    apply(project, match, same_share=SAME)
    assert load_library(project).get("t0002").same_as is None


def test_no_relation_is_deduced_from_two_proposals(project):
    library_of(project, ("t0001", 90.0, None), ("t0002", 30.0, None), ("t0003", 20.0, None))
    apply(project, {"t0002": [MusicMatch("t0001", 0.5, 10.0)],
                    "t0003": [MusicMatch("t0002", 0.5, 3.0)]}, same_share=SAME)  # fmt: skip
    pairs = {(r["track"], r["of"]) for r in load_similar(project)}
    assert pairs == {("t0002", "t0001"), ("t0003", "t0002")}
    library = load_library(project)
    for track in ("t0001", "t0002", "t0003"):
        assert group(library, track, load_sheets(project)) == {track}


def test_a_proposal_the_owner_accepted_is_no_longer_proposed(project):
    library_of(project, ("t0001", 90.0, None), ("t0002", 30.0, None))
    apply(project, {"t0002": [MusicMatch("t0001", 0.6, 21.3)]}, same_share=SAME)
    sheet(project, "t0002", excerpt_of="t0001")
    assert apply(project, {}, same_share=SAME)["pending"] == 0


def test_a_same_recording_the_owner_declares_joins_the_group(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 75.0, None), ("t0003", 60.0, None))
    sheet(project, "t0003", same_as=["t0001"])
    library = load_library(project)
    sheets = load_sheets(project)
    assert group(library, "t0001", sheets) == {"t0001", "t0003"}
    assert group(library, "t0003", sheets) == {"t0001", "t0003"}
    assert group(library, "t0002", sheets) == {"t0002"}


def test_same_as_and_distinct_from_on_one_pair_make_a_sheet_invalid(project):
    problems: list[str] = []
    parse_sheet({"format": 1, "same_as": ["t0001"], "distinct_from": ["t0001"]}, problems)
    assert problems and "t0001" not in " ".join(problems)
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    sheet(project, "t0002", same_as=["t0001"])
    sheet(project, "t0001", distinct_from=["t0002"])
    codes = {f.code for f in check_library(project)}
    assert "sheet_invalid" in codes


def test_a_declared_same_as_naming_an_unknown_track_is_reported(project):
    library_of(project, ("t0001", 60.0, None))
    sheet(project, "t0001", same_as=["t0009"])
    found = [f for f in check_library(project) if f.code == "sheet_track_unknown"]
    assert found and "t0009" in found[0].text


# -- the chroma measure ---------------------------------------------------------------------


def test_a_chroma_pair_of_equal_lengths_is_only_proposed(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 61.5, None))
    close = {"t0002": [MusicChromaMatch("t0001", 0.934)]}
    counts = apply(project, {}, same_share=SAME, chroma=close)
    assert all(t.same_as is None for t in load_library(project).tracks)
    assert load_similar(project) == [{"kind": "same_as", "track": "t0002", "of": "t0001",
                                      "measure": "chroma", "correlation": 0.93}]  # fmt: skip
    assert counts == {"linked": 0, "unlinked": 0, "proposed": 1, "pending": 1}
    assert not list(paths.music_dir(project).rglob("similar.json"))
    apply(project, {}, same_share=SAME, chroma=close)  # proposed once
    assert len(load_similar(project)) == 1


def test_a_chroma_pair_of_lengths_apart_is_not_proposed(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 62.5, None))
    apply(project, {}, same_share=SAME, chroma={"t0002": [MusicChromaMatch("t0001", 0.99)]})
    assert load_similar(project) == []


def test_a_chroma_pair_refused_or_already_proposed_is_not_proposed(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None), ("t0003", 60.0, None))
    sheet(project, "t0003", distinct_from=["t0001"])
    apply(project, {"t0002": [MusicMatch("t0001", 0.10, 0.0)]}, same_share=SAME,
          chroma={"t0002": [MusicChromaMatch("t0001", 0.99)],
                  "t0003": [MusicChromaMatch("t0001", 0.99)]})  # fmt: skip
    assert [(r["track"], r["measure"]) for r in load_similar(project)] == [("t0002", "fingerprint")]


def test_the_track_a_plan_uses_is_kept(project):
    library_of(project, ("t0001", 60.0, None), ("t0002", 60.0, None))
    write_plan(project, plan_data(cue(track="t0002")))
    apply(project, {}, same_share=SAME, chroma={"t0002": [MusicChromaMatch("t0001", 0.95)]})
    (proposed,) = load_similar(project)
    assert (proposed["track"], proposed["of"]) == ("t0001", "t0002")
