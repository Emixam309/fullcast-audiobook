"""``fullcast.music.registry``: the transitions register and its rules; its library checks."""

from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest

from fullcast.music import paths, placing, registry
from fullcast.music.check import check_library
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.music.registry import (
    Candidate,
    Fade,
    Registry,
    add_proposed,
    current,
    decided_tracks,
    fade_class,
    load_registry,
    near,
    reopen,
    status,
    update_registry,
)
from music_builder import sound_library, write_settings, write_tracks

S = 48000
SHA = "d" * 64  # the decodings' pcm_sha256 in music_builder.write_tracks


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S))
    return project


def loop(from_s=8.0, to_s=2.0, fade=240, shape="power", track="t0001") -> Candidate:
    return Candidate("loop", track, None, round(from_s * S), round(to_s * S), Fade(fade, shape))


def decide(project, transition_id: str, state: str, **more) -> None:
    """What the answer of the owner does (a later task): here, by hand, to test the rules."""

    def change(reg: Registry) -> Registry:
        entries = tuple(replace(e, state=state, decided_at="2026-12-21T10:00:00+00:00", **more)
                        if e.id == transition_id else e for e in reg.entries)  # fmt: skip
        return replace(reg, entries=entries)

    update_registry(project, change)


def test_ids_are_stable_and_never_reused(work):
    assert add_proposed(work, [loop(), loop(6.0, 1.0)], origin="sections") == ["x00001", "x00002"]
    data = json.loads(paths.registry_path(work).read_text("utf-8"))
    assert data["format"] == 1 and data["next"] == 3
    assert data["entries"][0]["from"] == 8 * S and data["entries"][0]["fade"] == {
        "samples": 240, "shape": "power"}  # fmt: skip
    assert add_proposed(work, [loop(5.0, 0.5)], origin="sections") == ["x00003"]

    def drop(reg: Registry) -> Registry:
        return replace(reg, entries=reg.entries[1:])

    with pytest.raises(MusicError) as refused:
        update_registry(work, drop)
    assert "never removed" in " ".join(refused.value.problems)
    assert [e.id for e in load_registry(work).entries] == ["x00001", "x00002", "x00003"]


@pytest.mark.parametrize(
    ("candidate", "said"),
    [
        (loop(fade=241), "even number"),
        (loop(from_s=9.999, fade=4800), "leaves a track"),
        (loop(from_s=11.0), "outside the decoding"),
        (Candidate("entry", "t0001", None, S, 2 * S, Fade(0, "linear")), "an entry has no from"),
        (Candidate("stop", "t0001", None, S, 2 * S, Fade(0, "linear")), "a stop has no to"),
        (Candidate("cross", "t0001", None, S, 2 * S, Fade(0, "power")), "a cross needs to_track"),
    ],
)
def test_each_refusal_at_writing(work, candidate, said):
    with pytest.raises(MusicError) as refused:
        add_proposed(work, [candidate], origin="manual")
    assert said in " ".join(refused.value.problems)
    assert not paths.registry_path(work).exists()


@pytest.mark.parametrize("shape", ["ramp", "sqrt"])
def test_an_odd_fade_is_taken_for_ramp_and_sqrt(work, shape):
    assert add_proposed(work, [loop(fade=241, shape=shape)], origin="manual") == ["x00001"]


def test_the_shapes_are_the_geometrys():
    from fullcast.worker import music_geometry

    assert registry.SHAPES == music_geometry.SHAPES
    assert registry.ODD_SHAPES == music_geometry.ODD_SHAPES


@pytest.mark.parametrize(
    "changed",
    [{"from_": 8 * S + 1}, {"to": 1}, {"fade": Fade(480, "power")}, {"kind": "jump"}],
)
def test_points_and_fade_never_change(work, changed):
    add_proposed(work, [loop()], origin="sections")
    before = paths.registry_path(work).read_bytes()

    def change(reg: Registry) -> Registry:
        return replace(reg, entries=(replace(reg.entries[0], **changed),))

    with pytest.raises(MusicError):
        update_registry(work, change)
    assert paths.registry_path(work).read_bytes() == before


def test_fade_class_at_its_bounds():
    assert [fade_class(n) for n in (0, 480, 482, 4800, 4802)] == [
        "cut", "cut", "short", "short", "long"]  # fmt: skip


def test_near_is_under_20_ms_whatever_the_fade(work):
    add_proposed(work, [loop()], origin="sections")
    reg = load_registry(work)
    at_19, at_21 = round(0.019 * S), round(0.021 * S)
    assert near(reg, "loop", "t0001", None, 8 * S + at_19, 2 * S - at_19).id == "x00001"
    assert near(reg, "loop", "t0001", None, 8 * S + at_21, 2 * S) is None
    assert near(reg, "jump", "t0001", None, 8 * S, 2 * S) is None


def test_a_candidate_near_a_refused_entry_is_left_out(work):
    add_proposed(work, [loop()], origin="sections")
    decide(work, "x00001", "refused")
    assert add_proposed(work, [loop(8.01, 2.0, fade=36000)], origin="repeats") == []
    assert add_proposed(work, [loop(8.01, 2.0)], origin="manual") == []  # same class: cut
    assert add_proposed(work, [loop(8.01, 2.0, fade=36000)], origin="manual") == ["x00002"]
    assert load_registry(work).get("x00001").state == "refused"


def test_reopen_cites_the_old_entry_which_stays_as_it_is(work):
    add_proposed(work, [loop()], origin="sections")
    decide(work, "x00001", "kept", remark="fine")
    assert reopen(work, "x00001") == "x00002"
    reg = load_registry(work)
    old, new = reg.get("x00001"), reg.get("x00002")
    assert old.state == "kept" and old.remark == "fine"
    assert new.state == "proposed" and new.supersedes == "x00001"
    assert (new.from_, new.to, new.fade) == (old.from_, old.to, old.fade)
    with pytest.raises(MusicError):  # already to be heard again
        reopen(work, "x00001")
    with pytest.raises(MusicError):
        reopen(work, "x00099")


def test_current_follows_a_kept_relisten_not_a_refused_one(work):
    add_proposed(work, [loop()], origin="sections")
    decide(work, "x00001", "kept")
    reopen(work, "x00001")
    assert current(load_registry(work), "x00001").id == "x00001"
    decide(work, "x00002", "refused")
    assert current(load_registry(work), "x00001").id == "x00001"
    reopen(work, "x00001")
    decide(work, "x00003", "kept")
    assert current(load_registry(work), "x00001").id == "x00003"


def test_status_in_its_four_values(work):
    library = load_library(work)
    add_proposed(work, [loop()], origin="sections")
    entry = load_registry(work).get("x00001")
    assert status(entry, library) == "not_kept"
    kept = replace(entry, state="kept")
    assert status(kept, library) == "to_verify"
    ok = {"pcm": {"t0001": SHA}, "geometry": placing.GEOMETRY, "at": "2026-12-21T10:00:00+00:00",
          "how": "same", "max_diff": 0, "residual_db": None}  # fmt: skip
    assert status(replace(kept, verified=ok), library) == "ok"
    other = {**ok, "pcm": {"t0001": "e" * 64}}
    assert status(replace(kept, verified=other), library) == "to_verify"
    old_geometry = {**ok, "geometry": placing.GEOMETRY + 1}
    assert status(replace(kept, verified=old_geometry), library) == "to_verify"
    failed = {**ok, "at": "2026-12-21T11:00:00+00:00", "how": None, "reason": "residual"}
    assert status(replace(kept, verified=ok, failed=failed), library) == "to_relisten"


def test_decided_tracks(work):
    add_proposed(work, [loop(), loop(track="t0002")], origin="sections")
    decide(work, "x00002", "refused")
    assert decided_tracks(load_registry(work)) == {"t0002"}


def test_two_writers_one_at_a_time_and_no_id_twice(work):
    results: list[list[str]] = []
    errors: list[BaseException] = []

    def write(seconds: float) -> None:
        try:
            results.append(add_proposed(work, [loop(seconds, 1.0)], origin="sections"))
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=write, args=(s,)) for s in (5.0, 6.0, 7.0, 8.0)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    ids = [e.id for e in load_registry(work).entries]
    assert sorted(ids) == ["x00001", "x00002", "x00003", "x00004"]
    assert sorted(i for r in results for i in r) == ids


@pytest.mark.parametrize("inner", ["update_registry", "add_proposed", "reopen"])
def test_a_nested_write_is_refused_at_once(work, inner):
    add_proposed(work, [loop()], origin="sections")
    decide(work, "x00001", "kept")
    before = paths.registry_path(work).read_bytes()
    calls = {
        "update_registry": lambda: update_registry(work, lambda reg: reg),
        "add_proposed": lambda: add_proposed(work, [loop(5.0, 1.0)], origin="sections"),
        "reopen": lambda: reopen(work, "x00001"),
    }

    def change(reg: Registry) -> Registry:
        calls[inner]()
        return reg

    with pytest.raises(MusicError) as refused:
        update_registry(work, change)
    assert "already holds the music lock" in str(refused.value)
    assert paths.registry_path(work).read_bytes() == before


def test_an_unreadable_register_is_left_as_it_is(work):
    path = paths.registry_path(work)
    path.write_bytes(b'{"format": 1, "next": 1, "entries": [')
    with pytest.raises(MusicError):
        add_proposed(work, [loop()], origin="sections")
    assert path.read_bytes() == b'{"format": 1, "next": 1, "entries": ['


@pytest.mark.parametrize("bad", [{"surprise": 1}, {"format": 2}])
def test_an_unknown_key_or_format_refuses_a_proposal_byte_for_byte(work, bad):
    path = paths.registry_path(work)
    data = {"format": 1, "next": 1, "entries": [], **bad}
    path.write_text(json.dumps(data), "utf-8")
    before = path.read_bytes()
    with pytest.raises(MusicError):
        add_proposed(work, [loop()], origin="sections")
    assert path.read_bytes() == before


def _analysis(project, track: str, mode: str) -> None:
    document = {
        "format": 1, "track": track, "pcm_sha256": SHA,
        "analyzer": {"name": "fullcast-form", "version": 1, "mode": mode},
        "bpm": 120.0, "beats": list(range(0, 10 * S, S // 2)),
        "downbeats": [] if mode == "degraded" else list(range(0, 10 * S, S)),
        "sections": [], "silences": [],
        "articulations": [{"at": S, "kind": "section", "confirmed": True, "novelty": 0.5}],
        "repeats": [], "key_moment": None, "uniform": False,
    }  # fmt: skip
    if mode == "degraded":
        document["degraded"] = "no_beats"
    path = paths.analysis_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), "utf-8")


def test_the_facts_of_a_cross_with_a_degraded_side(work):
    _analysis(work, "t0001", "full")
    _analysis(work, "t0002", "degraded")
    cross = Candidate("cross", "t0001", "t0002", 8 * S, S, Fade(48000, "sqrt"))
    found = registry.facts(work, load_library(work), cross)
    assert (found.grid, found.bars) == ("degraded", None)
    loop_ = registry.facts(work, load_library(work), loop(to_s=1.0, track="t0002"))
    assert (loop_.grid, loop_.bars, loop_.on_articulation) == ("degraded", None, False)
    whole = registry.facts(work, load_library(work), loop(to_s=1.0))
    assert (whole.grid, whole.bars) == ("full", 7)


# -- the library check: the register against the catalogue ------------------------------------


def registry_codes(project) -> list[tuple[str, str]]:
    return [(f.code, f.text) for f in check_library(project) if f.code.startswith("registry_")]


def write_raw(project, *entries: dict) -> None:
    base = {"kind": "loop", "track": "t0001", "from": 8 * S, "to": 2 * S,
            "fade": {"samples": 0, "shape": "power"}, "origin": "sections",
            "state": "proposed", "proposed_at": "2026-12-21T10:00:00+00:00"}  # fmt: skip
    listed = [{**base, "id": f"x0000{i + 1}", **e} for i, e in enumerate(entries)]
    data = {"format": 1, "next": 10, "entries": listed}
    paths.registry_path(project).write_text(json.dumps(data), "utf-8")


@pytest.fixture
def checked(work):
    sound_library(work)
    return work


def test_rule_registry_track_unknown(checked):
    write_raw(checked, {"track": "t0009"})
    assert registry_codes(checked) == [
        ("registry_track_unknown", "x00001: track t0009 is not in the catalogue")]  # fmt: skip


def test_rule_registry_point_outside(checked):
    write_raw(checked, {"from": 11 * S})
    ((code, text),) = registry_codes(checked)
    assert code == "registry_point_outside" and text.startswith("x00001: from 528000 is outside")


def test_rule_registry_supersedes_unknown(checked):
    write_raw(checked, {}, {"supersedes": "x00007"})
    text = "x00002: supersedes x00007, not in the register"
    assert registry_codes(checked) == [("registry_supersedes_unknown", text)]
