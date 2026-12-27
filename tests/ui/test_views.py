"""The read models of the page and the spoiler filter (the shared project reads up to vol02)."""

import json

import pytest
from ui_client import call

from fullcast.events import EventLog, Status
from fullcast.produce_state import State
from fullcast.spoilers import Label
from fullcast.ui import views
from fullcast.ui.routing import Router
from fullcast.ui.server import make_server
from fullcast.ui.views import LeakError, counts_only, volume_view

SECRET = "The hero opens the sealed door and finds the traitor"


def make_volumes(project, *names):
    for name in names:
        (project.root / "text" / name).mkdir(parents=True, exist_ok=True)


def append_raw(project, *records):
    """Lines written straight to the log: what an older run, or a boundary moved back since,
    may have left there."""
    project.events_path.parent.mkdir(parents=True, exist_ok=True)
    with project.events_path.open("ab") as handle:
        for record in records:
            handle.write((json.dumps(record) + "\n").encode("utf-8"))


TS = "2026-12-19T10:00:00.000+00:00"


# -- counts_only and volume_view ------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [None, 3, 2.5, True, "generate", "produce.generate:synthesize", TS, [1, "plan"],
     {"lines": 4, "refusals": {"too_long": 2}}, {"steps_done": [{"step": "m4b", "seconds": 1.5}]},
     Label("approved"), {Label("approved"): 2}],
)  # fmt: skip
def test_counts_and_fixed_words_pass(value):
    assert counts_only(value) == value


# a word shaped like a label but owned by no code: a character's or a voice's slug
SLUG = "newcharacter"


@pytest.mark.parametrize(
    "value",
    [SLUG, {"speaker": SLUG}, {"lines": 2, "voice": SLUG}, {SLUG: 3}, [SLUG],
     {"refusals": {SLUG: 1}}, "produce." + SLUG],
)  # fmt: skip
def test_a_word_the_code_does_not_own_does_not_pass(value):
    with pytest.raises(LeakError) as caught:
        counts_only(value)
    assert SLUG not in str(caught.value)


def test_a_view_may_name_its_own_fields(project):
    view = volume_view(project, "vol03", dict, lambda: {"voices_approved": 2},
                       fields=("voices_approved",))  # fmt: skip
    assert view["voices_approved"] == 2
    with pytest.raises(LeakError):
        volume_view(project, "vol03", dict, lambda: {"voices_approved": 2})


def test_a_slug_through_a_route_answers_500_without_the_slug(project):
    router = Router()

    @router.route("GET", "/api/voices/<volume>")
    def voices(request):
        def slugged():
            return {"voice": SLUG}

        return volume_view(request.project, request.params["volume"], slugged, slugged)

    running = make_server(project, token="t" * 40, router=router).start()
    try:
        hidden = call(running, "/api/voices/vol03", token="t" * 40)
        assert (hidden.status, hidden.json()) == (500, {"error": "internal"})
        assert SLUG.encode() not in hidden.body
    finally:
        running.stop()


@pytest.mark.parametrize(
    "value",
    [SECRET, "Hello", "a b", "x" * 49, ["ok", SECRET], {"text": SECRET}, {SECRET: 1},
     {"Title": 1}, "/media/abc?k=def", "build/takes/a.wav", float("nan"), b"bytes", object()],
)  # fmt: skip
def test_text_does_not_pass(value):
    with pytest.raises(LeakError):
        counts_only(value)


def test_a_restricted_volume_gets_its_restricted_view_only(project):
    called = []

    def readable():
        called.append("readable")
        return {"text": SECRET}

    def restricted():
        called.append("restricted")
        return {"lines": 12}

    assert volume_view(project, "vol03", readable, restricted) == {
        "lines": 12, "volume": "vol03", "restricted": True}  # fmt: skip
    assert called == ["restricted"]
    assert volume_view(project, "vol02", readable, restricted) == {
        "text": SECRET, "volume": "vol02", "restricted": False}  # fmt: skip


def test_text_in_a_restricted_view_is_refused(project):
    with pytest.raises(LeakError):
        volume_view(project, "vol03", dict, lambda: {"line": SECRET})


@pytest.mark.parametrize("name", ["vol", "volume3", "../vol01", "Vol01", "", "vol01 "])
def test_a_name_that_is_not_a_volume_is_refused(project, name):
    with pytest.raises(LeakError):
        volume_view(project, name, dict, dict)


def test_a_leak_through_a_route_answers_500_without_the_text(project):
    router = Router()

    @router.route("GET", "/api/leaky/<volume>")
    def leaky(request):
        return volume_view(request.project, request.params["volume"],
                           readable=lambda: {"line": SECRET},
                           restricted=lambda: {"line": SECRET})  # fmt: skip

    running = make_server(project, token="t" * 40, router=router).start()
    try:
        shown = call(running, "/api/leaky/vol01", token="t" * 40)
        assert shown.json()["line"] == SECRET
        hidden = call(running, "/api/leaky/vol03", token="t" * 40)
        assert (hidden.status, hidden.json()) == (500, {"error": "internal"})
        assert SECRET.encode() not in hidden.body
    finally:
        running.stop()


# -- the overview ---------------------------------------------------------------------------


def test_overview_of_a_fresh_work(project):
    data = views.overview(project)
    assert data["project"] == {"title": "Test Work", "author": "Someone", "language": "en",
                               "read_up_to": "vol02", "music_only": False,
                               "one_book": False,
                               "unreadable": False}  # fmt: skip
    assert data["control"] == "run"
    assert data["status"] is None
    assert data["volumes"] == []
    assert data["events"]["count"] == 0


def test_overview_lists_each_volume_with_its_state(project):
    make_volumes(project, "vol01", "vol03")
    log = EventLog(project)
    log.emit("take_kept", volume="vol01", attempts=2, accepted=True)
    log.emit("take_kept", volume="vol03", attempts=1, accepted=False)
    log.emit("take_refused", volume="vol03", reason=Label("too_long"))
    log.write_status(Status("running", step="produce.generate", volume="vol03", done=4, total=9))
    state = State.load(project.root, "vol01")
    state.record("check", "abc", 1.5, 0.0)
    state.record("m4b", "def", 20.0, 3.0)
    state.save()

    data = views.overview(project)
    names = [(v["volume"], v["restricted"]) for v in data["volumes"]]
    assert names == [("vol01", False), ("vol03", True)]
    first, third = data["volumes"]
    assert first["steps_done"] == [
        {"step": "check", "seconds": 1.5, "waited_seconds": 0.0},
        {"step": "m4b", "seconds": 20.0, "waited_seconds": 3.0},
    ]
    assert first["book_made"] is True
    assert first["activity"] is None
    assert first["takes"]["lines"] == 1
    assert third["activity"]["state"] == "running"
    assert (third["activity"]["done"], third["activity"]["total"]) == (4, 9)
    assert third["takes"] == {"lines": 1, "mean_attempts": 1.0, "below_threshold": 1,
                              "refusals": {"too_long": 1}}  # fmt: skip
    assert third["events"]["count"] == 2
    assert data["status"]["volume"] == "vol03"


def test_overview_counts_a_volume_known_only_by_its_produce_state(project):
    state = State.load(project.root, "vol05")
    state.record("plan", "abc", 1.0)
    state.save()
    assert [v["volume"] for v in views.overview(project)["volumes"]] == ["vol05"]


def test_overview_and_status_read_the_same_facts(project):
    from fullcast.events import collect_status

    make_volumes(project, "vol01")
    EventLog(project).emit("take_kept", volume="vol01", attempts=2, accepted=True)
    data = views.overview(project)
    status = collect_status(project)
    # the page adds whether project.toml can be read now (C N-2), whether there is a book
    # and whether there is only one
    own = ("unreadable", "music_only", "one_book")
    assert {k: v for k, v in data["project"].items() if k not in own} == status["project"]
    assert data["events"] == status["events"]


# -- the event log --------------------------------------------------------------------------


def test_events_of_a_volume_read_are_shown_with_their_text(project):
    EventLog(project).emit("note", volume="vol01", details={"line": "a line read"}, said="hi")
    (event,) = views.events(project)["events"]
    assert event["kind"] == "note"
    assert event["volume"] == "vol01"
    assert event["hidden"] is False
    assert event["fields"] == {"said": "hi"}
    assert event["details"] == {"line": "a line read"}


def test_events_of_a_restricted_volume_keep_counts_and_labels_only(project):
    EventLog(project).emit("take_kept", volume="vol03", details={"line": SECRET}, attempts=3,
                           step=Label("generate"))  # fmt: skip
    append_raw(project, {"ts": TS, "kind": "note", "volume": "vol03", "said": SECRET,
                         "nested": {"x": SECRET}, "list": [SECRET], "count": 2,
                         "details": SECRET})  # fmt: skip
    data = views.events(project)
    assert SECRET not in json.dumps(data)
    first, second = data["events"]
    assert first["hidden"] is True
    assert first["fields"] == {"attempts": 3, "step": "generate"}
    assert "details" not in first and "details_file" not in json.dumps(first)
    assert second["fields"] == {"count": 2}


def test_a_restricted_event_shows_only_the_words_the_code_owns(project):
    append_raw(project, {"ts": TS, "kind": "take_refused", "volume": "vol03", "speaker": SLUG,
                         "reason": "too_long", "step": "produce.generate:synthesize",
                         SLUG: 4, "code": SLUG})  # fmt: skip
    append_raw(project, {"ts": TS, "kind": SLUG, "volume": "vol03"})
    data = views.events(project)
    assert SLUG not in json.dumps(data)
    first, second = data["events"]
    assert first["fields"] == {"reason": "too_long", "step": "produce.generate:synthesize"}
    assert second["kind"] == "unknown"


def test_the_overview_of_a_restricted_volume_shows_no_slug(project):
    make_volumes(project, "vol03")
    append_raw(project, {"ts": TS, "kind": "take_refused", "volume": "vol03", "reason": SLUG},
               {"ts": TS, "kind": "take_refused", "volume": "vol03", "reason": "too_long"},
               {"ts": TS, "kind": SLUG, "volume": "vol03"})  # fmt: skip
    data = views.overview(project)
    assert SLUG not in json.dumps(data)
    (volume,) = data["volumes"]
    assert volume["takes"]["refusals"] == {"too_long": 1}
    assert volume["events"]["last_kind"] == "unknown"
    assert data["events"]["last_kind"] == "unknown"


def test_events_of_no_volume_are_hidden_while_a_boundary_is_set(project):
    append_raw(project, {"ts": TS, "kind": "guard_paused", "said": SECRET, "percent": 40})
    (event,) = views.events(project)["events"]
    assert event["hidden"] is True
    assert event["volume"] is None
    assert event["fields"] == {"percent": 40}


def test_a_malformed_volume_or_kind_is_never_shown(project):
    append_raw(project, {"ts": "yesterday", "kind": SECRET, "volume": SECRET, "said": SECRET})
    (event,) = views.events(project)["events"]
    assert SECRET not in json.dumps(event)
    assert event["volume"] is None and event["hidden"] is True
    assert event["kind"] == "unknown"
    assert event["ts"] is None


def test_events_since_an_offset(project):
    log = EventLog(project)
    log.emit("one", volume="vol01")
    first = views.events(project, 0)
    assert [e["kind"] for e in first["events"]] == ["one"]
    assert first["next"] == project.events_path.stat().st_size
    log.emit("two", volume="vol01")
    log.emit("three", volume="vol01")
    second = views.events(project, first["next"])
    assert [e["kind"] for e in second["events"]] == ["two", "three"]
    assert views.events(project, second["next"])["events"] == []


def test_a_line_still_being_written_waits_for_the_next_call(project):
    EventLog(project).emit("one", volume="vol01")
    with project.events_path.open("ab") as handle:
        handle.write(b'{"ts": "' + TS.encode() + b'", "kind": "tw')
    data = views.events(project, 0)
    assert [e["kind"] for e in data["events"]] == ["one"]
    with project.events_path.open("ab") as handle:
        handle.write(b'o", "volume": "vol01"}\n')
    assert [e["kind"] for e in views.events(project, data["next"])["events"]] == ["two"]


def test_a_log_shorter_than_the_offset_starts_over(project):
    EventLog(project).emit("one", volume="vol01")
    data = views.events(project, 10_000)
    assert data["reset"] is True
    assert [e["kind"] for e in data["events"]] == ["one"]


def test_an_offset_inside_a_line_starts_at_the_next_line(project):
    log = EventLog(project)
    log.emit("one", volume="vol01")
    log.emit("two", volume="vol01")
    assert [e["kind"] for e in views.events(project, 5)["events"]] == ["two"]


def test_a_corrupt_line_is_skipped(project):
    project.events_path.parent.mkdir(parents=True, exist_ok=True)
    project.events_path.write_bytes(b"not json\n[1]\n")
    EventLog(project).emit("one", volume="vol01")
    assert [e["kind"] for e in views.events(project, 0)["events"]] == ["one"]


def test_no_log_yet(project):
    assert views.events(project) == {"events": [], "next": 0, "reset": False, "earlier": False}
    assert views.events(project, 0) == {"events": [], "next": 0, "reset": False,
                                        "earlier": False}  # fmt: skip


def test_a_first_call_gives_the_last_events_and_a_long_log_comes_in_parts(project, monkeypatch):
    monkeypatch.setattr(views, "TAIL_EVENTS", 3)
    monkeypatch.setattr(views, "EVENTS_LIMIT", 4)
    log = EventLog(project)
    for n in range(10):
        log.emit("tick", volume="vol01", n=n)
    tail = views.events(project)
    assert [e["fields"]["n"] for e in tail["events"]] == [7, 8, 9]
    assert tail["earlier"] is True  # the page says that earlier lines are not shown
    assert tail["next"] == project.events_path.stat().st_size
    seen, offset = [], 0
    while True:
        part = views.events(project, offset)
        if not part["events"]:
            break
        assert len(part["events"]) <= 4
        seen += [e["fields"]["n"] for e in part["events"]]
        offset = part["next"]
    assert seen == list(range(10))


def test_a_first_call_says_whether_the_log_starts_before_what_it_gives(project, monkeypatch):
    monkeypatch.setattr(views, "TAIL_EVENTS", 3)
    log = EventLog(project)
    for n in range(3):
        log.emit("tick", volume="vol01", n=n)
    assert views.events(project)["earlier"] is False  # the whole log
    log.emit("tick", volume="vol01", n=3)
    assert views.events(project)["earlier"] is True
    monkeypatch.setattr(views, "_READ_CHUNK", 40)  # the tail read starts inside the log
    assert views.events(project)["earlier"] is True
    assert views.events(project, 0)["earlier"] is False  # from an offset: nothing is skipped


def test_the_events_route(server, project):
    log = EventLog(project)
    log.emit("one", volume="vol01")
    answer = call(server, "/api/events?since=0")
    assert [e["kind"] for e in answer.json()["events"]] == ["one"]
    assert call(server, "/api/events").status == 200
    for bad in ("-1", "x", "1e3", "%D9%A1"):
        refused = call(server, f"/api/events?since={bad}")
        assert (refused.status, refused.json()) == (400, {"error": "bad_since"}), bad


def test_the_overview_route_shows_no_text_of_a_restricted_volume(server, project):
    make_volumes(project, "vol03")
    EventLog(project).emit("take_kept", volume="vol03", details={"line": SECRET}, attempts=1,
                           accepted=True)  # fmt: skip
    append_raw(project, {"ts": TS, "kind": "note", "volume": "vol03", "said": SECRET})
    for path in ("/api/overview", "/api/events", "/api/events?since=0"):
        answer = call(server, path)
        assert answer.status == 200
        assert SECRET.encode() not in answer.body, path
        assert b"build/private" not in answer.body, path


@pytest.mark.parametrize("kind", [["x"], {"a": 1}, 3, None, True])
@pytest.mark.parametrize("volume", ["vol01", "vol03"])
def test_a_kind_that_is_not_a_string_is_unknown(project, kind, volume):
    append_raw(project, {"ts": TS, "kind": kind, "volume": volume})
    (event,) = views.events(project)["events"]
    assert event["kind"] == "unknown"


# -- the log read once per poll, from where it stopped ------------------------------------


def test_a_growing_log_is_read_from_where_it_stopped(project):
    make_volumes(project, "vol01")
    log = EventLog(project)
    for _ in range(200):
        log.emit("take_kept", volume="vol01", attempts=2, accepted=True)
    cache = views.event_cache(project)
    views.overview(project)
    views.volume_detail(project, "vol01")
    first = cache.bytes_read
    assert first == project.events_path.stat().st_size  # read once, whole, for both views
    size = project.events_path.stat().st_size
    log.emit("take_kept", volume="vol01", attempts=1, accepted=False)
    data = views.overview(project)
    views.volume_detail(project, "vol01")
    added = project.events_path.stat().st_size - size
    assert cache.bytes_read - first == added  # only the new line, not the log again
    assert data["volumes"][0]["takes"]["lines"] == 201
    assert data["events"]["count"] == 201


def test_a_log_replaced_by_a_shorter_one_is_read_again(project):
    make_volumes(project, "vol01")
    log = EventLog(project)
    for _ in range(5):
        log.emit("take_kept", volume="vol01", attempts=2, accepted=True)
    assert views.overview(project)["events"]["count"] == 5
    project.events_path.write_text("", encoding="utf-8")
    log.emit("take_kept", volume="vol01", attempts=2, accepted=True)
    assert views.overview(project)["events"]["count"] == 1


def test_a_line_still_being_written_is_counted_once_complete(project):
    make_volumes(project, "vol01")
    EventLog(project).emit("take_kept", volume="vol01", attempts=2, accepted=True)
    line = json.dumps({"ts": "2026-12-19T10:00:00+00:00", "kind": "take_kept",
                       "volume": "vol01", "attempts": 1, "accepted": True})  # fmt: skip
    with project.events_path.open("a", encoding="utf-8") as handle:
        handle.write(line[:20])
    assert views.overview(project)["events"]["count"] == 1
    with project.events_path.open("a", encoding="utf-8") as handle:
        handle.write(line[20:] + "\n")
    assert views.overview(project)["events"]["count"] == 2


# -- A/I-1: one list of the work's volumes ----------------------------------------------------


def test_every_volume_the_overview_lists_is_known_to_each_tabs_route(project):
    """A volume whose text and annotations were moved away, of which only a state file, a
    folder of assembled chapters or the status is left: the overview lists it, so the
    Follow-up, Voices and Takes routes answer for it (an empty list), never a 404 that would
    stop the page's loop."""
    from ui_client import TOKEN, call

    from fullcast.events import EventLog, Status
    from fullcast.produce_state import STATE_DIR
    from fullcast.ui.server import make_server

    state = project.root / STATE_DIR / "vol01.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("{}", encoding="utf-8")
    (project.root / "build" / "chapters" / "vol02").mkdir(parents=True)
    EventLog(project).write_status(Status(state="finished", volume="vol05"))
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        listed = [v["volume"] for v in call(running, "/api/overview").json()["volumes"]]
        assert listed == ["vol01", "vol02", "vol05"]
        assert views.known_volumes(project) == listed
        for volume in listed:
            for path in (f"/api/volumes/{volume}", f"/api/volumes/{volume}/voices",
                         f"/api/volumes/{volume}/chapters"):  # fmt: skip
                answer = call(running, path)
                assert answer.status == 200, (path, answer.body[:200])
        voices = call(running, "/api/volumes/vol01/voices").json()
        assert voices["voices"] == [] and voices["annotated"] is False
        # a volume no route knows is still refused, the same way by each
        for path in ("/api/volumes/vol09", "/api/volumes/vol09/voices",
                     "/api/volumes/vol09/chapters"):  # fmt: skip
            assert call(running, path).status == 404, path
    finally:
        running.stop()
