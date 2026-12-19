"""The closed vocabulary the page shows for a restricted volume keeps up with lot 1's code.

The source is read (``ast``): every event kind, event field, state and guard word that the
code writes as a literal must be in ``fullcast.ui.vocabulary``, or the page would hide it.
"""

import ast
from pathlib import Path

import pytest

from fullcast.spoilers import Label
from fullcast.ui import vocabulary
from fullcast.ui.vocabulary import is_fixed_key, is_fixed_value

SOURCE = Path(vocabulary.__file__).resolve().parents[1]


def calls():
    for path in sorted(SOURCE.rglob("*.py")):
        if "ui" in path.relative_to(SOURCE).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                yield node


def name_of(call):
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)


def literals(node):
    """The strings a first argument can be (a constant, or either side of ``a if c else b``)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return literals(node.body) | literals(node.orelse)
    return set()


def test_every_event_kind_and_field_written_is_known():
    kinds, names = set(), set()
    for call in calls():
        if name_of(call) == "emit" and call.args:
            kinds |= literals(call.args[0])
            names |= {k.arg for k in call.keywords if k.arg not in (None, "volume", "details")}
    assert kinds and names
    assert kinds - vocabulary.EVENT_KINDS == set()
    assert names - vocabulary.EVENT_FIELDS == set()


def test_every_state_written_is_known():
    states = set()
    for call in calls():
        if name_of(call) in ("status", "_status") and call.args:
            states |= literals(call.args[0])
        if name_of(call) == "Status":
            states |= {s for k in call.keywords if k.arg == "state" for s in literals(k.value)}
    assert states
    assert states - vocabulary.STATES == set()


def test_every_guard_word_written_is_known():
    words = set()
    for call in calls():
        if name_of(call) in ("cannot_see", "Decision") and call.args:
            words |= literals(call.args[0])
    assert {"busy", "probe_failed"} <= words
    assert words - vocabulary.GUARD_WORDS == set()


@pytest.mark.parametrize(
    "value",
    ["running", "generate", "produce.generate", "produce.generate:synthesize", "too_long",
     "missing_file", "take_kept", "unknown", Label("anything_code_made")],
)  # fmt: skip
def test_fixed_words_pass(value):
    assert is_fixed_value(value)


@pytest.mark.parametrize(
    "value",
    ["newcharacter", "alice", "produce.alice", "alice:running", "Running", "a b", "", 3, None],
)
def test_any_other_word_is_not_fixed(value):
    assert not is_fixed_value(value)


def test_keys_are_field_names_or_fixed_words():
    assert is_fixed_key("steps_done") and is_fixed_key("updated_at") and is_fixed_key("too_long")
    assert not is_fixed_key("newcharacter")
    assert is_fixed_key("voices_approved", frozenset({"voices_approved"}))
