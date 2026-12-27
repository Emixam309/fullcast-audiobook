"""The route of the work's Voices view: every voice once, under the characters it reads, in the
order of the volumes; its state and references as the Voices tab gives them; and the reading
boundary: nothing of a voice or a character no volume read needs, but a count."""

from __future__ import annotations

import json

import pytest
from ui_client import call
from voices_builder import SEGMENTS, cast_data, write_cast, write_wav
from voices_builder import work as volume_work

from fullcast.casting.approval import approve_voice
from fullcast.project import Project
from fullcast.review.remarks import RemarkLog
from fullcast.ui import voices_api
from plan_builder import narr, quote, write_chapter

ROUTE = "/api/voices"
# of the volumes past the boundary only: never in an answer
HIDDEN = ("Orsolya", "Ilse (old)", "Quill", "orsolya", "ilse-old", "quill", "vol03", "vol04")


def reference(project, relative: str, text: str) -> None:
    write_wav(project.root / relative)
    (project.root / relative).with_suffix(".txt").write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    """Read up to vol02. Ilse has a voice as a child (vol01), then hers, then another from
    vol03; Brann borrows the guard's; Orsolya speaks in vol03 only; Quill reads nobody."""
    project = volume_work(tmp_path)
    data = cast_data(project)
    voices = data["voices"]
    voices["Ilse (child)"] = {"refs": {"calm": "voices/ilse-child/calm.wav"}}
    voices["Ilse (old)"] = {"refs": {"calm": "voices/ilse-old/calm.wav"}}
    voices["Orsolya"] = {"refs": {"calm": "voices/orsolya/calm.wav"}}
    voices["Quill"] = {"refs": {"calm": "voices/quill/calm.wav"}}
    voices["Brann"] = {"same_as": "Gate guard"}
    data["volumes"] = {"vol04": {"Ilse (old)": {"approved": True}}}
    write_cast(project, data)
    for name in ("ilse-child", "ilse-old", "orsolya", "quill"):
        reference(project, f"voices/{name}/calm.wav", f"Zq words of {name}.")
    ilse = [{"voice": "Ilse (old)", "from": "vol03"}, {"voice": "Ilse", "from": "vol02",
            "to": "vol02"}, {"voice": "Ilse (child)", "to": "vol01"}]  # fmt: skip
    characters = {"narrator": "Ilse", "characters": [
        {"name": "Brann", "voices": "Brann"},
        {"name": "Orsolya", "main": True, "voices": "Orsolya"},
        {"name": "Ilse", "aliases": ["the Zq heir"], "voices": ilse},
    ]}  # fmt: skip
    (project.root / "characters.json").write_text(json.dumps(characters), encoding="utf-8")
    write_chapter(project, *SEGMENTS, volume="vol02", chapter="01")
    write_chapter(project, narr("0001", 0, "Zq snow."), quote("0002", 1, '"Zq I am back," ',
                  voice="Orsolya"), quote("0003", 2, '"Zq you," '), volume="vol03",
                  chapter="01")  # fmt: skip
    return project


def get(server) -> dict:
    answer = call(server, ROUTE)
    assert answer.status == 200, answer.body
    return answer.json()


def named(body: dict) -> dict[str, dict]:
    return {voice["name"]: voice for voice in body["voices"].values()}


def without_boundary(project) -> Project:
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace('read_up_to = "vol02"', "")
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def folders(body: dict) -> list[tuple[str, list[str]]]:
    return [(c["name"], [body["voices"][v["id"]]["name"] for v in c["voices"]])
            for c in body["characters"]]  # fmt: skip


def reading(name: str, start: int | None, end: int | None) -> list[dict]:
    return [{"character": name, "spans": [{"from": start, "to": end}]}]


def add_characters(project, *entries: dict) -> None:
    path = project.root / "characters.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["characters"] += entries
    path.write_text(json.dumps(data), encoding="utf-8")


def says(project, *names: str) -> None:
    """A chapter of vol02 where each of ``names`` has a line."""
    lines = [quote(f"{n:04d}", n, '"Zq yes," ', voice=name) for n, name in enumerate(names, 1)]
    write_chapter(project, *lines, volume="vol02", chapter="02")


def test_the_variants_of_a_name_share_a_folder_and_a_voice_comes_once(server, project):
    add_characters(
        project,
        {"name": "Ilse (child)", "main": True, "voices": "Ilse (child)"},
        {"name": "Guard (north gate)", "voices": "Gate guard"},
        {"name": "Aldo (young)", "voices": "Gate guard"},
        {"name": "Aldo (blind)", "voices": "Brann"},
    )
    says(project, "Ilse (child)", "Guard (north gate)", "Aldo (young)", "Aldo (blind)")
    body = get(server)
    assert folders(body)[1:] == [
        ("Ilse", ["Ilse (child)", "Ilse"]),
        ("Aldo", ["Brann", "Gate guard"]),  # no character is named Aldo alone
        ("Brann", ["Brann"]),
        ("Guard (north gate)", ["Gate guard"]),
    ]
    ilse = body["characters"][1]
    assert ilse["members"] == ["Ilse", "Ilse (child)"] and ilse["narrates"] and ilse["main"]
    assert ilse["voices"][0]["reads"] == [*reading("Ilse", None, 1),
                                          *reading("Ilse (child)", None, None)]  # fmt: skip


def test_a_variant_not_met_makes_no_folder_and_is_named_nowhere(server, project):
    add_characters(project, {"name": "Brann (hollow)", "main": True, "voices": "Quill"})
    write_chapter(project, quote("0001", 1, '"Zq no," ', voice="Brann (hollow)"),
                  volume="vol03", chapter="02")  # fmt: skip
    answer = call(server, ROUTE)
    assert "hollow" not in answer.body.decode("utf-8")
    body = answer.json()
    brann = body["characters"][2]
    assert (brann["name"], brann["members"], brann["main"]) == ("Brann", ["Brann"], False)
    assert [body["voices"][v["id"]]["name"] for v in brann["voices"]] == ["Brann"]
    assert body["hidden_characters"] == 2 and body["hidden"] == 3
    # the bare name not met, its variant alone: the variant keeps its whole name
    add_characters(project, {"name": "Tove", "voices": "Quill"},
                   {"name": "Tove (masked)", "voices": "Brann"})  # fmt: skip
    says(project, "Tove (masked)")
    body = get(server)
    assert [c["name"] for c in body["characters"]][2:] == ["Brann", "Tove (masked)"]
    assert body["hidden_characters"] == 3


def test_a_character_met_with_no_voice_is_not_counted_as_hidden(server, project):
    add_characters(project, {"name": "Piet", "voices": [{"voice": "Quill", "from": "vol05"}]})
    says(project, "Piet")
    assert get(server)["hidden_characters"] == 1  # Orsolya alone


def test_the_voices_of_a_character_are_together_in_the_order_of_the_volumes(server):
    body = get(server)
    assert folders(body) == [("narrator", ["narrator"]), ("Ilse", ["Ilse (child)", "Ilse"]),
                             ("Brann", ["Brann"])]  # fmt: skip
    narrator, ilse, brann = body["characters"]
    assert narrator["narrator"] and ilse["narrates"] and not brann["narrates"]
    assert ilse["voices"][0]["reads"] == reading("Ilse", None, 1)
    assert brann["voices"][0]["reads"] == reading("Brann", None, None)


def test_nothing_of_a_later_volume_leaves_but_a_count(server):
    answer = call(server, ROUTE)
    text = answer.body.decode("utf-8")
    for word in HIDDEN:
        assert word not in text, word
    assert "heir" not in text  # an alias may tell who someone is
    body = answer.json()
    assert body["hidden"] == 3 and body["bounded"] is True
    assert body["hidden_characters"] == 1
    # Ilse's voice of vol02, the last volume read: that another follows is not told
    assert body["characters"][1]["voices"][1]["reads"] == reading("Ilse", 2, None)
    # nor is it known by its id
    assert voices_api.voice_id("Orsolya") not in text


def test_a_voice_of_a_volume_read_where_its_character_is_silent_is_not_named(server, project):
    (project.annotations_dir / "vol01" / "01.json").unlink()
    write_chapter(project, narr("0001", 0, "Zq rain."), volume="vol01", chapter="01")
    body = get(server)
    assert folders(body)[1] == ("Ilse", ["Ilse"])
    assert body["hidden"] == 4 and "Ilse (child)" not in json.dumps(body)


def test_a_boundary_lowered_hides_at_once_what_was_shown(server, project):
    before = named(get(server))["Ilse"]["refs"][0]["audio"]
    assert call(server, before).status == 200
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('"vol02"', '"vol01"'), encoding="utf-8")
    body = get(server)
    assert folders(body)[1] == ("Ilse", ["Ilse (child)"])
    assert call(server, before).status == 404
    config.write_text("not toml [", encoding="utf-8")  # every volume is then past it
    assert folders(get(server)) == [("narrator", ["narrator"])]


def test_an_error_in_a_later_volume_or_the_cast_names_nothing(server, project):
    data = cast_data(project)
    data["volumes"]["vol04"]["Orsolya"] = {"refs": "broken"}
    write_cast(project, data)
    assert get(server)["cast"] == "ok"  # a block past the boundary is not read
    data["voices"]["Orsolya"]["refs"] = "broken"
    write_cast(project, data)
    answer = call(server, ROUTE)
    assert answer.json()["cast"] == "unreadable" and answer.json()["voices"] == {}
    assert "Orsolya" not in answer.body.decode("utf-8")


def test_without_a_boundary_every_voice_is_there(server, project):
    without_boundary(project)
    body = get(server)
    assert folders(body)[1:] == [("Ilse", ["Ilse (child)", "Ilse", "Ilse (old)"]),
                                 ("Orsolya", ["Orsolya"]), ("Brann", ["Brann"])]  # fmt: skip
    assert body["characters"][1]["voices"][1]["reads"] == reading("Ilse", 2, 2)
    assert [body["voices"][v]["name"] for v in body["others"]] == ["Gate guard", "Quill"]
    assert body["hidden"] == 0 and body["bounded"] is False
    assert body["hidden_characters"] == 0
    unused = named(body)["Quill"]
    assert unused["volume"] is None and call(server, unused["refs"][0]["audio"]).status == 200


def test_a_borrowed_voice_says_whose_it_is_and_plays_it(server):
    body = get(server)
    voices = named(body)
    assert [body["voices"][v]["name"] for v in body["others"]] == ["Gate guard"]
    assert voices["Brann"]["same_as"] == "Gate guard"
    assert voices["Gate guard"]["lent"] == ["Brann"]
    assert voices["Gate guard"]["volume"] is None  # it reads no line itself: no tab holds it
    for name in ("Brann", "Gate guard"):
        assert call(server, voices[name]["refs"][0]["audio"]).status == 200


def test_each_voice_is_told_as_the_voices_tab_tells_it(server, project):
    approve_voice(project, "Ilse")
    shown = named(get(server))
    tab = call(server, "/api/volumes/vol02/voices").json()["voices"]
    assert {v["name"] for v in tab} == {"narrator", "Ilse", "Brann"}
    for voice in tab:
        mine = shown[voice["name"]]
        assert mine["volume"] == "vol02"
        for field in ("id", "state", "required", "approval", "changed", "blocked", "same_as"):
            assert mine[field] == voice[field], (voice["name"], field)
        for ref, other in zip(mine["refs"], voice["refs"], strict=True):
            assert ref == {key: other[key] for key in ref}
    assert shown["Ilse"]["state"] == "approved"
    assert shown["narrator"]["approval"]["recorded"] is False
    # a reference written again: the approval no longer holds, at the next answer
    write_wav(project.root / "voices/ilse/calm.wav", hz=500.0)
    ilse = named(get(server))["Ilse"]
    assert (ilse["state"], ilse["changed"]) == ("changed", ["calm"])


def test_a_volume_whose_block_changes_a_voice_is_named_beside_it(server, project):
    reference(project, "voices/brann/late.wav", "Zq words.")
    data = cast_data(project)
    data["volumes"]["vol01"] = {"Brann": {"same_as": "Quill"}}
    write_cast(project, data)
    body = get(server)
    brann = named(body)["Brann"]
    assert brann["volume"] == "vol02" and brann["same_as"] == "Gate guard"
    assert brann["elsewhere"] == [{"volume": "vol01", "state": "to_approve"}]
    assert "Quill" in named(body)  # a volume read plays it now


def test_a_voice_refused_in_a_volume_read_is_never_shown_as_approved(server, project):
    approve_voice(project, "Ilse")
    write_chapter(project, quote("0001", 0, '"Zq yes," ', voice="Brann"), volume="vol02",
                  chapter="03")  # fmt: skip
    assert named(get(server))["Ilse"]["state"] == "approved"
    log = RemarkLog(project)
    log.add_voice("vol02", "Ilse", "Zq too old.")
    log.add_voice("vol01", "Brann", "Zq too loud.")  # shown for vol02, the same recordings
    log.add_voice("vol03", "narrator", "Zq hidden words.")  # past the boundary: not said
    answer = call(server, ROUTE)
    shown = named(answer.json())
    ilse, brann = shown["Ilse"], shown["Brann"]
    assert ilse["state"] == "refused" and ilse["refusal"]["text"] == "Zq too old."
    assert ilse["elsewhere"] == []
    assert brann["state"] == "refused" and brann["refusal"]["text"] == "Zq too loud."
    assert brann["volume"] == "vol02"
    assert brann["elsewhere"] == [{"volume": "vol01", "state": "refused"}]
    assert shown["narrator"]["state"] == "approved" and b"hidden words" not in answer.body
    for remark in log.pending():
        log.mark_done(remark["id"])
    assert named(get(server))["Ilse"]["state"] == "approved"


def test_a_character_whose_voice_has_no_recording_yet_says_so(server, project):
    data = cast_data(project)
    del data["voices"]["Ilse"]
    write_cast(project, data)
    ilse = named(get(server))["Ilse"]
    assert (ilse["state"], ilse["refs"], ilse["volume"]) == ("missing", [], None)


def test_an_answer_with_nothing_changed_reads_nothing_again(server, monkeypatch):
    from fullcast.ui import all_voices_api

    first = get(server)
    monkeypatch.setattr(all_voices_api, "gather", lambda *a: 1 / 0)
    monkeypatch.setattr(server.app.files, "register", lambda *a, **k: 1 / 0)
    assert get(server) == first
