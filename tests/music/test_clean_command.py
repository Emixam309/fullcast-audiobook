"""``fullcast music status VOL`` and ``fullcast music clean``."""

from __future__ import annotations

from fullcast import cli
from fullcast.assembly.chapter import chapter_path, timeline_path
from fullcast.music import paths, sessions
from fullcast.music.render import render_volume
from music_builder import FakeSessions, mixable, write_tracks

PLANTED = ("Zanzibarine", "Mill on the Hill", "the-mill-on-the-hill", "invented-album")


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def rendered(project, tmp_path, volume="vol01", chapters=("07", "08")):
    mixable(project, volume=volume, chapters=chapters, text="Zanzibarine said this.",
            why="Zanzibarine weeps.")  # fmt: skip
    write_tracks(project, ("t0001", 10.0, 10 * 48000), ("t0002", 10.0, None))
    render_volume(project, volume, None, open_session=FakeSessions(tmp_path),
                  out=lambda line: None, events=None)  # fmt: skip
    return project


def test_status_of_a_volume_gives_its_mixes_in_numbers(project, tmp_path, capsys):
    rendered(project, tmp_path)
    paths.mix_info_path(project, "vol01", "08").unlink()
    paths.mix_path(project, "vol01", "08").unlink()
    code, said = music(project, "status", "vol01", capsys=capsys)
    assert code == 0, said
    assert "vol01: 2 plan(s), 2 with cues" in said
    assert "vol01/07: mix fresh, coverage" in said and "vol01/08: mix missing" in said
    assert "mixes: 1 fresh, 0 stale, 1 missing" in said
    assert "tracks not used in vol01: 1 (t0002)" in said
    assert "room taken:" in said and "room the mixes of vol01 take once made: about" in said


def test_status_past_the_boundary_says_numbers_ids_and_paths(project, tmp_path, capsys):
    rendered(project, tmp_path, volume="vol03")
    code, said = music(project, "status", "vol03", capsys=capsys)
    assert code == 0 and "mixes: 2 fresh" in said
    for word in PLANTED:
        assert word not in said


def test_clean_lists_then_removes_with_yes_and_then_finds_nothing(project, tmp_path, capsys):
    rendered(project, tmp_path)
    extract = paths.relisten_dir(project, "vol01", "07") / "a.flac"
    extract.parent.mkdir(parents=True)
    extract.write_bytes(b"x" * 10)
    code, said = music(project, "clean", "vol01", "--mixes", capsys=capsys)
    assert code == 0 and "nothing removed; add --yes" in said
    assert "build/chapters/vol01/07.mix.flac" in said
    assert paths.mix_path(project, "vol01", "07").exists()

    code, said = music(project, "clean", "vol01", "--mixes", "--yes", capsys=capsys)
    assert code == 0 and "5 file(s) removed" in said
    assert not paths.mix_path(project, "vol01", "07").exists() and not extract.exists()
    voice = chapter_path(project.root, "vol01", "07")
    assert voice.is_file() and timeline_path(voice).is_file()
    assert paths.plan_path(project, "vol01", "07").is_file()
    code, said = music(project, "clean", "vol01", "--mixes", "--yes", capsys=capsys)
    assert "nothing to remove" in said


def test_clean_decoded_keeps_the_decoding_a_plan_cites(project, tmp_path, capsys):
    rendered(project, tmp_path)
    other = paths.decoded_path(project, "t0002")
    other.write_bytes(b"fLaC")
    code, said = music(project, "clean", "--decoded", "--yes", capsys=capsys)
    assert code == 0 and "1 file(s) removed" in said
    assert not other.exists() and paths.decoded_path(project, "t0001").is_file()


def test_clean_past_the_boundary_says_numbers_and_paths(project, tmp_path, capsys):
    rendered(project, tmp_path, volume="vol03")
    code, said = music(project, "clean", "vol03", capsys=capsys)
    assert code == 0 and "build/chapters/vol03/07.mix.flac" in said
    for word in PLANTED:
        assert word not in said


def test_status_without_a_volume_still_gives_the_catalogue(project, tmp_path, capsys,
                                                           monkeypatch):  # fmt: skip
    rendered(project, tmp_path)
    monkeypatch.setattr(sessions, "default_session", lambda: FakeSessions(tmp_path))
    code, said = music(project, "status", capsys=capsys)
    assert code == 0 and "2 tracks: 2 probed, 1 decoded" in said and "room taken:" in said


def test_clean_of_the_mixes_waits_for_the_volume_lock_then_refuses(project, tmp_path, capsys):
    from fullcast.produce_state import VolumeLock

    rendered(project, tmp_path)
    with VolumeLock(project.root, "vol01").held(project):
        code, said = music(project, "clean", "vol01", "--mixes", "--yes", capsys=capsys)
    assert code == 1 and "another fullcast produce of this volume is running" in said
    assert paths.mix_path(project, "vol01", "07").exists()


def test_clean_listen_keeps_the_sound_of_a_transition_request_not_copied(project, tmp_path,
                                                                        capsys):  # fmt: skip
    import json

    rendered(project, tmp_path)
    sound = paths.listen_dir(project) / "waiting.flac"
    sound.parent.mkdir(parents=True, exist_ok=True)
    sound.write_bytes(b"x" * 10)
    request = project.root / "review" / "requests" / "r0001"
    request.mkdir(parents=True)
    variants = [{"media": "x", "file": "x.flac", "label": "a",
                 "source": "build/music/listen/waiting.flac"}]  # fmt: skip
    (request / "request.json").write_text(
        json.dumps({"kind": "transition", "items": [{"variants": variants}]}), encoding="utf-8"
    )
    code, said = music(project, "clean", "--listen", "--yes", capsys=capsys)
    assert code == 0 and sound.is_file()
