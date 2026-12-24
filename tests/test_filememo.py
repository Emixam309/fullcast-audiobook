"""What the page's server keeps of the files it reads (``fullcast.filememo``)."""

from __future__ import annotations

import os

from fullcast import filememo
from fullcast.engine.keys import HASHES_FILE, FileHashes


class Reader:
    def __init__(self, path):
        self.path, self.calls = path, 0

    def __call__(self):
        self.calls += 1
        return self.path.read_text(encoding="utf-8")


def test_a_command_reads_every_time(tmp_path):
    path = tmp_path / "one.txt"
    path.write_text("a", encoding="utf-8")
    reader = Reader(path)
    assert [filememo.read("t", path, reader) for _ in range(2)] == ["a", "a"]
    assert reader.calls == 2


def test_a_file_is_read_again_only_when_it_changes(tmp_path):
    path = tmp_path / "two.txt"
    path.write_text("a", encoding="utf-8")
    reader = Reader(path)
    for _ in range(2):
        with filememo.keeping():
            assert filememo.read("t", path, reader) == "a"
    assert reader.calls == 1
    before = path.stat()
    other = tmp_path / "other.txt"
    other.write_text("b", encoding="utf-8")
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.replace(other, path)  # the same size and time: another file all the same
    with filememo.keeping():
        assert filememo.read("t", path, reader) == "b"
        path.write_text("cc", encoding="utf-8")
        assert filememo.read("t", path, reader) == "cc"  # written, then read back


def test_one_answer_sees_one_state_of_a_file(tmp_path):
    path = tmp_path / "three.txt"
    path.write_text("a", encoding="utf-8")
    reader = Reader(path)
    with filememo.keeping(once=True):
        assert filememo.read("t", path, reader) == "a"
        path.write_text("bb", encoding="utf-8")
        assert filememo.read("t", path, reader) == "a"
    with filememo.keeping(once=True):
        assert filememo.read("t", path, reader) == "bb"


def test_digests_are_kept_in_memory_and_nothing_is_written(tmp_path, monkeypatch):
    path = tmp_path / "ref.wav"
    path.write_bytes(b"sound")
    store = tmp_path / HASHES_FILE
    with filememo.keeping():
        first = FileHashes(store)
        digest = first.file(path)
        first.save()
    assert not store.exists()
    monkeypatch.setattr(FileHashes, "_digest", lambda *a: 1 / 0)
    with filememo.keeping():
        assert FileHashes(store).file(path) == digest
    monkeypatch.undo()
    path.write_bytes(b"other")
    with filememo.keeping():
        assert FileHashes(store).file(path) != digest


def test_a_value_of_several_files_is_made_once_per_answer_only():
    made = []
    for block in (lambda: filememo.keeping(once=True), filememo.keeping):
        with block():
            for _ in range(2):
                filememo.once(("k",), lambda: made.append(1))
    filememo.once(("k",), lambda: made.append(1))
    assert len(made) == 1 + 2 + 1
