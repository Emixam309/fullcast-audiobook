"""The review store: requests made by the AI, their page view, drafts, answers and the key."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from request_builder import (
    choice_sounds_spec,
    choice_spec,
    listen_spec,
    made_before_the_boundary,
    voice_spec,
    write_flac,
    write_m4a,
    write_mp3,
    write_wav,
)

from fullcast.review.requests import REQUESTS_DIR, RequestStore, ReviewError


@pytest.fixture
def store(project):
    return RequestStore(project)


def dumped(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def media_names(view, item=0):
    return [v["media"] for v in view["items"][item]["variants"]]


# -- creation ---------------------------------------------------------------------------------


def test_create_lays_out_the_request_folder(store, project):
    rid = store.create(listen_spec(project.root))
    folder = project.root / REQUESTS_DIR / rid
    assert (folder / "request.json").is_file()
    media = sorted(p.name for p in (folder / "media").iterdir())
    assert len(media) == 5
    assert all(re.fullmatch(r"[0-9a-f]{12}\.wav", name) for name in media)
    assert not (folder / "answer.json").exists()
    assert store.ids() == [rid]


def test_ids_sort_by_creation_time_and_are_safe_folder_names(store, project):
    ids = [store.create(choice_spec()) for _ in range(3)]
    assert store.ids() == ids == sorted(ids)
    assert all(re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[0-9a-f]{4}", i) for i in ids)


def test_every_audio_format_is_copied(store, project):
    spec = listen_spec(project.root, blind=False)
    src = project.root / "sounds"
    spec["items"][1]["variants"] = [
        {"label": "f", "audio": str(write_flac(src / "a.flac"))},
        {"label": "m", "audio": str(write_mp3(src / "b.mp3"))},
        {"label": "a", "audio": str(write_m4a(src / "c.m4a"))},
    ]
    rid = store.create(spec)
    suffixes = sorted(p.suffix for p in (project.root / REQUESTS_DIR / rid / "media").iterdir())
    assert suffixes == [".flac", ".m4a", ".mp3", ".wav", ".wav", ".wav"]


def test_create_names_every_error_at_once(store, project):
    spec = listen_spec(project.root)
    spec["title"] = ""
    spec["volume"] = "book three"
    spec["colour"] = "red"
    spec["items"][0]["select"] = "maybe"
    spec["items"][0]["variants"][1]["audio"] = "build/takes/missing.wav"
    spec["items"][1]["id"] = "line-1"
    spec["anonymous"] = True  # with no valid volume, else hidden for good: a 7th problem
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    problems = caught.value.problems
    assert len(problems) == 6
    text = "\n".join(problems)
    for needed in ("title", "volume", "colour", "select", "missing.wav", "line-1"):
        assert needed in text
    assert "6 problem(s)" in str(caught.value)


def test_a_failed_request_leaves_nothing_behind(store, project):
    spec = listen_spec(project.root)
    spec["items"][1]["variants"][1]["audio"] = "build/takes/missing.wav"
    with pytest.raises(ReviewError):
        store.create(spec)
    base = project.root / REQUESTS_DIR
    assert not base.exists() or list(base.iterdir()) == []
    assert store.ids() == []


def test_a_copy_that_fails_midway_leaves_nothing_behind(store, project, monkeypatch):
    import fullcast.review.requests as requests_module

    calls = {"n": 0}
    real = requests_module.shutil.copyfile

    def failing(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(requests_module.shutil, "copyfile", failing)
    with pytest.raises(OSError):
        store.create(listen_spec(project.root))
    base = project.root / REQUESTS_DIR
    assert not base.exists() or list(base.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("empty.wav", b""),
        ("text.wav", b"this is not a sound at all, only words"),
        ("fake.flac", b"RIFF\x00\x00\x00\x00WAVEfmt "),
        ("song.ogg", b"OggS" + bytes(40)),
    ],
)
def test_an_unreadable_or_unsupported_sound_refuses_the_request(store, project, name, content):
    spec = listen_spec(project.root)
    bad = project.root / "sounds" / name
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(content)
    spec["items"][0]["variants"][0]["audio"] = f"sounds/{name}"
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert name in "\n".join(caught.value.problems)


@pytest.mark.parametrize("path", ["C:take.wav", "~/take.wav", "\\take.wav"])
def test_an_ambiguous_path_is_refused(store, project, path):
    spec = listen_spec(project.root)
    spec["items"][0]["variants"][0]["audio"] = path
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert "ambiguous" in "\n".join(caught.value.problems)


def test_relative_paths_are_read_from_the_work_folder_not_the_current_one(
    store, project, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    write_wav(tmp_path / "elsewhere.wav")
    spec = listen_spec(project.root)
    spec["items"][0]["variants"][0]["audio"] = "elsewhere.wav"
    with pytest.raises(ReviewError):
        store.create(spec)


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda s: s.update(kind="poll"), "kind"),
        (lambda s: s.update(anonymous="yes"), "anonymous"),
        (lambda s: s.update(items=[]), "items"),
        (lambda s: s["items"][0].update(question=" "), "question"),
        (lambda s: s["items"][0].update(id="a b"), "id"),
        (lambda s: s["items"][0].update(variants=[]), "variants"),
        (lambda s: s["items"][0].update(defects=["noise", "noise"]), "defects"),
        (lambda s: s["items"][0].update(options=[{"id": "x", "text": "y"}]), "options"),
        (lambda s: s["items"][0]["variants"][1].update(label="seed 42"), "label"),
        (lambda s: s["items"][0]["facts"].append({"label": "x"}), "facts"),
    ],
)
def test_listen_request_fields_are_checked(store, project, change, needle):
    spec = listen_spec(project.root)
    change(spec)
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert needle in "\n".join(caught.value.problems)


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda s: s.update(blind=True), "blind"),
        (lambda s: s["items"][0].update(options=[]), "options"),
        (lambda s: s["items"][0].update(select="none"), "select"),
        (lambda s: s["items"][0].update(variants=[{"label": "a", "audio": "a.wav"}]), "variants"),
        (lambda s: s["items"][0]["options"].append({"id": "keep", "text": "again"}), "keep"),
        (lambda s: s["items"][0].update(other="sometimes"), "other"),
    ],
)
def test_choice_request_fields_are_checked(store, change, needle):
    spec = choice_spec()
    change(spec)
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert needle in "\n".join(caught.value.problems)


def test_a_voice_request_names_its_voice_and_may_have_no_item(store):
    rid = store.create(voice_spec())
    request = store.load(rid)
    assert request.kind == "voice" and request.voice == "Ferryman" and request.items == ()
    spec = voice_spec()
    del spec["voice"]
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert "voice" in "\n".join(caught.value.problems)


def test_a_transition_request_is_stored_but_not_displayable(store, project):
    """A transition request as an older version stored it (items as given), written on the
    disk as it is: read as legacy, open, without items, neither displayable nor answerable."""
    rid = store.create(choice_spec())
    path = project.root / REQUESTS_DIR / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data.update(kind="transition", title="From the market theme to the storm", items=[{"a": 1}])
    path.write_text(json.dumps(data), "utf-8")
    request = store.load(rid)
    assert request.kind == "transition" and request.legacy and request.items == ()
    assert store.state(request) == "open"
    view = store.page_view(rid)
    assert view["displayable"] is False
    assert "items" not in view
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {}})


def test_a_request_file_that_is_not_an_object_is_refused(store):
    with pytest.raises(ReviewError):
        store.create(["listen"])


# -- the blind view ---------------------------------------------------------------------------


def test_page_view_of_a_blind_request_holds_no_label_no_source_and_no_key(store, project):
    spec = listen_spec(project.root)
    rid = store.create(spec)
    view = store.page_view(rid)
    text = dumped(view)
    for item in spec["items"]:
        for variant in item["variants"]:
            assert variant["label"] not in text
            name = variant["audio"].replace("\\", "/").rsplit("/", 1)[-1]
            assert name not in text and name.removesuffix(".wav") not in text
    assert "seed" not in text and "build/" not in text
    assert '"key"' not in text and '"source"' not in text
    for variant in view["items"][0]["variants"]:
        assert set(variant) == {"media"}


def test_the_blind_order_is_drawn_once_and_kept(store, project):
    rid = store.create(listen_spec(project.root))
    first = store.page_view(rid)
    again = RequestStore(store.project).page_view(rid)
    assert media_names(first) == media_names(again)


def test_the_blind_order_is_not_the_given_order(store, project):
    orders = set()
    for _ in range(20):
        rid = store.create(listen_spec(project.root))
        request = store.load(rid)
        orders.add(tuple(v.label for v in request.items[0].variants))
    assert len(orders) > 1


def test_a_non_blind_request_shows_its_labels_in_the_given_order(store, project):
    rid = store.create(listen_spec(project.root, blind=False))
    view = store.page_view(rid)
    labels = [v["label"] for v in view["items"][0]["variants"]]
    assert labels == ["seed 42", "seed 7", "seed 3"]
    assert "source" not in dumped(view) and "seed-42" not in dumped(view)


def test_media_path_serves_only_the_request_s_own_sounds(store, project):
    rid = store.create(listen_spec(project.root))
    view = store.page_view(rid)
    for name in media_names(view):
        path = store.media_path(rid, name)
        assert path.is_file()
        assert path.parent == project.root / REQUESTS_DIR / rid / "media"
    for bad in ("../request.json", "request.json", "0" * 12, media_names(view)[0] + ".wav"):
        with pytest.raises(ReviewError):
            store.media_path(rid, bad)


def test_the_key_is_in_no_page_view_before_submission_and_joins_the_answer(store, project):
    spec = listen_spec(project.root)
    rid = store.create(spec)
    view = store.page_view(rid)
    first, second = media_names(view, 0), media_names(view, 1)
    draft = {"items": {"line-1": {"chosen": [first[1]], "remark": "a bit fast"}}}
    store.save_draft(rid, draft)
    after_draft = dumped(store.page_view(rid))
    for label in ("seed 42", "seed 7", "seed 3", "before", "after"):
        assert label not in after_draft
    assert store.answer(rid) is None

    store.submit(
        rid,
        {
            "items": {
                "line-1": {"chosen": [first[1]], "defects": {first[0]: ["noise"]}},
                "line-2": {"skipped": True, "remark": "both too quiet"},
            }
        },
    )
    answer = store.answer(rid)
    request = store.load(rid)
    by_media = {v.media: v.label for v in request.items[0].variants}
    assert answer["items"]["line-1"]["chosen"] == [first[1]]
    assert answer["items"]["line-1"]["chosen_labels"] == [by_media[first[1]]]
    assert answer["items"]["line-1"]["defects_by_label"] == {by_media[first[0]]: ["noise"]}
    assert answer["items"]["line-2"]["skipped"] is True
    key = answer["key"]["line-1"]
    assert {k: v["label"] for k, v in key.items()} == by_media
    assert key[first[0]]["position"] == 1
    assert set(answer["key"]["line-2"]) == set(second)
    assert "key" not in dumped(store.page_view(rid))


# -- drafts and answers -----------------------------------------------------------------------


def test_a_draft_can_be_saved_many_times_and_is_given_back(store, project):
    rid = store.create(listen_spec(project.root))
    names = media_names(store.page_view(rid))
    store.save_draft(rid, {"items": {"line-1": {"chosen": [names[0]]}}})
    store.save_draft(rid, {"items": {"line-1": {"chosen": [names[2]], "remark": "x"}}})
    view = store.page_view(rid)
    assert view["draft"]["items"]["line-1"]["chosen"] == [names[2]]
    assert view["state"] == "open"


def test_an_unreadable_draft_is_no_draft(store, project):
    rid = store.create(choice_spec())
    (project.root / REQUESTS_DIR / rid / "draft.json").write_text("{trunc", encoding="utf-8")
    assert store.page_view(rid)["draft"] is None
    store.save_draft(rid, {"items": {"term-1": {"chosen": ["keep"]}}})
    assert store.page_view(rid)["draft"]["items"]["term-1"]["chosen"] == ["keep"]


def test_submit_removes_the_draft_and_refuses_any_further_answer(store, project):
    rid = store.create(choice_spec())
    store.save_draft(rid, {"items": {"term-1": {"chosen": ["keep"]}}})
    store.submit(rid, {"items": {"term-1": {"chosen": ["keep"], "remark": "as in the book"}}})
    folder = project.root / REQUESTS_DIR / rid
    assert not (folder / "draft.json").exists()
    assert (folder / "answer.json").is_file()
    assert store.page_view(rid)["state"] == "answered"
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"term-1": {"chosen": ["translate"]}}})
    with pytest.raises(ReviewError):
        store.save_draft(rid, {"items": {}})
    assert store.answer(rid)["items"]["term-1"]["chosen"] == ["keep"]


def test_submit_needs_every_item_answered_or_skipped(store, project):
    rid = store.create(listen_spec(project.root))
    names = media_names(store.page_view(rid))
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {"line-1": {"chosen": [names[0]]}}})
    assert "line-2" in "\n".join(caught.value.problems)
    assert store.answer(rid) is None


@pytest.mark.parametrize(
    ("entry", "needle"),
    [
        ({"chosen": []}, "one"),
        ({"chosen": ["keep", "translate"]}, "one"),
        ({"chosen": ["drop"]}, "drop"),
        ({"chosen": ["keep"], "other": "Vel Marra"}, "other"),
        ({"skipped": True, "chosen": ["keep"]}, "skipped"),
        ({"chosen": ["keep"], "defects": {"keep": ["noise"]}}, "defects"),
        ({"chosen": ["keep"], "remark": 3}, "remark"),
        ({"chosen": ["keep"], "colour": "red"}, "colour"),
    ],
)
def test_a_choice_answer_is_checked(store, entry, needle):
    rid = store.create(choice_spec())
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {"term-1": entry}})
    assert needle in "\n".join(caught.value.problems)


def test_a_choice_may_be_answered_by_another_text(store):
    rid = store.create(choice_spec())
    store.submit(rid, {"items": {"term-1": {"other": "Vel Marra, two words"}}})
    assert store.answer(rid)["items"]["term-1"]["other"] == "Vel Marra, two words"


def test_other_is_refused_when_the_item_does_not_allow_it(store):
    spec = choice_spec()
    spec["items"][0]["other"] = False
    rid = store.create(spec)
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"term-1": {"other": "something"}}})


def test_listen_answers_are_checked_against_the_media_names(store, project):
    rid = store.create(listen_spec(project.root))
    names = media_names(store.page_view(rid))
    bad = [
        {"line-1": {"chosen": ["seed 42"]}},
        {"line-1": {"chosen": [names[0]], "defects": {names[1]: ["hiss"]}}},
        {"line-1": {"chosen": [names[0]], "defects": {"seed-42.wav": ["noise"]}}},
        {"unknown": {"skipped": True}},
    ]
    for items in bad:
        items.setdefault("line-2", {"skipped": True})
        with pytest.raises(ReviewError):
            store.submit(rid, {"items": items})
    assert store.answer(rid) is None


def test_several_needs_at_least_one_and_none_takes_no_choice(store, project):
    spec = listen_spec(project.root, blind=False)
    spec["items"][0]["select"] = "none"
    rid = store.create(spec)
    view = store.page_view(rid)
    first, second = media_names(view, 0), media_names(view, 1)
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"line-1": {}, "line-2": {"chosen": []}}})
    with pytest.raises(ReviewError):
        store.submit(
            rid, {"items": {"line-1": {"chosen": [first[0]]}, "line-2": {"skipped": True}}}
        )
    store.submit(
        rid,
        {"items": {"line-1": {"remark": "all fine"}, "line-2": {"chosen": second}}},
    )
    assert store.answer(rid)["items"]["line-2"]["chosen_labels"] == ["before", "after"]


def test_a_voice_request_is_answered_by_a_decision(store):
    rid = store.create(voice_spec())
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {}})
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {}, "decision": "maybe"})
    store.submit(rid, {"items": {}, "decision": "approved"})
    assert store.answer(rid)["decision"] == "approved"


def test_a_closed_request_refuses_answers(store):
    rid = store.create(choice_spec())
    store.close(rid)
    store.close(rid)  # closing twice is harmless
    assert store.load(rid).closed_at
    assert store.page_view(rid)["state"] == "closed"
    with pytest.raises(ReviewError):
        store.save_draft(rid, {"items": {}})
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"term-1": {"chosen": ["keep"]}}})


def test_unknown_or_malformed_ids_are_refused(store):
    for bad in ("20260101-000000-000000-abcd", "../x", "", "a/b"):
        with pytest.raises(ReviewError):
            store.load(bad)
        with pytest.raises(ReviewError):
            store.page_view(bad)


# -- the spoiler rule -------------------------------------------------------------------------


def test_a_request_past_the_boundary_is_hidden_unless_anonymous(store, project):
    hidden = made_before_the_boundary(project, choice_spec(volume="vol03"))
    shown = store.create({**choice_spec(volume="vol03"), "anonymous": True})
    open_volume = store.create(choice_spec(volume="vol02"))
    assert store.page_view(hidden) is None
    assert store.page_view(shown)["title"]
    assert store.page_view(open_volume)["title"]
    assert store.is_hidden(hidden) and not store.is_hidden(shown)
    assert store.count_hidden() == 1
    with pytest.raises(ReviewError):
        store.save_draft(hidden, {"items": {}})


def test_a_request_without_a_volume_is_hidden_when_a_boundary_is_set(store, project):
    rid = made_before_the_boundary(project, choice_spec(volume=None))
    assert store.page_view(rid) is None
    assert store.count_hidden(state="open") == 1
    assert store.count_hidden(state="answered") == 0


def test_media_of_a_hidden_request_is_never_served(store, project):
    rid = made_before_the_boundary(project, listen_spec(project.root, volume="vol03"))
    request = store.load(rid)
    with pytest.raises(ReviewError):
        store.media_path(rid, request.items[0].variants[0].media)


def test_without_a_boundary_nothing_is_hidden(tmp_path):
    from fullcast.project import Project, write_new_project

    root = write_new_project(tmp_path / "open", title="Open Work", language="en")
    store = RequestStore(Project.load(root))
    rid = store.create(choice_spec(volume=None))
    assert store.page_view(rid)["title"]


def test_an_error_about_a_hidden_volume_shows_no_text(store, project):
    spec = choice_spec(volume="vol03")
    spec["items"][0]["question"] = ""
    spec["title"] = 12
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    rendered = caught.value.render()
    assert "problem(s)" in rendered and "build/private/" in rendered
    assert "question" not in rendered


def test_the_stored_request_keeps_the_spec_it_was_made_from(store, project):
    spec = listen_spec(project.root, blind=False)
    original = copy.deepcopy(spec)
    rid = store.create(spec)
    assert spec == original
    request = store.load(rid)
    assert request.title == spec["title"] and request.volume == "vol01"
    assert [v.label for v in request.items[0].variants] == ["seed 42", "seed 7", "seed 3"]
    assert request.items[0].variants[0].source == "build/takes/seed-42.wav"


# -- the documentation describes what the code accepts ----------------------------------------

DOC = Path(__file__).resolve().parents[2] / "skills" / "reference" / "formats.md"


def doc_section(number: str) -> str:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(rf"^### {re.escape(number)} .*?(?=^##)", text, re.M | re.S)
    assert match, number
    return match.group(0)


def test_the_doc_tables_name_exactly_the_fields_the_code_accepts():
    from fullcast.review import requests as module

    section = doc_section("13.1")
    named = re.findall(r"^\| `(\w+)` \|", section, re.M)
    assert set(named) == set(module._SPEC_KEYS) | set(module._ITEM_KEYS)
    for kind in module.KINDS:
        assert f"`{kind}`" in section
    for select in module.SELECTS:
        assert f"`{select}`" in section
    for suffix in module.AUDIO_FORMATS:
        assert suffix[1:].upper() in section


def test_every_example_request_of_the_doc_is_accepted(store, project):
    examples = re.findall(r"```json\n(.*?)```", doc_section("13.1"), re.S)
    assert len(examples) == 4
    for text in examples:
        spec = json.loads(text)
        for item in spec.get("items", []):
            for variant in item.get("variants", []):
                write = write_flac if variant["audio"].endswith(".flac") else write_wav
                write(project.root / variant["audio"])
        rid = store.create({**spec, "volume": "vol01"})
        assert store.load(rid).kind == spec["kind"]


def test_the_example_answer_of_the_doc_has_the_shape_submit_writes(store, project):
    documented = json.loads(re.findall(r"```json\n(.*?)```", doc_section("13.2"), re.S)[0])
    rid = store.create(listen_spec(project.root, volume="vol01"))
    names = media_names(store.page_view(rid))
    store.submit(
        rid,
        {
            "items": {
                "line-1": {"chosen": [names[0]], "defects": {names[1]: ["noise"]}, "remark": "x"},
                "line-2": {"skipped": True},
            }
        },
    )
    written = store.answer(rid)
    assert set(written) == set(documented)
    assert set(written["items"]["line-1"]) == set(documented["items"]["line-1"])
    first_key = next(iter(written["key"]["line-1"].values()))
    assert set(first_key) == set(next(iter(documented["key"]["line-1"].values())))


# -- fix round 1: one answer only, the gates of the page, nothing to sort the blind order by ---


def test_an_answer_that_appears_after_the_check_is_never_replaced(store, project, monkeypatch):
    import fullcast.review.requests as module

    rid = store.create(choice_spec())
    answer_file = project.root / REQUESTS_DIR / rid / "answer.json"
    real = module.check_answer

    def answered_meanwhile(request, answer, complete):
        if complete and not answer_file.exists():
            answer_file.write_text('{"first": true}\n', encoding="utf-8")
        return real(request, answer, complete)

    monkeypatch.setattr(module, "check_answer", answered_meanwhile)
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"term-1": {"chosen": ["keep"]}}})
    assert json.loads(answer_file.read_text(encoding="utf-8")) == {"first": True}
    assert [p.name for p in answer_file.parent.iterdir() if p.suffix == ".tmp"] == []


def test_a_close_that_comes_after_the_check_refuses_the_answer(store, project, monkeypatch):
    import fullcast.review.requests as module

    rid = store.create(choice_spec())
    request_file = project.root / REQUESTS_DIR / rid / "request.json"
    real = module.check_answer

    def closed_meanwhile(request, answer, complete):
        data = json.loads(request_file.read_text(encoding="utf-8"))
        data["closed_at"] = "2026-12-19T12:00:00+00:00"  # as another process would
        request_file.write_text(json.dumps(data), encoding="utf-8")
        return real(request, answer, complete)

    monkeypatch.setattr(module, "check_answer", closed_meanwhile)
    with pytest.raises(ReviewError):
        store.submit(rid, {"items": {"term-1": {"chosen": ["keep"]}}})
    assert store.answer(rid) is None


def test_two_submissions_at_once_record_one_answer(store, project):
    import threading

    rid = store.create(choice_spec())
    start = threading.Barrier(8)
    outcomes: list[str] = []

    def submit(option):
        start.wait()
        try:
            store.submit(rid, {"items": {"term-1": {"chosen": [option]}}})
            outcomes.append(option)
        except ReviewError:
            outcomes.append("refused")

    threads = [
        threading.Thread(target=submit, args=("keep" if n % 2 else "translate",)) for n in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    accepted = [o for o in outcomes if o != "refused"]
    assert len(accepted) == 1
    assert store.answer(rid)["items"]["term-1"]["chosen"] == accepted


def test_answer_and_draft_of_a_hidden_request_are_refused_to_the_page(store, project):
    rid = store.create(choice_spec(volume="vol01"))
    store.save_draft(rid, {"items": {"term-1": {"chosen": ["keep"]}}})
    store.submit(rid, {"items": {"term-1": {"chosen": ["keep"], "remark": "as written"}}})
    other = store.create(choice_spec(volume="vol01"))
    store.save_draft(other, {"items": {"term-1": {"chosen": ["keep"]}}})
    # the boundary is lowered after the answers were given
    config = project.root / "project.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace('read_up_to = "vol02"', 'read_up_to = "vol00"'),
        encoding="utf-8",
    )
    from fullcast.project import Project

    lowered = RequestStore(Project.load(project.root))
    assert lowered.is_hidden(rid)
    with pytest.raises(ReviewError):
        lowered.answer(rid)
    with pytest.raises(ReviewError):
        lowered.draft(other)
    # the terminal's own path still reads it, and applies the rule on its output
    assert lowered.answer_ungated(rid)["items"]["term-1"]["remark"] == "as written"


def test_sounds_are_copied_in_the_order_the_page_hears_them(store, project, monkeypatch):
    import fullcast.review.requests as module

    class Reversing:
        def shuffle(self, values):
            values.reverse()

    monkeypatch.setattr(module.secrets, "SystemRandom", Reversing)
    copied: list[str] = []
    real = module.shutil.copyfile

    def recording(src, dst):
        copied.append(Path(dst).stem)
        return real(src, dst)

    monkeypatch.setattr(module.shutil, "copyfile", recording)
    rid = store.create(listen_spec(project.root))
    request = store.load(rid)
    stored = [v.media for item in request.items for v in item.variants]
    assert copied == stored
    assert [v.label for v in request.items[0].variants] == ["seed 3", "seed 7", "seed 42"]


def test_a_blind_item_with_mixed_formats_is_refused(store, project):
    spec = listen_spec(project.root)
    spec["items"][0]["variants"][1]["audio"] = str(write_flac(project.root / "s" / "a.flac"))
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert "format" in "\n".join(caught.value.problems)
    spec["blind"] = False
    store.create(spec)  # mixed formats are fine when the labels are shown anyway


# -- fix wave of lot 4 (area E) ------------------------------------------------------------


def test_a_voice_request_needs_its_volume_and_takes_no_sounds(project):
    """E-M2: a voice request is answered in the Voices tab of its volume, where no sound of
    it is played: without a volume, or with items, it could never be answered or heard."""
    from fullcast.review.requests import check_spec

    no_volume = {k: v for k, v in voice_spec().items() if k != "volume"}
    _, _, problems = check_spec(project, {**no_volume, "anonymous": True})
    assert any(p.startswith("volume") for p in problems), problems
    with_sound = {**voice_spec(), "items": [{"id": "a", "question": "?", "variants": []}]}
    _, _, problems = check_spec(project, with_sound)
    assert any(p.startswith("items") for p in problems), problems
    _, _, problems = check_spec(project, voice_spec())
    assert problems == []
    # past the boundary the Voices tab refuses every decision, anonymous or not
    _, _, problems = check_spec(project, {**voice_spec(volume="vol03"), "anonymous": True})
    assert any(p.startswith("volume") and "Voices" in p for p in problems), problems


# -- a choice with sounds ----------------------------------------------------------------------


def test_a_choice_may_carry_sounds_that_are_only_played(store, project):
    rid = store.create(choice_sounds_spec(project.root))
    (item,) = store.page_view(rid)["items"]
    assert [v["label"] for v in item["variants"]] == ["t0001", "t0002"]
    assert [o["id"] for o in item["options"]] == ["same_theme", "different"]
    assert "defects" not in item and "build/extracts" not in dumped(item)
    for media in media_names(store.page_view(rid)):
        assert store.media_path(rid, media).is_file()
    store.submit(rid, {"items": {"t0001-t0002": {"chosen": ["different"]}}})
    answer = store.answer(rid)
    assert answer["items"]["t0001-t0002"]["chosen"] == ["different"]
    assert answer["key"] == {}  # nothing is blind: the answer is the option alone


@pytest.mark.parametrize(
    ("entry", "needle"),
    [
        (lambda media: {"chosen": [media]}, "option"),
        (lambda media: {"chosen": ["different"], "defects": {media: ["noise"]}}, "defects"),
    ],
    ids=["a sound", "a defect"],
)
def test_the_sounds_of_a_choice_are_not_an_answer(store, project, entry, needle):
    rid = store.create(choice_sounds_spec(project.root))
    media = media_names(store.page_view(rid))[0]
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {"t0001-t0002": entry(media)}})
    assert needle in "\n".join(caught.value.problems)


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda s: s["items"][0].update(variants=[]), "variants"),
        (lambda s: s["items"][0]["variants"][0].update(audio="no.wav"), "not found"),
        (lambda s: s["items"][0]["variants"][1].update(label="t0001"), "another variant"),
        (lambda s: s["items"][0].update(defects=["noise"]), "defects"),
        (lambda s: s.update(blind=True), "blind"),
    ],
)
def test_the_sounds_of_a_choice_are_checked(store, project, change, needle):
    spec = choice_sounds_spec(project.root)
    change(spec)
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    assert needle in "\n".join(caught.value.problems)


def test_a_choice_without_sounds_is_stored_and_viewed_as_before(store):
    rid = store.create(choice_spec())
    assert "variants" not in store.load(rid).raw["items"][0]
    assert set(store.page_view(rid)["items"][0]) == {
        "id", "question", "select", "facts", "options", "other",
    }  # fmt: skip
