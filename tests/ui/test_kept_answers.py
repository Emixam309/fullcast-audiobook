"""What the slow routes keep between two answers: a file changed changes the next answer, a
boundary lowered hides at once what was kept, and a GET writes nothing in the work."""

from __future__ import annotations

import threading

import pytest
import takes_builder
import voices_builder
from media_voices_builder import media_voices_project
from music_ui_builder import sheet
from ui_client import TOKEN, call

from fullcast import filememo
from fullcast.quality.verdict import Reason, Verdict
from fullcast.ui import takes_api, voices_api, warmup
from fullcast.ui.server import make_server
from music_builder import mixable, plan_data, write_plan
from take_builder import store

MISHEARD = Verdict(0.5, (Reason("text_mismatch", 0.5),))


@pytest.fixture
def open_page():
    running = []

    def start(project):
        running.append(make_server(project, port=0, token=TOKEN).start())
        return running[-1]

    yield start
    for server in running:
        server.stop()


def get(server, path):
    answer = call(server, path)
    assert answer.status == 200, answer.body
    return answer.json()


def lower(project, boundary):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    assert 'read_up_to = "vol02"' in text
    config.write_text(text.replace('read_up_to = "vol02"', f'read_up_to = "{boundary}"'),
                      encoding="utf-8")  # fmt: skip


def to_listen(server):
    [chapter] = get(server, "/api/volumes/vol01/chapters")["chapters"]
    return chapter["to_listen"]


def test_the_takes_follow_the_records_and_the_lexicon(open_page, tmp_path):
    project = takes_builder.work(tmp_path)
    plan = takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    server = open_page(project)
    assert to_listen(server) == 0
    take = plan.takes[0]
    store(project.root, take.key, text="nothing alike at all", verdict=MISHEARD)
    assert to_listen(server) == 1
    store(project.root, take.key, text=take.original, verdict=MISHEARD)
    assert to_listen(server) == 0  # its words are those expected: accepted as judged now
    # the line is now sent otherwise: this take is no longer the one planned, as stored again
    (project.root / "lexicon.tsv").write_text("heading\theddin\n", encoding="utf-8")
    assert to_listen(server) == 1


def test_a_take_written_elsewhere_costs_no_new_judgement(open_page, tmp_path, monkeypatch):
    project = takes_builder.work(tmp_path)
    plan = takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    take = plan.takes[0]
    store(project.root, take.key, text=take.original, verdict=MISHEARD)
    server = open_page(project)
    assert to_listen(server) == 0
    monkeypatch.setattr(takes_api.Judge, "verdict", lambda *a: 1 / 0)
    store(project.root, "f" * 32, text="a take of another volume")
    assert to_listen(server) == 0


def test_a_volume_to_listen_to_is_judged_once_and_follows_its_files(
    open_page, tmp_path, monkeypatch
):
    project = takes_builder.work(tmp_path)
    plan = takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    take = plan.takes[0]
    store(project.root, take.key, text="nothing alike at all", verdict=MISHEARD)
    server = open_page(project)

    def check():
        [entry] = get(server, "/api/volumes/vol01/to-listen")["entries"]
        [found] = entry["checks"]
        return found

    before = check()
    assert before["words"]["heard_text"] == "nothing alike at all"
    with monkeypatch.context() as patch:
        patch.setattr(takes_api, "take_check", lambda *a: 1 / 0)
        assert check() == before
    store(project.root, take.key, text="something else was heard", verdict=MISHEARD)
    assert check()["words"]["heard_text"] == "something else was heard"
    takes_builder.write_audit(project, "vol01", [
        {"chapter": "01", "key": take.key, "reason": "suspect"}])  # fmt: skip
    assert "suspicion" in check()


def test_the_voices_follow_the_lexicon_and_the_references(open_page, tmp_path):
    project = voices_builder.work(tmp_path)
    server = open_page(project)

    def voice(name):
        found = get(server, "/api/volumes/vol01/voices")["voices"]
        return next(v for v in found if v["name"] == name)

    before = voice("Ilse")
    reference = project.root / voices_builder.VOICES["Ilse"]["refs"]["calm"]
    voices_builder.write_wav(reference, hz=330.0)
    assert voice("Ilse")["revision"] != before["revision"]
    missing = project.root / voices_builder.VOICES["Brann"]["refs"]["calm"]
    missing.unlink()
    assert "ref_file" in [f["code"] for f in voice("Brann")["findings"]]
    # the only line that needs it has nothing left to say
    (project.root / "lexicon.tsv").write_text("Zq never again\t \n", encoding="utf-8")
    assert "ref_file" not in [f["code"] for f in voice("Brann")["findings"]]


def test_the_music_follows_its_files(open_page, project):
    mixable(project, "vol01", ("02",))
    server = open_page(project)

    def cues():
        chapters = get(server, "/api/volumes/vol01/music")["chapters"]
        return next(len(c["cues"]) for c in chapters if c["chapter"] == "02")

    assert cues() == 1
    assert not get(server, "/api/music/library")["tracks"][0]["sung"]
    write_plan(project, plan_data(volume="vol01", chapter="02"), "vol01", "02")
    assert cues() == 0
    sheet(project, "t0001", vocals="sung")
    assert get(server, "/api/music/library")["tracks"][0]["sung"]


@pytest.mark.parametrize("route", ["voices", "chapters", "music"])
def test_a_boundary_lowered_hides_at_once_what_was_kept(open_page, tmp_path, route):
    project = voices_builder.work(tmp_path)
    voices_builder.write_chapter(project, *voices_builder.SEGMENTS, volume="vol02", chapter="01")
    server = open_page(project)
    path = f"/api/volumes/vol02/{route}"
    assert get(server, path)["restricted"] is False
    assert get(server, path)["restricted"] is False  # kept
    lower(project, "vol01")
    answer = call(server, path)
    assert answer.json()["restricted"] is True
    assert not any(word in answer.body.decode("utf-8") for word in voices_builder.SECRETS)


def test_a_boundary_lowered_hides_the_groups_of_the_media(open_page, project):
    media_voices_project(project)
    server = open_page(project)
    [before] = get(server, "/api/media/voices")["dubs"]
    lower(project, "vol01")
    [after] = get(server, "/api/media/voices")["dubs"]
    count = sum(g["media_items"] for g in before["groups"])
    assert sum(g["media_items"] for g in after["groups"]) < count


def test_the_slow_routes_write_nothing(open_page, tmp_path):
    project = voices_builder.work(tmp_path)
    voices_builder.audition_files(project)

    def files():
        return {p: p.stat().st_mtime_ns for p in project.root.rglob("*") if p.is_file()}

    (project.root / "build" / "cache" / "file_hashes.json").unlink(missing_ok=True)
    before = files()
    server = open_page(project)
    for route in ("voices", "chapters", "music"):
        get(server, f"/api/volumes/vol01/{route}")
    assert files() == before


def test_the_warm_up_makes_the_volumes_read_ready_the_one_looked_at_first(
    open_page, tmp_path, monkeypatch
):
    project = voices_builder.work(tmp_path)
    voices_builder.write_chapter(project, *voices_builder.SEGMENTS, volume="vol02", chapter="01")
    server = open_page(project)
    done = []
    monkeypatch.setattr(voices_api, "analysis_of", lambda project, volume: done.append(volume))
    server.app.looked_at = "vol02"
    warmup.warm(server.app, threading.Event())
    assert done == ["vol02", "vol01"]  # never vol03, past the boundary


def test_rules_changed_during_the_warm_up_are_followed(open_page, tmp_path):
    project = takes_builder.work(tmp_path)
    plan = takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    take = plan.takes[0]
    store(project.root, take.key, text=take.original, verdict=MISHEARD)
    server = open_page(project)
    with filememo.keeping():
        *earlier, listening, _voices = warmup.steps(server.app, "vol01")
        for step in earlier:
            step()  # the chapter is planned with the lexicon of before
        (project.root / "lexicon.tsv").write_text("heading\theddin\n", encoding="utf-8")
        listening()
    assert to_listen(server) == 1  # no longer the take planned


def test_settings_or_a_reference_changed_during_an_analysis_are_followed(
    open_page, tmp_path, monkeypatch
):
    project = voices_builder.work(tmp_path)
    server = open_page(project)
    lower(project, "vol01")
    voices_api.analysis_of(project, "vol01")  # the settings of before, the file of now
    assert voices_api._first_stamp(server.app.project, "vol01") != voices_api._memo[
        (str(project.root), "vol01")][0]  # fmt: skip

    reference = project.root / voices_builder.VOICES["Ilse"]["refs"]["calm"]
    analyse = voices_api.analyse

    def overtaken(project, volume):
        found = analyse(project, volume)
        voices_builder.write_wav(reference, hz=330.0)
        return found

    voices_api.forget()
    monkeypatch.setattr(voices_api, "analyse", overtaken)
    before = voices_api.analysis_of(project, "vol01")
    monkeypatch.undo()
    after = voices_api.analysis_of(project, "vol01")
    ident = voices_api.voice_id("Ilse")
    assert after.by_id(ident).revision != before.by_id(ident).revision
