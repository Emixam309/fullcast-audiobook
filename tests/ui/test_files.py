"""The registry of servable files and the reading of a part of a file."""

from pathlib import Path

import pytest

from fullcast.ui import files
from fullcast.ui.files import ByteRange, FileRegistry, RangeNotSatisfiable, parse_range, read_part


def sound(root: Path, name: str = "a.wav", size: int = 100) -> Path:
    path = root / "build" / "takes" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(range(256)) * (size // 256) + bytes(range(size % 256)))
    return path


def test_an_id_is_opaque_and_says_nothing_of_the_file(tmp_path):
    registry = FileRegistry([tmp_path])
    path = sound(tmp_path, "secret-name.wav")
    file_id = registry.register(path)
    assert files.ID_RE.fullmatch(file_id)
    assert "secret" not in file_id and "wav" not in file_id
    entry = registry.lookup(file_id)
    assert entry.path == path.resolve()
    assert entry.content_type == "audio/wav"


def test_the_same_file_keeps_its_id_unless_blind(tmp_path):
    registry = FileRegistry([tmp_path])
    path = sound(tmp_path)
    first = registry.register(path)
    assert registry.register(path) == first
    blind = registry.register(path, blind=True)
    assert blind != first
    assert registry.register(path, blind=True) != blind  # never given twice
    assert registry.register(path) == first  # a blind id is never the one shown elsewhere
    assert registry.lookup(blind).path == path.resolve()


@pytest.mark.parametrize(
    "name, expected",
    [("a.wav", "audio/wav"), ("a.flac", "audio/flac"), ("a.mp3", "audio/mpeg"),
     ("a.m4a", "audio/mp4"), ("A.WAV", "audio/wav"), ("a.ogg", "audio/ogg")],
)  # fmt: skip
def test_content_type_by_extension(tmp_path, name, expected):
    registry = FileRegistry([tmp_path])
    assert registry.lookup(registry.register(sound(tmp_path, name))).content_type == expected


def test_only_sounds_inside_the_roots_are_listed(tmp_path):
    root = tmp_path / "work"
    registry = FileRegistry([root])
    outside = sound(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="outside"):
        registry.register(outside)
    with pytest.raises(ValueError, match="outside"):
        registry.register(root / ".." / "elsewhere" / "build" / "takes" / "a.wav")
    text = root / "project.toml"
    text.parent.mkdir(parents=True)
    text.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="sound"):
        registry.register(text)
    with pytest.raises(ValueError, match="no such file"):
        registry.register(root / "missing.wav")


@pytest.mark.parametrize(
    "file_id",
    ["", "..", "../project.toml", "..%2Fproject.toml", "C:\\x", "a" * 21, "a" * 65, "ab/cd" * 6,
     None, 3],
)  # fmt: skip
def test_lookup_of_anything_not_listed_is_none(tmp_path, file_id):
    registry = FileRegistry([tmp_path])
    registry.register(sound(tmp_path))
    assert registry.lookup(file_id) is None


def test_an_unknown_id_of_the_right_shape_is_none(tmp_path):
    registry = FileRegistry([tmp_path])
    assert registry.lookup("A" * 32) is None


def test_the_oldest_ids_are_forgotten_past_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "MAX_ENTRIES", 3)
    registry = FileRegistry([tmp_path])
    ids = [registry.register(sound(tmp_path, f"{n}.wav")) for n in range(4)]
    assert registry.lookup(ids[0]) is None
    assert all(registry.lookup(i) for i in ids[1:])
    # a forgotten file registered again gets a new id
    assert registry.register(tmp_path / "build" / "takes" / "0.wav") != ids[0]


@pytest.mark.parametrize(
    "header, expected",
    [
        (None, None),
        ("", None),
        ("bytes=0-9", ByteRange(0, 9)),
        ("bytes=10-", ByteRange(10, 99)),
        ("bytes=-5", ByteRange(95, 99)),
        ("bytes=-500", ByteRange(0, 99)),
        ("bytes=90-500", ByteRange(90, 99)),
        ("bytes=0-0", ByteRange(0, 0)),
        ("bytes=0-1,5-6", None),  # several ranges: the whole file
        ("items=0-9", None),
        ("bytes=9-3", None),
        ("bytes=-", None),
        ("garbage", None),
        ("bytes=" + "9" * 5000 + "-", None),  # not a number of a sound: ignored, never parsed
        ("bytes=-" + "9" * 16, None),
        ("bytes=0-" + "9" * 15, ByteRange(0, 99)),
    ],
)
def test_parse_range(header, expected):
    assert parse_range(header, 100) == expected


@pytest.mark.parametrize("header", ["bytes=100-", "bytes=150-200", "bytes=-0"])
def test_a_range_past_the_end_is_not_satisfiable(header):
    with pytest.raises(RangeNotSatisfiable):
        parse_range(header, 100)


def test_a_long_file_is_read_in_chunks(tmp_path):
    path = sound(tmp_path, size=10_000)
    chunks = list(read_part(path, 1000, 5000, chunk=1024))
    assert [len(c) for c in chunks] == [1024] * 4 + [904]
    assert b"".join(chunks) == path.read_bytes()[1000:6000]


def test_a_file_rewritten_gets_a_new_id_and_its_old_id_is_no_longer_served(tmp_path):
    """The id of a file names its content as it was listed (size and time): a chapter
    assembled again, an extract rewritten, gets a new address, and the old address never
    serves the new bytes (the player would play them against the old timeline)."""
    import os

    registry = FileRegistry([tmp_path])
    path = sound(tmp_path, size=100)
    first = registry.register(path)
    assert registry.register(path) == first  # unchanged: the same id
    path.write_bytes(b"x" * 120)  # another size
    assert registry.lookup(first) is None
    second = registry.register(path)
    assert second != first and registry.lookup(second).path == path.resolve()
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))  # same size, later
    assert registry.lookup(second) is None
    third = registry.register(path)
    assert third not in (first, second)
    assert registry.register(path) == third


def test_a_part_is_read_whole_and_the_file_let_go_before_it_is_sent(tmp_path, monkeypatch):
    """On Windows a file open for reading cannot be replaced: a part asked by Range is read
    whole (at most MAX_PART bytes) and the file closed, so that lot 1 can assemble the
    chapter again while the page plays it."""
    import os

    monkeypatch.setattr(files, "MAX_PART", 1000)
    registry = FileRegistry([tmp_path])
    path = sound(tmp_path, size=300_000)
    old = path.read_bytes()
    entry = registry.lookup(registry.register(path))
    start, end, size, data = files.read_window(entry, "bytes=500-")
    assert (start, end, size, data) == (500, 1499, 300_000, old[500:1500])  # less than asked
    other = path.with_name("new.part")
    other.write_bytes(b"n" * 5000)
    os.replace(other, path)  # nothing holds the file
    with pytest.raises(FileNotFoundError):  # the old address does not read the new file
        files.read_window(entry, "bytes=0-9")
    fresh = registry.lookup(registry.register(path))
    assert files.read_window(fresh, "bytes=0-9")[3] == b"n" * 10


def test_a_file_changed_while_it_is_sent_in_pieces_stops_the_sending(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "MAX_PART", 100)
    registry = FileRegistry([tmp_path])
    path = sound(tmp_path, size=1000)
    old = path.read_bytes()
    entry = registry.lookup(registry.register(path))
    assert b"".join(files.iter_pieces(entry)) == old
    pieces = files.iter_pieces(entry)
    first = next(pieces)
    path.write_bytes(b"z" * 1000)  # the same size, another time: another file
    import os

    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    with pytest.raises(files.FileChanged):
        next(pieces)
    assert first == old[:100]
