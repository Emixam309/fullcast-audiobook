"""Finding games that use the GPU."""

import sys
from types import SimpleNamespace

import pytest

from fullcast.gpu import find_games

SMI = (
    "100, C:\\Windows\\explorer.exe\n"
    "200, C:\\Program Files (x86)\\Steam\\steamapps\\common\\Some Game\\game.exe\n"
    "300, C:\\Program Files (x86)\\Steam\\steamapps\\common\\wallpaper_engine\\wallpaper64.exe\n"
    "400, C:\\Program Files\\GOG Galaxy\\GalaxyClient.exe\n"
    "500, /home/u/.steam/steamapps/common/Other/other\n"
)
TASKS = '"Hidden.exe","42","Console","1","10 K"\n"explorer.exe","7","Console","1","10 K"\n'


def fake_run(outputs):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv[0])
        if argv[0] in outputs and isinstance(outputs[argv[0]], Exception):
            raise outputs[argv[0]]
        return SimpleNamespace(stdout=outputs.get(argv[0], ""))

    run.calls = calls
    return run


def test_games_in_game_folders_minus_launchers_and_wallpapers():
    run = fake_run({"nvidia-smi": SMI})
    found = find_games(run=run)
    assert found == [
        "/home/u/.steam/steamapps/common/Other/other",
        "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Some Game\\game.exe",
    ]
    assert run.calls == ["nvidia-smi"]  # no process list without named games


@pytest.mark.skipif(sys.platform != "win32", reason="tasklist output format")
def test_hidden_games_by_process_name_on_windows():
    run = fake_run({"tasklist": TASKS})
    assert find_games(["hidden.exe"], run=run) == ["Hidden.exe"]


@pytest.mark.skipif(sys.platform == "win32", reason="ps output format")
def test_hidden_games_by_process_name_on_linux():
    run = fake_run({"ps": "bash\nHidden\n"})
    assert find_games(["hidden"], run=run) == ["Hidden"]


def test_missing_tools_mean_no_game():
    run = fake_run({"nvidia-smi": FileNotFoundError(), "tasklist": OSError(), "ps": OSError()})
    assert find_games(["x.exe"], run=run) == []


def test_non_ascii_program_names_never_raise():
    smi = "200, C:\\Games\\J\u00e9u\\game.exe\n".encode("cp1252") + b"\xff\xfe\n"
    tasks = '"\u00c9pique.exe","42"\n'.encode("cp850")
    run = fake_run({"nvidia-smi": smi, "tasklist": tasks, "ps": tasks})
    found = find_games(["other.exe"], run=run)
    assert len(found) == 1 and found[0].endswith("game.exe")
