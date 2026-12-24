"""What the Follow-up tab says of a volume by what exists on the disk (``ui.standing``), with no
event nor state of ``produce``: the files are lot 1's own (``takes_builder``). The library's
copy beside the book made here, and a library that does not answer."""

import os
import threading
import time

import pytest
import takes_builder
from ui_client import TOKEN, call

from fullcast.assembly import m4b
from fullcast.ui import standing, views
from fullcast.ui.server import make_server
from plan_builder import write_chapter


@pytest.fixture
def project(tmp_path):
    return takes_builder.work(tmp_path)


@pytest.fixture
def ask(project):
    running = make_server(project, port=0, token=TOKEN).start()

    def cards(until=lambda cards: True):
        deadline = time.monotonic() + 20
        while True:
            answer = call(running, "/api/volumes")
            assert answer.status == 200, answer.body[:300]
            found = {card["volume"]: card for card in answer.json()["volumes"]}
            if until(found):
                return found
            assert time.monotonic() < deadline, found
            time.sleep(0.05)

    yield cards
    running.stop()


def planned(cards):
    return cards["vol01"]["exists"]["plan"] != "checking"


def make_book(project, volume, data=b"m4b"):
    book = m4b.book_path(project, volume)
    book.parent.mkdir(parents=True, exist_ok=True)
    book.write_bytes(data)
    return book


def test_a_volume_made_by_another_tool_is_complete_without_any_event(project, ask):
    plan = takes_builder.assembled(project)
    keys = {take.key for take in plan}
    make_book(project, "vol01")
    first = ask()["vol01"]  # answered at once, whatever is not known yet
    assert first["standing"] == "book"
    card = ask(planned)["vol01"]
    assert card["standing"] == "book" and card["complete"] is True
    assert card["steps"] == [] and card["run"]["started_at"] is None
    assert card["exists"] == {"plan": "known", "planned": len(keys), "made": len(keys),
                              "chapters": 1, "annotated": 1, "assembled": 1, "to_mix": 0,
                              "mixed": 0}  # fmt: skip


def test_takes_missing_are_counted_against_the_plan_as_it_is_now(project, ask):
    plan = takes_builder.assembled(project)
    keys = {take.key for take in plan}
    ask(planned)
    takes_builder.annotated(project, chapter="02", segments=takes_builder.SEGMENTS[:2])
    first = ask(lambda c: c["vol01"]["exists"]["annotated"] == 2)["vol01"]
    assert first["complete"] is False  # one chapter of two
    lost = next(iter(keys))
    (project.root / "build" / "takes" / f"{lost}.wav").unlink()
    card = ask(lambda c: c["vol01"]["exists"]["made"] == len(keys) - 1)["vol01"]
    assert card["standing"] == "assembled" and card["exists"]["assembled"] == 1
    assert card["exists"]["chapters"] == 2
    for file in (project.root / "build" / "chapters" / "vol01").iterdir():
        file.unlink()
    assert ask()["vol01"]["standing"] == "takes"


def test_an_annotation_changed_after_the_recorded_plan_is_planned_again(project, ask):
    from fullcast.produce import PLAN_FORMAT, chapter_entry
    from fullcast.spoilers import atomic_write_text

    plan = takes_builder.assembled(project)
    recorded = project.root / "build" / "produce" / "vol01.plan.json"
    recorded.parent.mkdir(parents=True, exist_ok=True)
    body = views.json.dumps({"format": PLAN_FORMAT, "chapters": [chapter_entry(plan)]})
    atomic_write_text(recorded, body)
    whole = ask()["vol01"]["exists"]
    assert whole["plan"] == "known" and whole["made"] == whole["planned"]
    line = takes_builder.narr("0009", 9, "Zq a line added since.")
    write_chapter(project, *takes_builder.SEGMENTS, line, volume="vol01", chapter="01")
    later = recorded.stat().st_mtime_ns + 10**9
    os.utime(project.annotations_dir / "vol01" / "01.json", ns=(later, later))
    card = ask(lambda c: c["vol01"]["exists"]["planned"] > whole["planned"])["vol01"]
    assert card["exists"]["made"] < card["exists"]["planned"] and card["complete"] is False


def finished(project):
    """vol01 whole, its plan recorded and its book made: the plan's file."""
    from fullcast.produce import PLAN_FORMAT, chapter_entry

    plan = takes_builder.assembled(project)
    recorded = project.root / "build" / "produce" / "vol01.plan.json"
    recorded.parent.mkdir(parents=True, exist_ok=True)
    body = {"format": PLAN_FORMAT, "chapters": [chapter_entry(plan)]}
    recorded.write_text(views.json.dumps(body), encoding="utf-8")
    make_book(project, "vol01")
    return recorded


def change_annotation(project, recorded, *lines):
    write_chapter(project, *takes_builder.SEGMENTS, *lines, volume="vol01", chapter="01")
    later = recorded.stat().st_mtime_ns + 10**9
    os.utime(project.annotations_dir / "vol01" / "01.json", ns=(later, later))


def test_a_finished_volume_that_can_no_longer_be_planned_is_not_complete(project, ask):
    recorded = finished(project)
    whole = ask()["vol01"]
    assert whole["complete"] is True
    voiceless = takes_builder.quote("0009", 9, '"Zq who speaks?"', voice="Nobody")
    change_annotation(project, recorded, voiceless)
    first = ask()["vol01"]
    assert first["complete"] is False
    card = ask(planned)["vol01"]
    assert card["exists"]["plan"] == "unknown" and card["exists"]["planned"] is None
    assert card["complete"] is False
    assert card["standing"] == "book" and card["book"]["made"] is True


def test_no_volume_is_planned_while_another_one_is_at_work(project, monkeypatch):
    recorded = finished(project)
    change_annotation(project, recorded, takes_builder.narr("0009", 9, "Zq a line added since."))
    looked = []
    monkeypatch.setattr(standing, "_plan", lambda work, busy: looked.append(work.volume))

    def card():
        return views.volume_cards(project, lambda volume: None)["volumes"][0]

    def settle():
        deadline = time.monotonic() + 20
        while standing._planning:
            assert time.monotonic() < deadline
            time.sleep(0.01)

    other = [{"volume": "vol02", "what": "production"}]
    with monkeypatch.context() as during:
        during.setattr(views, "_work", lambda *a: iter(other))
        seen = card()
        assert seen["exists"]["plan"] == "checking" and seen["complete"] is False
        assert seen["exists"]["made"] == seen["exists"]["planned"] > 0  # the recorded plan's
        assert not standing._asked
    with monkeypatch.context() as during:  # it starts between the answer and the thread's turn
        during.setattr(views, "work_at_work", lambda project: other[0])
        card()
        settle()
    assert looked == [] and not standing._asked
    card()
    settle()
    assert looked == ["vol01"]


def test_a_book_whose_chapters_are_not_all_mixed_is_not_complete(project, monkeypatch):
    finished(project)

    def card():
        return views.volume_cards(project, lambda volume: None)["volumes"][0]

    assert card()["complete"] is True
    monkeypatch.setattr(standing, "_to_mix", lambda *a: 1)
    seen = card()
    assert seen["standing"] == "book" and seen["complete"] is False


def test_a_volume_with_nothing_made_is_the_only_one_not_started(project, ask):
    (project.text_dir / "vol02").mkdir(parents=True)
    takes_builder.annotated(project, chapter="01")
    cards = ask(planned)
    assert cards["vol01"]["standing"] == cards["vol02"]["standing"] == "empty"
    assert cards["vol01"]["exists"]["planned"] > 0 and cards["vol01"]["exists"]["made"] == 0


def test_a_volume_past_the_boundary_gives_its_counts_and_whether_it_has_news(project, ask):
    from fullcast.events import EventLog

    takes_builder.assembled(project, volume="vol03")
    card = ask()["vol03"]
    assert card["restricted"] and card["followed"] is False
    assert card["exists"]["assembled"] == 1 and "lines" not in card["below"]
    EventLog(project).emit("produce_start", volume="vol03")
    card = ask()["vol03"]
    assert card["followed"] and card["standing"] == "assembled"
    # never planned from its text: what is not recorded is not counted
    assert card["exists"]["plan"] == "unknown" and card["exists"]["planned"] is None
    text = str(card)
    assert not [word for word in takes_builder.SECRETS if word in text]


def with_library(project, folder):
    import dataclasses

    return dataclasses.replace(project, output_dir=folder)


def library_word(project, wanted):
    """The word of vol01's book in the library, once it is ``wanted``."""
    deadline = time.monotonic() + 20
    while True:
        cards = views.volume_cards(project, lambda volume: None)["volumes"]
        word = cards[0]["book"]["library"]
        if word == wanted:
            return cards[0]["book"]
        assert time.monotonic() < deadline, word
        time.sleep(0.02)


def test_the_librarys_book_is_told_from_the_one_made_here(project, tmp_path, monkeypatch):
    monkeypatch.setattr(standing, "LOOK_EVERY", 0.0)
    project = with_library(project, tmp_path / "library")
    (project.text_dir / "vol01").mkdir(parents=True)
    book = make_book(project, "vol01")
    assert library_word(project, "none")["library_path"] is None
    dest, _ = m4b.copy_to_library(project, "vol01", book)
    assert library_word(project, "same")["library_path"] == str(dest)
    made = dest.stat().st_mtime_ns + 60 * 10**9
    make_book(project, "vol01", b"m4b made again")
    os.utime(book, ns=(made, made))
    library_word(project, "older")


def test_a_library_that_does_not_answer_holds_back_no_answer(project, tmp_path, monkeypatch):
    project = with_library(project, tmp_path / "gone")
    (project.text_dir / "vol01").mkdir(parents=True)
    make_book(project, "vol01")
    absent = threading.Event()

    def no_drive(paths):
        absent.wait(20)
        raise OSError(53, "no such network path")

    real = os.stat
    anchor = (tmp_path / "gone").anchor
    stat = lambda path, *a, **k: no_drive(path) if path == anchor else real(path, *a, **k)  # noqa: E731
    monkeypatch.setattr(standing.os, "stat", stat)
    begun = time.monotonic()
    first = views.volume_cards(project, lambda volume: None)["volumes"][0]
    assert first["book"]["library"] == "checking" and time.monotonic() - begun < 5
    monkeypatch.setattr(standing, "PATIENCE", 0.0)  # still waiting past the patience
    library_word(project, "unreachable")
    monkeypatch.setattr(standing, "PATIENCE", 60.0)
    absent.set()  # the drive has said no
    library_word(project, "unreachable")
