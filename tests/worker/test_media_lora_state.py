"""The kept state of a LoRA training: whole folders, where a launch resumes, the log read."""

from __future__ import annotations

import os

import pytest
from lora_fakes import state_files, write_state

from fullcast.worker.media_lora import (
    STATE_FILES,
    LogLine,
    complete,
    log_mark,
    read_log,
    restore_latest,
    resume_point,
)


def test_a_whole_folder_gives_its_step(tmp_path):
    write_state(tmp_path / "step_0000500", 500)
    assert complete(tmp_path / "step_0000500") == 500
    write_state(tmp_path / "latest", 500)
    assert complete(tmp_path / "latest") == 500


@pytest.mark.parametrize("name", STATE_FILES)
def test_a_missing_or_empty_file_is_not_whole(tmp_path, name):
    folder = tmp_path / "step_0000500"
    write_state(folder, 500)
    (folder / name).write_bytes(b"")
    assert complete(folder) is None
    (folder / name).unlink()
    assert complete(folder) is None


@pytest.mark.parametrize("state", [b"not json", b'{"other": 1}', b'{"step": 400}'])
def test_a_wrong_training_state_is_not_whole(tmp_path, state):
    folder = tmp_path / "step_0000500"
    write_state(folder, 500)
    (folder / "training_state.json").write_bytes(state)
    assert complete(folder) is None


def test_cut_weights_or_a_cut_archive_are_not_whole(tmp_path):
    folder = tmp_path / "step_0000500"
    write_state(folder, 500)
    weights = state_files(500)["lora_weights.safetensors"]
    (folder / "lora_weights.safetensors").write_bytes(weights[:-2])
    assert complete(folder) is None
    write_state(folder, 500)
    archive = state_files(500)["optimizer.pth"]
    (folder / "optimizer.pth").write_bytes(archive[: len(archive) // 2])
    assert complete(folder) is None


def _replacing(work, cut):
    """The trainer saving step 500 over a latest at 400, cut at ``cut``."""
    write_state(work / "step_0000400", 400)
    write_state(work / "latest", 400)
    files = list(STATE_FILES)
    if cut < 5:  # writing step_0000500, ``cut`` files done
        write_state(work / "step_0000500", 500, only=cut)
        return
    write_state(work / "step_0000500", 500)
    if cut == 5:
        return  # latest still the old one
    for name in files:
        (work / "latest" / name).unlink()
    (work / "latest").rmdir()
    if cut == 6:
        return  # latest removed
    write_state(work / "latest", 500, only=cut - 7)


@pytest.mark.parametrize("cut", range(5))
def test_cut_while_the_step_folder_is_written_resumes_from_the_step_before(tmp_path, cut):
    _replacing(tmp_path, cut)
    assert resume_point(tmp_path, 1) == ("latest", 400)


@pytest.mark.parametrize("cut", range(5, 12))
def test_cut_while_latest_is_replaced_resumes_from_the_step_folder(tmp_path, cut):
    _replacing(tmp_path, cut)
    assert resume_point(tmp_path, 1) == ("step", 500)


def test_a_cut_file_in_the_copied_latest_resumes_from_the_step_folder(tmp_path):
    _replacing(tmp_path, 5)
    write_state(tmp_path / "latest", 500)
    weights = (tmp_path / "latest" / "lora_weights.safetensors").read_bytes()
    (tmp_path / "latest" / "lora_weights.safetensors").write_bytes(weights[:-1])
    assert resume_point(tmp_path, 1) == ("step", 500)
    (tmp_path / "latest" / "lora_weights.safetensors").write_bytes(weights)
    assert resume_point(tmp_path, 1) == ("latest", 500)


def test_start_restart_and_a_lost_launches_file(tmp_path):
    assert resume_point(tmp_path / "work", 0) == ("start", 0)
    write_state(tmp_path / "work" / "latest", 300, only=2)
    assert resume_point(tmp_path / "work", 2) == ("restart", 0)
    assert resume_point(tmp_path / "work", 0) == ("restart", 0)
    write_state(tmp_path / "work" / "latest", 300)
    assert resume_point(tmp_path / "work", 0) == ("latest", 300)
    assert complete(tmp_path / "work" / "latest") == 300  # nothing removed


def test_restore_latest_makes_it_whole_and_equal_to_the_step(tmp_path):
    write_state(tmp_path / "step_0000500", 500, b"\x09\x09")
    write_state(tmp_path / "latest", 500, only=2)
    (tmp_path / "latest.tmp").mkdir()  # left by a cut
    restore_latest(tmp_path, 500)
    assert complete(tmp_path / "latest") == 500 and not (tmp_path / "latest.tmp").exists()
    for name in STATE_FILES:
        assert (tmp_path / "latest" / name).read_bytes() == (
            tmp_path / "step_0000500" / name
        ).read_bytes()


def _lines(count, start=0):
    return "".join(f"[train] step {s}: loss/diff: 0.250000, loss/stop: 0.1\n"
                   for s in range(start, start + count))  # fmt: skip


def test_read_log_reads_whole_lines_of_both_forms(tmp_path):
    log = tmp_path / "train.log"
    log.write_text("[train] step 3: loss/diff: 0.500000, loss/stop: 0.2, lr: 0.0001\n"
                   "Signal 15 received.\n[val] step 3: loss/total: 0.750000\n[train] step 4: lo",
                   encoding="utf-8")  # fmt: skip
    lines, mark = read_log(log, log_mark(tmp_path / "absent"))
    assert lines == [LogLine("train", 3, 0.5), LogLine("val", 3, 0.75)]
    with log.open("a", encoding="utf-8") as handle:
        handle.write("ss/diff: 0.125000\n")
    lines, mark = read_log(log, mark)
    assert lines == [LogLine("train", 4, 0.125)]
    assert read_log(log, mark) == ([], mark)


def test_read_log_after_the_log_grew_was_recreated_or_replaced(tmp_path):
    log = tmp_path / "train.log"
    log.write_text(_lines(10), encoding="utf-8")
    mark = log_mark(log)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(_lines(2, 10))
    assert [line.step for line in read_log(log, mark)[0]] == [10, 11]
    log.write_text(_lines(2, 20), encoding="utf-8")  # made anew, shorter
    assert [line.step for line in read_log(log, mark)[0]] == [20, 21]
    log.write_text(_lines(10), encoding="utf-8")
    mark = log_mark(log)
    other = tmp_path / "other.log"
    other.write_text(_lines(12, 30), encoding="utf-8")
    os.replace(other, log)  # another file, longer than the mark
    assert len(read_log(log, mark)[0]) == 12


def test_read_log_of_a_missing_file(tmp_path):
    log = tmp_path / "train.log"
    mark = log_mark(log)
    assert read_log(log, mark) == ([], mark)
    log.write_text(_lines(3), encoding="utf-8")
    assert len(read_log(log, mark)[0]) == 3
