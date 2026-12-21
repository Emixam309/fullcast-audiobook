"""The volume's most suspect takes by sound: the old glitch scan's sum, from the records."""

import json

from fullcast import cli
from fullcast.project import Project
from fullcast.quality.audit import audit_volume
from fullcast.quality.suspicion import Suspicion, most_suspect, suspicion
from fullcast.quality.verdict import Reason, Verdict
from plan_builder import english_work, narr, plan_of, quote
from take_builder import store, tone


def test_the_suspicion_is_the_old_scans_sum_of_deviations():
    # similarity 0.38, worst window 0.30, pace 1.9, hiss 0.4, score 0.7, 2 s long:
    # (0.55 - 0.38) * 4 + (0.4 - 0.3) * 2 + (1.9 - 1.6) + 0.4 * 3 + (0.85 - 0.7) = 2.53
    verdict = Verdict(
        0.7,
        (
            Reason("voice_drift", 0.62),
            Reason("voice_drift_window", 0.7),
            Reason("slow_pace", 1.9),
            Reason("hiss", 0.4),
        ),
    )
    found = suspicion(verdict, 2.0)
    assert found == Suspicion(
        2.53,
        (
            ("voice_drift", 0.68),
            ("voice_drift_window", 0.2),
            ("slow_pace", 0.3),
            ("hiss", 1.2),
            ("score", 0.15),
        ),
    )


def test_a_short_take_counts_its_voice_but_not_its_score():
    # 1 s, similarity 0.35: (0.55 - 0.35) * 4 = 0.8; the score of a take under 1.5 s is left
    found = suspicion(Verdict(0.5, (Reason("voice_drift_short", 0.65),)), 1.0)
    assert found == Suspicion(0.8, (("voice_drift", 0.8),))
    assert suspicion(Verdict(1.0), 0.2) is None  # too short to judge, as the old scan


def test_the_ranking_keeps_the_settings_count_and_never_a_clean_take():
    items = [
        ("a", Suspicion(0.4)),
        ("b", Suspicion(0.0)),
        ("c", Suspicion(1.2)),
        ("d", Suspicion(0.9)),
    ]
    assert [k for k, _ in most_suspect(items, 2)] == ["c", "d"]
    assert [k for k, _ in most_suspect(items, 20)] == ["c", "d", "a"]
    assert most_suspect(items, 0) == []


def volume_with_suspects(tmp_path, read_up_to=None, suspects=None):
    project = english_work(tmp_path, read_up_to=read_up_to)
    if suspects is not None:
        config = project.root / "project.toml"
        text = config.read_text("utf-8").replace("# suspects = 20", f"suspects = {suspects}")
        config.write_text(text, encoding="utf-8")
        project = Project.load(project.root)
    plan = plan_of(
        project,
        narr("0001", 0, "The orchard was white."),
        quote("0002", 1, '"The hill is dark," '),
        narr("0003", 2, "Night fell."),
    )
    assert len(plan.takes) == 3
    hissing = Verdict(0.95, (Reason("hiss", 0.5),))
    dragging = Verdict(0.95, (Reason("slow_pace", 2.0),))
    for take, verdict in zip(plan.takes, (hissing, None, dragging), strict=True):
        words = [(w, 0.95) for w in take.text.split()]
        store(project.root, take.key, tone(2.0), words=words, verdict=verdict)
    return project, plan


def test_the_audit_lists_the_most_suspect_takes_in_its_details(tmp_path, capsys):
    project, plan = volume_with_suspects(tmp_path)
    report = audit_volume(project, "vol01")
    assert [(s.key, s.suspicion) for s in report.suspects] == [
        (plan.takes[0].key, 1.5),
        (plan.takes[2].key, 0.4),
    ]
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    assert "2 take(s) the most suspect by sound" in capsys.readouterr().out
    details = json.loads((project.root / "build" / "audit" / "vol01.json").read_text("utf-8"))
    listed = [t for t in details["to_listen"] if t["reason"] == "suspect"]
    assert [(t["key"], t["suspicion"], t["parts"]) for t in listed] == [
        (plan.takes[0].key, 1.5, [["hiss", 1.5]]),
        (plan.takes[2].key, 0.4, [["slow_pace", 0.4]]),
    ]


def test_the_setting_sets_how_many_and_zero_lists_none(tmp_path):
    project, plan = volume_with_suspects(tmp_path, suspects=1)
    assert [s.key for s in audit_volume(project, "vol01").suspects] == [plan.takes[0].key]
    project, _ = volume_with_suspects(tmp_path / "b", suspects=0)
    assert audit_volume(project, "vol01").suspects == ()
