import json
import os
from pathlib import Path

import pytest

from fullcast.spoilers import (
    FullcastError,
    atomic_write_text,
    is_restricted,
    redact,
    volume_number,
)

SECRET = "The hero opens the sealed door and finds the traitor"


def test_volume_number_parses_numeric_names():
    assert volume_number("vol01") == 1
    assert volume_number("vol14") == 14
    assert volume_number("vol100") == 100
    assert volume_number("volume1") is None
    assert volume_number("vol") is None


@pytest.mark.parametrize(
    ("read_up_to", "volume", "expected"),
    [
        ("vol02", "vol02", False),
        ("vol02", "vol01", False),
        ("vol02", "vol03", True),
        ("vol09", "vol10", True),  # numeric, not alphabetical
        ("vol10", "vol9x", True),  # cannot be compared: restricted
        ("junk", "vol01", True),  # boundary cannot be compared: restricted
        (None, "vol99", False),  # no boundary: nothing restricted
        (None, "weird", False),
    ],
)
def test_is_restricted(read_up_to, volume, expected):
    assert is_restricted(read_up_to, volume) is expected


def test_read_up_to_vol00_restricts_every_volume_of_a_book_not_read(tmp_path):
    # the owner has read none of the book: `read_up_to = "vol00"` (the skills and formats.md
    # say so), never the line left out, which would restrict nothing
    from fullcast.project import Project, write_new_project

    root = tmp_path / "work"
    write_new_project(root, title="Unread", language="en", author="")
    config = root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('# read_up_to = "vol03"', 'read_up_to = "vol00"'), "utf-8")
    project = Project.load(root)
    assert project.read_up_to == "vol00"
    for volume in ("vol01", "vol02", "vol14", "vol100"):
        assert is_restricted(project.read_up_to, volume), volume


def test_redact_restricted_volume_hides_details_and_writes_private_file(project):
    out = redact(project, "vol03", "{n} takes below threshold", SECRET, n=4)
    assert SECRET not in out
    assert out.startswith("4 takes below threshold")
    rel = out.split("build/private/")[1].rstrip("]) ")
    private = project.private_dir / rel
    assert private.is_file()
    assert SECRET in json.loads(private.read_text("utf-8"))["details"]
    assert str(project.root) not in out


def test_redact_unrestricted_volume_shows_details(project):
    out = redact(project, "vol01", "{n} takes below threshold", {"line": SECRET}, n=4)
    assert SECRET in out
    assert not project.private_dir.exists()


def test_redact_without_boundary_restricts_nothing(tmp_path):
    from fullcast.project import Project, write_new_project

    write_new_project(tmp_path / "p", title="T", language="en")
    open_project = Project.load(tmp_path / "p")
    assert SECRET in redact(open_project, "vol99", "failed", SECRET)


def test_redact_rejects_text_passed_as_a_parameter(project):
    with pytest.raises(TypeError):
        redact(project, "vol03", "bad line: {line}", None, line=SECRET)


def test_redact_rejects_secret_repeated_in_the_message(project):
    with pytest.raises(ValueError):
        redact(project, "vol03", f"failed on {SECRET}", SECRET)


def test_redact_rejects_template_without_matching_parameters(project):
    with pytest.raises(ValueError):
        redact(project, "vol03", "{n} and {m}", None, n=1)
    with pytest.raises(ValueError):
        redact(project, "vol03", "only {n}", None, n=1, m=2)
    with pytest.raises(ValueError):
        redact(project, "vol03", "{n.real}", None, n=1)


def test_redact_renders_paths_inside_the_project_as_relative(project):
    out = redact(project, "vol03", "see {where}", None, where=project.root / "text" / "vol03")
    assert out == "see text/vol03"


def test_redact_private_file_names_cannot_escape(project):
    out = redact(project, "../../evil", "x", "secret details")
    assert ".." not in out
    assert all(
        p.resolve().is_relative_to(project.private_dir) for p in project.private_dir.iterdir()
    )


def test_error_carries_details_apart_from_its_text(project):
    err = FullcastError("{n} takes failed", SECRET, volume="vol03", project=project, n=3)
    assert str(err) == "3 takes failed"
    assert SECRET not in repr(err)
    assert SECRET not in str(err.args)
    rendered = err.render()
    assert SECRET not in rendered
    assert "build/private/" in rendered


def test_error_without_project_withholds_details():
    err = FullcastError("failed", SECRET, volume="vol03")
    assert SECRET not in err.render()


def test_error_for_open_volume_shows_details_when_rendered(project):
    err = FullcastError("failed", SECRET, volume="vol01", project=project)
    assert SECRET in err.render()
    assert SECRET not in str(err)


def test_error_rejects_text_parameters():
    with pytest.raises(TypeError):
        FullcastError("bad {x}", x=SECRET)


def test_cli_top_level_prints_errors_through_redact(project, capsys, monkeypatch):
    from fullcast import cli

    def boom(args):
        raise FullcastError("{n} takes failed", SECRET, volume="vol03", project=project, n=3)

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom))
    assert cli.main(["boom"]) == 1
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "3 takes failed" in captured.err


def _parser_with(handler, project_option=False):
    import argparse

    def build():
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        boom = sub.add_parser("boom")
        if project_option:
            boom.add_argument("--project")
        boom.set_defaults(handler=handler)
        return parser

    return build


def test_path_type_is_accepted_as_parameter(project):
    out = redact(project, "vol03", "{p}", None, p=Path("a/b"))
    assert out == "a/b"


# -- fix round 1 -----------------------------------------------------------------------------


def test_missing_volume_fails_closed_when_a_boundary_is_set(project):
    out = redact(project, None, "failed", SECRET)
    assert SECRET not in out
    assert "build/private/" in out
    err = FullcastError("failed", SECRET, project=project)
    assert SECRET not in err.render()
    assert "build/private/" in err.render()


def test_missing_volume_stays_open_without_a_boundary(tmp_path):
    from fullcast.project import Project, write_new_project

    write_new_project(tmp_path / "p", title="T", language="en")
    open_project = Project.load(tmp_path / "p")
    assert SECRET in redact(open_project, None, "failed", SECRET)
    assert SECRET in FullcastError("failed", SECRET, project=open_project).render()


def test_paths_in_details_are_normalised_for_open_and_restricted_volumes(project):
    inside = project.root / "text" / "vol01"
    out = redact(project, "vol01", "failed", {"file": inside})
    assert "text/vol01" in out and str(project.root) not in out
    out = redact(project, "vol03", "failed", {"files": [inside], "n": 1})
    rel = out.split("[details: ")[1].rstrip("]")
    stored = (project.root / rel).read_text(encoding="utf-8")
    assert str(project.root) not in stored
    assert "text/vol01" in stored


def test_unexpected_exception_is_guarded_by_the_top_level(project, capsys, monkeypatch):
    from fullcast import cli

    def boom(args):
        try:
            raise KeyError(SECRET)
        except KeyError as cause:
            raise RuntimeError(SECRET) from cause

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom, project_option=True))
    assert cli.main(["boom", "--project", str(project.root)]) == 1
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "RuntimeError" in captured.err
    assert "build/private/" in captured.err
    private = list(project.private_dir.glob("*.json"))
    assert len(private) == 1
    assert SECRET in private[0].read_text(encoding="utf-8")


def test_unexpected_exception_with_an_unloadable_project_fails_closed(
    tmp_path, capsys, monkeypatch
):
    from fullcast import cli

    root = tmp_path / "broken"
    root.mkdir()
    (root / "project.toml").write_text("[project\n", encoding="utf-8")

    def boom(args):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom, project_option=True))
    assert cli.main(["boom", "--project", str(root)]) == 1
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert (root / "build" / "private").is_dir()


def test_unexpected_exception_without_boundary_or_project_prints_a_normal_traceback(
    tmp_path, capsys, monkeypatch
):
    from fullcast import cli
    from fullcast.project import write_new_project

    def boom(args):
        raise RuntimeError("visible message")

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom, project_option=True))
    write_new_project(tmp_path / "open", title="T", language="en")
    assert cli.main(["boom", "--project", str(tmp_path / "open")]) == 1
    assert "visible message" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path / "open" / "voices")  # still inside; then outside any project
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    assert cli.main(["boom"]) == 1
    assert "visible message" in capsys.readouterr().err


def test_guard_reports_when_the_private_file_cannot_be_written(project, capsys, monkeypatch):
    from fullcast import cli, spoilers

    def boom(args):
        raise RuntimeError(SECRET)

    def no_write(*a, **k):
        raise OSError(SECRET)

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom, project_option=True))
    monkeypatch.setattr(spoilers, "atomic_write_text", no_write)
    assert cli.main(["boom", "--project", str(project.root)]) == 1
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "could not" in captured.err


def test_keyboard_interrupt_is_not_swallowed(project, monkeypatch):
    from fullcast import cli

    def boom(args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "build_parser", _parser_with(boom, project_option=True))
    with pytest.raises(KeyboardInterrupt):
        cli.main(["boom", "--project", str(project.root)])


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_atomic_write_gives_the_normal_file_mode(tmp_path):
    """mkstemp creates 0600 files; files read by the host and the container need the usual mode."""
    umask = os.umask(0)
    os.umask(umask)
    target = tmp_path / "status.json"
    atomic_write_text(target, "{}")
    assert target.stat().st_mode & 0o777 == 0o666 & ~umask
