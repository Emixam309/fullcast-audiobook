"""The Voices tab's routes: the voices of a volume (references, transcripts, findings,
audition examples, approval), approving and refusing a voice, and an audition launched.

The work (``voices_builder``) has real reference files and annotations; vol01 is read, vol03
is restricted. Approval goes through lot 1's own function and is compared with what
``fullcast cast approve`` writes. Auditions are started through a stand-in command, never a
real one.
"""

from __future__ import annotations

import datetime as real_datetime
import json
import shutil
import sys

import pytest
from ui_client import TOKEN, call, post_json
from voices_builder import SECRETS, audition_files, cast_data, work, write_cast, write_wav

from fullcast import cli
from fullcast.casting import approval
from fullcast.casting.cast import Cast
from fullcast.produce_state import VolumeLock
from fullcast.review.remarks import RemarkLog
from fullcast.review.requests import RequestStore, read_json
from fullcast.ui import jobs, voices_api
from fullcast.ui.server import make_server

DAY = "2026-12-18"


class FixedDate(real_datetime.date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 18)


@pytest.fixture
def project(tmp_path):
    return work(tmp_path)


@pytest.fixture
def server(project):
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield running
    finally:
        running.stop()


@pytest.fixture
def same_day(monkeypatch):
    """The page and the command line approve on the same day, whatever the clock says."""
    monkeypatch.setattr(approval, "date", FixedDate)


STAND_IN = """
import sys, time, pathlib, json
args = sys.argv[1:]
root = pathlib.Path(args[args.index("--project") + 1])
with open(root / "argv.jsonl", "a", encoding="utf-8") as out:
    out.write(json.dumps(args) + "\\n")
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


def started(project):
    path = project.root / "argv.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def get(server, path):
    answer = call(server, path)
    assert answer.status == 200, (path, answer.body[:300])
    return answer.json()


def voices(server, volume="vol01"):
    return get(server, f"/api/volumes/{volume}/voices")


def voice(server, name, volume="vol01"):
    return next(v for v in voices(server, volume)["voices"] if v["name"] == name)


def vid(name):
    return voices_api.voice_id(name)


def approve(server, name, volume="vol01", body=None):
    return post_json(server, f"/api/volumes/{volume}/voices/{vid(name)}/approve",
                     {} if body is None else body)  # fmt: skip


def refuse(server, name, text, volume="vol01"):
    return post_json(server, f"/api/volumes/{volume}/voices/{vid(name)}/refuse", {"text": text})


def audition(server, body, volume="vol01"):
    return post_json(server, f"/api/volumes/{volume}/audition", body)


def no_secret(answer):
    text = answer.body.decode("utf-8")
    for secret in SECRETS:
        assert secret not in text, secret
    return text


# -- the list --------------------------------------------------------------------------------


def test_the_voices_of_a_volume_come_in_the_order_of_the_cast_with_their_state(server, project):
    data = voices(server)
    assert data["volume"] == "vol01" and data["restricted"] is False
    # the voices that read a line of the volume, in the order of cast.json ("Gate guard"
    # reads none)
    assert [v["name"] for v in data["voices"]] == ["narrator", "Ilse", "Brann"]
    narrator, ilse, brann = data["voices"]
    assert narrator["state"] == "approved" and narrator["approval"]["recorded"] is False
    assert ilse["state"] == "to_approve" and ilse["required"] is True
    assert brann["state"] == "to_approve" and brann["required"] is False
    assert ilse["id"] == vid("Ilse") and ilse["lines"] == 3
    assert [r["key"] for r in ilse["refs"]] == ["anger", "calm"]
    calm = next(r for r in ilse["refs"] if r["key"] == "calm")
    assert calm["audio"].startswith("/media/")
    assert calm["transcript"] == "Zq words of the calm reference."
    assert calm["lines"] == 1 and calm["heard"] == "never"
    assert brann["fallbacks"] == [{"from": "anger", "to": "calm", "lines": 1}]


def test_a_reference_is_served_to_the_player(server, project):
    url = voice(server, "Ilse")["refs"][0]["audio"]
    answer = call(server, url, token=None, headers={"Range": "bytes=0-3"})
    assert answer.status == 206 and answer.body == b"RIFF"


def test_what_cast_check_says_is_given_per_voice_as_codes(server, project):
    ilse = voice(server, "Ilse")
    codes = {(f["code"], f.get("key")) for f in ilse["findings"]}
    assert ("family", "fear") in codes  # no reference for the emotion, no fallback written
    assert ("approval", None) in codes  # a main character's voice not approved
    family = next(f for f in ilse["findings"] if f["code"] == "family")
    assert family["count"] == 1 and family["level"] == "error"
    calm = next(r for r in ilse["refs"] if r["key"] == "calm")
    # never checked by cast add: a warning of lot 1's own check, by its code
    assert [f["code"] for f in calm["findings"]] == ["not_measured"]
    narrator = voice(server, "narrator")
    assert "approved_without_record" in [f["code"] for f in narrator["findings"]]
    for item in voices(server)["voices"]:
        for finding in item["findings"] + [f for r in item["refs"] for f in r["findings"]]:
            assert finding["code"] in voices_api.FINDING_CODES
            assert set(finding) <= {"code", "level", "key", "count"}


def test_a_voice_whose_reference_cannot_be_heard_cannot_be_approved(server, project):
    (project.root / "voices" / "ilse" / "anger.wav").unlink()
    ilse = voice(server, "Ilse")
    assert ilse["state"] == "blocked"
    assert {"code": "ref_missing", "key": "anger"} in ilse["blocked"]
    anger = next(r for r in ilse["refs"] if r["key"] == "anger")
    assert anger["audio"] is None
    answer = approve(server, "Ilse")
    assert answer.status == 409 and answer.json() == {"error": "cannot_approve"}
    assert "approval" not in cast_data(project)["voices"]["Ilse"]
    (project.root / "voices" / "ilse" / "anger.txt").unlink()
    write_wav(project.root / "voices" / "ilse" / "anger.wav")
    assert {"code": "transcript_missing", "key": "anger"} in voice(server, "Ilse")["blocked"]


def test_missing_reference_blocks_a_legacy_approval(server, project):
    (project.root / "voices/narrator/calm.wav").unlink()
    assert voice(server, "narrator")["state"] == "blocked"
    assert approve(server, "narrator").status == 409
    assert "approval" not in cast_data(project)["voices"]["narrator"]


def test_approval_rechecks_the_content_it_will_record(server, project, monkeypatch):
    revision = voice(server, "Ilse")["revision"]
    original = approval.approve_voice

    def replace_before_write(*args, **kwargs):
        write_wav(project.root / "voices/ilse/calm.wav", hz=440.0)
        return original(*args, **kwargs)

    monkeypatch.setattr(approval, "approve_voice", replace_before_write)
    refused = approve(server, "Ilse", body={"revision": revision})
    assert refused.status == 409 and refused.json() == {"error": "voice_changed"}
    assert "approval" not in cast_data(project)["voices"]["Ilse"]


def test_approval_checks_the_version_shown_on_the_page(server, project):
    old = voice(server, "Ilse")["revision"]
    write_wav(project.root / "voices/ilse/calm.wav", hz=440.0)
    refused = approve(server, "Ilse", body={"revision": old})
    assert refused.status == 409 and refused.json() == {"error": "voice_changed"}
    assert "approval" not in cast_data(project)["voices"]["Ilse"]
    new = voice(server, "Ilse")["revision"]
    assert approve(server, "Ilse", body={"revision": new}).status == 200


def test_an_approval_shows_its_date_and_a_change_of_a_reference_cancels_it(server, project):
    approval.approve_voice(project, "Ilse", today=DAY)
    ilse = voice(server, "Ilse")
    assert ilse["state"] == "approved"
    assert ilse["approval"] == {"date": DAY, "recorded": True, "part": "shared"}
    write_wav(project.root / "voices" / "ilse" / "calm.wav", hz=440.0)
    ilse = voice(server, "Ilse")
    assert ilse["state"] == "changed" and ilse["changed"] == ["calm"]
    assert ilse["approval"]["date"] == DAY


def test_audition_examples_are_listed_when_they_exist(server, project):
    assert voice(server, "Ilse")["examples"] == []
    folder = audition_files(project)
    (folder / "ilse" / "joy.example.wav.part").write_bytes(b"RIFF half")  # being written
    approval.record_audition(project, "vol01", "Ilse", "calm", Cast.load(project, "vol01"))
    ilse = voice(server, "Ilse")
    assert [e["key"] for e in ilse["examples"]] == ["anger", "calm"]
    calm = next(e for e in ilse["examples"] if e["key"] == "calm")
    assert calm["reference"].startswith("/media/") and calm["example"].startswith("/media/")
    assert calm["current"] is True
    assert next(e for e in ilse["examples"] if e["key"] == "anger")["current"] is False
    assert next(r for r in ilse["refs"] if r["key"] == "calm")["heard"] == "current"
    # the reference changed since: the example was made with its earlier content
    write_wav(project.root / "voices" / "ilse" / "calm.wav", hz=500.0)
    ilse = voice(server, "Ilse")
    assert next(e for e in ilse["examples"] if e["key"] == "calm")["current"] is False
    assert next(r for r in ilse["refs"] if r["key"] == "calm")["heard"] == "earlier"


def test_an_unknown_volume_or_voice_is_not_found(server, project):
    assert call(server, "/api/volumes/vol09/voices").json() == {"error": "unknown_volume"}
    for bad in ("0123456789abcdef", "Ilse", "..", "%2E%2E"):
        answer = post_json(server, f"/api/volumes/vol01/voices/{bad}/approve", {})
        assert answer.status == 404, bad
    answer = post_json(server, "/api/volumes/vol01/voices/0123456789abcdef/approve", {})
    assert answer.json() == {"error": "unknown_voice"}
    # a voice of cast.json that reads no line of the volume is not one of its voices
    assert approve(server, "Gate guard").status == 404


def test_an_unreadable_cast_is_said_and_nothing_is_approved(server, project):
    (project.root / "cast.json").write_text("{not json", encoding="utf-8")
    data = voices(server)
    assert data["cast"] == "unreadable" and data["voices"] == []
    assert data["message"]
    assert approve(server, "Ilse").status == 409
    restricted = call(server, "/api/volumes/vol03/voices")
    assert restricted.status == 200 and restricted.json()["cast"] == "unreadable"
    no_secret(restricted)


# -- spoilers ----------------------------------------------------------------------------------


def test_a_restricted_volume_shows_its_voices_as_counts_only(server, project):
    audition_files(project, volume="vol03")
    answer = call(server, "/api/volumes/vol03/voices")
    assert answer.status == 200
    no_secret(answer)
    data = answer.json()
    assert data["restricted"] is True and data["count"] == 3
    assert data["states"] == {"approved": 1, "to_approve": 2}
    assert "voices" not in data


def test_nothing_is_approved_refused_or_auditioned_on_a_restricted_volume(server, project,
                                                                          stand_in):  # fmt: skip
    before = (project.root / "cast.json").read_bytes()
    for name in ("Ilse", "Nobody"):  # refused alike, whether the voice exists or not
        for answer in (approve(server, name, volume="vol03"),
                       refuse(server, name, "Zq too sleepy.", volume="vol03"),
                       audition(server, {"voices": [vid(name)]}, volume="vol03")):  # fmt: skip
            assert answer.status == 403 and answer.json() == {"error": "restricted_volume"}
    assert audition(server, {}, volume="vol03").status == 403
    assert (project.root / "cast.json").read_bytes() == before
    assert RemarkLog(project).records() == []
    assert started(project) == []


# -- approving: the same act as the command line ---------------------------------------------


def test_a_voice_is_heard_approved_and_refused_through_the_api_as_the_command_line_does(
    server, project, tmp_path, same_day
):
    copy = tmp_path / "copy"
    shutil.copytree(project.root, copy)
    # heard: its references and transcripts are there to play
    ilse = voice(server, "Ilse")
    assert all(r["audio"] for r in ilse["refs"]) and ilse["state"] == "to_approve"
    assert call(server, ilse["refs"][0]["audio"], token=None).status == 200
    # refused: a remark the AI reads, and nothing approved
    before = (project.root / "cast.json").read_bytes()
    answer = refuse(server, "Ilse", "Zq too sleepy for an angry line.")
    assert answer.status == 201
    assert (project.root / "cast.json").read_bytes() == before
    (remark,) = RemarkLog(project).records()
    assert remark["voice"] == "Ilse" and remark["volume"] == "vol01"
    assert "chapter" not in remark and "segment_id" not in remark
    # approved: cast.json is what `fullcast cast approve Ilse` writes on a copy
    answer = approve(server, "Ilse")
    assert answer.status == 200, answer.body
    body = answer.json()
    assert body["approved"] is True and body["date"] == DAY and body["part"] == "shared"
    assert body["unheard"] == ["anger", "calm"]  # no audition made: said, never refused
    assert cli.main(["cast", "approve", "Ilse", "--project", str(copy)]) == 0
    assert (project.root / "cast.json").read_bytes() == (copy / "cast.json").read_bytes()
    assert voice(server, "Ilse")["state"] == "approved"


def test_an_approval_goes_in_the_volume_block_that_changed_the_recordings(
    server, project, tmp_path, same_day
):
    data = cast_data(project)
    data["volumes"] = {"vol01": {"Ilse": {"refs": {"calm": "voices/ilse/vol01/calm.wav"}}}}
    write_cast(project, data)
    write_wav(project.root / "voices" / "ilse" / "vol01" / "calm.wav")
    (project.root / "voices" / "ilse" / "vol01" / "calm.txt").write_text(
        "Zq other words.", encoding="utf-8"
    )
    approval.approve_voice(project, "Ilse")  # the shared part: not enough for vol01
    copy = tmp_path / "copy"
    shutil.copytree(project.root, copy)
    ilse = voice(server, "Ilse")
    assert ilse["state"] == "to_approve" and ilse["block"] is True
    answer = approve(server, "Ilse")
    assert answer.status == 200 and answer.json()["part"] == "volume"
    assert cli.main(["cast", "approve", "Ilse", "--volume", "vol01", "--project", str(copy)]) == 0
    assert (project.root / "cast.json").read_bytes() == (copy / "cast.json").read_bytes()
    assert cast_data(project)["volumes"]["vol01"]["Ilse"]["approved"] is True
    assert voice(server, "Ilse")["approval"]["part"] == "volume"


def test_approve_takes_only_an_optional_revision(server, project):
    for body in ({"zz": 1}, [], {"voice": "Brann"}):
        assert approve(server, "Ilse", body=body).status == 400
    assert "approval" not in cast_data(project)["voices"]["Ilse"]


# -- refusing --------------------------------------------------------------------------------


@pytest.mark.parametrize("body", [{}, {"text": ""}, {"text": "   "}, {"text": 3},
                                  {"text": "x" * 10_001}, {"text": "a\x00b"},
                                  {"text": "ok", "zz": 1}])  # fmt: skip
def test_a_refusal_needs_a_remark(server, project, body):
    answer = post_json(server, f"/api/volumes/vol01/voices/{vid('Ilse')}/refuse", body)
    assert answer.status == 400
    assert answer.json()["error"] in ("bad_body", "bad_remark")
    assert RemarkLog(project).records() == []


def test_a_remark_about_a_voice_is_listed_for_the_ai(server, project, capsys):
    assert refuse(server, "Brann", "Zq sounds too old.").status == 201
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "vol01 voice Brann: Zq sounds too old." in out
    assert cli.main(["remarks", "list", "--json", "--project", str(project.root)]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["voice"] == "Brann" and row["text"] == "Zq sounds too old."


def test_a_remark_about_a_voice_past_the_boundary_is_listed_without_its_name(project, capsys):
    RemarkLog(project).add_voice("vol03", "Brann", "Zq hidden words.")
    assert cli.main(["remarks", "list", "--json", "--project", str(project.root)]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert "voice" not in row and "text" not in row and row["text_file"]


def test_the_remark_log_checks_a_voice_remark(project):
    from fullcast.review.requests import ReviewError

    log = RemarkLog(project)
    for args in (("vol1x", "Ilse", "t"), ("vol01", "", "t"), ("vol01", "Ilse", " "),
                 ("vol01", "a\nb", "t"), ("vol01", "x" * 201, "t")):  # fmt: skip
        with pytest.raises(ReviewError):
            log.add_voice(*args)


# -- voice requests --------------------------------------------------------------------------


def voice_request(project, name="Ilse", volume="vol01", items=()):
    spec = {"kind": "voice", "title": f"Approve the voice {name}", "volume": volume,
            "voice": name, "items": []}  # fmt: skip
    store = RequestStore(project)
    if not items:
        return store.create(spec)
    # request new refuses sounds in a voice request since lot 4's fix wave (E-M2); one made
    # earlier may hold some: made here as a listen request, then turned into a voice request
    listen = {k: v for k, v in spec.items() if k != "voice"}
    rid = store.create({**listen, "kind": "listen", "items": list(items)})
    path = store.base / rid / "request.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(kind="voice", voice=name)
    path.write_text(json.dumps(data), encoding="utf-8")
    return rid


def answer_of(project, rid):
    return read_json(project.root / "review" / "requests" / rid / "answer.json")


def test_an_approval_answers_the_open_voice_requests_about_it(server, project):
    first = voice_request(project)
    second = voice_request(project)
    other = voice_request(project, name="Brann")
    elsewhere = voice_request(project, volume="vol02")
    listed = voice(server, "Ilse")["requests"]
    assert [r["id"] for r in listed] == [first, second]
    assert listed[0]["title"] == "Approve the voice Ilse"
    answer = approve(server, "Ilse")
    assert answer.json()["answered"] == 2
    for rid in (first, second):
        assert answer_of(project, rid)["decision"] == "approved"
        assert answer_of(project, rid)["items"] == {}
    for rid in (other, elsewhere):
        assert not (project.root / "review" / "requests" / rid / "answer.json").exists()
    assert voice(server, "Ilse")["requests"] == []


def test_a_refusal_answers_a_request_with_items_skipping_them_and_keeping_the_remark(
    server, project
):
    sound = project.root / "sounds" / "zq.wav"
    write_wav(sound)
    items = [{"id": "take-1", "question": "Zq how is it?", "select": "none",
              "variants": [{"label": "seed 1", "audio": str(sound)}]},
             {"id": "take-2", "question": "Zq and this?", "select": "none",
              "variants": [{"label": "seed 2", "audio": str(sound)}]}]  # fmt: skip
    rid = voice_request(project, items=items)
    answer = refuse(server, "Ilse", "Zq too sleepy.")
    assert answer.status == 201 and answer.json()["answered"] == 1
    stored = answer_of(project, rid)
    assert stored["decision"] == "refused"
    assert stored["items"]["take-1"]["skipped"] is True
    assert stored["items"]["take-1"]["remark"] == "Zq too sleepy."
    assert stored["items"]["take-2"] == {"skipped": True, "chosen": [], "defects": {},
                                         "remark": "", "chosen_labels": [],
                                         "defects_by_label": {}}  # fmt: skip


def test_an_approval_with_no_request_open_simply_approves(server, project):
    rid = voice_request(project)
    RequestStore(project).close(rid)
    answer = approve(server, "Ilse")
    assert answer.status == 200 and answer.json()["answered"] == 0
    assert not (project.root / "review" / "requests" / rid / "answer.json").exists()


# -- auditions --------------------------------------------------------------------------------


def test_an_audition_of_one_voice_starts_the_command_detached(server, project, stand_in):
    answer = audition(server, {"voices": [vid("Ilse")]})
    assert answer.status == 202, answer.body
    assert answer.json()["started"] is True
    assert wait_for(lambda: started(project))
    assert started(project) == [["audition", "vol01", "--voices", "Ilse",
                                 "--project", str(project.root)]]  # fmt: skip
    data = voices(server)
    assert data["audition"]["voices"] == ["Ilse"]
    assert wait_for(lambda: voices(server)["audition"]["running"] is False)
    assert voices(server)["audition"]["code"] == 0


def test_an_audition_of_every_voice_still_to_approve_is_the_commands_default(
    server, project, stand_in
):
    assert audition(server, {}).status == 202
    assert wait_for(lambda: started(project))
    assert started(project) == [["audition", "vol01", "--project", str(project.root)]]
    assert voices(server)["audition"]["voices"] is None


def test_several_voices_are_named_in_one_argument(server, project, stand_in):
    assert audition(server, {"voices": [vid("Ilse"), vid("Brann")]}).status == 202
    assert wait_for(lambda: started(project))
    assert started(project)[0][:4] == ["audition", "vol01", "--voices", "Ilse,Brann"]


@pytest.mark.parametrize("body", [{"voices": []}, {"voices": "Ilse"}, {"voices": [3]},
                                  {"voices": [vid("Ilse")], "zz": 1}, {"all": True},
                                  {"voices": [vid("Ilse")] * 2}])  # fmt: skip
def test_an_audition_takes_voices_of_the_volume_only(server, project, stand_in, body):
    answer = audition(server, body)
    assert answer.status == 400 and answer.json() == {"error": "bad_body"}
    assert audition(server, {"voices": [vid("Gate guard")]}).status == 404
    assert started(project) == []


def test_an_audition_is_refused_while_another_audition_or_a_production_runs(server, project,
                                                                            stand_in):  # fmt: skip
    stand_in(3.0)
    assert audition(server, {}).status == 202
    again = audition(server, {"voices": [vid("Ilse")]})
    assert again.status == 409 and again.json() == {"error": "audition_running"}
    busy = post_json(server, "/api/volumes/vol01/produce", {})
    assert busy.status == 409 and busy.json() == {"error": "audition_running"}
    job = jobs.running(project, "audition:vol01")
    job._process.kill()
    job._process.wait(10)
    produce = post_json(server, "/api/volumes/vol01/produce", {})
    assert produce.status == 202
    refused = audition(server, {})
    assert refused.status == 409 and refused.json() == {"error": "already_running"}


def test_an_audition_is_refused_while_the_volumes_lock_is_held(server, project, stand_in):
    import threading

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
        answer = audition(server, {})
        assert answer.status == 409 and answer.json()["error"] == "already_running"
        assert started(project) == []
    finally:
        release.set()
        thread.join(10)


def test_the_audition_command_takes_only_what_the_page_may_send(project):
    check = voices_api._check_audition
    check(project, ["vol01"])
    check(project, ["vol01", "--all"])
    check(project, ["vol01", "--voices", "Ilse"])
    check(project, ["vol01", "--voices", "Ilse,Brann"])
    check(project, ["vol01", "--all", "--voices", "Ilse"])
    for args in ([], ["vol09"], ["vol01", "--voices"], ["vol01", "--voices", "Nobody"],
                 ["vol01", "--voices", "Ilse,"], ["vol01", "--voices", " Ilse"],
                 ["vol01", "--voices", "Ilse", "--all"], ["vol01", "--out", "x"],
                 ["vol01", "--voices", "Ilse", "--voices", "Brann"], ["vol01", "--all", "--all"],
                 ["vol01", "--voices", "Ilse --out x"]):  # fmt: skip
        with pytest.raises(ValueError):
            check(project, args)
    data = cast_data(project)
    data["voices"]["-x"] = {"refs": {"calm": "voices/guard/calm.wav"}}
    data["voices"]["a,b"] = {"refs": {"calm": "voices/guard/calm.wav"}}
    write_cast(project, data)
    for name in ("-x", "a,b"):  # voices of the cast, but not a safe argument
        with pytest.raises(ValueError):
            check(project, ["vol01", "--voices", name])


# -- the server's checks and the page's words -------------------------------------------------


def test_the_routes_keep_the_servers_checks(server, project):
    paths = (("GET", "/api/volumes/vol01/voices"),
             ("POST", f"/api/volumes/vol01/voices/{vid('Ilse')}/approve"),
             ("POST", f"/api/volumes/vol01/voices/{vid('Ilse')}/refuse"),
             ("POST", "/api/volumes/vol01/audition"))  # fmt: skip
    for method, path in paths:
        assert call(server, path, method, token=None).status == 401
        assert call(server, path, method, headers={"Origin": "http://elsewhere.example"},
                    body=b"{}").status == 403  # fmt: skip
    for _, path in paths[1:]:
        assert call(server, path, "POST", body=b"{}").status == 415
        assert call(server, path).status == 405


def test_each_refusal_has_a_sentence():
    from test_static import string_table

    from fullcast.ui.server import static_files

    static = {name: data.decode("utf-8") for name, data in static_files().items()}
    for language, strings in string_table(static).items():
        for code in voices_api.ERROR_CODES:
            assert f"error.{code}" in strings, (language, code)
        for code in voices_api.FINDING_CODES:
            assert f"voices.finding.{code}" in strings, (language, code)
        for code in voices_api.BLOCK_CODES:
            assert f"voices.blocked.{code}" in strings, (language, code)
        for state in voices_api.STATES:
            assert f"voices.state.{state}" in strings, (language, state)


# -- odd files ----------------------------------------------------------------------------------

ODD = ([1, 2], {"a": {"b": 1}}, 3, True, None, "x" * 100_000)


@pytest.mark.parametrize("target", ["auditions", "auditions_voice", "auditions_key", "check",
                                    "check_errors", "listing", "listing_bytes",
                                    "annotation"])  # fmt: skip
@pytest.mark.parametrize("shape", range(len(ODD)))
def test_an_odd_file_never_breaks_the_voices_routes(server, project, target, shape):
    odd = ODD[shape]
    root = project.root
    audition_files(project)
    audition_files(project, volume="vol03")
    if target.startswith("auditions"):
        body = {"voices": odd}
        if target == "auditions_voice":
            body = {"voices": {"Ilse": odd}}
        elif target == "auditions_key":
            body = {"voices": {"Ilse": {"calm": odd}}}
        path = root / "build" / "private" / "auditions.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body), encoding="utf-8")
    elif target.startswith("check"):
        body = {"sha256": odd} if target == "check" else {"errors": [odd], "warnings": odd}
        for volume_ref in ("voices/ilse/calm.check.json", "voices/narrator/calm.check.json"):
            (root / volume_ref).write_text(json.dumps(body), encoding="utf-8")
    elif target == "listing":
        for volume in ("vol01", "vol03"):
            (root / "build" / "audition" / volume / "listen.txt").write_text(
                json.dumps(odd), encoding="utf-8"
            )
    elif target == "listing_bytes":
        (root / "build" / "audition" / "vol01" / "listen.txt").write_bytes(bytes(range(256)) * 9)
    else:
        (root / "annotations" / "vol01" / "01.json").write_text(json.dumps(odd), encoding="utf-8")
        (root / "annotations" / "vol03" / "01.json").write_text(json.dumps(odd), encoding="utf-8")
    for volume in ("vol01", "vol03"):
        answer = call(server, f"/api/volumes/{volume}/voices")
        assert answer.status == 200, (target, shape, answer.body[:300])
        assert answer.json()["restricted"] is (volume == "vol03")
        if volume == "vol03":
            no_secret(answer)
    assert approve(server, "Ilse").status < 500
    assert refuse(server, "Ilse", "Zq a remark.").status < 500
