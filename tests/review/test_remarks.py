"""The remarks the owner leaves on a take, and the AI marking them done."""

from __future__ import annotations

import json

import pytest

from fullcast.review.remarks import DONE_FILE, REMARKS_FILE, RemarkLog
from fullcast.review.requests import ReviewError


@pytest.fixture
def log(project):
    return RemarkLog(project)


def test_add_appends_one_json_line_and_returns_an_id(log, project):
    first = log.add("vol01", "07", "0012", "The miller sounds sleepy here.")
    second = log.add("vol01", "07", "0013", "Too fast.")
    lines = (project.root / REMARKS_FILE).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["id"] for line in lines] == [first, second]
    record = json.loads(lines[0])
    assert record["volume"] == "vol01" and record["chapter"] == "07"
    assert record["segment_id"] == "0012" and record["text"] == "The miller sounds sleepy here."
    assert record["at"]
    assert first < second


def test_pending_lists_what_is_not_done_and_done_is_its_own_file(log, project):
    first = log.add("vol01", "07", "0012", "Sleepy.")
    second = log.add("vol02", "01", "0003", "A click at the end.")
    before = (project.root / REMARKS_FILE).read_bytes()
    log.mark_done(first)
    assert [r["id"] for r in log.pending()] == [second]
    assert (project.root / REMARKS_FILE).read_bytes() == before  # one author per file
    assert first in json.loads((project.root / DONE_FILE).read_text(encoding="utf-8"))["done"]
    log.mark_done(first)  # twice is harmless
    assert [r["id"] for r in RemarkLog(project).pending()] == [second]


def test_mark_done_refuses_an_unknown_id(log):
    log.add("vol01", "07", "0012", "Sleepy.")
    with pytest.raises(ReviewError):
        log.mark_done("20260101-000000-000000-abcd")
    with pytest.raises(ReviewError):
        log.mark_done("../x")


@pytest.mark.parametrize(
    "args",
    [
        ("book1", "07", "0012", "x"),
        ("vol01", "seven", "0012", "x"),
        ("vol01", "07", "a b", "x"),
        ("vol01", "07", "0012", "  "),
        ("vol01", "07", "0012", "x" * 10001),
    ],
)
def test_add_checks_its_fields(log, args):
    with pytest.raises(ReviewError):
        log.add(*args)


def test_a_truncated_line_is_skipped_not_fatal(log, project):
    first = log.add("vol01", "07", "0012", "Sleepy.")
    path = project.root / REMARKS_FILE
    path.write_bytes(path.read_bytes() + b'{"id": "2026')
    second = log.add("vol01", "07", "0013", "Fast.")
    assert [r["id"] for r in log.pending()] == [first, second]


def test_no_remark_file_means_no_remark(log):
    assert log.pending() == []


LINE_BREAKERS = ["plain", "line one\u2028line two", "x\x85y", "a\u2029b"]


def test_a_text_holding_what_python_takes_for_a_line_break_survives(log, project):
    """U+2028, U+2029 and U+0085 are written as they are (ensure_ascii=False) and are no line
    end of the file: a reader that split on them lost the remark, and the next add erased it."""
    ids = [log.add("vol01", "07", "0012", text) for text in LINE_BREAKERS]
    assert [r["text"] for r in RemarkLog(project).pending()] == LINE_BREAKERS
    later = log.add("vol01", "07", "0013", "later")
    kept = RemarkLog(project).pending()
    assert [r["id"] for r in kept] == [*ids, later]
    assert [r["text"] for r in kept] == [*LINE_BREAKERS, "later"]
    assert (project.root / REMARKS_FILE).read_bytes().count(b"\n") == 5


def test_the_remarks_are_read_once_their_file_is_no_longer_being_replaced(project, monkeypatch):
    """C/M-4 (part): Windows refuses a read while the server replaces the file: the read is
    tried again, as ``read_json`` does, instead of ending ``remarks list`` with a traceback."""
    from pathlib import Path

    log = RemarkLog(project)
    log.add("vol01", "01", "0001", "Kept.")
    real = Path.read_bytes
    refused = []

    def busy(self):
        if self == log.path and len(refused) < 2:
            refused.append(self)
            raise PermissionError(13, "being replaced")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", busy)
    assert [r["text"] for r in log.pending()] == ["Kept."]
    assert len(refused) == 2
