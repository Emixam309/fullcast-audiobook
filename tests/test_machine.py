"""The machine's settings file: the guard's switch, read at every check, written atomically."""

import json

import pytest

from fullcast import gpu, machine
from fullcast.machine import GuardRule, GuardSettings, guard_enabled, guard_settings, set_guard


def test_it_lives_beside_the_per_user_lock(monkeypatch, tmp_path):
    monkeypatch.undo()  # the autouse fixture points settings_path elsewhere
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    lock_file, queue = gpu.default_lock_paths()
    assert machine.settings_path().parent == lock_file.parent
    assert machine.settings_path().parent != queue  # never a new file in the queue folder


def test_a_missing_file_means_never_set(tmp_path):
    path = tmp_path / "machine.json"
    assert guard_enabled(path) is None
    assert guard_settings(path) == GuardSettings(None, GuardRule())


def test_on_and_off_round_trip_and_keep_the_other_keys(tmp_path):
    path = tmp_path / "machine.json"
    path.write_text(
        json.dumps({"other": {"x": 1}, "guard": {"busy_percent": 40, "ignore": ["Obs64.exe"]}}),
        encoding="utf-8",
    )
    set_guard(True, path)
    assert guard_enabled(path) is True
    set_guard(False, path)
    assert guard_enabled(path) is False
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["other"] == {"x": 1}
    assert data["guard"]["busy_percent"] == 40
    settings = guard_settings(path)
    assert settings.rule.busy_percent == 40.0
    assert settings.rule.ignore == ("obs64.exe",)
    assert [p.name for p in tmp_path.iterdir()] == ["machine.json"]  # no temp file left


def test_a_half_written_or_wrong_file_never_raises(tmp_path):
    path = tmp_path / "machine.json"
    for text in ('{"guard": {"enabled": tr', "[1, 2]", "", "\x00\xff"):
        path.write_text(text, encoding="utf-8", errors="replace")
        read = guard_settings(path)
        assert (read.enabled, read.rule) == (None, GuardRule())
        assert read.unreadable  # B2: said, not taken for "never set"
    path.write_text('{"guard": "on"}', encoding="utf-8")
    assert guard_settings(path) == GuardSettings()  # read; its guard value is the defaults
    set_guard(True, path)
    assert guard_enabled(path) is True


def test_the_switch_never_writes_over_a_file_it_cannot_read(tmp_path):
    """B2: a hand edit that does not parse keeps the owner's thresholds and lists: the
    switch refuses, with the file and what to do."""
    path = tmp_path / "machine.json"
    broken = '{"guard": {"busy_percent": 40, "always_busy": ["game.exe"],}}'
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(machine.MachineSettingsError) as refused:
        set_guard(True, path)
    said = refused.value.render()
    assert path.as_posix() in said and "nothing was written" in said
    assert path.read_text(encoding="utf-8") == broken


def test_a_file_held_by_another_writer_is_read_once_freed(tmp_path, monkeypatch):
    """B2: a sharing race (Windows) is tried again long enough, then said, never read as
    empty and written over."""
    path = tmp_path / "machine.json"
    path.write_text(json.dumps({"guard": {"busy_percent": 40}}), encoding="utf-8")
    real = machine.Path.read_text
    busy = [5]

    def held(self, *args, **kwargs):
        if self == path and busy[0]:
            busy[0] -= 1
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(machine.Path, "read_text", held)
    monkeypatch.setattr(machine.time, "sleep", lambda s: None)
    assert guard_settings(path).rule.busy_percent == 40.0
    busy[0] = 1000
    assert guard_settings(path).unreadable
    with pytest.raises(machine.MachineSettingsError):
        set_guard(True, path)


def test_a_wrong_value_falls_back_to_its_default_only(tmp_path):
    path = tmp_path / "machine.json"
    guard = {
        "enabled": "yes",
        "interval_seconds": 0,
        "busy_percent": "high",
        "busy_memory_gb": 2,
        "busy_readings": 2.5,
        "clear_seconds": True,
        "always_busy": ["Game.exe", 3, ""],
    }
    path.write_text(json.dumps({"guard": guard}), encoding="utf-8")
    settings = guard_settings(path)
    assert settings.enabled is None
    assert settings.rule == GuardRule(busy_memory_gb=2.0, always_busy=("game.exe",))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("interval_seconds", 0.001),  # a busy loop
        ("interval_seconds", 600),
        ("busy_percent", 0),  # every process busy: a pause for ever
        ("busy_percent", 101),
        ("busy_memory_gb", 0),
        ("busy_memory_percent", -1),
        ("busy_memory_percent", 101),
        ("busy_readings", 0),
        ("busy_readings", 1000),
        ("clear_seconds", -5),
        ("clear_seconds", 100_000),
    ],
)
def test_an_out_of_range_value_falls_back_to_its_default(tmp_path, key, value):
    path = tmp_path / "machine.json"
    path.write_text(json.dumps({"guard": {key: value}}), encoding="utf-8")
    assert guard_settings(path).rule == GuardRule()


def test_the_floors_and_ceilings_themselves_are_accepted(tmp_path):
    path = tmp_path / "machine.json"
    bounds = {"interval_seconds": 1, "busy_percent": 1, "busy_memory_gb": 0.1,
              "busy_memory_percent": 0, "busy_readings": 1, "clear_seconds": 0}  # fmt: skip
    path.write_text(json.dumps({"guard": bounds}), encoding="utf-8")
    rule = guard_settings(path).rule
    assert (rule.interval, rule.busy_percent, rule.busy_memory_gb) == (1.0, 1.0, 0.1)
    assert (rule.busy_memory_percent, rule.busy_readings, rule.clear_seconds) == (0.0, 1, 0.0)


def test_a_file_saved_with_a_byte_order_mark_is_read(tmp_path):
    """Ledger (AB re-review): an editor that saves UTF-8 with a BOM leaves a valid file."""
    path = tmp_path / "machine.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"guard": {"enabled": True}}).encode())
    assert guard_settings(path).unreadable is None and guard_enabled(path) is True
