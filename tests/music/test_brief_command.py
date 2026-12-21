"""``fullcast music brief VOL``: numbers and the public path of the folder, never a text."""

from __future__ import annotations

from fullcast import cli
from fullcast.music import paths
from music_builder import (
    EVEN,
    EVEN_IDS,
    write_annotation,
    write_settings,
    write_tracks,
    write_voice,
)

S = 48000


def test_past_the_boundary_only_numbers_and_paths(project, capsys):
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S))
    write_annotation(project, EVEN_IDS, "vol05", "03", text="Plantedword of a later volume.")
    write_voice(project, EVEN, rate=S, volume="vol05", chapter="03")
    code = cli.main(["music", "brief", "vol05", "--project", str(project.root)])
    said = capsys.readouterr()
    out = said.out + said.err
    assert code == 0, out
    assert out.strip() == ("build/private/music/vol05: 1 chapter dossier(s), 1 track(s) in the "
                           "digest, 1 batch(es)")  # fmt: skip
    assert "Plantedword" in (paths.private_dir(project, "vol05") / "03.md").read_text("utf-8")
    assert "Mill" not in out


def test_an_unknown_chapter_is_refused_by_count(project, capsys):
    write_settings(project)
    write_annotation(project, EVEN_IDS, "vol05", "03")
    code = cli.main(["music", "brief", "vol05", "09", "--project", str(project.root)])
    said = capsys.readouterr()
    assert code != 0
    assert "1 chapter(s) asked" in said.out + said.err
