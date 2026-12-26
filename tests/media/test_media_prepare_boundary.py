"""The reading boundary of media prepare, media status and media clean, through copies."""

from __future__ import annotations

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import access, paths
from fullcast.media.config import Selector, SubtitleTrack, load_config
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

PLANTED = "Wolfsbane"
SUBTITLES = ass_text([(1.0, 2.4, "Ilse", "We ride at dawn")])


def run(project, capsys, *words) -> str:
    cli.main(["media", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return out.out + out.err


def test_nothing_of_a_hidden_media_item_leaves_but_codes_and_numbers(tmp_path, monkeypatch, capsys):
    project = media_project(tmp_path, read_up_to="vol01")
    codes = ("e01", "e02", "e03")
    described = {
        code: media_item_description(
            code, seconds=150.0, audio=speech(150.0), subtitles={2: SUBTITLES}
        )
        for code in codes
    }
    add_source(
        project, codes=codes, volumes=("vol01", "vol05", None), media_items=described,
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip
    folder = load_config(project).source("serie-s1").folder
    for code in ("e02", "e03"):  # file names that carry a title
        (folder / f"{code}.mkv").rename(folder / f"{code} {PLANTED}.mkv")
    found = access.folder_print(folder)
    access.write_access(project, "serie-s1", access.Access("copy", "network_path", None, found))
    errors = {
        ("media_extract", "e02.audio"): ("failed", f"cannot read {folder}/e02 {PLANTED}.mkv"),
    }
    fake_media_session.install(monkeypatch, item_errors=errors)
    out = run(project, capsys, "prepare", "serie-s1")
    out += run(project, capsys, "status")
    out += run(project, capsys, "clean", "serie-s1", "--all")
    assert PLANTED not in out
    assert "serie-s1:e02 extract: failed" in out
    log = paths.private_media_item_dir(project, load_config(project).refs()[1]) / "errors.log"
    assert PLANTED in log.read_text(encoding="utf-8")
    private = project.private_dir.resolve()
    for path in project.root.rglob("*"):
        if path.is_file() and not path.resolve().is_relative_to(private):
            assert PLANTED not in path.name
            assert PLANTED not in path.read_text(encoding="utf-8", errors="replace"), path
    # no text of the work outside build/private/
    shown = paths.source_dir(project, "serie-s1")
    assert not [p for p in shown.rglob("*") if p.name in ("cues.json", "words.json")]
