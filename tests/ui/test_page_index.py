"""The index of a work (``pageindex``) is only a cache: whatever happens to it, the page answers
as it would without one; and it opens nothing the reading boundary hides."""

from __future__ import annotations

import contextlib
import json
import pickle
import re
import sqlite3
import threading

import pytest
import takes_builder
import voices_builder
from ui_client import TOKEN, call

from fullcast import filememo, pageindex
from fullcast.engine import plan as engine_plan
from fullcast.quality import voice_history
from fullcast.quality.verdict import Reason, Verdict
from fullcast.scout import speakers
from fullcast.ui import take_records, takes_api, voices_api
from fullcast.ui.server import make_server
from take_builder import store
from voice_history_builder import around, earlier_takes

MISHEARD = Verdict(0.5, (Reason("text_mismatch", 0.5),))
ROUTES = ("/api/volumes/vol01/chapters", "/api/volumes/vol01/to-listen",
          "/api/volumes/vol01/voices", "/api/voices")  # fmt: skip


def new_process():
    """Forget what the page keeps in memory, as another process would."""
    for memo in (takes_api._chapters, takes_api._plans, takes_api._listens, takes_api._accepted,
                 takes_api._checks, take_records._kept, voices_api._memo, voice_history._kept,
                 voice_history._looked, filememo._kept, speakers._SAID):  # fmt: skip
        memo.clear()


@contextlib.contextmanager
def launched(project, *, index: bool = True):
    """A server just started, whose warm-up is over."""
    new_process()
    server = make_server(project, port=0, token=TOKEN)
    if index:
        server.warm()
        [warming] = [t for t in threading.enumerate() if "(warm)" in t.name]
        warming.join(60)
        assert not warming.is_alive()
    with server:
        yield server
    new_process()


def answers(server) -> list:
    found = []
    for route in ROUTES:
        answer = call(server, route)
        assert answer.status == 200, answer.body
        # an address is drawn at each launch
        found.append(json.loads(re.sub(r"/media/[^\"]*", "", answer.body.decode("utf-8"))))
    return found


@pytest.fixture
def work(tmp_path):
    """Two takes assembled, one of them to listen to for its words."""
    project = takes_builder.work(tmp_path)
    plan = takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    store(project.root, plan.takes[0].key, text="nothing alike", verdict=MISHEARD)
    return project


def index_path(project):
    return project.root / pageindex.INDEX_FILE


def without_index(project) -> list:
    with launched(project, index=False) as server:
        return answers(server)


def test_a_second_launch_opens_no_record_and_makes_nothing_again(work, monkeypatch):
    with launched(work) as server:
        first = answers(server)

    def never(*args, **fields):
        raise AssertionError("made again")

    monkeypatch.setattr(take_records, "_record", never)
    monkeypatch.setattr(engine_plan, "build_plan", never)
    for name in ("find_listen", "take_check"):
        monkeypatch.setattr(takes_api, name, never)
    monkeypatch.setattr(voices_api, "analyse", never)
    with launched(work) as server:
        assert answers(server) == first
    monkeypatch.undo()
    assert without_index(work) == first


def test_what_a_passing_failure_hid_is_not_kept_for_the_next_launch(work, monkeypatch):
    def refused(*args, **fields):
        raise PermissionError("held by another program")

    monkeypatch.setattr(engine_plan, "build_plan", refused)
    with launched(work) as server:
        answers(server)
    monkeypatch.undo()
    with launched(work) as server:
        found = answers(server)
    assert found == without_index(work)


def _garbage(path):
    path.write_bytes(b"not a database at all" * 500)


def _other_format(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version = 12345")


def _holed(path):
    """Its pages overwritten past the first one: it opens, and breaks when read."""
    size = path.stat().st_size
    with path.open("r+b") as file:
        file.seek(4096)
        file.write(b"\xff" * (size - 4096))


@pytest.mark.parametrize("harm", [lambda path: path.unlink(), _garbage, _other_format, _holed])
def test_an_index_lost_or_broken_is_filled_again_without_a_word(work, harm, capfd):
    with launched(work) as server:
        first = answers(server)
    harm(index_path(work))
    with launched(work) as server:
        assert answers(server) == first
    with contextlib.closing(sqlite3.connect(index_path(work))) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT count(*) FROM takes").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM kept WHERE kind = 'plan'").fetchone()[0] == 1
    assert capfd.readouterr() == ("", "")


def _a_record(project):
    [path] = [p for p in (project.root / "build" / "takes").glob("*.transcript.json")
              if "nothing alike" in p.read_text("utf-8")]  # fmt: skip
    key = path.name.removesuffix(".transcript.json")
    store(project.root, key, text="something else was heard", verdict=MISHEARD)


def _a_take_gone(project):
    for path in (project.root / "build" / "takes").glob("*.transcript.json"):
        path.unlink()


def _the_lexicon(project):
    (project.root / "lexicon.tsv").write_text("heading\theddin\n", encoding="utf-8")


def _a_reference(project):
    for path in (project.root / "voices").rglob("*.wav"):
        voices_builder.write_wav(path, hz=330.0)


def _a_transcript(project):
    for path in (project.root / "voices").rglob("*.txt"):
        path.write_text("Other words.", encoding="utf-8")


@pytest.mark.parametrize(
    "change", [_a_record, _a_take_gone, _the_lexicon, _a_reference, _a_transcript]
)
def test_a_file_changed_between_two_launches_is_followed(work, change):
    with launched(work) as server:
        before = answers(server)
    change(work)
    with launched(work) as server:
        after = answers(server)
    assert after != before
    assert after == without_index(work)


def test_a_launch_opens_the_new_records_alone(work, monkeypatch):
    with launched(work):
        pass
    store(work.root, "f" * 32, text="a take of another volume")
    opened = []
    read = take_records._record
    monkeypatch.setattr(take_records, "_record", lambda raw: opened.append(raw) or read(raw))
    with launched(work):
        pass
    [raw] = opened
    assert b"a take of another volume" in raw


def test_records_kept_after_the_bounds_were_change_the_bounds(work):
    """A server stopped between the two: the next one finds no record new to the index."""
    with launched(work):
        before = voice_history.history(work.root).bounds
    earlier_takes(work, "Ilse", around(0.25, 0.03))
    index = pageindex.Index(work.root)
    for path in (work.root / "build" / "takes").glob("*.transcript.json"):
        found = path.stat()
        row = take_records._row((found.st_size, found.st_mtime_ns), path.read_bytes())
        index.put_takes({path.name.removesuffix(".transcript.json"): row})
    index.close()
    with launched(work):
        after = voice_history.history(work.root).bounds
    new_process()
    assert after == voice_history.history(work.root).bounds != before


def test_two_servers_share_the_index(work):
    first = make_server(work, port=0, token=TOKEN)
    beside = pageindex.Index(work.root)  # the one of another server
    with launched(work) as server:
        found = answers(server)
        beside.put("other", "name", 1, "value")
        beside.flush()
        assert filememo.recall(work.root, "other", "name", 1) == "value"
        filememo.remember(work.root, "other", "name", 2, "another")
    assert beside.get("other", "name", 1) is filememo.MISSING
    assert beside.get("other", "name", 2) == "another"
    beside.close()
    first.stop()
    with launched(work) as server:
        assert answers(server) == found


def test_a_request_never_fails_because_of_the_index(work, monkeypatch, capfd):
    expected = without_index(work)

    def locked(*args, **fields):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", locked)
    with launched(work) as server:
        assert answers(server) == expected
    assert capfd.readouterr() == ("", "")


def test_a_boundary_lowered_between_two_launches_hides_what_the_index_holds(tmp_path, capfd):
    project = voices_builder.work(tmp_path)
    voices_builder.write_chapter(project, *voices_builder.SEGMENTS, volume="vol02", chapter="01")
    with launched(project) as server:
        assert call(server, "/api/volumes/vol02/voices").json()["restricted"] is False
    held = index_path(project).read_bytes()
    assert any(word.encode() in held for word in voices_builder.SECRETS)  # as the files do
    config = project.config_path
    config.write_text(
        config.read_text("utf-8").replace('read_up_to = "vol02"', 'read_up_to = "vol01"'), "utf-8"
    )
    with launched(type(project).load(project.root)) as server:
        for route in ("voices", "chapters", "to-listen", "music"):
            answer = call(server, f"/api/volumes/vol02/{route}")
            assert answer.json()["restricted"] is True
            text = answer.body.decode("utf-8")
            assert not any(word in text for word in voices_builder.SECRETS)
    assert capfd.readouterr() == ("", "")


def test_no_file_of_the_work_is_touched(work):
    def files():
        return {p: p.stat().st_mtime_ns for p in work.root.rglob("*")
                if p.is_file() and not p.name.startswith(index_path(work).name)}  # fmt: skip

    before = files()
    with launched(work) as server:
        answers(server)
    assert files() == before


def test_a_server_without_its_warm_up_makes_no_index(work):
    assert without_index(work)
    assert not index_path(work).exists()


class _Planted:
    def __reduce__(self):
        return print, ("planted",)


def test_a_value_planted_in_the_index_runs_nothing(tmp_path, capfd):
    index = pageindex.Index(tmp_path)
    index.put("plan", "vol01/01", 1, "value")
    index.flush()
    with contextlib.closing(sqlite3.connect(index.path)) as db, db:
        db.execute("UPDATE kept SET value = ?", (pickle.dumps(_Planted()),))
    assert index.get("plan", "vol01/01", 1) is filememo.MISSING
    index.close()
    assert capfd.readouterr() == ("", "")
