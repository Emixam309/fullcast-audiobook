"""``fullcast.music.budget``: the room taken by kind, the estimate, and what may be removed."""

from __future__ import annotations

import itertools
import json

import pytest

from fullcast.assembly.chapter import chapter_path, timeline_path
from fullcast.music import budget, paths
from music_builder import cue, mixable, plan_data, write_plan


def put(path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def tree(project):
    """A work with a file of every kind, each of its own size."""
    mixable(project)  # plan of vol01/07 citing t0001; its decoding on the disk (4 bytes)
    root = project.root
    put(paths.mix_path(project, "vol01", "07"), 100)
    put(paths.mix_info_path(project, "vol01", "07"), 10)
    put(paths.mix_path(project, "vol03", "02"), 1000)
    put(paths.decoded_path(project, "t0002"), 20)
    put(paths.relisten_dir(project, "vol01", "07") / "a.flac", 30)
    put(paths.listen_dir(project) / "copied.flac", 40)
    put(paths.listen_dir(project) / "waiting.flac", 50)
    put(paths.sources_dir(project) / "abc.flac", 60)
    put(paths.sources_dir(project) / "serie" / "e01.cues.json", 70)
    request = root / "review" / "requests" / "r0001"
    put(request / "media" / "x.flac", 80)
    variants = [{"media": "x", "file": "x.flac", "label": "a",
                 "source": "build/music/listen/copied.flac"}]  # fmt: skip
    (request / "request.json").write_text(
        json.dumps({"kind": "transition", "items": [{"variants": variants}]}), encoding="utf-8"
    )
    return project


def test_usage_counts_each_kind(project):
    tree(project)
    assert budget.usage(project, "vol01") == {
        "mixes": 110, "decoded": 24, "listened": 80, "pending": 90, "copies": 60,
        "relisten": 30,
    }  # fmt: skip
    assert budget.usage(project)["mixes"] == 1110


def test_estimate_is_045_gb_per_hour():
    assert budget.estimate_mix_bytes(3600) == 450_000_000
    assert budget.estimate_mix_bytes(1800) == 225_000_000


def removed(project, volume="vol01", **flags) -> set[str]:
    found = budget.removable(project, volume, **flags)
    return {paths.relative(project, p) for p, _ in found}


def test_each_flag_removes_its_own_files(project):
    tree(project)
    none = dict(mixes=False, decoded=False, listen=False)
    assert removed(project, **{**none, "mixes": True}) == {
        "build/chapters/vol01/07.mix.flac", "build/chapters/vol01/07.mix.json",
        "build/music/relisten/vol01/07/a.flac",
    }  # fmt: skip
    assert removed(project, **{**none, "decoded": True}) == {"build/music/decoded/t0002.flac"}
    assert removed(project, **{**none, "listen": True}) == {
        "build/music/listen/copied.flac", "build/music/sources/abc.flac",
    }  # fmt: skip


def test_a_register_that_cannot_be_read_keeps_every_decoding(project):
    tree(project)
    paths.registry_path(project).write_text(
        json.dumps({"format": 1, "entries": [{"track": "t0002"}]}), encoding="utf-8"
    )
    assert removed(project, mixes=False, decoded=True, listen=False) == set()


@pytest.mark.parametrize("flags", list(itertools.product((False, True), repeat=3)))
def test_never_a_file_of_the_owner_nor_a_voice_chapter(project, flags):
    tree(project)
    write_plan(project, plan_data(cue(track="t0009")), chapter="07")
    put(paths.decoded_path(project, "t0009"), 5)
    mixes, decoded, listen = flags
    for volume in ("vol01", None):
        found = budget.removable(project, volume, mixes=mixes, decoded=decoded, listen=listen)
        voice = chapter_path(project.root, "vol01", "07")
        for path, _ in found:
            shown = paths.relative(project, path)
            assert not shown.startswith(("review/", "music/")), shown
            assert path not in (voice, timeline_path(voice))
            assert not shown.endswith("t0009.flac") and "cues" not in shown


def test_a_transition_request_never_copied_keeps_its_sound(project):
    # the real store keeps a transition request's items as they are: a source, no copy
    tree(project)
    request = project.root / "review" / "requests" / "r0002"
    variants = [{"media": "y", "file": "y.flac", "label": "a",
                 "source": "build/music/listen/waiting.flac"}]  # fmt: skip
    request.mkdir(parents=True)
    (request / "request.json").write_text(
        json.dumps({"kind": "transition", "items": [{"variants": variants}]}), encoding="utf-8"
    )
    found = removed(project, mixes=False, decoded=False, listen=True)
    assert "build/music/listen/waiting.flac" not in found
    assert "build/music/listen/copied.flac" in found  # its copy is in r0001/media/


@pytest.mark.parametrize("state", ["kept", "refused", "proposed"])
def test_clean_decoded_keeps_the_decoding_of_a_track_of_the_register(project, state):
    tree(project)
    entry = {"id": "x00001", "kind": "stop", "track": "t0002", "from": 100,
             "fade": {"samples": 0, "shape": "linear"}, "origin": "manual", "state": state,
             "proposed_at": "2026-12-21T10:00:00+00:00"}  # fmt: skip
    paths.registry_path(project).write_text(
        json.dumps({"format": 1, "next": 2, "entries": [entry]}), encoding="utf-8"
    )
    found = removed(project, mixes=False, decoded=True, listen=False)
    assert found == set()
