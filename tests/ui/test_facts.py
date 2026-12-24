"""The facts a volume's card has beyond what exists on the disk (``ui.facts``): its voices, the
takes to listen to, its music, the step a run would start from. Known by a thread, never
awaited by an answer; counts and fixed words only for a volume past the boundary. And, step by
step, the counts each of the eight steps of a volume is told by."""

import json
import struct
import time

import music_ui_builder
import pytest
import takes_builder
import voices_builder
from test_kept_answers import MISHEARD
from test_music_volume_api import rendered

from fullcast import produce
from fullcast.assembly import m4b
from fullcast.produce_state import STATE_FORMAT
from fullcast.ui import facts, standing, views, voices_api, warmup

OTHER = [{"volume": "vol09", "what": "production"}]


@pytest.fixture(autouse=True)
def looks_at_once(monkeypatch):
    monkeypatch.setattr(facts, "LOOK_EVERY", 0.0)
    monkeypatch.setattr(standing, "LOOK_EVERY", 0.0)
    monkeypatch.setattr(facts, "SOON", 0.0)


def cards(project):
    found = views.volume_cards(project, lambda volume: None)["volumes"]
    return {card["volume"]: card for card in found}


def settled(project):
    """The cards once every look asked for has ended."""
    for asked in (False, True):  # a look asked for before is let end first
        if asked:
            cards(project)
        deadline = time.monotonic() + 20
        while (
            facts._looking
            or standing._planning
            or any(library._looking for library in standing._libraries.values())
        ):
            assert time.monotonic() < deadline
            time.sleep(0.01)
    return cards(project)


def m4b_file(path, seconds, scale=1000, version=0):
    """The boxes of a book its length is read from, the sound before them."""
    if version:
        body = struct.pack(">I", 1 << 24) + bytes(16) + struct.pack(">IQ", scale, seconds * scale)
    else:
        body = bytes(12) + struct.pack(">II", scale, seconds * scale)
    header = struct.pack(">I4s", len(body) + 88, b"mvhd") + body + bytes(80)
    moov = struct.pack(">I4s", len(header) + 8, b"moov") + header
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack(">I4s", 108, b"mdat") + bytes(100) + moov)


def test_nothing_is_said_known_before_it_is_looked_at(tmp_path):
    project = voices_builder.work(tmp_path)
    first = cards(project)
    assert first["vol01"]["voices"] == first["vol01"]["listen"] == {"known": "checking"}
    assert first["vol03"]["voices"] == {"known": "checking"}
    assert first["vol01"]["music"] is None  # the work has none


def test_the_voices_of_a_volume_missing_to_complete_and_to_approve(tmp_path):
    project = voices_builder.work(tmp_path)
    seen = settled(project)
    told = voices_api.analysis_of(project, "vol01")
    waiting = [v for v in told.voices if v.required and v.state != "approved"]
    # Ilse reads in fear, which no reference of hers says
    assert seen["vol01"]["voices"] == {"known": "known", "count": len(told.voices),
                                       "missing": 0, "incomplete": 1,
                                       "to_approve": len(waiting)}  # fmt: skip
    assert waiting
    assert seen["vol03"]["voices"]["count"] == len(told.voices)  # past the boundary: counts
    data = voices_builder.cast_data(project)
    del data["voices"]["Brann"]
    voices_builder.write_cast(project, data)
    voices = settled(project)["vol01"]["voices"]
    assert voices["missing"] == 1 and voices["incomplete"] == 1
    (project.root / "cast.json").write_text("{", encoding="utf-8")
    assert settled(project)["vol01"]["voices"] == {"known": "unknown"}


def test_the_places_to_listen_to_and_the_chapter_with_the_most(tmp_path):
    project = takes_builder.work(tmp_path)
    takes_builder.assembled(project, segments=takes_builder.SEGMENTS[:2])
    takes_builder.assembled(project, volume="vol03")
    assert settled(project)["vol01"]["listen"] == {"known": "known", "count": 0, "chapter": None}
    line = takes_builder.narr("0001", 1, "Zq another line.")
    takes_builder.assembled(project, chapter="02", segments=(line,), verdicts={"0001": MISHEARD})
    seen = settled(project)
    assert seen["vol01"]["listen"] == {"known": "known", "count": 1, "chapter": "02"}
    assert "listen" not in seen["vol03"]
    assert not [word for word in takes_builder.SECRETS if word in str(seen["vol03"])]


def test_beside_a_work_the_takes_and_the_volumes_past_the_boundary_wait(tmp_path, monkeypatch):
    project = voices_builder.work(tmp_path)
    with monkeypatch.context() as during:
        during.setattr(views, "_work", lambda *a: iter(OTHER))
        seen = settled(project)
        assert seen["vol01"]["voices"]["known"] == "known"  # approving goes on beside a work
        assert seen["vol01"]["listen"] == seen["vol03"]["voices"] == {"known": "checking"}
    seen = settled(project)
    assert seen["vol01"]["listen"]["known"] == seen["vol03"]["voices"]["known"] == "known"


def test_a_volume_being_made_ready_is_looked_at_after(tmp_path, monkeypatch):
    project = voices_builder.work(tmp_path)
    monkeypatch.setitem(warmup._waiting, str(project.root), {"vol01": None})
    seen = settled(project)
    assert seen["vol01"]["voices"] == seen["vol03"]["voices"] == {"known": "checking"}
    monkeypatch.setitem(warmup._waiting, str(project.root), {})
    assert settled(project)["vol01"]["voices"]["known"] == "known"


def test_the_music_of_a_volume_its_bookends_and_what_it_covers(project):
    project = music_ui_builder.bookend_volume(project)
    seen = settled(project)["vol01"]
    assert seen["music"] == {"known": "known", "bookends": 3, "coverage": None}  # nothing mixed
    rendered(project, "vol01", "01")
    assert settled(project)["vol01"]["music"]["coverage"] == 0.25


def test_the_length_of_the_book_is_read_from_its_header(tmp_path):
    project = takes_builder.work(tmp_path)
    (project.text_dir / "vol01").mkdir(parents=True)
    book = m4b.book_path(project, "vol01")
    for version in (0, 1):
        m4b_file(book, 3723, version=version)
        assert m4b.book_seconds(book) == 3723.0
    seen = cards(project)["vol01"]["book"]
    assert seen["seconds"] == 3723.0 and seen["size"] == book.stat().st_size
    assert views._is_timestamp(seen["made_at"]) and seen["library_at"] is None
    for broken in (b"m4b", b"", book.read_bytes()[:140]):
        book.write_bytes(broken)
        assert m4b.book_seconds(book) is None


def test_the_step_a_run_would_start_from(tmp_path, monkeypatch):
    project = takes_builder.work(tmp_path)
    takes_builder.assembled(project)
    now = dict.fromkeys(produce.STEPS, "same")
    monkeypatch.setattr(produce, "FINGERPRINTS", {s: lambda run, s=s: now[s] for s in now})
    assert settled(project)["vol01"]["next_step"] is None  # never ran here
    state = project.root / "build" / "produce" / "vol01.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    steps = {s: {"fingerprint": "same"} for s in produce.STEPS if s != "copy"}
    state.write_text(json.dumps({"format": STATE_FORMAT, "steps": steps, "chapters": {}}),
                     encoding="utf-8")  # fmt: skip
    assert settled(project)["vol01"]["next_step"] == "copy"
    now["retakes"] = "changed"
    assert settled(project)["vol01"]["next_step"] == "copy"  # no file changed: not read again
    (project.root / "lexicon.tsv").write_text("heading\theddin\n", encoding="utf-8")
    assert settled(project)["vol01"]["next_step"] == "retakes"


def test_the_counts_of_each_step_as_it_goes_on(tmp_path, monkeypatch):
    """The eight steps by what the card says of each: nothing, a part, all of it, too old."""
    import dataclasses
    import os

    project = dataclasses.replace(takes_builder.work(tmp_path), output_dir=tmp_path / "library")
    text = project.text_dir / "vol01"
    text.mkdir(parents=True)

    def seen():
        return settled(project)["vol01"]

    def said(*names):
        exists = seen()["exists"]
        return tuple(exists[name] for name in names)

    assert said("chapters", "annotated", "planned", "assembled") == (0, 0, 0, 0)
    for chapter in ("01", "02"):
        (text / f"{chapter}.txt").write_text("Words.\n", encoding="utf-8")
    assert said("chapters", "annotated") == (2, 0)
    assert seen()["voices"] == {"known": "known", "count": 0, "missing": 0, "incomplete": 0,
                                "to_approve": 0}  # fmt: skip
    takes_builder.annotated(project, chapter="01")
    assert said("chapters", "annotated", "made") == (2, 1, 0)
    takes_builder.assembled(project, chapter="01")
    planned, made = said("planned", "made")
    assert planned == made > 0 and said("annotated", "assembled") == (1, 1)
    takes_builder.annotated(project, chapter="02", segments=(
        *takes_builder.SEGMENTS, takes_builder.narr("0099", 99, "Zq another line.")))  # fmt: skip
    planned, made = said("planned", "made")
    assert planned > made > 0 and said("annotated", "assembled") == (2, 1)
    assert said("to_mix", "mixed") == (0, 0)

    assert (seen()["book"]["made"], seen()["book"]["library"]) == (False, "none")
    book = m4b.book_path(project, "vol01")
    m4b_file(book, 60)
    dest, _ = m4b.copy_to_library(project, "vol01", book)
    told = seen()["book"]
    assert told["made"] and not told["stale"] and told["library"] == "same"
    assert views._is_timestamp(told["library_at"])
    old = book.stat().st_mtime_ns - 3600 * 10**9
    os.utime(dest, ns=(old, old))
    assert seen()["book"]["library"] == "older"
    os.utime(book, ns=(old, old))
    assert seen()["book"]["stale"] is True
