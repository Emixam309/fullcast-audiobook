"""``fullcast remarks bookmarks``: the bookmarks of an Audiobookshelf server made remarks, with
a server of the test on 127.0.0.1 that answers as the real one does."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from book_builder import book_work, finished
from fullcast import cli
from fullcast.assembly import m4b
from fullcast.assembly.book_time import read_book
from fullcast.engine.plan import build_plan
from fullcast.project import Project
from fullcast.review.remarks import RemarkLog

TOKEN = "tok-3f9a77c1e5"
STORY = ("Zq", "Ilse", "Brann", "narrator", "orchard")
MADE = 4000000000000  # a bookmark left after any book made here


class Shelf:
    """The server: its bookmarks, the files of its items, and the requests it received."""

    def __init__(self):
        self.bookmarks, self.items, self.requests = [], {}, []
        self.redirect = None
        shelf = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                shelf.requests.append((self.command, self.path, self.headers["Authorization"]))
                if shelf.redirect:
                    self.send_response(302)
                    self.send_header("Location", shelf.redirect + self.path)
                    self.end_headers()
                    return
                status, body = shelf.answer(self.path, self.headers["Authorization"])
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path, authorization):
        if authorization != f"Bearer {TOKEN}":
            return 401, b"Unauthorized"
        if path == "/abs/api/me/bookmarks":
            return 200, {"bookmarks": self.bookmarks}
        item = path.removeprefix("/abs/api/items/").removesuffix("?expanded=1")
        if item not in self.items:
            return 404, b"Not Found"
        rows = [{"metadata": {"filename": name}} for name in self.items[item]]
        return 200, {"id": item, "media": {"audioFiles": rows}, "libraryFiles": rows}

    def mark(self, item, time, title, made=MADE):
        self.bookmarks.append(
            {"libraryItemId": item, "title": title, "time": time, "createdAt": made}
        )

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def shelf():
    shelf = Shelf()
    yield shelf
    shelf.close()


@pytest.fixture
def project(tmp_path, shelf, monkeypatch):
    """Two volumes assembled, vol03 past the reading, both in the library of the server."""
    monkeypatch.setenv("AUDIOBOOKSHELF_TOKEN", TOKEN)
    project = book_work(tmp_path, chapters=("01", "02"))
    for volume in ("vol01", "vol03"):
        finished(project, read_book(project, volume).seconds, volume)
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    text = text.replace('# output_dir = "../library"', 'output_dir = "../library"')
    config.write_text(text + f'\n[audiobookshelf]\nurl = "{shelf.url}/abs/"\n', encoding="utf-8")
    project = Project.load(project.root)
    for volume in ("vol01", "vol03"):
        name = m4b.library_path(project, volume).name
        shelf.items[f"li_{volume}"] = ["cover.jpg", name.upper()]
    shelf.items["li_other"] = ["Another book.m4b"]
    return project


def run(project, capsys, *args):
    code = cli.main(["remarks", "bookmarks", *args, "--project", str(project.root)])
    seen = capsys.readouterr()
    assert TOKEN not in seen.out + seen.err
    for path in project.root.parent.rglob("*"):
        assert not path.is_file() or TOKEN.encode() not in path.read_bytes(), path
    return code, seen.out, seen.err


def test_each_bookmark_of_a_volume_becomes_a_remark_once(project, shelf, capsys):
    place = read_book(project, "vol01").at(13)
    assert place.inside
    shelf.mark("li_vol01", 13, "Too\nloud\u2028here")
    shelf.mark("li_vol01", 1, "")
    shelf.mark("li_other", 5, "Not mine")
    shelf.mark("li_gone", 5, "Removed")
    code, out, _ = run(project, capsys)
    assert code == 0
    assert "4 bookmark(s): 2 imported, 0 imported before, 1 in other books, 1 of items" in out
    assert (f"vol01 at 0:13: chapter {place.chapter}, take {place.take.index + 1} of 6: "
            "Too loud here") in out  # fmt: skip
    assert "Not mine" not in out and "Removed" not in out
    first, second = RemarkLog(project).records()
    assert first["text"] == "[0:01]" and first["id"] < second["id"]
    assert {k: v for k, v in second.items() if k not in ("id", "at", "done")} == {
        "volume": "vol01", "chapter": place.chapter, "segment_id": place.take.segments[0],
        "take": place.take.key, "mark": place.take.mark, "text": "[0:13] Too loud here",
        "source": "audiobookshelf",
        "bookmark": {"item": "li_vol01", "time": 13, "createdAt": MADE}}  # fmt: skip
    assert {method for method, _, _ in shelf.requests} == {"GET"}

    # marked done, it is still not taken again; the file is not even written
    RemarkLog(project).mark_done(second["id"])
    before = RemarkLog(project).path.stat().st_mtime_ns
    code, out, _ = run(project, capsys)
    assert code == 0 and "0 imported, 2 imported before" in out
    assert RemarkLog(project).path.stat().st_mtime_ns == before
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    assert "[0:01]" in capsys.readouterr().out


def doubts(project):
    return [r.get("doubts") for r in RemarkLog(project).records()]


def listed(project, capsys):
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    return capsys.readouterr().out.splitlines()


def test_a_bookmark_left_before_the_book_was_made_again_keeps_the_doubt(project, shelf, capsys):
    made = m4b.book_path(project, "vol01").stat().st_mtime_ns // 1_000_000
    shelf.mark("li_vol01", 13, "Before", made - 60_000)
    shelf.mark("li_vol01", 13.2, "After", made + 60_000)
    shelf.mark("li_vol01", 13.5, "No date", None)
    code, out, _ = run(project, capsys)
    assert code == 0 and out.count("the book was made again since the bookmark") == 1
    assert doubts(project) == [["remade_book"], None, None]
    before, after, undated = listed(project, capsys)
    assert "[take not certain: the book was made again since the bookmark]" in before
    assert "not certain" not in after + undated


def test_the_other_doubts_are_kept_too(project, shelf, capsys):
    book = read_book(project, "vol01")
    shelf.mark("li_vol01", book.chapters[0].end + 0.5, "Between two chapters")
    assert run(project, capsys)[0] == 0
    path = m4b.book_path(project, "vol01")
    os.utime(path, (1_600_000_000, 1_600_000_000))  # its chapters were made after it
    shelf.mark("li_vol01", 13, "Of an old book")
    assert run(project, capsys)[0] == 0
    assert doubts(project) == [["approximate"], ["older_book"]]
    nearest, older = listed(project, capsys)
    assert "take not certain: the nearest one or a guess" in nearest
    assert "take not certain: the book was older than its chapters" in older


def test_a_dry_run_shows_the_same_and_writes_nothing(project, shelf, capsys):
    shelf.mark("li_vol01", 12, "Too loud")
    code, out, _ = run(project, capsys, "--dry-run")
    assert code == 0 and "1 to import (nothing written)" in out and "Too loud" in out
    assert not RemarkLog(project).path.exists()


def test_past_the_reading_it_is_imported_and_its_title_not_shown(project, shelf, capsys):
    shelf.mark("li_vol03", 12, "Zq title of Ilse")
    code, out, err = run(project, capsys)
    assert code == 0 and "vol03 at 0:12: chapter" in out and "title hidden" in out
    assert not [word for word in STORY if word in out + err]
    (remark,) = RemarkLog(project).records()
    assert remark["text"] == "[0:12] Zq title of Ilse"
    assert cli.main(["remarks", "list", "--project", str(project.root)]) == 0
    seen = capsys.readouterr()
    assert not [word for word in STORY if word in seen.out + seen.err]


def test_what_cannot_be_placed_is_counted_and_the_rest_imported(project, shelf, capsys):
    shelf.mark("li_vol01", 90000, "Past the end")
    shelf.mark("li_vol01", 12, "Kept")
    shelf.mark("li_vol03", 12, "Not assembled")
    (project.root / "build/chapters/vol03/02.wav").unlink()
    code, out, _ = run(project, capsys)
    assert code == 0 and "1 imported" in out
    assert "vol01: 1 bookmark(s) past the end" in out
    assert "vol03: 1 bookmark(s) left out" in out
    assert [r["text"] for r in RemarkLog(project).records()] == ["[0:12] Kept"]


def test_volumes_that_share_a_file_name_are_refused(project, shelf, capsys):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    line = 'output_dir = "../library"\n'
    config.write_text(text.replace(line, line + 'output_name = "{vol}/{title}.m4b"\n'), "utf-8")
    code, _, err = run(project, capsys)
    assert code == 1 and "vol01 and vol03 have the same file name" in err and "{number}" in err


@pytest.mark.parametrize("token, said", [
    (None, "set the environment variable AUDIOBOOKSHELF_TOKEN"),
    (f"Bearer {TOKEN}", "does not hold a token alone"),
    (f"{TOKEN}\nx", "does not hold a token alone"),
])  # fmt: skip
def test_no_usable_token(project, shelf, capsys, monkeypatch, token, said):
    monkeypatch.delenv("AUDIOBOOKSHELF_TOKEN")
    if token:
        monkeypatch.setenv("AUDIOBOOKSHELF_TOKEN", token)
    code, out, err = run(project, capsys)
    assert code == 1 and said in err and out == "" and shelf.requests == []


def test_a_token_refused(project, capsys, monkeypatch):
    monkeypatch.setenv("AUDIOBOOKSHELF_TOKEN", "tok-of-yesterday")
    code, _, err = run(project, capsys)
    assert code == 1 and "refuses the token" in err and "401" in err
    assert "tok-of-yesterday" not in err


def test_a_server_that_does_not_answer(project, shelf, capsys):
    shelf.close()
    code, _, err = run(project, capsys)
    assert code == 1 and "does not answer" in err


def test_a_redirection_is_not_followed(project, shelf, capsys):
    other = Shelf()
    try:
        shelf.redirect = other.url
        code, _, err = run(project, capsys)
    finally:
        other.close()
    assert code == 1 and "302" in err and other.requests == []


def test_no_address_in_the_project(tmp_path, capsys):
    project = book_work(tmp_path, chapters=("01",), volumes=("vol01",))
    code, _, err = run(project, capsys)
    assert code == 1 and "[audiobookshelf]" in err


def test_the_address_changes_no_take(project):
    config = project.config_path
    with_it = [take.key for take in build_plan(project, "vol01", "01")]
    config.write_text(config.read_text("utf-8").split("\n[audiobookshelf]\n")[0], "utf-8")
    without = Project.load(project.root)
    assert without.audiobookshelf_url is None
    assert [take.key for take in build_plan(without, "vol01", "01")] == with_it
