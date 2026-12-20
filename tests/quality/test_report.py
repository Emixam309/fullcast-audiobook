"""Refusals and tries in the event log, and their summary in ``fullcast status``."""

import json

from fullcast import cli
from fullcast.events import EventLog, read_events
from fullcast.quality.report import record_take, summarize_takes
from fullcast.quality.verdict import Reason, Verdict

CUT = Verdict(0.5, (Reason("cut_end", -8.0),))
BOTH = Verdict(0.5, (Reason("end_missing", 1.0), Reason("cut_end", -3.5)))
GOOD = Verdict(0.97)
NOTE = Verdict(0.95, (Reason("cannot_judge", 1.0),))


def test_each_refusal_is_logged_with_its_reason_and_value(project):
    (project.text_dir / "vol03").mkdir(parents=True)
    log = EventLog(project)
    record_take(log, "vol03", [CUT, BOTH, GOOD], kept=GOOD)
    events = read_events(project)
    refused = [(e["reason"], e["value"]) for e in events if e["kind"] == "take_refused"]
    assert refused == [("cut_end", -8.0), ("end_missing", 1.0), ("cut_end", -3.5)]
    kept = [e for e in events if e["kind"] == "take_kept"]
    assert kept[0]["attempts"] == 3 and kept[0]["accepted"] is True


def test_summary_gives_mean_tries_and_reasons(project):
    log = EventLog(project)
    record_take(log, "vol01", [CUT, BOTH, GOOD], kept=GOOD)
    record_take(log, "vol01", [GOOD], kept=GOOD)
    record_take(log, "vol01", [NOTE], kept=NOTE)  # a note is not a refusal
    record_take(log, "vol01", [CUT, CUT, CUT], kept=CUT)
    summary = summarize_takes(read_events(project))
    assert summary == {
        "lines": 4,
        "mean_attempts": 2.0,
        "below_threshold": 1,
        "refusals": {"cut_end": 5, "end_missing": 1},
    }


def test_status_shows_the_takes_of_the_volume_asked(project, capsys):
    log = EventLog(project)
    record_take(log, "vol01", [CUT, GOOD], kept=GOOD)
    record_take(log, "vol02", [GOOD], kept=GOOD)
    assert cli.main(["status", "vol01", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "Takes: 1 lines, 2.0 tries per line on average" in out
    assert "refusals: cut_end 1" in out
    assert cli.main(["status", "--project", str(project.root), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["takes"]["lines"] == 2


def test_status_without_takes_says_nothing_about_them(project, capsys):
    assert cli.main(["status", "--project", str(project.root)]) == 0
    assert "Takes:" not in capsys.readouterr().out


UNHEARD = Verdict(0.5, (Reason("cut_end", -3.0), Reason("not_transcribed", 0.5)))


def test_tries_never_transcribed_are_counted_apart(project, capsys):
    # their word codes are not known: the refusals counted are those of their sound
    log = EventLog(project)
    record_take(log, "vol01", [UNHEARD, UNHEARD, GOOD], kept=GOOD)
    record_take(log, "vol01", [CUT, GOOD], kept=GOOD)
    events = read_events(project)
    kept = [e for e in events if e["kind"] == "take_kept"]
    assert kept[0]["not_transcribed"] == 2 and "not_transcribed" not in kept[1]
    summary = summarize_takes(events)
    assert summary["refusals"] == {"cut_end": 3} and summary["not_transcribed"] == 2
    assert cli.main(["status", "--project", str(project.root)]) == 0
    assert "2 refused tries never transcribed" in capsys.readouterr().out


def test_wave_status_identifies_history(project, capsys):
    from fullcast.quality.report import format_takes

    assert "all runs" in format_takes(
        dict(lines=4, mean_attempts=1, below_threshold=1, refusals={})
    )
