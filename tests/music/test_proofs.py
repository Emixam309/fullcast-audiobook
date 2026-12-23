"""``fullcast.music.proofs``: the form of a sound, what is to verify, and the check by sound."""

from __future__ import annotations

import json

import pytest

from fullcast.music import paths, placing
from fullcast.music.library import load_library
from fullcast.music.proofs import form_of, splice_spec, to_verify, verify
from fullcast.music.registry import Fade, Transition, load_registry, status
from fullcast.music.sessions import NO_VOLUME
from music_builder import FakeSessions, write_decoded, write_settings, write_tracks

S = 48000
DECODED = "d" * 64  # the digest write_tracks gives every decoding
OLD = "e" * 64
LONG_AGO = "2026-12-01T10:00:00+00:00"


def heard(pcm: str = DECODED, form: str = "splice") -> dict:
    return {"media": "review/requests/r0001/media/x00001.flac", "pcm_sha256": "a" * 64,
            "form": form, "splices": [480000], "before_s": 10.0, "after_s": 10.0,
            "geometry": placing.GEOMETRY, "pcm": {"t0001": pcm}}  # fmt: skip


def checked(pcm: str = DECODED, geometry: int = placing.GEOMETRY) -> dict:
    return {"pcm": {"t0001": pcm}, "geometry": geometry, "at": LONG_AGO, "how": "same",
            "max_diff": 0, "residual_db": None}  # fmt: skip


def entry(ident: str, **fields) -> dict:
    data = {"id": ident, "kind": "loop", "track": "t0001", "from": 40 * S, "to": 20 * S,
            "fade": {"samples": 240, "shape": "power"}, "origin": "sections", "state": "kept",
            "proposed_at": LONG_AGO, "decided_at": LONG_AGO, "listen": heard(),
            "verified": checked()}  # fmt: skip
    data.update(fields)
    return data


def write_registry(project, *entries: dict) -> None:
    data = {"format": 1, "next": len(entries) + 1, "entries": list(entries)}
    paths.registry_path(project).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S))
    write_decoded(project, "t0001")
    return project


def transition(kind: str, origin: str = "sections") -> Transition:
    return Transition("x00001", kind, "t0001", None, None, None, Fade(0, "linear"), origin=origin)


def test_the_form_of_each_kind_of_transition():
    assert form_of(transition("loop", "repeats")) == "loop3"
    assert [form_of(transition(k)) for k in ("loop", "jump", "cross")] == ["splice"] * 3
    assert form_of(transition("entry")) == "entry" and form_of(transition("stop")) == "stop"


def test_a_spec_carries_the_decodings_and_the_window_of_its_form(work):
    write_registry(work, entry("x00001"), entry("x00002", origin="repeats"))
    registry = load_registry(work)
    spec = json.loads(splice_spec(work, registry.get("x00001"), "listen"))
    assert spec["tracks"] == {"t0001": {"decoded": "build/music/decoded/t0001.flac",
                                        "pcm_sha256": DECODED}}  # fmt: skip
    assert (spec["form"], spec["before_s"], spec["after_s"]) == ("splice", 10.0, 10.0)
    loop3 = json.loads(splice_spec(work, registry.get("x00002"), "listen"))
    assert (loop3["form"], loop3["before_s"], loop3["after_s"]) == ("loop3", 3.0, 6.0)
    check = json.loads(splice_spec(work, registry.get("x00001"), "verify"))
    assert check["proof"]["media"] == heard()["media"] and check["decode_changed"] is False


def test_to_verify_names_a_kept_transition_whose_proof_is_out_of_date(work):
    write_registry(
        work,
        entry("x00001"),  # up to date
        entry("x00002", verified=checked(pcm=OLD)),  # another decoding
        entry("x00003", verified=checked(geometry=0)),  # another geometry
        entry("x00004", state="refused", verified=None),
        entry("x00005", listen=None, verified=None),  # kept without a sound heard: no check
    )
    assert to_verify(work) == ["x00002", "x00003"]
    assert to_verify(work, ["x00001", "x00003"]) == ["x00003"]


@pytest.mark.parametrize("how", ["same", "rounding", "tolerance"])
def test_verify_writes_what_passed(work, tmp_path, how, capsys):
    write_registry(work, entry("x00001", listen=heard(pcm=OLD), verified=checked(pcm=OLD)))
    fake = FakeSessions(tmp_path, f"music-verify={how}")
    with fake(work, NO_VOLUME) as session:
        verdicts = verify(work, session, ["x00001"], out=print)
    assert verdicts == {"x00001": how}
    (request,) = fake.requests("music_splice")
    spec = json.loads(request["params"]["items"][0]["spec"])
    assert spec["mode"] == "verify" and spec["decode_changed"] is True
    done = load_registry(work).get("x00001")
    assert done.verified["how"] == how and done.verified["pcm"] == {"t0001": DECODED}
    assert done.state == "kept" and done.failed is None
    assert status(done, load_library(work)) == "ok"
    said = capsys.readouterr().out
    assert ("1 transition(s) passed by tolerance" in said) == (how == "tolerance")


def test_a_failed_check_leaves_the_decision_and_makes_it_to_hear_again(work, tmp_path):
    write_registry(work, entry("x00001", verified=checked(pcm=OLD)))
    before = load_registry(work).get("x00001")
    fake = FakeSessions(tmp_path, "music-verify=failed")
    said = []
    with fake(work, NO_VOLUME) as session:
        assert verify(work, session, ["x00001"], out=said.append) == {"x00001": "failed"}
    after = load_registry(work).get("x00001")
    assert after.state == "kept" and after.listen == before.listen
    assert after.verified == before.verified and after.failed["reason"]
    assert status(after, load_library(work)) == "to_relisten"
    assert any("x00001: to hear again" in line for line in said)


def test_a_failure_and_a_success_in_the_same_second_are_read_in_their_order(work, tmp_path):
    # no clock made up: both checks may well fall in the same second
    write_registry(work, entry("x00001", verified=checked(pcm=OLD)))
    with FakeSessions(tmp_path / "a", "music-verify=failed")(work, NO_VOLUME) as session:
        verify(work, session, ["x00001"], out=print)
    with FakeSessions(tmp_path / "b")(work, NO_VOLUME) as session:
        verify(work, session, ["x00001"], out=print)
    passed = load_registry(work).get("x00001")
    assert passed.failed is None and status(passed, load_library(work)) == "ok"
    with FakeSessions(tmp_path / "c", "music-verify=failed")(work, NO_VOLUME) as session:
        verify(work, session, ["x00001"], out=print)
    assert status(load_registry(work).get("x00001"), load_library(work)) == "to_relisten"
