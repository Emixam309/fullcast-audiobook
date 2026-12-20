"""Extracts to listen to again after an assembly: tags, takes under the threshold, changes."""

import json

import pytest

from fullcast.assembly import relisten
from fullcast.assembly.chapter import assemble_chapter
from fullcast.engine import wav
from fullcast.engine.plan import build_plan
from fullcast.engine.retakes import request_retake
from plan_builder import english_work, narr, plan_of, quote, tag
from take_builder import RATE, store, store_plan, tone

SEGMENTS = (
    narr("0001", 0, "The orchard was white and the wind was cold."),
    narr("0002", 1, "Nobody had come up the road since the morning."),
    quote("0003", 2, '"You are late," '),
    tag("0004", 2, "said Ilse."),
    narr("0005", 3, "Night fell over the hill and the lamps were lit."),
    narr("0006", 4, "The dogs slept by the door until the bell rang."),
)


def made(tmp_path, seconds=2.0):
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS)
    store_plan(project.root, plan, seconds)
    return project, plan


def index_of(audio):
    folder = audio.extracts[0].parent if audio.extracts else None
    if folder is None:
        return []
    return json.loads((folder / "relisten.json").read_text(encoding="utf-8"))["extracts"]


def test_a_speech_tag_is_given_with_a_margin_around_it(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    assert [p.name for p in audio.extracts] == ["001-tag.wav"]
    tag_take, following = audio.timeline.takes[3], audio.timeline.takes[4]
    rate, count = wav.info(audio.extracts[0])
    # the pause before the tag, the tag, the pause after it, and one second on both sides
    expected = following.start_sample - tag_take.start_sample + tag_take.pause_samples + 2 * RATE
    assert rate == RATE and count == expected
    assert index_of(audio)[0]["segment_ids"] == ["0004"]


def test_a_take_kept_under_the_threshold_is_given_alone(tmp_path):
    project, plan = made(tmp_path)
    store(project.root, plan.takes[0].key, tone(2.0), score=0.6)
    audio = assemble_chapter(plan, project.root)
    names = [p.name for p in audio.extracts]
    assert names == ["001-below_threshold.wav", "002-tag.wav"]


def test_the_first_assembly_has_no_changed_places_and_is_listened_to_whole(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    assert all("changed" not in p.name for p in audio.extracts)
    assert audio.relisten.whole
    data = json.loads((audio.extracts[0].parent / "relisten.json").read_text("utf-8"))
    assert data["whole_chapter"] is True


def test_after_a_retake_only_the_new_take_and_its_junctions_are_given(tmp_path):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    request_retake(project, "vol01", "01", "0002")
    again = build_plan(project, "vol01", "01")
    assert again.takes[1].key != plan.takes[1].key
    store(project.root, again.takes[1].key, tone(2.5))
    audio = assemble_chapter(again, project.root)
    assert [p.name for p in audio.extracts] == ["001-changed.wav", "002-tag.wav"]
    take = audio.timeline.takes[1]
    entry = index_of(audio)[0]
    assert entry["segment_ids"] == ["0002"]
    # both junctions of the new take are in the extract, with the start of the next take
    following = audio.timeline.takes[2]
    assert entry["start"] < take.start - take.pause and entry["end"] > following.start


def test_overlapping_extracts_are_one_file_and_old_extracts_are_removed(tmp_path):
    project, plan = made(tmp_path, seconds=0.5)
    store(project.root, plan.takes[2].key, tone(0.5), score=0.5)  # the line before the tag
    audio = assemble_chapter(plan, project.root)
    assert [p.name for p in audio.extracts] == ["001-tag+below_threshold.wav"]
    assert index_of(audio)[0]["segment_ids"] == ["0003", "0004"]
    store(project.root, plan.takes[2].key, tone(0.5), score=1.0)
    audio = assemble_chapter(plan, project.root)
    assert sorted(p.name for p in audio.extracts[0].parent.glob("*.wav")) == ["001-tag.wav"]


def test_extract_names_say_nothing_of_the_story(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    body = (audio.extracts[0].parent / "relisten.json").read_text(encoding="utf-8")
    for take in plan:
        assert take.text not in body and take.voice not in body
        assert all(take.voice not in p.name for p in audio.extracts)


def test_a_pause_changed_before_a_take_is_given_again(tmp_path):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    longer = narr("0005", 3, SEGMENTS[4].text, pause_before=2.5)
    again = plan_of(project, *SEGMENTS[:4], longer, SEGMENTS[5])
    assert [t.key for t in again] == [t.key for t in plan]  # the same takes
    audio = assemble_chapter(again, project.root)
    # the tag's extract reaches the take after it: one extract for both
    assert [p.name for p in audio.extracts] == ["001-tag+changed.wav"]
    assert index_of(audio)[0]["segment_ids"] == ["0004", "0005"]


MANY = tuple(narr(f"{i:04d}", i, f"Line number {i} of the long chapter.") for i in range(1, 13))


def test_neighbouring_flagged_takes_give_several_extracts_each_under_the_cap(tmp_path):
    # merged without limit, a chapter where everything is flagged was one extract of 1 GB
    project = english_work(tmp_path)
    plan = plan_of(project, *MANY)
    for take in plan:
        store(project.root, take.key, tone(4.0), score=0.5)
    audio = assemble_chapter(plan, project.root)
    assert len(audio.extracts) > 1
    cap = relisten.MAX_EXTRACT_SECONDS * RATE
    assert all(wav.info(p)[1] <= cap for p in audio.extracts)
    covered = {i for e in index_of(audio) for i in e["segment_ids"]}
    assert covered == {f"{i:04d}" for i in range(1, 13)}


def test_a_chapter_where_everything_changed_is_listened_to_whole(tmp_path):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    for take in plan:  # every take made again: new audio under the same keys
        store(project.root, take.key, tone(3.0, 0.2))
    audio = assemble_chapter(plan, project.root)
    assert audio.relisten.whole
    assert [p.name for p in audio.extracts] == ["001-tag.wav"]  # tags are still offered


def test_extracts_are_copied_block_by_block(tmp_path, monkeypatch):
    project, plan = made(tmp_path)
    store(project.root, plan.takes[0].key, tone(2.0), score=0.5)
    assembled = _assembled_without_extracts(project, plan)
    monkeypatch.setattr(wav, "BLOCK", 1000)
    sizes = []
    real = wav.WavWriter.write
    monkeypatch.setattr(wav.WavWriter, "write",
                        lambda self, s: sizes.append(len(s)) or real(self, s))  # fmt: skip
    result = relisten.write_extracts(plan, *assembled)
    assert len(result.paths) == 2 and sizes and max(sizes) <= 1000


def _assembled_without_extracts(project, plan):
    from fullcast.assembly.chapter import read_take_states

    audio = assemble_chapter(plan, project.root, relisten=False)
    states = read_take_states(plan, project.root)
    return audio.timeline, audio.path, states, relisten.folder_for(project.root, plan)


def test_changes_made_without_extracts_are_offered_at_the_next_assembly(tmp_path, monkeypatch):
    monkeypatch.setattr(relisten, "WHOLE_SHARE", 1.0)  # a short chapter: two changes are half
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    request_retake(project, "vol01", "01", "0002")
    first = build_plan(project, "vol01", "01")
    store(project.root, first.takes[1].key, tone(2.5))
    quiet = assemble_chapter(first, project.root, relisten=False)
    folder = relisten.folder_for(project.root, first)
    # the extracts of the assembly before are not left as if current
    assert quiet.extracts == () and not list(folder.glob("*.wav"))
    assert not (folder / "relisten.json").exists()
    request_retake(project, "vol01", "01", "0006")
    second = build_plan(project, "vol01", "01")
    store(project.root, second.takes[5].key, tone(2.5))
    audio = assemble_chapter(second, project.root)
    changed = [e["segment_ids"] for e in index_of(audio) if "changed" in e["kinds"]]
    assert changed == [["0002"], ["0006"]]


def test_a_removed_take_flags_the_junction_it_leaves(tmp_path):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    shorter = plan_of(project, *SEGMENTS[:1], *SEGMENTS[2:])
    audio = assemble_chapter(shorter, project.root)
    changed = [e["segment_ids"] for e in index_of(audio) if "changed" in e["kinds"]]
    assert changed == [["0003"]] or changed == [["0003", "0004"]]


def test_a_take_made_again_under_the_same_key_is_changed(tmp_path):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    store(project.root, plan.takes[1].key, tone(3.0, 0.3))
    audio = assemble_chapter(plan, project.root)
    assert [e["segment_ids"] for e in index_of(audio) if "changed" in e["kinds"]] == [["0002"]]


SLOW = 8000  # a low rate keeps the long chapters below quick to build


def long_chapter(tmp_path, count, seconds):
    project = english_work(tmp_path)
    segments = tuple(narr(f"{i:04d}", i, f"Line number {i} of the long chapter.")
                     for i in range(1, count + 1))  # fmt: skip
    plan = plan_of(project, *segments)
    sound = tone(seconds, rate=SLOW)
    for take in plan:
        store(project.root, take.key, sound, rate=SLOW)
    assemble_chapter(plan, project.root)
    return project, plan


def test_many_small_retakes_in_a_long_chapter_still_give_extracts(tmp_path):
    # an absolute limit of 20 changed takes said "listen to it whole" for 21 retakes of 376
    project, plan = long_chapter(tmp_path, 100, 6.0)
    other = tone(6.0, 0.3, rate=SLOW)
    for take in plan.takes[::4]:  # 25 takes made again, far apart
        store(project.root, take.key, other, rate=SLOW)
    audio = assemble_chapter(plan, project.root)
    assert not audio.relisten.whole
    assert sum("changed" in e.kinds for e in audio.relisten.extracts) == 25


def test_a_chapter_mostly_changed_is_listened_to_whole(tmp_path):
    project, plan = long_chapter(tmp_path, 12, 3.0)
    other = tone(3.0, 0.3, rate=SLOW)
    for take in plan.takes[:9]:
        store(project.root, take.key, other, rate=SLOW)
    audio = assemble_chapter(plan, project.root)
    assert audio.relisten.whole and audio.extracts == ()


def test_one_take_longer_than_the_cap_is_given_whole_with_its_margins(tmp_path):
    # the one exception to the cap: the take itself is longer
    project = english_work(tmp_path)
    plan = plan_of(project, narr("0001", 0, "Short."), narr("0002", 1, "Long."),
                   narr("0003", 2, "Short again."))  # fmt: skip
    seconds = relisten.MAX_EXTRACT_SECONDS + 2
    for take, length, score in zip(plan, (1.0, seconds, 1.0), (1.0, 0.5, 1.0), strict=True):
        store(project.root, take.key, tone(length, rate=SLOW), rate=SLOW, score=score)
    audio = assemble_chapter(plan, project.root)
    (path,) = audio.extracts
    assert wav.info(path)[1] == round((seconds + 2 * relisten.MARGIN_SECONDS) * SLOW)


def test_a_failure_while_writing_extracts_leaves_none_and_keeps_the_changes(tmp_path, monkeypatch):
    project, plan = made(tmp_path, seconds=3.0)
    assemble_chapter(plan, project.root)
    folder = relisten.folder_for(project.root, plan)
    listened = (folder / "listened.json").read_text(encoding="utf-8")
    store(project.root, plan.takes[1].key, tone(3.0, 0.3))
    calls = []
    real = wav.WavWriter.__exit__

    def fail_second(self, kind, error, trace):
        calls.append(1)
        if len(calls) == 3 and kind is None:  # the chapter, one extract, then the second
            real(self, RuntimeError, RuntimeError("disk"), None)
            raise RuntimeError("disk")
        return real(self, kind, error, trace)

    monkeypatch.setattr(wav.WavWriter, "__exit__", fail_second)
    with pytest.raises(RuntimeError):
        assemble_chapter(plan, project.root)
    monkeypatch.undo()
    assert not list(folder.glob("*.wav")) and not (folder / "relisten.json").exists()
    assert (folder / "listened.json").read_text(encoding="utf-8") == listened
    assert [p for p in folder.parent.iterdir() if p.name != folder.name] == []


def test_an_extract_being_played_while_it_is_replaced_is_replaced_once_freed(tmp_path, monkeypatch):
    """UI lot corrective round (AB N-3): on Windows the replace of an extract fails while the
    page plays it; it is tried again for a moment, as the chapter's own replace is."""
    import os

    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    real = os.replace
    refused = []

    def held(src, dst):
        moved_in = "relisten" in str(dst) and os.path.basename(os.path.dirname(dst)) == "01"
        if moved_in and str(dst).endswith(".wav") and len(refused) < 4:
            refused.append(dst)
            raise PermissionError(13, "in use by another process")
        real(src, dst)

    monkeypatch.setattr(os, "replace", held)
    store(project.root, plan.takes[3].key, tone(1.7))
    audio = assemble_chapter(plan, project.root)
    assert len(refused) == 4
    assert audio.extracts and all(p.is_file() for p in audio.extracts)
