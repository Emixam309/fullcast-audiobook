"""fullcast media status and fullcast media clean."""

from __future__ import annotations

import dataclasses

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import access, paths
from fullcast.media import prepare as media_prepare
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack, load_config, save_config
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

SUBTITLES = ass_text([(1.0, 2.4, "Ilse", "We ride at dawn")])


def prepared(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    codes = ("e01", "e02")
    described = {
        code: media_item_description(
            code, seconds=150.0, audio=speech(150.0), subtitles={2: SUBTITLES}
        )
        for code in codes
    }
    add_source(
        project, codes=codes, volumes=("vol01", "vol01"), media_items=described,
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, keep_mix=True)))  # fmt: skip
    assert cli.main(["media", "prepare", "serie-s1", "--project", str(project.root)]) == 0
    return project


def run(project, capsys, *words) -> str:
    assert cli.main(["media", *words, "--project", str(project.root)]) == 0
    return capsys.readouterr().out


def test_status_gives_each_step_the_access_and_the_separator(tmp_path, monkeypatch, capsys):
    project = prepared(tmp_path, monkeypatch)
    capsys.readouterr()
    out = run(project, capsys, "status", "serie-s1")
    assert "access: mount (probe_ok)" in out
    line = next(row for row in out.splitlines() if "serie-s1:e01" in row)
    for step in ("probe done", "extract done", "separate done", "assemble done", "transcribe done"):
        assert step in line
    assert "separator htdemucs" in line and " MB" in line
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, separator="roformer")))  # fmt: skip
    assert "to prepare again" in run(project, capsys, "status")


def test_clean_removes_what_it_says_and_nothing_of_the_owner(tmp_path, monkeypatch, capsys):
    project = prepared(tmp_path, monkeypatch)
    folder = load_config(project).source("serie-s1").folder
    witnesses = [folder / "e01.mkv", paths.media_dir(project) / "witness.txt",
                 paths.store_dir(project) / "witness.txt"]  # fmt: skip
    for path in witnesses[1:]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep", encoding="utf-8")
    before = {path: path.read_bytes() for path in witnesses}
    ref = MediaItemRef("serie-s1", "e01")
    clips = paths.media_item_dir(project, ref) / "clips" / "a.flac"
    clips.parent.mkdir()
    clips.write_text("{}", encoding="utf-8")
    out = run(project, capsys, "clean", "serie-s1", "e01")
    assert "1 file(s) removed (mix.flac)" in out
    assert not media_prepare.mix_path(project, ref).exists()
    assert media_prepare.rest_path(project, ref).exists()
    assert media_prepare.mix_path(project, MediaItemRef("serie-s1", "e02")).exists()
    run(project, capsys, "clean", "serie-s1", "--all")
    assert not media_prepare.voice_path(project, ref).exists()
    assert not media_prepare.rest_path(project, ref).exists()
    assert clips.exists()
    assert {path: path.read_bytes() for path in witnesses} == before
    assert access.read_access(project, "serie-s1") is not None
