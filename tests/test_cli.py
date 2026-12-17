import subprocess
import sys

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
