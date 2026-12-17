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
