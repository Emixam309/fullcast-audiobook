"""``fullcast scout draft --target-seconds``: two drafts of one voice, of two lengths, under two
keys of the same proposal, for the owner to compare by ear (skills/reference/media.md, "How long
should a reference be")."""

from __future__ import annotations

import pytest

from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.scout.draft import parse_target
from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import load_proposal
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

SENTENCES = tuple(
    f"We ride {word} at dawn today."
    for word in ("north", "south", "east", "west", "home", "away", "far", "fast", "slow", "low")
)
GAP = 0.35  # [reference] gap by default


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ready(tmp_path, monkeypatch, capsys):
    """Ilse says ten whole sentences in e01 (read); every line cut and measured."""
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse"])
    sound = spoken(*SENTENCES, lead=1.0, pause=2.0)
    cues = [(a - 0.1, b + 0.1, "Ilse", s) for (a, b), s in zip(sound["loud"], SENTENCES,
                                                              strict=True)]  # fmt: skip
    write_cues(project, "e01", cues)
    prepared(project, "e01", sound["words"], seconds=sound["seconds"])
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project


def joined(ref) -> float:
    return sum(p.window[1] - p.window[0] for p in ref.parts) + GAP * (len(ref.parts) - 1)


def test_parse_target_takes_a_positive_range_and_refuses_the_rest():
    assert parse_target("8-12") == (8.0, 12.0)
    assert parse_target(" 7.5 - 30 ") == (7.5, 30.0)
    assert parse_target("18-120") == (18.0, 120.0)  # no other bound
    for wrong in ("", "12", "12-8", "10-10", "0-5", "-3-5", "a-b", "8-12-20"):
        with pytest.raises(ScoutError) as caught:
            parse_target(wrong)
        assert caught.value.code == "bad_target"


def test_two_lengths_under_two_keys_of_one_proposal(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--key", "calm",
                    "--target-seconds", "8-12")  # fmt: skip
    assert code == 0 and "calm: drafted" in out and "aimed at 8-12 s" in out, out
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--key", "calm-long",
                    "--target-seconds", "21-25")  # fmt: skip
    assert code == 0 and "calm-long: drafted" in out and "aimed at 21-25 s" in out, out
    path = project.root / "media" / "proposals" / "ilse.json"
    refs = load_proposal(path).refs
    short, long = joined(refs["calm"]), joined(refs["calm-long"])
    assert 8.0 <= short <= 12.0 and 21.0 <= long <= 25.0
    assert len(refs["calm"].parts) < len(refs["calm-long"].parts)
    # the long key passes the range of the settings: a warning, not a refusal
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    assert "warning: length_out_of_range: calm-long" in out
    assert "length_out_of_range: calm:" not in out


def test_without_the_option_the_settings_decide(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0 and "aimed at 8-20 s" in out, out
    ref = load_proposal(project.root / "media" / "proposals" / "ilse.json").refs["calm"]
    assert 8.0 <= joined(ref) <= 20.0


def test_a_wrong_range_is_refused_before_anything_is_written(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--target-seconds", "12-8")
    assert code != 0 and "--target-seconds takes MIN-MAX" in out, out
    assert not (project.root / "media" / "proposals" / "ilse.json").exists()
