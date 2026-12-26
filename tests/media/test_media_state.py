"""``state.json`` of a media item: the steps, their inputs, their slices; codes, never messages."""

from __future__ import annotations

import json
import re

import pytest

from fullcast.media import paths, state
from fullcast.media.config import MediaItemRef
from fullcast.media.state import MediaItemState, StepState
from media_builder import media_project

REF = MediaItemRef("serie-s1", "e01")


def test_the_steps_are_named_in_their_order():
    assert state.STEPS == (
        "copy", "probe", "extract", "separate", "assemble", "transcribe", "clips",
    )  # fmt: skip


def test_a_state_goes_and_comes_back(tmp_path):
    project = media_project(tmp_path)
    written = MediaItemState(
        fingerprint="12:abc",
        missing=False,
        steps={
            "extract": StepState("done", "d1", seconds=61.5),
            "separate": StepState("suspect", "d2", ("0000000", "0005800"), limited=1),
            "transcribe": StepState("failed", "d3", ("0000000",), code="missing_file"),
        },
        alerts=("separation_suspect",),
        separator="roformer",
        separation=3,
    )
    state.write_state(project, REF, written)
    assert state.read_state(project, REF) == written
    body = json.loads((paths.media_item_dir(project, REF) / "state.json").read_text("utf-8"))
    assert body["format"] == 1


def test_no_state_is_an_empty_one(tmp_path):
    project = media_project(tmp_path)
    assert state.read_state(project, REF) == MediaItemState()
    path = paths.media_item_dir(project, REF) / "state.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert state.read_state(project, REF) == MediaItemState()


def test_a_step_is_current_only_when_finished_with_the_same_inputs():
    finished = MediaItemState(steps={
        "extract": StepState("done", "a"),
        "separate": StepState("suspect", "b"),
        "assemble": StepState("skipped", "c"),
        "transcribe": StepState("failed", "d"),
        "probe": StepState("", "e"),
    })  # fmt: skip
    assert state.is_current(finished, "extract", "a")
    assert not state.is_current(finished, "extract", "other")
    assert state.is_current(finished, "separate", "b")
    assert state.is_current(finished, "assemble", "c")
    assert not state.is_current(finished, "transcribe", "d")
    assert not state.is_current(finished, "probe", "e")
    assert not state.is_current(finished, "clips", "")


def test_the_digest_of_inputs_changes_with_any_of_them():
    first = state.inputs_digest("12:abc", 1, "htdemucs", 60.0)
    assert first == state.inputs_digest("12:abc", 1, "htdemucs", 60.0)
    assert first != state.inputs_digest("12:abc", 1, "roformer", 60.0)
    assert first != state.inputs_digest("12:abc", 1, "htdemucs", 30.0)
    assert re.fullmatch(r"[0-9a-f]{32}", first)


def test_a_failure_keeps_only_a_code(tmp_path):
    project = media_project(tmp_path)
    secret = "Cannot open D:/videos/The Hidden Duel.mkv"
    failed = MediaItemState(steps={"extract": StepState("failed", "x", code=secret)})
    state.write_state(project, REF, failed)
    text = (paths.media_item_dir(project, REF) / "state.json").read_text("utf-8")
    assert "Hidden" not in text
    assert state.read_state(project, REF).steps["extract"].code == "failed"


def test_an_unknown_step_or_state_is_refused(tmp_path):
    project = media_project(tmp_path)
    with pytest.raises(ValueError):
        state.write_state(project, REF, MediaItemState(steps={"cook": StepState("done")}))
    with pytest.raises(ValueError):
        state.write_state(project, REF, MediaItemState(steps={"probe": StepState("great")}))
