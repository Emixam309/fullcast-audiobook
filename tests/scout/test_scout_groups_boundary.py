"""``scout groups`` and the reading boundary: a group heard only in media items not read yet says
nothing of itself, and its centre waits in the hidden store."""

from __future__ import annotations

import dataclasses

import pytest

from fake_media_session import install
from fullcast import cli
from fullcast.media.config import load_config, save_config
from fullcast.media.errors import MediaError
from fullcast.scout import groups
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, heard_media_item, move_boundary, scout_project

PRINTS = {"A": (1.0, 0.0, 0.0), "B": (0.0, 1.0, 0.0), "C": (0.0, 0.0, 1.0)}
PLANTED = "zanzibar"
LONG = "we ride at dawn and we ride again at night."  # over min_unit_seconds


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def two_media_items(tmp_path):
    """e01 (read): A and B; e02 (vol02, not read): A and C, saying the planted word."""
    project = scout_project(tmp_path, read_up_to="vol01")
    config = load_config(project)
    every_group = dataclasses.replace(config.groups, min_group_units=1)
    save_config(project, dataclasses.replace(config, groups=every_group))
    heard_media_item(project, "e01", ["A", "B", "A"], said=LONG)
    heard_media_item(project, "e02", ["C", "A", "C"], said=f"{PLANTED} rides at dawn and {LONG}")
    return project


def hidden_group(project) -> groups.Group:
    [found] = [
        g for g in groups.read_groups(project, SOURCE) if f"{SOURCE}:e01" not in g.media_items
    ]
    return found


def test_a_group_of_hidden_media_items_shows_counts_only_and_gives_nothing_to_listen_to(
    tmp_path, monkeypatch, capsys
):
    project = two_media_items(tmp_path)
    install(monkeypatch, voice_vectors=PRINTS)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    secret = hidden_group(project)
    assert secret.id not in out and PLANTED not in out and "e02" not in out
    assert "1 more group(s) in media items not read yet" in out
    listened = [p.name for p in groups.listen_dir(project, SOURCE).rglob("*.wav")]
    assert listened and not any("_e02_" in name for name in listened)
    assert not (groups.listen_dir(project, SOURCE) / secret.id).exists()


def test_the_centre_of_a_decided_hidden_group_waits_in_the_store_until_read(
    tmp_path, monkeypatch, capsys
):
    project = two_media_items(tmp_path)
    install(monkeypatch, voice_vectors=PRINTS)
    assert run(project, capsys, "scout", "groups", SOURCE)[0] == 0
    secret = hidden_group(project)
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", secret.id, "use=no")[0] == 0
    stored = groups.stored_centres_path(project, SOURCE)
    readable = groups.readable_centres_path(project, SOURCE)
    assert secret.id in stored.read_text(encoding="utf-8")
    assert not readable.exists() or secret.id not in readable.read_text(encoding="utf-8")
    project = move_boundary(project, "vol02")
    code, out = run(project, capsys, "scout", "speakers", SOURCE)
    assert code == 0, out
    assert "1 group centre(s) became readable" in out
    assert secret.id in readable.read_text(encoding="utf-8")
    assert not stored.exists() or secret.id not in stored.read_text(encoding="utf-8")


def test_a_worker_that_does_not_start_is_told_without_a_volume(tmp_path, monkeypatch, capsys):
    project = two_media_items(tmp_path)
    install(monkeypatch, voice_vectors=PRINTS, start_error=True)
    config = load_config(project)
    with pytest.raises(MediaError) as caught:
        groups.run_groups(project, config, load_table(project), SOURCE)
    assert caught.value.volume is None
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code != 0 and PLANTED not in out


def test_a_failed_grouping_shows_a_code_its_text_in_private_details(tmp_path, monkeypatch, capsys):
    project = two_media_items(tmp_path)
    text = f"cannot open /films/{PLANTED} part two.mkv"
    install(monkeypatch, voice_vectors=PRINTS,
            item_errors={("media_voices", "groups"): ("missing_file", text)})  # fmt: skip
    config = load_config(project)
    with pytest.raises(ScoutError) as caught:
        groups.run_groups(project, config, load_table(project), SOURCE)
    assert caught.value.volume is None and caught.value.details == text
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code != 0 and "missing_file" in out and PLANTED not in out


def test_a_group_of_read_and_unread_media_items_counts_its_read_ones_only(
    tmp_path, monkeypatch, capsys
):
    project = two_media_items(tmp_path)
    install(monkeypatch, voice_vectors=PRINTS)
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    [mixed] = [g for g in groups.read_groups(project, SOURCE) if len(g.media_items) == 2]
    assert len(mixed.clips) == 3
    [line] = [line for line in out.splitlines() if line.strip().startswith(mixed.id)]
    assert "2 clip(s)" in line and "in 1 media item(s) read" in line
