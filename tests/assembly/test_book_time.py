"""From an instant of the finished book to the take heard there."""

import os

import pytest

from book_builder import assembled, book_work, finished, mixed
from fullcast.assembly import book_time
from fullcast.assembly.chapter import chapter_path, read_chapter


@pytest.fixture
def project(tmp_path):
    return book_work(tmp_path)


def timeline(project, chapter, volume="vol01"):
    return read_chapter(chapter_path(project.root, volume, chapter), project)


def length(line):
    return line.samples / line.rate


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("1:02:03", 3723), ("62:03", 3723), ("3723", 3723), ("1h02m03", 3723),
     ("1 h 02 min 03 s", 3723), ("1h02", 3720), ("12m", 720), ("0:05", 5)],
)  # fmt: skip
def test_an_instant_is_written_in_several_ways(text, seconds):
    assert book_time.parse_time(text) == seconds


@pytest.mark.parametrize("text", ["", "soon", "1:75", "1:75:00", "1h75m", "-3", "1:2:3:4"])
def test_what_is_no_instant_is_refused(text):
    with pytest.raises(book_time.BookTimeError) as refused:
        book_time.parse_time(text)
    assert refused.value.code == "bad_time"


def test_the_middle_of_the_second_chapter_falls_on_its_take(project):
    first, second = timeline(project, "01"), timeline(project, "02")
    finished(project, book_time.read_book(project, "vol01").seconds)
    book = book_time.read_book(project, "vol01")
    middle = second.takes[3]
    place = book.at(length(first) + 2.0 + middle.start + 0.4)
    assert (place.chapter, place.take.index, place.takes) == ("02", 3, 6)
    assert place.take.key == middle.key and place.take.mark == middle.mark
    assert place.take.segments == middle.segment_ids
    assert place.at == pytest.approx(middle.start + 0.4)
    assert place.inside and not place.approximate and book.made and not book.older
    voice, text = book_time.words_of(project, "vol01", "02", place.take.segments)
    assert (voice, text) == ("narrator", "said Ilse.")


def test_a_mixed_chapter_counts_its_music_and_its_instant_is_the_voice_s(project):
    first, second = timeline(project, "01"), timeline(project, "02")
    lasts = mixed(project, first, lead=5.0, tail=3.0)
    mixed(project, second, lead=4.0)
    book = book_time.read_book(project, "vol01")
    place = book.at(lasts + 2.0 + 4.0 + second.takes[3].start + 0.4)
    assert (place.chapter, place.take.index, place.inside) == ("02", 3, True)
    assert place.at == pytest.approx(second.takes[3].start + 0.4)
    # the music before the voice, then after it: the first and the last take
    before, after = book.at(1.0), book.at(lasts - 0.5)
    assert (before.chapter, before.take.index, before.at, before.inside) == ("01", 0, 0.0, False)
    assert (after.chapter, after.take.index, after.inside) == ("01", 5, False)


def test_a_silence_gives_the_nearest_take(project):
    first = timeline(project, "01")
    book = book_time.read_book(project, "vol01")
    index = max(range(1, 6), key=lambda i: first.takes[i].pause)
    take, before = first.takes[index], first.takes[index - 1]
    near_end = book.at(before.end + 0.01)
    near_start = book.at(take.start - 0.01)
    assert (near_end.take.index, near_end.inside) == (index - 1, False)
    assert (near_start.take.index, near_start.inside) == (index, False)
    # between two chapters: the last take of the one, then the first of the other
    end = length(first)
    assert [(p.chapter, p.take.index) for p in (book.at(end + 0.1), book.at(end + 1.9))] == [
        ("01", 5), ("02", 0)]  # fmt: skip


def test_past_the_end_or_a_chapter_not_assembled_is_refused(project):
    book = book_time.read_book(project, "vol01")
    assert book.at(book.seconds).chapter == "03"
    with pytest.raises(book_time.BookTimeError, match="past the end") as refused:
        book.at(book.seconds + 1)
    assert refused.value.code == "past_the_end"
    chapter_path(project.root, "vol01", "02").unlink()
    with pytest.raises(book_time.BookTimeError, match="1 chapter") as refused:
        book_time.read_book(project, "vol01")
    assert refused.value.code == "book_not_assembled"


def test_a_book_older_than_its_chapters_is_said_and_answered(project):
    path = finished(project, book_time.read_book(project, "vol01").seconds)
    os.utime(path, ns=(1, 1))
    book = book_time.read_book(project, "vol01")
    assert book.older and book.at(0.5).take.index == 0
    # a mix of another voice: the book is to be made again too
    mixed(project, timeline(project, "01"))
    assembled(project, "vol01", "01", seconds=1.5)
    finished(project, book_time.read_book(project, "vol01").seconds)
    os.utime(path, ns=(2**62, 2**62))
    assert book_time.read_book(project, "vol01").older


def test_a_volume_with_music_whose_book_was_made_without_it(project):
    first = timeline(project, "01")
    voices = sum(length(timeline(project, c)) for c in ("01", "02", "03")) + 4.0
    lasts = mixed(project, first, lead=30.0)
    finished(project, voices)
    book = book_time.read_book(project, "vol01")
    assert book.seconds == pytest.approx(voices) and book.at(0.5).inside
    finished(project, voices - length(first) + lasts)
    assert book_time.read_book(project, "vol01").at(0.5).inside is False


def test_a_book_made_before_more_music_keeps_its_music_and_is_said_older(project):
    first, second = timeline(project, "01"), timeline(project, "02")
    start = mixed(project, first, lead=25.0, tail=0.0) + 2.0
    path = finished(project, book_time.read_book(project, "vol01").seconds)
    assert not book_time.read_book(project, "vol01").older
    mixed(project, timeline(project, "03"), lead=70.0)  # nearer to no music than to this
    os.utime(path, ns=(2**62, 2**62))  # said by its length, whatever the dates
    book = book_time.read_book(project, "vol01")
    place = book.at(start + second.takes[3].start + 0.4)
    assert (place.chapter, place.take.index, place.inside) == ("02", 3, True)
    assert book.older
