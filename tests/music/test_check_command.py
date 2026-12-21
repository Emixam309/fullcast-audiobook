"""``fullcast music check``: one line per finding, a total, exit code 1 on an error."""

from __future__ import annotations

import json
import traceback

from fullcast import cli
from fullcast.music import paths
from music_builder import (
    cue,
    plan_data,
    sound_library,
    write_annotation,
    write_plan,
    write_sections,
    write_settings,
    write_tracks,
    write_voice,
)

S = 48000
EVEN = [(2 * i * S, (2 * i + 1) * S, [f"{i + 1:04d}"]) for i in range(20)]
IDS = [f"{i + 1:04d}" for i in range(20)]


def chapter(project, *cues, volume="vol01", chapter="07", plan=None, **said) -> None:
    write_settings(project)
    write_tracks(project, ("t0001", 30.0, 30 * S), ("t0002", 10.0, 10 * S))
    sound_library(project)  # the library check finds nothing
    write_annotation(project, IDS, volume, chapter, **said)
    write_voice(project, EVEN, rate=S, volume=volume, chapter=chapter)
    write_plan(project, plan or plan_data(*cues, volume=volume, chapter=chapter), volume, chapter)


def run(project, *argv: str):
    """The exit code (None when it raised), stdout, stderr and the text of what it raised."""
    raised = ""
    try:
        code = cli.main(["music", "check", *argv, "--project", str(project.root)])
    except BaseException as error:  # noqa: BLE001 - every channel is looked at
        code, raised = None, "".join(traceback.format_exception(error))
    return code, raised


def test_a_clean_project_exits_0(project, capsys):
    chapter(project, cue())
    code, raised = run(project)
    out, err = capsys.readouterr()
    assert (code, raised, err) == (0, "", "")
    assert out.splitlines()[-1] == "0 error(s), 0 warning(s)"


def test_one_line_per_finding_and_a_total(project, capsys):
    chapter(project, cue(why=""), cue("late", track="t0002", segment="0002"))
    code, _ = run(project)
    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert lines == ["error why_empty vol01/07 cue mill: why is empty", "1 error(s), 0 warning(s)"]


def test_a_warning_alone_exits_0(project, capsys):
    chapter(project, cue(segment="0001", anchor={"track_s": 15.0, "pass": 1}))
    code, _ = run(project)
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert any(line.startswith("warning intro_clamped vol01/07 cue mill: ") for line in lines)


def test_an_estimate_is_marked(project, capsys):
    chapter(project, cue(), cue("b", track="t0002", segment="0002"))
    for path in (project.root / "build" / "chapters").rglob("*.json"):
        path.unlink()  # the timeline gone: the chapter is no longer assembled
    run(project)
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("warning overlap ") and line.endswith("(estimated)")
               for line in lines)  # fmt: skip


def test_volume_restricts_the_check(project, capsys):
    chapter(project, cue(why=""), volume="vol01")
    chapter(project, cue(), volume="vol02")
    assert run(project, "--volume", "vol02")[0] == 0
    assert capsys.readouterr().out.splitlines()[-1] == "0 error(s), 0 warning(s)"
    assert run(project)[0] == 1


def test_a_project_without_music_is_told_to_run_init(project, capsys):
    code, raised = run(project)
    out, err = capsys.readouterr()
    assert (code, raised) == (1, "")
    assert "fullcast music init" in err
    assert "tracks" not in out and "unknown track" not in out + err
    assert not paths.music_dir(project).exists()


SECRETS = ("Mill on the Hill", "mill-on-the-hill", "invented-album", "secret-scene",
           "lightning", "secret-key", "Secretline", "Secretspeaker", "Secrettitle")  # fmt: skip


def assert_hidden(text: str) -> None:
    for secret in SECRETS:
        assert secret.lower() not in text.lower(), secret


def files_outside_private(project) -> dict:
    private = project.root / "build" / "private"
    return {p: p.read_bytes() for p in project.root.rglob("*")
            if p.is_file() and not p.is_relative_to(private)}  # fmt: skip


def test_past_the_boundary_no_title_name_or_text_on_any_channel(project, capsys):
    # vol03 lies past read_up_to (vol02); the catalogue holds a title and a file name, the
    # chapter a line, a speaker and a title of the story
    write_sections(project, "vol03", ("07", "Secrettitle", True), ("08", "Secrettitle", True))
    chapter(project, cue("secret-scene", why="The lightning strikes the mill-on-the-hill."),
            cue("secret-scene-2", track="t0002", segment="0002", why=""),
            cue("secret-scene-3", segment="Secretline"), volume="vol03",
            text="Secretline of the story.", voice="Secretspeaker")  # fmt: skip
    write_annotation(project, IDS, "vol03", "08", text="Secretline.", voice="Secretspeaker")
    write_plan(project, plan_data(cue(**{"secret-key": 1}), volume="vol03", chapter="08"),
               "vol03", "08")  # fmt: skip
    before = files_outside_private(project)
    code, raised = run(project)
    out, err = capsys.readouterr()
    assert code == 1
    assert "plan_invalid vol03/08" in out and "segment_unknown vol03/07" in out
    assert_hidden(out)
    assert_hidden(err)
    assert_hidden(raised)
    assert "build/private/" in out
    after = files_outside_private(project)
    assert after == before  # the check writes nothing outside build/private/
    # a catalogue that cannot be read: the refusal names no title either
    library = paths.library_path(project)
    data = json.loads(library.read_text("utf-8"))
    data["tracks"][0]["id"] = "Mill on the Hill"
    library.write_text(json.dumps(data), encoding="utf-8")
    before = files_outside_private(project)
    code, raised = run(project)
    out, err = capsys.readouterr()
    assert code == 1 and err
    assert_hidden(out)
    assert_hidden(err)
    assert_hidden(raised)
    assert files_outside_private(project) == before
