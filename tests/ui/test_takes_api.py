"""The Takes tab's routes: the chapters of a volume, one chapter take by take, what to listen
to, remarks on a take, and a take made again.

The work is made by lot 1 itself (``takes_builder``): chapters planned, their takes stored and
assembled with their extracts to relisten. vol01 is read, vol03 is restricted. Retakes are
started through a stand-in command, never a real production.
"""

from __future__ import annotations

import json
import sys
import threading

import pytest
from takes_builder import (
    BELOW,
    SECRETS,
    TAG_ALONE,
    annotated,
    assembled,
    close,
    read_timeline,
    rewrite_timeline,
    write_audit,
)
from ui_client import TOKEN, call, post_json

from fullcast.assembly.relisten import MARGIN_SECONDS
from fullcast.produce_state import VolumeLock
from fullcast.review.remarks import RemarkLog
from fullcast.ui import jobs, takes_api
from fullcast.ui.server import make_server


@pytest.fixture
def project(tmp_path):
    from takes_builder import work

    return work(tmp_path)


@pytest.fixture
def server(project):
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield running
    finally:
        running.stop()


STAND_IN = """
import sys, time, pathlib
args = sys.argv[1:]
root = pathlib.Path(args[args.index("--project") + 1])
(root / "argv.json").write_text(__import__("json").dumps(args), encoding="utf-8")
wait = root / "stand-in-seconds.txt"
time.sleep(float(wait.read_text()) if wait.exists() else 0.1)
"""


@pytest.fixture
def stand_in(tmp_path, monkeypatch, project):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setattr(jobs, "launcher", lambda: [sys.executable, str(script)])

    def seconds(value):
        (project.root / "stand-in-seconds.txt").write_text(str(value), encoding="utf-8")

    return seconds


def wait_for(predicate, seconds=20.0):
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def get(server, path):
    answer = call(server, path)
    assert answer.status == 200, (path, answer.body[:300])
    return answer.json()


def no_secret(answer):
    text = answer.body.decode("utf-8")
    for secret in SECRETS:
        assert secret not in text, secret
    return text


# -- the chapters -------------------------------------------------------------------------


def test_the_chapters_of_a_volume_are_listed_with_their_state_and_counts(server, project):
    assembled(project, verdicts={"0003": BELOW})
    annotated(project, chapter="02")
    data = get(server, "/api/volumes/vol01/chapters")
    assert data["volume"] == "vol01" and data["restricted"] is False
    first, second = data["chapters"]
    assert first["chapter"] == "01" and first["state"] == "assembled"
    assert first["takes"] == 6 and close(first["seconds"], 10.9)
    assert first["to_listen"] == 2  # the tag cut from its line, the take under the threshold
    assert isinstance(first["version"], int)
    assert second == {"chapter": "02", "state": "not_assembled", "takes": None,
                      "seconds": None, "to_listen": None, "version": None,
                      "revision": None, "whole": None}  # fmt: skip


def test_an_unknown_volume_or_chapter_is_not_found(server, project):
    assembled(project)
    assert call(server, "/api/volumes/vol09/chapters").status == 404
    assert call(server, "/api/volumes/vol09/chapters").json() == {"error": "unknown_volume"}
    for chapter in ("07", "1x", "00001", "..", "%2E%2E"):
        answer = call(server, f"/api/volumes/vol01/chapters/{chapter}")
        assert answer.status == 404, chapter
    assert call(server, "/api/volumes/vol01/chapters/07").json() == {"error": "unknown_chapter"}


def test_a_chapter_gives_each_take_its_place_text_voice_emotion_verdict_tries(server, project):
    assembled(project, verdicts={"0003": BELOW}, attempts={"0003": 4})
    data = get(server, "/api/volumes/vol01/chapters/01")
    timeline = read_timeline(project)
    assert data["state"] == "assembled" and close(data["seconds"], timeline["seconds"])
    assert data["audio"].startswith("/media/")
    takes = data["takes"]
    assert [t["segments"] for t in takes] == [e["segment_ids"] for e in timeline["takes"]]
    for take, entry in zip(takes, timeline["takes"], strict=True):
        assert close(take["start"], entry["start"]) and close(take["end"], entry["end"])
        assert close(take["pause"], entry["pause"])
    first, _, late, said, _, wait = takes
    assert first["text"] == "Zq orchard heading." and first["voice"] == "narrator"
    assert first["emotion"] == "calm" and first["verdict"] == {"accepted": True, "score": 1.0,
                                                               "reasons": []}  # fmt: skip
    assert late["voice"] == "Ilse" and late["tries"] == 4
    assert late["verdict"] == {"accepted": False, "score": 0.5, "reasons": ["cut_end"]}
    assert late["listen"] == ["below_threshold"]
    assert said["tag"] is True and said["listen"] == ["tag"]
    assert wait["voice"] == "Brann" and wait["emotion"] == "anger" and wait["nuance"] == "Zq dry"
    assert first["remarks"] == [] and first["part"] is None


def test_the_chapter_file_is_served_in_parts_for_the_player_to_seek(server, project):
    assembled(project)
    url = get(server, "/api/volumes/vol01/chapters/01")["audio"]
    part = call(server, url, token=None, headers={"Range": "bytes=0-99"})
    assert part.status == 206 and part.header("Content-Type") == "audio/wav"
    assert part.header("Content-Range").startswith("bytes 0-99/")


def test_a_chapter_not_assembled_yet_is_said_and_has_no_take(server, project):
    annotated(project, chapter="02")
    data = get(server, "/api/volumes/vol01/chapters/02")
    assert data["state"] == "not_assembled" and data["takes"] == [] and data["audio"] is None


def test_a_chapter_whose_audio_and_timeline_do_not_match_is_said(server, project):
    assembled(project)
    audio = project.root / "build" / "chapters" / "vol01" / "01.wav"
    audio.write_bytes(audio.read_bytes() + b"\0\0\0\0")  # an assembly interrupted
    data = get(server, "/api/volumes/vol01/chapters/01")
    assert data["state"] == "unmatched" and data["takes"] == [] and data["audio"] is None
    listed = get(server, "/api/volumes/vol01/chapters")["chapters"][0]
    assert listed["state"] == "unmatched" and listed["takes"] is None


def test_a_restricted_volume_shows_its_chapters_and_counts_only(server, project):
    assembled(project, volume="vol03", verdicts={"0003": BELOW})
    write_audit(project, "vol03", [{"chapter": "01", "key": "x", "voice": "Ilse",
                                    "reason": "tag_alone", "segment_ids": ["0004"]}])  # fmt: skip
    answer = call(server, "/api/volumes/vol03/chapters")
    no_secret(answer)
    assert answer.json()["restricted"] is True
    assert answer.json()["chapters"][0]["takes"] == 6
    answer = call(server, "/api/volumes/vol03/chapters/01")
    assert answer.status == 200
    no_secret(answer)
    data = answer.json()
    assert data == {"chapter": "01", "state": "assembled", "count": 6,
                    "seconds": data["seconds"], "to_listen": 2, "below": 1,
                    "version": data["version"], "revision": data["revision"],
                    "volume": "vol03", "restricted": True}  # fmt: skip
    assert isinstance(data["revision"], int)
    answer = call(server, "/api/volumes/vol03/to-listen")
    assert answer.status == 200
    no_secret(answer)
    data = answer.json()
    assert data["count"] == 2 and data["restricted"] is True
    assert data["chapters"] == [{"chapter": "01", "count": 2, "whole": True,
                                 "reasons": {"tag": 1, "below_threshold": 1}}]  # fmt: skip


# -- to listen ----------------------------------------------------------------------------


def test_the_three_lists_to_listen_are_one_each_take_once_with_why(server, project):
    plan = assembled(project, verdicts={"0003": BELOW, "0004": BELOW, "0006": TAG_ALONE})
    keys = [take.key for take in plan]
    # the audit names the take of 0006 too (a tag spoken alone): one entry, not two
    write_audit(project, "vol01", [{"chapter": "01", "key": keys[5], "voice": "Brann",
                                    "reason": "tag_alone", "segment_ids": ["0006"]}])  # fmt: skip
    data = get(server, "/api/volumes/vol01/to-listen")
    assert data["audit"] == "ok"
    entries = data["entries"]
    taken = [i for entry in entries for i in entry["takes"]]
    assert sorted(taken) == [2, 3, 5] and len(taken) == len(set(taken))
    by_take = {i: entry for entry in entries for i in entry["takes"]}
    # 0003 and 0004 are neighbours: lot 1 made one extract of them, kept as one entry
    assert by_take[2] is by_take[3] or by_take[2] == by_take[3]
    assert sorted(by_take[3]["reasons"]) == ["below_threshold", "tag"]
    assert by_take[5]["reasons"] == ["tag_alone"]
    assert by_take[5]["text"] == '"Then we Zq wait,"' and by_take[5]["voice"] == "Brann"
    assert data["count"] == 3 and len(entries) == 2  # takes to listen to, in two places
    assert data["chapters"] == [{"chapter": "01", "whole": True}]


def test_a_take_to_listen_plays_in_context(server, project):
    assembled(project, verdicts={"0006": TAG_ALONE})
    timeline = read_timeline(project)["takes"]
    data = get(server, "/api/volumes/vol01/to-listen")
    extract = next(e for e in data["entries"] if "tag" in e["reasons"])
    # lot 1's own extract, played whole
    assert extract["extract"] is True and extract["region"] is None
    assert extract["audio"].startswith("/media/")
    sound = call(server, extract["audio"], token=None)
    assert sound.status == 200 and sound.body.startswith(b"RIFF")
    alone = next(e for e in data["entries"] if e["reasons"] == ["tag_alone"])
    # no extract: a region of the chapter, with lot 1's margins (from the end of the take
    # before to the start of the next, one second more on both sides)
    assert alone["extract"] is False
    assert alone["audio"] == get(server, "/api/volumes/vol01/chapters/01")["audio"]
    before, last = timeline[4], timeline[5]
    assert close(alone["region"]["start"], max(0.0, before["end"] - MARGIN_SECONDS))
    assert close(alone["region"]["end"], last["end"])  # the chapter ends there
    assert close(alone["start"], alone["region"]["start"])


def test_no_audit_yet_still_lists_what_the_takes_say(server, project):
    assembled(project, verdicts={"0006": TAG_ALONE})
    data = get(server, "/api/volumes/vol01/to-listen")
    assert data["audit"] == "none"
    assert any(e["reasons"] == ["tag_alone"] for e in data["entries"])


def test_the_places_of_one_chapter_only(server, project):
    assembled(project, verdicts={"0003": BELOW})
    assembled(project, chapter="02", verdicts={"0003": BELOW})
    both = get(server, "/api/volumes/vol01/to-listen")
    one = get(server, "/api/volumes/vol01/to-listen?chapter=02")
    assert {e["chapter"] for e in both["entries"]} == {"01", "02"}
    assert one["entries"] and one["count"] == both["count"]
    assert [{**e, "audio": None} for e in one["entries"]] == [
        {**e, "audio": None} for e in both["entries"] if e["chapter"] == "02"]  # fmt: skip
    answer = call(server, "/api/volumes/vol01/to-listen?chapter=09")
    assert answer.status == 404 and answer.json()["error"] == "unknown_chapter"


def test_a_chapter_not_assembled_has_nothing_to_listen_yet(server, project):
    annotated(project, chapter="02")
    data = get(server, "/api/volumes/vol01/to-listen")
    assert data["entries"] == [] and data["count"] == 0


# -- remarks ------------------------------------------------------------------------------


def remark(server, body, volume="vol01"):
    return post_json(server, "/api/remarks", {"volume": volume, **body})


def test_a_remark_is_appended_to_the_log_and_shown_beside_its_take(server, project):
    assembled(project)
    answer = remark(server, {"chapter": "01", "segment": "0003", "text": "Too <b>fast</b>."})
    assert answer.status == 201, answer.body
    rid = answer.json()["id"]
    (kept,) = RemarkLog(project).pending()
    assert kept["id"] == rid and kept["volume"] == "vol01" and kept["chapter"] == "01"
    assert kept["segment_id"] == "0003" and kept["text"] == "Too <b>fast</b>."
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert [r["text"] for r in takes[2]["remarks"]] == ["Too <b>fast</b>."]
    assert takes[2]["remarks"][0]["done"] is False
    assert all(not t["remarks"] for i, t in enumerate(takes) if i != 2)
    RemarkLog(project).mark_done(rid)
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert takes[2]["remarks"][0]["done"] is True


def test_a_remark_holding_a_unicode_line_separator_is_kept_and_read_back(server, project,
                                                                       capsys):  # fmt: skip
    """U+2028, U+2029 and U+0085 are text, not line ends: taken by the route, kept by the
    log through a later remark, shown beside the take, and given to the AI by the command."""
    from fullcast import cli

    assembled(project)
    texts = ["plain", "line one\u2028line two", "x\x85y", "a\u2029b"]
    for text in [*texts, "later"]:
        answer = remark(server, {"chapter": "01", "segment": "0003", "text": text})
        assert answer.status == 201, answer.body
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert [r["text"] for r in takes[2]["remarks"]] == [*texts, "later"]
    assert cli.main(["remarks", "list", "--json", "--project", str(project.root)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [r["text"] for r in listed] == [*texts, "later"]


BAD_REMARKS = [
    ("no text", {"chapter": "01", "segment": "0003", "text": "   "}, 400, "bad_remark"),
    ("text too long", {"chapter": "01", "segment": "0003", "text": "x" * 10_001}, 400,
     "bad_remark"),
    ("text not a string", {"chapter": "01", "segment": "0003", "text": ["x"]}, 400, "bad_body"),
    ("a control character", {"chapter": "01", "segment": "0003", "text": "a\x00b"}, 400,
     "bad_remark"),
    ("unknown key", {"chapter": "01", "segment": "0003", "text": "x", "other": 3}, 400,
     "bad_body"),
    ("a take not a string", {"chapter": "01", "segment": "0003", "text": "x", "take": 3}, 400,
     "bad_body"),
    ("a take of no line", {"chapter": "01", "segment": "0003", "text": "x", "take": "f" * 16},
     404, "unknown_take"),
    ("no segment", {"chapter": "01", "text": "x"}, 400, "bad_body"),
    ("a segment of no take", {"chapter": "01", "segment": "0099", "text": "x"}, 404,
     "unknown_take"),
    ("a segment shaped otherwise", {"chapter": "01", "segment": "../x", "text": "x"}, 404,
     "unknown_take"),
    ("an unknown chapter", {"chapter": "07", "segment": "0003", "text": "x"}, 404,
     "unknown_chapter"),
    ("a chapter not assembled", {"chapter": "02", "segment": "0003", "text": "x"}, 409,
     "not_assembled"),
    ("a chapter not digits", {"chapter": "01/..", "segment": "0003", "text": "x"}, 404,
     "unknown_chapter"),
    ("arabic-indic digits", {"chapter": "\u0660\u0661", "segment": "0003", "text": "x"}, 404,
     "unknown_chapter"),
]  # fmt: skip


@pytest.mark.parametrize("name, body, status, code", BAD_REMARKS, ids=[b[0] for b in BAD_REMARKS])
def test_a_remark_is_checked_against_the_timeline(server, project, name, body, status, code):
    assembled(project)
    annotated(project, chapter="02")
    answer = remark(server, body)
    assert (answer.status, answer.json()) == (status, {"error": code}), name
    assert RemarkLog(project).pending() == []


def test_a_remark_names_a_volume_of_the_work(server, project):
    assembled(project)
    for volume in ("vol09", "x", 3, None):
        body = {"volume": volume, "chapter": "01", "segment": "0003", "text": "x"}
        answer = post_json(server, "/api/remarks", body)
        assert answer.status in (400, 404), volume
    assert post_json(server, "/api/remarks", ["x"]).status == 400


def test_a_remark_on_a_restricted_volume_is_refused(server, project):
    assembled(project, volume="vol03")
    answer = remark(server, {"chapter": "01", "segment": "0003", "text": "x"}, volume="vol03")
    assert (answer.status, answer.json()) == (403, {"error": "restricted_volume"})
    assert RemarkLog(project).pending() == []


# -- making a take again ------------------------------------------------------------------


def retake(server, body, volume="vol01"):
    return post_json(server, f"/api/volumes/{volume}/retake", body)


def test_a_retake_starts_the_production_with_the_take_named(server, project, stand_in):
    assembled(project)
    answer = retake(server, {"chapter": "01", "segment": "0003"})
    assert answer.status == 202, answer.body
    assert answer.json() == {"started": True, "volume": "vol01", "restricted": False}
    argv = project.root / "argv.json"
    assert wait_for(argv.exists)
    # C/I-1: that take and its chapter only (a partial run: no other chapter, no book, no
    # copy to the library), and no automatic retake that could replace the owner's take
    assert json.loads(argv.read_text("utf-8")) == [
        "produce", "vol01", "--retake", "01/0003", "--chapters", "01", "--no-auto-retakes",
        "--project", str(project.root)]  # fmt: skip
    # the Follow-up tab shows it as the volume's production
    assert wait_for(lambda: get(server, "/api/volumes/vol01")["job"] is not None)


def test_the_retakes_confirmation_counts_the_other_takes_of_the_chapter_waiting_to_be_made(
    server, project
):
    """The page's retake also makes the chapter's takes whose plan changed since it was
    assembled: the confirmation says how many, before anything starts (corrective round)."""
    import dataclasses

    from takes_builder import SEGMENTS

    from plan_builder import write_chapter

    assembled(project)
    path = "/api/volumes/vol01/chapters/01/retake?segment=0003"
    assert get(server, path) == {"waiting": 0, "volume": "vol01", "restricted": False}
    changed = [dataclasses.replace(s, text="Zq another night fell.") if s.id == "0005" else s
               for s in SEGMENTS]  # fmt: skip
    write_chapter(project, *changed, volume="vol01", chapter="01")
    assert get(server, path)["waiting"] == 1
    # the take named is not counted: it is made again anyway
    assert get(server, "/api/volumes/vol01/chapters/01/retake?segment=0005")["waiting"] == 0
    assembled(project, volume="vol03")
    answer = call(server, "/api/volumes/vol03/chapters/01/retake?segment=0003")
    assert (answer.status, answer.json()) == (403, {"error": "restricted_volume"})
    assert call(server, "/api/volumes/vol01/chapters/01/retake?segment=9999").status == 404
    assert call(server, "/api/volumes/vol01/chapters/01/retake").status == 404


def test_a_retake_may_name_any_segment_of_a_take(server, project, stand_in):
    from fullcast.annotation.model import Segment

    merged = (Segment("0001", 0, "narr", "Zq one.", voice="narrator", family="calm"),
              Segment("0002", 0, "narr", "Zq two.", voice="narrator", family="calm"))  # fmt: skip
    plan = assembled(project, segments=merged)
    assert [t.segment_ids for t in plan] == [("0001", "0002")]  # merged into one take
    assert retake(server, {"chapter": "01", "segment": "0002"}).status == 202


def test_a_retake_is_refused_while_a_production_of_the_volume_runs(server, project, stand_in):
    assembled(project)
    stand_in(3.0)
    assert post_json(server, "/api/volumes/vol01/produce", {}).status == 202
    again = retake(server, {"chapter": "01", "segment": "0003"})
    assert (again.status, again.json()) == (409, {"error": "already_running"})


def test_a_retake_is_refused_while_the_volume_lock_is_held(server, project, stand_in):
    assembled(project)
    held = threading.Event()
    release = threading.Event()

    def hold():
        with VolumeLock(project.root, "vol01").held(project, lambda _: None):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(10)
        answer = retake(server, {"chapter": "01", "segment": "0003"})
        assert answer.status == 409 and answer.json()["error"] == "already_running"
        assert not (project.root / "argv.json").exists()
    finally:
        release.set()
        thread.join(10)


def test_a_leftover_pause_does_not_stall_a_retake(server, project, stand_in):
    from fullcast.events import read_control, write_control

    assembled(project)
    write_control(project, "pause")
    assert retake(server, {"chapter": "01", "segment": "0003"}).status == 202
    assert read_control(project) == "run"


BAD_RETAKES = [
    ("empty", {}, 400, "bad_body"),
    ("unknown key", {"chapter": "01", "segment": "0003", "until": "m4b"}, 400, "bad_body"),
    ("not strings", {"chapter": 1, "segment": 3}, 400, "bad_body"),
    ("an option in the segment", {"chapter": "01", "segment": "0003 --until m4b"}, 404,
     "unknown_take"),
    ("a second retake in the segment", {"chapter": "01", "segment": "0003/02/0004"}, 404,
     "unknown_take"),
    ("an option in the chapter", {"chapter": "--until", "segment": "0003"}, 404,
     "unknown_chapter"),
    ("a path", {"chapter": "../01", "segment": "0003"}, 404, "unknown_chapter"),
    ("a segment of no take", {"chapter": "01", "segment": "0099"}, 404, "unknown_take"),
    ("a chapter not assembled", {"chapter": "02", "segment": "0003"}, 409, "not_assembled"),
    ("full-width digits", {"chapter": "01", "segment": "\uff10\uff10\uff10\uff13"}, 404,
     "unknown_take"),
]  # fmt: skip


@pytest.mark.parametrize("name, body, status, code", BAD_RETAKES, ids=[b[0] for b in BAD_RETAKES])
def test_a_retake_names_a_take_of_the_timeline_only(server, project, stand_in, name, body,
                                                    status, code):  # fmt: skip
    assembled(project)
    annotated(project, chapter="02")
    answer = retake(server, body)
    assert (answer.status, answer.json()) == (status, {"error": code}), name
    assert not (project.root / "argv.json").exists()


def test_a_retake_on_a_restricted_volume_is_refused(server, project, stand_in):
    assembled(project, volume="vol03")
    answer = retake(server, {"chapter": "01", "segment": "0003"}, volume="vol03")
    assert (answer.status, answer.json()) == (403, {"error": "restricted_volume"})
    assert not (project.root / "argv.json").exists()


def test_produce_takes_a_volume_a_retake_or_no_automatic_retakes():
    from fullcast.ui.follow import _check_produce

    class Work:
        def volumes(self):
            return ["vol01"]

    _check_produce(Work(), ["vol01"])
    _check_produce(Work(), ["vol01", "--no-auto-retakes"])  # the copy to the library
    _check_produce(Work(), ["vol01", "--retake", "01/0003", "--chapters", "01",
                            "--no-auto-retakes"])  # fmt: skip
    _check_produce(Work(), ["vol01", "--retake", "01/0003b", "--chapters", "01",
                            "--no-auto-retakes"])  # fmt: skip
    for args in (["vol01", "--retake"],
                 ["vol01", "--retake", "01"], ["vol01", "--until", "m4b"],
                 ["vol01", "--retake", "01/0003", "--chapters", "01"],  # automatic retakes
                 ["vol01", "--retake", "01/0003"],  # a retake is never the whole chain
                 ["vol01", "--retake", "01/0003", "--chapters", "02"],  # another chapter
                 ["vol01", "--retake", "01/0003", "--chapters", "01,02"],
                 ["vol01", "--chapters", "01"],
                 ["vol01", "--no-auto-retakes", "--chapters", "01"],
                 ["vol01", "--chapters", "01", "--no-auto-retakes"],
                 ["vol01", "--no-auto-retakes", "--no-auto-retakes"],
                 ["vol02", "--no-auto-retakes"], ["--no-auto-retakes"],
                 ["vol01", "--retake", "01/0003", "--retake", "01/0004"],
                 ["vol01", "--retake", "01/0003 --until m4b"], ["vol02"], []):  # fmt: skip
        with pytest.raises(ValueError):
            _check_produce(Work(), args)


# -- the server's rules, the strings ------------------------------------------------------


def test_the_routes_keep_the_servers_checks(server, project):
    assembled(project)
    routes = (("GET", "/api/volumes/vol01/chapters"), ("GET", "/api/volumes/vol01/chapters/01"),
              ("GET", "/api/volumes/vol01/to-listen"), ("POST", "/api/remarks"),
              ("POST", "/api/volumes/vol01/retake"))  # fmt: skip
    for method, path in routes:
        body = b"{}" if method != "GET" else None
        json_type = {"Content-Type": "application/json"}
        assert call(server, path, method, token=None, body=body, headers=json_type).status == 401
        foreign = {**json_type, "Origin": "http://evil.example"}
        assert call(server, path, method, body=body, headers=foreign).status == 403
        if method == "POST":
            plain = {"Content-Type": "text/plain"}
            assert call(server, path, method, body=body, headers=plain).status == 415
            assert call(server, path).status == 405


def test_each_refusal_has_a_sentence():
    from fullcast.ui.server import static_files

    text = static_files()["strings.js"].decode()
    body = text.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    table = json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))
    for language in ("en", "fr"):
        for code in takes_api.ERROR_CODES:
            assert f"error.{code}" in table[language], (language, code)
        for reason in takes_api.LISTEN_REASONS:
            assert f"takes.reason.{reason}" in table[language], (language, reason)


# -- done when ----------------------------------------------------------------------------


def test_a_take_is_found_annotated_and_sent_to_a_retake_through_the_api(server, project,
                                                                        stand_in):  # fmt: skip
    assembled(project, verdicts={"0006": BELOW})
    # found: the list of what to listen to names it, with its place in the chapter
    entries = get(server, "/api/volumes/vol01/to-listen")["entries"]
    entry = next(e for e in entries if "below_threshold" in e["reasons"])
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    # lot 1 heard it with the speech tag before it: one extract, each take with its own why
    index = next(i for i in entry["takes"] if "below_threshold" in takes[i]["listen"])
    take = takes[index]
    assert take["verdict"]["accepted"] is False and take["text"] == '"Then we Zq wait,"'
    # annotated
    first = take["segments"][0]
    answer = remark(server, {"chapter": "01", "segment": first, "text": "Mumbled."})
    assert answer.status == 201
    again = get(server, "/api/volumes/vol01/chapters/01")["takes"][index]
    assert [r["text"] for r in again["remarks"]] == ["Mumbled."]
    # sent to a retake
    assert retake(server, {"chapter": "01", "segment": first}).status == 202
    assert wait_for((project.root / "argv.json").exists)
    argv = json.loads((project.root / "argv.json").read_text("utf-8"))
    assert argv[:4] == ["produce", "vol01", "--retake", f"01/{first}"]


# -- fix round 1 --------------------------------------------------------------------------


def test_an_entry_to_listen_gives_the_start_of_the_take_it_leads_to(server, project):
    assembled(project, verdicts={"0003": BELOW})
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    for entry in get(server, "/api/volumes/vol01/to-listen")["entries"]:
        assert close(entry["at"], takes[entry["takes"][0]]["start"])
        assert entry["start"] <= entry["at"]  # the context starts before it


def test_the_follow_up_knows_its_last_run_was_a_retake(server, project, stand_in):
    assembled(project)
    assert retake(server, {"chapter": "01", "segment": "0003"}).status == 202
    assert wait_for(lambda: get(server, "/api/volumes/vol01")["job"]["running"] is False)
    assert get(server, "/api/volumes/vol01")["job"]["retake"] is True
    assert post_json(server, "/api/volumes/vol01/produce", {}).status == 202
    assert get(server, "/api/volumes/vol01")["job"]["retake"] is False


def test_a_chapter_assembled_again_gets_a_new_sound_address(server, project):
    from takes_builder import store, tone

    from fullcast.assembly.chapter import assemble_chapter
    from fullcast.engine.plan import build_plan

    assembled(project)
    before = get(server, "/api/volumes/vol01/chapters/01")
    plan = build_plan(project, "vol01", "01")
    store(project.root, plan.takes[2].key, tone(1.5))  # a take made again, longer
    assemble_chapter(plan, project.root)
    after = get(server, "/api/volumes/vol01/chapters/01")
    assert after["version"] != before["version"] and after["audio"] != before["audio"]
    stale = call(server, before["audio"], token=None, headers={"Range": "bytes=0-99"})
    assert stale.status == 404  # never the new bytes under the old address
    assert call(server, after["audio"], token=None, headers={"Range": "bytes=0-99"}).status == 206
    entries = get(server, "/api/volumes/vol01/to-listen")["entries"]
    assert all(call(server, e["audio"], token=None, headers={"Range": "bytes=0-9"}).status == 206
               for e in entries)  # fmt: skip


def test_the_chapter_list_does_not_read_every_record_at_each_poll(server, project, monkeypatch):
    assembled(project, verdicts={"0003": BELOW})
    get(server, "/api/volumes/vol01/chapters")
    calls = []
    original = takes_api.find_listen
    monkeypatch.setattr(takes_api, "find_listen", lambda *a: calls.append(1) or original(*a))
    get(server, "/api/volumes/vol01/chapters")
    assert calls == []  # nothing changed: kept
    from takes_builder import record_path

    path = record_path(project, read_timeline(project)["takes"][0]["key"])
    data = json.loads(path.read_text("utf-8"))
    data["verdict"]["score"] = 0.2
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data), "utf-8")
    import os

    os.replace(part, path)  # as lot 1 writes a record
    assert get(server, "/api/volumes/vol01/chapters")["chapters"][0]["to_listen"] == 3
    assert calls == [1]


def test_a_record_changed_without_an_assembly_changes_the_chapters_revision(server, project):
    """The chapter's ``version`` says it was assembled again (the player reloads); its
    ``revision`` says that what is shown of it changed (a verdict, an extract, the
    annotation): the page fetches it again without reloading the player."""
    import os

    from takes_builder import record_path

    assembled(project)
    before = get(server, "/api/volumes/vol01/chapters")["chapters"][0]
    path = record_path(project, read_timeline(project)["takes"][0]["key"])
    data = json.loads(path.read_text("utf-8"))
    data["verdict"]["score"] = 0.2
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data), "utf-8")
    os.replace(part, path)
    after = get(server, "/api/volumes/vol01/chapters")["chapters"][0]
    assert after["version"] == before["version"] and after["revision"] != before["revision"]
    chapter = get(server, "/api/volumes/vol01/chapters/01")
    assert chapter["revision"] == after["revision"]
    assert chapter["takes"][0]["verdict"]["accepted"] is False


# -- a remark knows its take (C/I-5, C/M-1, C/M-2) ---------------------------------------------


def cut_second_take(project):
    """Take 2 (segment 0002) cut in two parts, as lot 1 writes a line too long for one take:
    two takes of the same segments, one after the other. Returns the two parts' keys."""
    data = read_timeline(project)
    first = data["takes"][1]
    middle = (first["start_sample"] + first["end_sample"]) // 2
    one = {**first, "end_sample": middle, "key": "a1" * 8}
    two = {**first, "start_sample": middle, "key": "b2" * 8, "mark": "beef"}
    data["takes"][1:2] = [one, two]
    rewrite_timeline(project, data)
    return one["key"], two["key"]


def test_a_remark_records_the_take_it_is_about_even_a_second_part(server, project):
    assembled(project)
    _, second = cut_second_take(project)
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert takes[2]["key"] == second and takes[2]["part"] == [2, 2]
    answer = remark(server, {"chapter": "01", "segment": "0002", "take": second,
                             "text": "The end is cut."})  # fmt: skip
    assert answer.status == 201, answer.body
    (kept,) = RemarkLog(project).pending()
    assert kept["take"] == second and kept["mark"] == "beef" and kept["part"] == 2
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    # on the part it was left on, never on the first part of the line
    assert [r["text"] for r in takes[2]["remarks"]] == ["The end is cut."]
    assert takes[1]["remarks"] == [] and takes[2]["remarks"][0]["changed"] is False


def test_a_take_that_is_not_the_segments_own_is_refused(server, project):
    assembled(project)
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    answer = remark(server, {"chapter": "01", "segment": "0003", "take": takes[0]["key"],
                             "text": "x"})  # fmt: skip
    assert (answer.status, answer.json()) == (404, {"error": "unknown_take"})


def test_a_remark_on_a_take_made_again_since_says_so_on_the_page_and_to_the_ai(
    server, project, capsys
):
    from fullcast import cli

    assembled(project)
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert remark(server, {"chapter": "01", "segment": "0003", "take": takes[2]["key"],
                           "text": "Mumbled."}).status == 201  # fmt: skip
    # an old line of the log, written before remarks named their take: still shown and listed
    log = RemarkLog(project)
    old = {
        "id": "20261201-000000-000000",
        "at": "2026-12-01T00:00:00+00:00",
        "volume": "vol01",
        "chapter": "01",
        "segment_id": "0005",
        "text": "Older.",
    }
    log.path.write_text(log.path.read_text("utf-8") + json.dumps(old) + "\n", "utf-8")
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    assert "made again since" not in capsys.readouterr().out
    # the take is made again (a retake from the page): another key in the timeline
    data = read_timeline(project)
    data["takes"][2]["key"] = "c3" * 8
    rewrite_timeline(project, data)
    takes = get(server, "/api/volumes/vol01/chapters/01")["takes"]
    assert [(r["text"], r["changed"]) for r in takes[2]["remarks"]] == [("Mumbled.", True)]
    assert [(r["text"], r["changed"]) for r in takes[4]["remarks"]] == [("Older.", False)]
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "Mumbled." in x)
    assert "the take was made again since this remark" in line
    assert "made again since" not in next(x for x in out.splitlines() if "Older." in x)
    assert cli.main(["remarks", "list", "--json", "--project", str(project.root)]) == 0
    rows = {r["text"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["Mumbled."]["take_changed"] is True and rows["Older."]["take_changed"] is None


def test_a_remark_whose_segment_no_longer_starts_a_take_is_listed_apart(server, project):
    assembled(project)
    assert remark(server, {"chapter": "01", "segment": "0004", "text": "Tag."}).status == 201
    data = read_timeline(project)
    data["takes"] = [t for t in data["takes"] if "0004" not in t["segment_ids"]]
    rewrite_timeline(project, data)
    chapter = get(server, "/api/volumes/vol01/chapters/01")
    assert all(not t["remarks"] for t in chapter["takes"])
    assert [(r["text"], r["segment"]) for r in chapter["other_remarks"]] == [("Tag.", "0004")]


def test_remarks_list_skips_a_line_without_a_volume(project, capsys):
    """C/M-8: a hand-edited line such as {"id": "x"} never ends the command."""
    from fullcast import cli

    log = RemarkLog(project)
    log.path.parent.mkdir(parents=True, exist_ok=True)
    log.path.write_text('{"id": "x"}\n{"id": "y", "volume": 3}\n', encoding="utf-8")
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    assert "no remark pending" in capsys.readouterr().out


def test_the_chapters_are_lot_1s_kept_and_annotated_ones(server, project):
    """The Takes tab lists what every step of lot 1 reads (``text.chapters.volume_chapters``):
    an annotated chapter that ``chapters.toml`` does not keep is not there, nor its sound."""
    assembled(project)
    assembled(project, chapter="02")
    (project.text_dir / "vol01").mkdir(parents=True, exist_ok=True)
    (project.text_dir / "vol01" / "chapters.toml").write_text(
        '[[section]]\nnumber="01"\nfile="01.txt"\nkept=true\n'
        '[[section]]\nnumber="02"\nfile="02.txt"\nkept=false\n',
        encoding="utf-8",
    )
    listed = get(server, "/api/volumes/vol01/chapters")["chapters"]
    assert [c["chapter"] for c in listed] == ["01"]
    assert call(server, "/api/volumes/vol01/chapters/02").status == 404
    assert {e["chapter"] for e in get(server, "/api/volumes/vol01/to-listen")["entries"]} <= {"01"}


def test_remarks_of_a_chapter_that_left_the_list_are_still_shown(server, project):
    """Corrective round (C N-3): a remark is never hidden. Remarks on a chapter that
    ``chapters.toml`` no longer keeps are listed under the volume, apart; those of a chapter
    listed but no longer assembled are listed apart under that chapter."""
    assembled(project)
    assembled(project, chapter="02")
    for chapter in ("01", "02"):
        body = {"chapter": chapter, "segment": "0003", "text": f"Zq remark {chapter}."}
        assert remark(server, body).status == 201
    (project.text_dir / "vol01").mkdir(parents=True, exist_ok=True)
    (project.text_dir / "vol01" / "chapters.toml").write_text(
        '[[section]]\nnumber="01"\nfile="01.txt"\nkept=true\n'
        '[[section]]\nnumber="02"\nfile="02.txt"\nkept=false\n',
        encoding="utf-8",
    )
    listed = get(server, "/api/volumes/vol01/chapters")
    assert [c["chapter"] for c in listed["chapters"]] == ["01"]
    (elsewhere,) = listed["elsewhere_remarks"]
    assert (elsewhere["chapter"], elsewhere["segment"], elsewhere["text"]) == (
        "02", "0003", "Zq remark 02.")  # fmt: skip
    # chapter 01 no longer assembled: its remark is still shown, apart
    from fullcast.assembly.chapter import chapter_path

    chapter_path(project.root, "vol01", "01").unlink()
    data = get(server, "/api/volumes/vol01/chapters/01")
    assert [r["text"] for r in data["other_remarks"]] == ["Zq remark 01."]
    # past the boundary: counts only, no remark
    assembled(project, volume="vol03")
    assert "elsewhere_remarks" not in get(server, "/api/volumes/vol03/chapters")


def _heard(project, key, words, verdict):
    """The record of take ``key`` written again with ``words`` heard (word, probability)."""
    from fullcast.engine import cache
    from fullcast.quality.transcript import Transcript, Word, write_take_record

    heard = tuple(Word(w, i * 0.3, i * 0.3 + 0.25, p) for i, (w, p) in enumerate(words))
    transcript = Transcript(" ".join(w for w, _ in words), "en", heard)
    write_take_record(cache.take_audio(project.root, key), transcript, verdict, 3)


def test_a_take_to_listen_shows_the_words_heard_its_score_reasons_and_tries(server, project):
    from fullcast.quality.verdict import Reason, Verdict

    plan = assembled(project)
    below = Verdict(0.6, (Reason("text_mismatch", 0.6), Reason("start_missing", 0.42)))
    _heard(project, list(plan)[4].key, [("Zq", 0.9), ("knight", 0.3), ("fell", 0.9), ("over", 0.9),
                                  ("hill.", 0.9)], below)  # fmt: skip
    data = get(server, "/api/volumes/vol01/to-listen")
    entry = next(e for e in data["entries"] if e["takes"] == [4])
    (check,) = entry["checks"]
    assert check["index"] == 4 and check["score"] == 0.6 and check["threshold"] == 0.9
    assert check["tries"] == 3 and check["accepted"] is False
    assert check["reasons"] == [
        {"code": "text_mismatch", "value": 0.6, "unit": "ratio"},
        {"code": "start_missing", "value": 0.42, "unit": "ratio"},
    ]
    words = check["words"]
    assert words["heard_text"] == "Zq knight fell over hill."
    assert [w["text"] for w in words["expected"]] == ["Zq", "night", "fell", "over", "the",
                                                      "hill."]  # fmt: skip
    assert words["expected"][1]["marks"] == ["replaced"]
    assert words["expected"][4]["marks"] == ["missing"]
    assert words["heard"][1] == {"text": "knight", "marks": ["replaced"], "probability": 0.3}
    assert check["book"] == "Zq night fell over the hill."
    assert words["runs"] == [{"op": "replaced", "expected": [1, 2], "heard": [1, 2]},
                             {"op": "missing", "expected": [4, 5], "heard": [4, 4]}]  # fmt: skip


def test_the_words_of_a_restricted_volume_never_leave_the_server(server, project):
    from fullcast.quality.verdict import Reason, Verdict

    plan = assembled(project, volume="vol03")
    _heard(project, list(plan)[4].key, [("Zq", 0.9), ("knight", 0.3), ("fell", 0.9)],
           Verdict(0.5, (Reason("end_missing", 2.0),)))  # fmt: skip
    answer = call(server, "/api/volumes/vol03/to-listen")
    assert answer.status == 200 and answer.json()["count"] >= 1
    text = no_secret(answer)
    for word in ("knight", "checks", "heard", "expected", "night"):
        assert word not in text, word


# -- the volume's most suspect takes by sound ---------------------------------------------


def hissing():
    from fullcast.quality.verdict import Reason, Verdict

    return Verdict(0.95, (Reason("hiss", 0.5),))


def test_the_audits_suspect_takes_are_offered_with_their_suspicion(server, project):
    from fullcast import cli

    plan = assembled(project, verdicts={"0002": hissing()})
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    index = project.root / "build" / "relisten" / "vol01" / "01" / "relisten.json"
    written = json.loads(index.read_text("utf-8"))
    listed = get(server, "/api/volumes/vol01/chapters")["chapters"]
    assert listed[0]["whole"] is written["whole_chapter"]
    kinds = [e["kinds"] for e in written["extracts"]]
    assert any("suspect" in k for k in kinds)
    data = get(server, "/api/volumes/vol01/to-listen")
    entry = next(e for e in data["entries"] if "suspect" in e["reasons"])
    check = next(c for c in entry["checks"] if c["index"] == 1)
    assert plan.takes[1].segment_ids == ("0002",)
    assert check["suspicion"] == {"value": 1.5, "parts": [{"code": "hiss", "value": 1.5}]}


def test_past_the_boundary_the_suspect_takes_are_counted_only(server, project, capsys):
    from fullcast import cli

    assembled(project, volume="vol03", verdicts={"0002": hissing()})
    assert cli.main(["audit", "vol03", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "1 take(s) the most suspect by sound" in out
    assert not any(secret in out for secret in SECRETS)
    answer = call(server, "/api/volumes/vol03/to-listen")
    no_secret(answer)
    assert answer.json()["chapters"][0]["reasons"]["suspect"] == 1


def test_a_drift_forgiven_by_the_bound_of_its_voice_leaves_the_list(server, project):
    from fullcast.quality.verdict import Reason, Verdict
    from voice_history_builder import around, earlier_takes, measured

    drifted = Verdict(0.6, (Reason("voice_drift", 0.62),))
    plan = assembled(project, verdicts={"0002": drifted})
    take = plan.takes[1]

    def shown():
        """Whether the page says the take accepted, and lists it to listen to."""
        listed = get(server, "/api/volumes/vol01/chapters/01")["takes"][1]
        entries = get(server, "/api/volumes/vol01/to-listen")["entries"]
        checks = [c for e in entries for c in e["checks"] if c["index"] == 1]
        return listed["verdict"]["accepted"], all(c["accepted"] for c in checks)

    assert shown() == (False, False)
    measured(project, take.key, take.voice, 0.62)
    earlier_takes(project, take.voice, around(0.55, 0.04))
    # known once the server has looked at the records, aside
    from fullcast.quality import voice_history

    voice_history._looked.clear()
    assert wait_for(lambda: shown() == (True, True))
    assert not (project.root / voice_history.INDEX_FILE).exists()
