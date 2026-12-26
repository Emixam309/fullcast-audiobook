"""The Takes tab's "Go to an instant of the book": its route, then the whole page under plain
``node`` on what the real server answers."""

import json
import shutil

import pytest
import takes_builder
from page_driver import run_page
from takes_builder import SECRETS, assembled
from test_closed_tabs import START
from test_routes import LOOK, work_answers
from ui_client import TOKEN, call

from fullcast.ui.server import make_server


@pytest.fixture
def project(tmp_path):
    project = takes_builder.work(tmp_path)
    for chapter in ("01", "02"):
        assembled(project, chapter=chapter)
        assembled(project, "vol03", chapter)
    return project


def instant(project, index, volume="vol01"):
    line = takes_builder.read_timeline(project, volume, "01")
    take = takes_builder.read_timeline(project, volume, "02")["takes"][index]
    return line["seconds"] + 2.0 + take["start"] + 0.5, take["start"] + 0.5


def test_the_route_gives_the_take_and_refuses_with_a_code(server, project):
    seconds, at = instant(project, 3)
    path = "/api/volumes/vol01/book-time"
    found = call(server, f"{path}?time={seconds}").json()
    assert found == {"chapter": "02", "take": 3, "seconds": seconds, "at": round(at, 3),
                     "inside": True, "approximate": False, "older": False, "volume": "vol01",
                     "restricted": False}  # fmt: skip
    for query, status, code in (("?time=soon", 400, "bad_time"), ("", 400, "bad_time"),
                                ("?time=9:00:00", 404, "past_the_end")):  # fmt: skip
        answer = call(server, path + query)
        assert (answer.status, answer.json()["error"]) == (status, code)
    takes_builder.timeline_file(project, chapter="02").unlink()
    answer = call(server, f"{path}?time=1")
    assert (answer.status, answer.json()["error"]) == (409, "book_not_assembled")


def test_past_the_reading_the_route_gives_numbers_only(server, project):
    seconds, _ = instant(project, 3, "vol03")
    answer = call(server, f"/api/volumes/vol03/book-time?time={seconds}")
    body = answer.body.decode("utf-8")
    assert answer.status == 200 and answer.json()["restricted"] is True
    assert not [word for word in SECRETS if word in body]


GO = (
    START
    + LOOK
    + r"""
await go("#/volume/vol01/takes");
const form = () => byClass(panel("takes"), "book-time")[0];
const field = () => form().children.find((n) => n.tagName === "INPUT");
const chosenCell = () => byClass(panel("takes"), "take-cell")
  .findIndex((n) => n.getAttribute("aria-pressed") === "true");
const said = () => byClass(panel("takes"), "action-said").filter((n) => !n.hidden)
  .map((n) => n.textContent);
const jump = async (text) => { field().value = text; form().fire("submit"); await settle();
  await settle(); };
const now = () => ({ hash: location.hash, cell: chosenCell(), said: said(),
  title: byClass(panel("takes"), "take-detail")[0].children[0].textContent,
  focused: document.activeElement === byClass(panel("takes"), "take-cell")[chosenCell()],
  error: byClass(form(), "action-error")[0].textContent });
seen.hidden = form().hidden;
const route = "/api/volumes/vol01/book-time";
answers[route] = answers.other;
await jump("0:15");
seen.other = now();
answers[route] = answers.same; // in the chapter shown already
await jump("0:16");
seen.same = now();
delete answers[route];
await jump("9:00:00");
seen.refused = now();
await go("#/volume/vol01/takes/01");
seen.left = [said(), field().value];
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_page_opens_the_chapter_and_shows_the_take(tmp_path, project):
    given = work_answers()
    with make_server(project, port=0, token=TOKEN) as server:
        for path in ("chapters", "chapters/01", "chapters/02", "to-listen"):
            path = f"/api/volumes/vol01/{path}"
            given[path] = call(server, path).json()
        for name, index in (("other", 3), ("same", 1)):
            seconds, _ = instant(project, index)
            path = f"/api/volumes/vol01/book-time?time={seconds}"
            given[name] = call(server, path).json()
    given["same"] |= {"inside": False, "older": True}
    seen = run_page(tmp_path / "page", GO, given)
    assert seen["hidden"] is False
    other = seen["other"]
    assert other["hash"] == "#/volume/vol01/takes/02" and other["cell"] == 3 and other["focused"]
    assert other["title"].startswith("Take 4 of 6") and other["error"] == ""
    (said,) = other["said"]
    assert "chapter 02" in said and "take 4" in said and "nearest" not in said
    same = seen["same"]
    assert same["cell"] == 1 and same["hash"] == other["hash"]
    assert "nearest" in same["said"][0] and "older than its chapters" in same["said"][0]
    assert seen["refused"]["error"] and seen["refused"]["cell"] == 1
    assert seen["left"][0] == [], json.dumps(seen)
