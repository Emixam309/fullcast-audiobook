"""``fullcast.music.asking``: the listening sounds and the requests, then the answers filed."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager

import pytest

from fullcast.music import paths, placing
from fullcast.music.asking import DEFECTS, Recorded, ask, record
from fullcast.music.library import load_library
from fullcast.music.lock import music_lock
from fullcast.music.proofs import verify
from fullcast.music.registry import load_registry, status
from fullcast.music.sessions import NO_VOLUME
from fullcast.review.requests import RequestStore
from music_builder import FakeSessions, sound_library, write_settings, write_tracks

S = 48000
LONG_AGO = "2026-12-01T10:00:00+00:00"


def proposed(ident: str, kind: str = "loop", track: str = "t0001", **fields) -> dict:
    points = {"loop": (40 * S, 20 * S), "jump": (30 * S, 50 * S), "entry": (None, 12 * S),
              "stop": (55 * S, None), "cross": (40 * S, 10 * S)}[kind]  # fmt: skip
    data = {"id": ident, "kind": kind, "track": track, "from": points[0], "to": points[1],
            "fade": {"samples": 240, "shape": "power"}, "origin": "sections",
            "state": "proposed", "proposed_at": LONG_AGO}  # fmt: skip
    data.update(fields)
    return data


def write_registry(project, *entries: dict) -> None:
    data = {"format": 1, "next": len(entries) + 1, "entries": list(entries)}
    paths.registry_path(project).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S), ("t0002", 60.0, 60 * S))
    sound_library(project)
    return project


def answer(project, request_id: str, **chosen: str) -> None:
    """Submit an answer: ``x00001="keep"``, ``"refuse"`` or ``"skip"``."""
    store = RequestStore(project)
    request = store.load(request_id)
    items = {}
    for item in request.items:
        what = chosen[item.id]
        if what == "skip":
            items[item.id] = {"skipped": True}
        else:
            items[item.id] = {"chosen": [what], "remark": "an invented remark",
                              "defects": {item.variants[0].media: [DEFECTS[0]]}}  # fmt: skip
    store.submit(request_id, {"items": items})


def files_under(folder) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file()}  # fmt: skip


# -- ask ---------------------------------------------------------------------------------------


def test_ask_makes_one_request_per_track_in_the_order_of_the_track(work, tmp_path):
    write_registry(work, proposed("x00001"), proposed("x00002", "jump"),
                   proposed("x00003", "entry"), proposed("x00004", track="t0002"))  # fmt: skip
    fake = FakeSessions(tmp_path)
    said: list[str] = []
    made = ask(work, fake, out=said.append)
    assert len(made) == 2
    store = RequestStore(work)
    first, second = (store.load(r) for r in made)
    # t0001: the entry starts at 12 s, the jump at 30 s, the loop at 40 s
    assert [i.transition for i in first.items] == ["x00003", "x00002", "x00001"]
    assert [i.transition for i in second.items] == ["x00004"]
    assert first.items[0].variants[0].label == "t0001"  # the id, never the title
    assert first.anonymous and second.anonymous  # a boundary is set and no volume given
    raw = json.dumps([first.raw, second.raw])
    assert "Mill" not in raw and "invented-album" not in raw
    assert not any(paths.listen_dir(work).iterdir())  # every waiting sound copied, then removed
    entry = load_registry(work).get("x00001")
    assert set(entry.listen) == {"media", "pcm_sha256", "form", "splices", "before_s",
                                 "after_s", "geometry", "pcm"}  # fmt: skip
    assert (work.root / entry.listen["media"]).is_file()
    assert entry.listen["media"].startswith(f"review/requests/{made[0]}/media/")
    assert entry.listen["geometry"] == placing.GEOMETRY
    assert entry.listen["pcm"] == {"t0001": "d" * 64} and entry.listen["splices"] == [480000]
    assert (entry.request, entry.item) == (made[0], "x00001")
    assert first.items[2].splices == (10.0,)
    assert "Mill" not in "\n".join(said)


def test_a_request_of_a_volume_read_is_not_anonymous(work, tmp_path):
    write_registry(work, proposed("x00001"))
    (made,) = ask(work, FakeSessions(tmp_path), volume="vol01", out=print)
    request = RequestStore(work).load(made)
    assert not request.anonymous and request.volume == "vol01"
    assert ask(work, FakeSessions(tmp_path), out=print) == []  # held by an open request


def test_the_form_asked_is_that_of_form_of(work, tmp_path):
    write_registry(work, proposed("x00001", origin="repeats"), proposed("x00002", "jump"))
    fake = FakeSessions(tmp_path)
    ask(work, fake, out=print)
    (request,) = fake.requests("music_splice")
    forms = {i["id"]: json.loads(i["spec"])["form"] for i in request["params"]["items"]}
    assert forms == {"x00001": "loop3", "x00002": "splice"}
    assert load_registry(work).get("x00001").listen["before_s"] == 3.0


def test_the_facts_of_a_crossing_give_both_tempos(work, tmp_path):
    for track, bpm in (("t0001", 120.0), ("t0002", 126.0)):
        analysis = {"format": 1, "track": track, "pcm_sha256": "d" * 64,
                    "analyzer": {"name": "fullcast-form", "version": 1, "mode": "full"},
                    "bpm": bpm, "beats": [], "downbeats": [], "sections": [], "silences": [],
                    "articulations": [], "repeats": [], "key_moment": None,
                    "uniform": False}  # fmt: skip
        path = paths.analysis_path(work, track)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(analysis), encoding="utf-8")
    write_registry(work, proposed("x00001", "cross", to_track="t0002", grid="full", bars=7),
                   proposed("x00002", "loop", grid="degraded", bars=9))  # fmt: skip
    (made,) = ask(work, FakeSessions(tmp_path), out=print)
    request = RequestStore(work).load(made)
    cross = dict(request.item("x00001").facts)
    assert cross["Tempo"] == "120 → 126 bpm, 5.0 % apart"
    assert request.item("x00001").variants[0].label == "t0001 → t0002"
    loop = dict(request.item("x00002").facts)
    assert loop["Length"] == "9 bars (grid unreliable), 20.00 s"  # no verdict on a parity
    assert loop["Grid"].startswith("degraded")


def test_a_track_not_decoded_yet_is_decoded_first(work, tmp_path):
    data = json.loads(paths.library_path(work).read_text(encoding="utf-8"))
    track = data["tracks"][1]
    del track["decoded"]
    outside = work.root.parent / "outside-tracks" / "t0002.flac"
    track["files"][0]["sha256"] = hashlib.sha256(outside.read_bytes()).hexdigest()
    paths.library_path(work).write_text(json.dumps(data), encoding="utf-8")
    write_registry(work, proposed("x00001", track="t0002", **{"from": S, "to": 0}))
    fake = FakeSessions(tmp_path, "music-seconds=2")
    ask(work, fake, out=print)
    assert [r["op"] for r in fake.requests()] == ["music_decode", "music_splice"]
    assert load_library(work).get("t0002").decoded is not None
    assert load_registry(work).get("x00001").listen is not None


def test_the_lock_of_music_is_free_while_the_sounds_are_made(work, tmp_path):
    write_registry(work, proposed("x00001"))
    fake = FakeSessions(tmp_path)
    entered = []

    @contextmanager
    def watching(project, volume, outside=()):
        with music_lock(project):  # another writer of the register passes
            entered.append(volume)
        with fake(project, volume, outside) as session:
            yield session

    ask(work, watching, out=print)
    assert entered == [NO_VOLUME]


# -- record ------------------------------------------------------------------------------------


def test_record_files_the_answers_closes_and_changes_nothing_run_again(work, tmp_path):
    write_registry(work, proposed("x00001"), proposed("x00002", "jump"),
                   proposed("x00003", "entry"))  # fmt: skip
    (made,) = ask(work, FakeSessions(tmp_path), out=print)
    store = RequestStore(work)
    # nothing submitted yet: a draft is not filed
    assert record(work, out=print) == Recorded(0, 0, 0)
    answer(work, made, x00001="keep", x00002="refuse", x00003="skip")
    before = files_under(work.root / "review")
    events = []

    class Log:
        def emit(self, kind, **fields):
            events.append((kind, fields))

    done = record(work, out=print, events=Log())
    assert (done.kept, done.refused, done.skipped) == (1, 1, 1)
    assert events == [("music_answers_recorded", {"kept": 1, "refused": 1, "skipped": 1})]
    registry = load_registry(work)
    kept, refused, skipped = (registry.get(i) for i in ("x00001", "x00002", "x00003"))
    assert kept.state == "kept" and kept.remark == "an invented remark"
    assert kept.defects == (DEFECTS[0],) and kept.decided_at
    assert kept.verified["pcm"] == kept.listen["pcm"] and kept.verified["how"] == "same"
    assert (kept.verified["max_diff"], kept.verified["residual_db"]) == (0, None)
    assert status(kept, load_library(work)) == "ok"
    assert refused.state == "refused" and refused.remark and refused.verified is None
    assert skipped.state == "proposed"
    assert store.state(store.load(made)) == "closed"
    text = paths.registry_path(work).read_text(encoding="utf-8")
    assert record(work, out=print) == Recorded(0, 0, 0)
    assert paths.registry_path(work).read_text(encoding="utf-8") == text
    after = files_under(work.root / "review")
    assert set(before) <= set(after)  # nothing removed (closing dates request.json only)
    assert all(after[k] == v for k, v in before.items() if "/media/" in k)
    # the point skipped comes back, heard by the same sound
    (again,) = ask(work, FakeSessions(tmp_path / "again"), out=print)
    request = store.load(again)
    assert [i.transition for i in request.items] == ["x00003"]
    assert load_registry(work).get("x00003").listen == skipped.listen
    assert set(files_under(work.root / "review")) >= set(before)


def test_a_decoding_changed_between_ask_and_record_makes_the_kept_one_to_verify(work, tmp_path):
    write_registry(work, proposed("x00001"))
    (made,) = ask(work, FakeSessions(tmp_path), out=print)
    data = json.loads(paths.library_path(work).read_text(encoding="utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = "e" * 64
    paths.library_path(work).write_text(json.dumps(data), encoding="utf-8")
    answer(work, made, x00001="keep")
    record(work, out=print)
    entry = load_registry(work).get("x00001")
    assert entry.state == "kept" and status(entry, load_library(work)) == "to_verify"


def test_a_transition_to_hear_again_is_asked_again_by_a_new_entry(work, tmp_path, monkeypatch):
    from fullcast.music import asking

    monkeypatch.setattr(asking, "_now", lambda: LONG_AGO)  # checked before the check fails
    write_registry(work, proposed("x00001"))
    (made,) = ask(work, FakeSessions(tmp_path), out=print)
    answer(work, made, x00001="keep")
    record(work, out=print)
    with FakeSessions(tmp_path / "check", "music-verify=failed")(work, NO_VOLUME) as session:
        verify(work, session, ["x00001"], out=print)
    assert status(load_registry(work).get("x00001"), load_library(work)) == "to_relisten"
    (again,) = ask(work, FakeSessions(tmp_path / "again"), out=print)
    new = load_registry(work).get("x00002")
    assert new.supersedes == "x00001" and new.request == again
    assert dict(RequestStore(work).load(again).item("x00002").facts)["Heard again"]
    assert ask(work, FakeSessions(tmp_path / "third"), out=print) == []  # not twice
