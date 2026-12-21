import subprocess
import sys

import pytest

import fullcast
from fullcast import cli


def test_version_flag_prints_package_version(capsys):
    try:
        cli.main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert fullcast.__version__ in capsys.readouterr().out


def test_module_entry_point_runs_in_subprocess():
    result = subprocess.run(
        [sys.executable, "-m", "fullcast.cli", "--version"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert fullcast.__version__ in result.stdout


# -- output encoding (a redirected stream on Windows uses a legacy code page) ----------------

NON_LATIN_TITLE = "日本語の灯台 \U0001f600"


def _child(args, cwd, env_extra, stdout):
    import os

    env = {**os.environ, **env_extra}
    env.pop("PYTHONUTF8", None)
    return subprocess.run(
        [sys.executable, "-m", "fullcast.cli", *args],
        cwd=cwd, env=env, stdout=stdout, stderr=subprocess.PIPE,
    )  # fmt: skip


def _project_with_title(tmp_path, title=NON_LATIN_TITLE):
    from fullcast.project import write_new_project

    write_new_project(tmp_path / "book", title=title, language="en")
    return tmp_path / "book"


def test_status_with_non_latin_text_survives_a_legacy_redirected_stdout_pipe(tmp_path):
    root = _project_with_title(tmp_path)
    done = _child(["status"], root, {"PYTHONIOENCODING": "cp1252"}, subprocess.PIPE)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert NON_LATIN_TITLE.encode("utf-8") in done.stdout


def test_status_with_non_latin_text_survives_a_legacy_redirected_stdout_file(tmp_path):
    root = _project_with_title(tmp_path)
    out = tmp_path / "out.txt"
    with out.open("wb") as handle:
        done = _child(["status"], root, {"PYTHONIOENCODING": "cp1252"}, handle)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert NON_LATIN_TITLE.encode("utf-8") in out.read_bytes()


def test_status_json_prints_the_text_not_escapes(tmp_path):
    root = _project_with_title(tmp_path)
    done = _child(["status", "--json"], root, {"PYTHONIOENCODING": "cp1252"}, subprocess.PIPE)
    assert done.returncode == 0
    assert NON_LATIN_TITLE.encode("utf-8") in done.stdout
    assert b"\\u" not in done.stdout


def test_an_error_message_with_non_latin_text_is_not_escaped_on_stderr(tmp_path):
    done = _child(
        ["status", "--project", str(tmp_path / "日本語")], tmp_path,
        {"PYTHONIOENCODING": "cp1252"}, subprocess.PIPE,
    )  # fmt: skip
    assert done.returncode == 1
    assert b"\\u" not in done.stderr
    assert "日本語".encode() in done.stderr


def test_configure_streams_sets_utf8_on_both_streams_and_survives_a_lone_surrogate():
    import io

    from fullcast import cli

    raw_out, raw_err = io.BytesIO(), io.BytesIO()
    old = sys.stdout, sys.stderr
    sys.stdout = io.TextIOWrapper(raw_out, encoding="cp1252", errors="strict")
    sys.stderr = io.TextIOWrapper(raw_err, encoding="cp1252", errors="strict")
    try:
        cli.configure_streams()
        print("日本語 \U0001f600 \udc80")
        print("日本語", file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()
        out, err = raw_out.getvalue(), raw_err.getvalue()
    finally:
        sys.stdout, sys.stderr = old
    assert "日本語 \U0001f600 ".encode() in out
    assert "日本語".encode() in err


def test_the_media_and_scout_commands_close_the_command_modules(capsys):
    from fullcast.media import commands as media_commands
    from fullcast.scout import commands as scout_commands

    assert cli.COMMAND_MODULES[-2:] == (media_commands, scout_commands)
    with pytest.raises(SystemExit):
        cli.main(["scout", "--help"])
    assert "speakers" in capsys.readouterr().out
