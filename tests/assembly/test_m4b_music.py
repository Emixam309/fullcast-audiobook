"""The book with chapter mixes: stereo, marks following the mixes, the voices measured."""

import dataclasses

import pytest

from fullcast.assembly import m4b
from fullcast.assembly.chapter import assemble_chapter, chapter_path
from fullcast.worker.protocol import EncodeItem
from plan_builder import english_work, narr, plan_of, quote
from take_builder import store_plan

SEGMENTS = (narr("0001", 0, "The orchard was white."), quote("0002", 1, '"You are late."'))
MUSIC_FIELDS = ("channels", "rate", "gaps", "input_channels", "measure_inputs")


@pytest.fixture
def work(tmp_path):
    project = english_work(tmp_path)
    plans = [plan_of(project, *SEGMENTS, chapter=c) for c in ("01", "02")]
    for plan in plans:
        store_plan(project.root, plan)
        assemble_chapter(plan, project.root, relisten=False)
    return project, plans


def test_without_mixes_the_book_is_the_mono_book(work):
    project, plans = work
    item = m4b.book_item(project, "vol01", plans)
    defaults = {f.name: f.default for f in dataclasses.fields(EncodeItem)}
    assert all(getattr(item, name) == defaults[name] for name in MUSIC_FIELDS)
    assert item.bitrate_k == m4b.BITRATE_K


def test_a_chapter_with_a_mix_makes_a_stereo_book(work):
    project, plans = work
    voices = [str(chapter_path(project.root, "vol01", c)) for c in ("01", "02")]
    mix = project.root / "build" / "chapters" / "vol01" / "01.mix.flac"
    samples = 5 * m4b.STEREO_RATE + 24000  # 5.5 s, its lead-in included
    item = m4b.book_item(project, "vol01", plans, mixes={"01": m4b.MixEntry(mix, samples)},
                         bitrate_k=160)  # fmt: skip
    assert item.inputs == (str(mix), voices[1])
    assert item.input_channels == (2, 1)
    assert item.measure_inputs == tuple(voices)
    assert (item.channels, item.rate, item.bitrate_k) == (2, 48000, 160)
    first, second = item.chapters
    assert (first.start_ms, first.end_ms) == (0, 5500)
    assert second.start_ms == round((5.5 + m4b.GAP_SECONDS) * 1000)
    voice = m4b.chapter_seconds(project, "vol01", "02")
    assert second.end_ms == round((5.5 + m4b.GAP_SECONDS + voice) * 1000)
