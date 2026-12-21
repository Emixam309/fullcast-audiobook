import importlib.util
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "lock_engine_requirements.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("lock_engine_requirements", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


COMPILED = """\
click==8.2.1 \\
    --hash=sha256:aaa
einops==0.8.2 \\
    --hash=sha256:bbb
flash-attn @ https://example.org/flash_attn-2.8.3-cp311-linux_x86_64.whl \\
    --hash=sha256:ccc
typing-extensions==4.16.0 \\
    --hash=sha256:ddd
"""


def test_packages_already_in_base_at_same_version_are_dropped(tool):
    base = {"click": "8.2.1", "typing-extensions": "4.14.1"}
    lock = tool.filter_lock(COMPILED, base)
    assert "click==" not in lock
    assert "einops==0.8.2 \\\n    --hash=sha256:bbb" in lock
    assert "flash-attn @ " in lock
    assert "typing-extensions==4.16.0" in lock  # upgrade of a base package is kept


def test_base_torch_stack_is_never_locked(tool):
    with pytest.raises(SystemExit):
        tool.filter_lock("torch==2.9.0 \\\n    --hash=sha256:eee\n", {"torch": "2.8.0"})


def test_read_pins_ignores_line_continuations_and_comments(tool, tmp_path):
    f = tmp_path / "pins.txt"
    f.write_text("# c\nFoo_Bar==1.0 \\\n    --hash=sha256:x\nbaz==2  # note\n", encoding="utf-8")
    assert tool.read_pins(f) == {"foo-bar": "1.0", "baz": "2"}


def fake_run(calls):
    def run(command, check):
        calls.append(command)
        out = Path(command[command.index("--output-file") + 1])
        out.write_text("examplepkg==1.0 \\\n    --hash=sha256:fff\n", encoding="utf-8")

    return run


def test_default_run_launches_the_same_command_as_before(tool, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tool.subprocess, "run", fake_run(calls))
    output = tmp_path / "out.lock"
    monkeypatch.setattr(sys, "argv", ["lock_engine_requirements.py", "--output", str(output)])
    assert tool.main() == 0
    [command] = calls
    assert command[:4] == ["uv", "pip", "compile", str(tool.DOCKER / "requirements.in")]
    assert command[4] == "--constraint"
    assert command[6:] == [
        "--python-version", tool.PYTHON_VERSION,
        "--python-platform", tool.PLATFORM,
        "--exclude-newer", tool.EXCLUDE_NEWER,
        "--generate-hashes", "--no-header", "--no-annotate",
        "--output-file", command[-1],
    ]  # fmt: skip
    assert len(command) == 17
    assert "--no-deps" not in command
    assert output.read_text(encoding="utf-8").startswith(tool.HEADER)


LAYER_COMPILED = """\
newpkg==1.2.0 \\
    --hash=sha256:aaa
    --hash=sha256:bbb
sharedpkg==0.6.5 \\
    --hash=sha256:ccc
"""


def test_filter_layer_keeps_packages_the_image_lacks_after_its_header(tool):
    lock = tool.filter_layer(LAYER_COMPILED, {"sharedpkg": "0.9.2"})
    assert lock.startswith(tool.LAYER_HEADER)
    assert "newpkg==1.2.0 \\\n    --hash=sha256:aaa\n    --hash=sha256:bbb" in lock
    assert "sharedpkg==0.6.5" in lock  # another version than the image's is kept


def test_filter_layer_refuses_the_base_torch_stack(tool):
    with pytest.raises(SystemExit, match="base-stack"):
        tool.filter_layer("torch==2.9.0 \\\n    --hash=sha256:eee\n", {})


def test_filter_layer_refuses_a_package_already_in_the_image_at_this_version(tool):
    with pytest.raises(SystemExit, match="already in the image at this version"):
        tool.filter_layer(LAYER_COMPILED, {"sharedpkg": "0.6.5"})


def test_layer_command_resolves_nothing_and_hashes_everything(tool, tmp_path):
    command = tool.layer_command(tmp_path / "layer.in", tmp_path / "layer.lock")
    assert "--no-deps" in command
    assert "--generate-hashes" in command
    assert "--constraint" not in command


def test_layer_run_launches_the_layer_command(tool, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tool.subprocess, "run", fake_run(calls))
    output = tmp_path / "layer.lock"
    monkeypatch.setattr(
        sys,
        "argv",
        ["lock_engine_requirements.py", "--layer", "separator-roformer", "--output", str(output)],
    )
    assert tool.main() == 0
    [command] = calls
    source = tool.DOCKER / tool.LAYER_FILES["separator-roformer"][0]
    assert command == tool.layer_command(source, Path(command[-1]))
    assert output.read_text(encoding="utf-8").startswith(tool.LAYER_HEADER)


def test_every_layer_list_exists(tool):
    for source, _lock in tool.LAYER_FILES.values():
        assert (tool.DOCKER / source).is_file(), source
