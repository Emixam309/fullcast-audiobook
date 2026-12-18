"""Retakes asked after listening live in build/, never in the annotation."""

import pytest

from fullcast.engine.plan import build_plan
from fullcast.engine.retakes import request_retake
from fullcast.spoilers import FullcastError
from plan_builder import english_work, narr, plan_of, quote, write_chapter


def test_a_retake_changes_the_key_of_every_take_of_the_segment_and_nothing_else(tmp_path):
    project = english_work(tmp_path)
    long_text = " ".join(f"Sentence number {n} of a very long paragraph." for n in range(8))
    segments = (narr("0001", 0, long_text), quote("0002", 1, '"Hello."'))
    before = plan_of(project, *segments)
    annotation = (project.annotations_dir / "vol01" / "01.json").read_bytes()
    changed = request_retake(project, "vol01", "01", "0001")
    after = build_plan(project, "vol01", "01")
    assert [t.retake for t in after] == [1, 1, 0]
    assert [t.key for t in changed["01"]] == [t.key for t in after][:2]
    assert after.takes[0].key != before.takes[0].key
    assert after.takes[2].key == before.takes[2].key
    assert (project.annotations_dir / "vol01" / "01.json").read_bytes() == annotation


def test_a_second_retake_counts_up(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    request_retake(project, "vol01", "01", "0001")
    request_retake(project, "vol01", "01", "0001")
    assert build_plan(project, "vol01", "01").takes[0].retake == 2


def test_a_retake_survives_an_unrelated_edit_of_the_chapter(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, narr("0001", 0, "Heading"), quote("0002", 1, '"Hello."'))
    request_retake(project, "vol01", "01", "0002")
    write_chapter(
        project,
        narr("0001", 0, "Another heading"),
        narr("0001a", 1, "A paragraph added before."),
        quote("0002", 2, '"Hello."'),
    )
    assert [t.retake for t in build_plan(project, "vol01", "01")] == [0, 0, 1]


def test_a_retake_by_a_merged_piece_retakes_the_whole_merged_take(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, narr("0001", 0, "One. "), narr("0002", 0, "Two."))
    changed = request_retake(project, "vol01", "01", "0002")
    assert [t.segment_ids for t in changed["01"]] == [("0001", "0002")]


def test_a_retake_of_an_unknown_segment_is_refused(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    with pytest.raises(FullcastError):
        request_retake(project, "vol01", "01", "0099")


def test_the_retake_file_holds_no_story_text(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello there."'))
    request_retake(project, "vol01", "01", "0001")
    stored = (project.root / "retakes" / "vol01.json").read_text(encoding="utf-8")
    assert "Hello" not in stored and "Ilse" not in stored


def test_a_retake_on_a_chapter_read_line_by_line_changes_the_key_the_plan_uses(tmp_path):
    from plan_builder import unmerged

    project = unmerged(english_work(tmp_path), "01")
    before = plan_of(project, narr("0001", 0, "Book one. "), narr("0002", 0, "Read by A."))
    request_retake(project, "vol01", "01", "0002")
    after = build_plan(project, "vol01", "01")
    assert [t.retake for t in after] == [0, 1]
    assert after.takes[1].key != before.takes[1].key


def test_retakes_live_in_a_project_file_kept_outside_build(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    request_retake(project, "vol01", "01", "0001")
    assert (project.root / "retakes" / "vol01.json").is_file()
    assert not (project.build_dir / "retakes").exists()


def test_a_retake_survives_an_upgrade_of_the_engine_or_of_the_key(tmp_path, monkeypatch):
    from fullcast.engine import keys, settings

    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    request_retake(project, "vol01", "01", "0001")
    monkeypatch.setattr(keys, "KEY_VERSION", 99)
    monkeypatch.setattr(keys, "ENGINE_IDENTITY", "another engine")
    monkeypatch.setattr(settings, "REFERENCE_SILENCE_SECONDS", 0.5)
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace("# seeds = [42, 7, 3]", "seeds = [1]")
    config.write_text(text.replace("# cfg = 2.0", "cfg = 3.0"), encoding="utf-8")
    from fullcast.project import Project

    assert build_plan(Project.load(project.root), "vol01", "01").takes[0].retake == 1


def test_a_retake_of_a_line_used_in_two_chapters_returns_both_chapters(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Again."'), chapter="01")
    plan_of(project, narr("0001", 0, "Later."), quote("0002", 1, '"Again."'), chapter="02")
    changed = request_retake(project, "vol01", "02", "0002")
    assert sorted(changed) == ["01", "02"]
    assert build_plan(project, "vol01", "01").takes[0].retake == 1


def test_retakes_no_take_uses_any_more_are_reported_not_dropped(tmp_path, capsys):
    from fullcast import cli
    from fullcast.annotation.checks import check_volume

    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    request_retake(project, "vol01", "01", "0001")
    write_chapter(project, quote("0001", 1, '"Hello there."'))
    cli.main(["plan", "vol01", "--project", str(project.root)])
    assert "1 retake(s) in retakes/vol01.json match no take" in capsys.readouterr().out
    report = check_volume(project, "vol01")
    assert any("1 retake(s)" in note for note in report.skipped)
    stored = (project.root / "retakes" / "vol01.json").read_text(encoding="utf-8")
    assert '": 1' in stored  # kept


def test_unused_retakes_of_a_restricted_volume_are_counted_only(tmp_path, capsys):
    from fullcast import cli

    project = english_work(tmp_path, read_up_to="vol00")
    plan_of(project, quote("0001", 1, '"Hello, Ilse."'))
    request_retake(project, "vol01", "01", "0001")
    write_chapter(project, quote("0001", 1, '"Goodbye, Ilse."'))
    cli.main(["plan", "vol01", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert "1 retake(s)" in out and "Ilse" not in out and "Goodbye" not in out


def test_two_writers_of_the_retakes_file_never_lose_each_other_numbers(tmp_path):
    # another fullcast holds the lock and writes a number for another line meanwhile
    import json
    import threading
    import time

    from fullcast.engine.retakes import Retakes

    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'), quote("0002", 2, '"Bye."'))
    path = Retakes.path_for(project, "vol01")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = Retakes.lock_path_for(project, "vol01")
    lock.write_text("held by another process", encoding="utf-8")
    worker = threading.Thread(target=request_retake, args=(project, "vol01", "01", "0001"))
    worker.start()
    time.sleep(0.3)
    assert worker.is_alive()  # waits for the lock
    other = build_plan(project, "vol01", "01").takes[1].line_key
    path.write_text(json.dumps({"format": 1, "retakes": {other: 4}}), encoding="utf-8")
    lock.unlink()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert [t.retake for t in build_plan(project, "vol01", "01")] == [1, 4]
    assert not lock.exists()


def test_a_retakes_file_locked_for_too_long_is_refused_with_the_lock_named(tmp_path, monkeypatch):
    from fullcast.engine import retakes
    from fullcast.engine.retakes import Retakes

    monkeypatch.setattr(retakes, "LOCK_WAIT_SECONDS", 0.2)
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))
    lock = Retakes.lock_path_for(project, "vol01")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("held", encoding="utf-8")
    with pytest.raises(FullcastError) as caught:
        request_retake(project, "vol01", "01", "0001")
    assert "lock" in str(caught.value)
    assert lock.exists()  # never taken from its owner


def test_a_retake_in_one_chapter_is_not_refused_for_the_needs_of_another(tmp_path):
    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'), chapter="01")
    write_chapter(project, quote("0001", 1, '"Hello."', voice="Nobody"), chapter="02")
    changed = request_retake(project, "vol01", "01", "0001")
    assert list(changed) == ["01"]
    assert build_plan(project, "vol01", "01").takes[0].retake == 1


def test_a_failed_write_of_the_lock_leaves_no_lock_and_keeps_its_own_error(tmp_path, monkeypatch):
    from fullcast.engine import retakes
    from fullcast.engine.retakes import Retakes

    project = english_work(tmp_path)
    plan_of(project, quote("0001", 1, '"Hello."'))

    def full_disk(handle, token):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(retakes, "_write_token", full_disk)
    with pytest.raises(OSError) as caught:
        request_retake(project, "vol01", "01", "0001")
    assert caught.value.errno == 28
    # the descriptor was closed: the lock could be removed, even on Windows
    assert not Retakes.lock_path_for(project, "vol01").exists()


def test_a_lock_that_is_no_longer_ours_is_left_to_its_owner(tmp_path):
    from fullcast.engine.retakes import Retakes

    project = english_work(tmp_path)
    lock = Retakes.lock_path_for(project, "vol01")
    with Retakes.locked(project, "vol01"):
        # a person removed it as stale, and another fullcast took it
        lock.unlink()
        lock.write_text("another fullcast", encoding="utf-8")
    assert lock.read_text(encoding="utf-8") == "another fullcast"
