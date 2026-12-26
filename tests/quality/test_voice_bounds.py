"""Each voice has its own drift bound, from its own takes: it judges new takes, and only
forgives the takes already kept (``quality.voice_bounds``, ``quality.voice_history``)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from sounds import NumpyPitch
from test_judge import CLEAN, Line, Models, said

from fullcast import cli, filememo
from fullcast.casting.cast import Cast
from fullcast.engine import cache
from fullcast.engine.generate import make_takes
from fullcast.languages import get_language
from fullcast.quality import voice_history
from fullcast.quality.audit import audit_volume
from fullcast.quality.forced import Rejudge, current_verdict
from fullcast.quality.judge import judge
from fullcast.quality.suspicion import suspicion
from fullcast.quality.take_check import VoiceProfile
from fullcast.quality.transcript import (
    TakeRecord,
    Transcript,
    VoiceDistances,
    read_take_record,
    transcript_path,
)
from fullcast.quality.verdict import Reason, Verdict
from fullcast.quality.voice_bounds import (
    BOUND_MAX,
    BOUND_MIN,
    DRIFT_MAX,
    JUDGED_SECONDS,
    MIN_TAKES,
    VoiceBound,
    voice_bounds,
)
from fullcast.quality.voice_centre import reference_files
from fullcast.quality.voice_drift import Drift, drift_problems
from plan_builder import english_work, narr, plan_of, quote
from take_builder import store, tone
from voice_history_builder import around, centre_of, earlier_takes, measured

EN = get_language("en")
DRIFTED = Verdict(0.6, (Reason("voice_drift", 0.62),))


def bound_of(distances, seconds=2.0, **constants) -> VoiceBound:
    return voice_bounds([("v", "c", d, seconds) for d in distances], **constants)["v", "c"]


# -- the pure function --------------------------------------------------------------------


def test_the_bound_is_the_median_and_four_spreads():
    # median 0.4, deviations 0.02 0.01 0 0.01 0.1: median 0.01, one far take moves nothing
    found = bound_of([0.38, 0.39, 0.40, 0.41, 0.50], min_takes=5)
    assert found == VoiceBound(5, 0.4, 0.0148, 0.4593, True)
    assert bound_of([0.38, 0.39, 0.40, 0.41, 0.50], min_takes=5, k=2.0).bound == 0.4297


def test_the_bound_stays_between_its_least_and_its_most():
    assert bound_of(around(0.1, 0.01)).bound == BOUND_MIN
    assert bound_of(around(0.7, 0.05)).bound == BOUND_MAX


def test_too_few_takes_keep_the_fixed_bound_and_short_ones_do_not_count():
    few = bound_of(around(0.25, 0.03, MIN_TAKES - 1))
    assert (few.takes, few.bound, few.own) == (MIN_TAKES - 1, DRIFT_MAX, False)
    assert bound_of(around(0.25, 0.03, MIN_TAKES)).own
    assert bound_of(around(0.25, 0.03), seconds=1.4) == VoiceBound(0, None, None, 0.6, False)


def test_two_centres_of_one_voice_are_never_mixed():
    measures = [("v", "a", d, 2.0) for d in around(0.25, 0.03)]
    measures += [("v", "b", d, 2.0) for d in around(0.55, 0.04)]
    found = voice_bounds(measures)
    assert (found["v", "a"].usual, found["v", "b"].usual) == (0.25, 0.55)
    assert (found["v", "a"].bound, found["v", "b"].bound) == (0.37, 0.71)


# -- new takes ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("usual", "spread", "distance", "refused"),
    [(0.25, 0.03, 0.50, True), (0.55, 0.04, 0.62, False),
     (None, None, 0.50, False), (None, None, 0.62, True)],
)  # fmt: skip
def test_a_new_take_is_judged_by_the_bound_of_its_voice(usual, spread, distance, refused):
    history = around(usual, spread) if usual else [0.25]
    bound = bound_of(history).bound
    voice = VoiceProfile(centre=np.array([1.0, 0.0]), centre_print="abc", drift_max=bound)
    vector = np.array([1 - distance, (1 - (1 - distance) ** 2) ** 0.5])
    models = Models(said("The old lighthouse kept blinking."), embedding=vector)
    judged = judge(CLEAN, Line(), EN, models, voice=voice, tracker=NumpyPitch())
    assert ("voice_drift" in judged.verdict.codes) is refused
    assert judged.verdict.accepted is not refused
    assert judged.voice_distances.bound == bound  # kept with the distances


def test_a_short_take_beyond_the_bound_is_noted_only():
    assert drift_problems(Drift(0.5, 0.5, 1.0), 0.37) == ([], [("voice_drift_short", 0.5)])


def work(tmp_path, **options):
    project = english_work(tmp_path, **options)
    for path in reference_files(Cast.load(project, "vol01"), "Brann"):
        path.write_bytes(path.read_bytes() + b"Brann")  # not the narrator's recordings
    plan = plan_of(project, narr("0001", 0, "The orchard was white."),
                   quote("0002", 1, '"Late again, all of you."', voice="Brann"),
                   narr("0003", 2, "Nobody came."))  # fmt: skip
    return project, plan


class Session:
    """A session that only says what it was asked."""

    def __init__(self):
        self.asked = None

    def __call__(self, project, volume, outside=()):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def synthesize(self, takes, **kwargs):
        self.asked = [t.id for t in takes], kwargs["bounds"]
        return iter(())


def test_the_session_gets_the_bounds_and_no_key_changes(tmp_path):
    project, plan = work(tmp_path)
    earlier_takes(project, "Brann", around(0.25, 0.03))
    earlier_takes(project, "narrator", around(0.25, 0.03, 10))  # too few: not sent
    session = Session()
    make_takes(project, "vol01", plan.takes, plan_takes=plan.takes, session=session)
    keys, bounds = session.asked
    assert bounds == {"Brann": (0.3698, centre_of(project, "Brann"))}
    assert keys == [t.key for t in plan] == [t.key for t in work(tmp_path / "bare")[1]]


# -- takes already kept -------------------------------------------------------------------


def record(verdict, distance=0.62, text="The sailor rode home"):
    return TakeRecord(Transcript(text, "en"), verdict, 1, None,
                      VoiceDistances(distance, 0.7, 2.0, "c"))  # fmt: skip


def test_a_drift_under_the_bound_of_now_is_forgiven_and_nothing_else():
    own = VoiceBound(40, 0.55, 0.04, 0.71, True)

    def now(verdict, bound=own, **fields):
        return current_verdict(record(verdict, **fields), ["The sailor rode home"], EN, bound=bound)

    hissing = Verdict(0.6, (Reason("voice_drift", 0.62), Reason("hiss", 0.4)))
    assert now(hissing) == Verdict(1.0, (Reason("hiss", 0.4),))
    assert now(DRIFTED, bound=None) == DRIFTED
    far = Verdict(0.6, (Reason("voice_drift", 0.72),))
    assert now(far, distance=0.72) == far
    cut = Verdict(0.5, (Reason("cut_end", -3.0), Reason("voice_drift", 0.62)))
    assert now(cut) == cut  # still refused for another reason: as stored
    # its words had passed when it was made: they do not refuse it now
    assert now(DRIFTED, text="sailor rode").accepted
    mumbled = Verdict(0.5, (Reason("text_mismatch", 0.5), Reason("voice_drift", 0.62)))
    assert now(mumbled, text="sailor rode") == mumbled


def test_a_kept_take_is_never_refused_by_a_bound():
    own = VoiceBound(40, 0.25, 0.03, 0.37, True)
    kept = Verdict(0.95)
    assert current_verdict(record(kept, 0.5), ["The sailor rode home"], EN, bound=own) is kept


def test_the_bound_forgives_only_distances_to_the_references_of_now(tmp_path):
    project, plan = work(tmp_path)
    earlier_takes(project, "Brann", around(0.55, 0.04))
    line = plan.takes[1]
    audio = store(project.root, line.key, tone(2.0), text=line.text, verdict=DRIFTED)

    def accepted():
        verdict = Rejudge.for_project(project, "vol01").of_take(read_take_record(audio), line)
        return verdict.accepted

    assert not accepted()  # a record without distances
    measured(project, line.key, "Brann", 0.62, centre="0123456789abcdef")
    assert not accepted()
    measured(project, line.key, "Brann", 0.62)
    assert accepted()


def test_the_suspicion_counts_the_spreads_over_the_voices_own_bound():
    own = VoiceBound(40, 0.25, 0.04, 0.41, True)
    # (0.49 - 0.41) / 0.04 * 0.25; the fixed bounds would have seen nothing
    assert suspicion(Verdict(1.0), 2.0, (0.49, own)).parts == (("voice_drift", 0.5),)
    assert suspicion(DRIFTED, 2.0, (0.40, own)).parts == (("score", 0.25),)
    still = VoiceBound(40, 0.4, 0.0, 0.4, True)
    assert suspicion(Verdict(1.0), 2.0, (0.44, still)).value == 0.5  # no division by nothing


def test_a_short_take_keeps_the_fixed_term_of_the_suspicion():
    tight = VoiceBound(40, 0.25, 0.04, 0.41, True)
    wide = VoiceBound(40, 0.55, 0.05, 0.75, True)
    short, judged = JUDGED_SECONDS - 0.01, JUDGED_SECONDS
    noted = Verdict(1.0, (Reason("voice_drift_short", 0.49),))  # past the voice's bound only
    assert suspicion(noted, short, (0.49, tight)).value == 0.0
    assert suspicion(noted, judged, (0.49, tight)).parts == (("voice_drift", 0.5),)
    # past the fixed bound, (0.65 - 0.45) * 4, noted when it was made or not
    assert suspicion(Verdict(1.0), short, (0.65, wide)).parts == (("voice_drift", 0.8),)
    assert suspicion(Verdict(1.0), judged, (0.65, wide)).value == 0.0


# -- the audit ----------------------------------------------------------------------------


def audited(tmp_path, **options):
    """Brann usually at 0.25, one kept take of the volume at 0.50."""
    project, plan = work(tmp_path, **options)
    for take, distance in zip(plan, (0.3, 0.5, 0.3), strict=True):
        words = [(w, 0.95) for w in take.text.split()]
        store(project.root, take.key, tone(2.0), words=words)
        measured(project, take.key, take.voice, distance)
    earlier_takes(project, "Brann", around(0.25, 0.03))
    return project, plan


def test_the_audit_counts_the_takes_beyond_and_asks_nothing_for_them(tmp_path, capsys):
    project, plan = audited(tmp_path)
    before = [transcript_path(cache.take_audio(project.root, t.key)).read_bytes() for t in plan]
    report = audit_volume(project, "vol01")
    brann, narrator = report.voices
    assert (brann.voice, brann.measured, brann.beyond, brann.history) == ("Brann", 1, 1, 41)
    assert brann.own and brann.usual == pytest.approx(0.25, abs=0.03)
    assert (narrator.measured, narrator.beyond, narrator.bound) == (2, 0, DRIFT_MAX)
    assert report.retakes == () and [s.key for s in report.suspects] == [plan.takes[1].key]
    assert cache.missing_takes(project.root, plan) == []
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    line = "2 voice(s) measured against their references: 1 with a drift bound of their own"
    assert line in capsys.readouterr().out
    details = json.loads((project.root / "build" / "audit" / "vol01.json").read_text("utf-8"))
    assert [v["voice"] for v in details["voices"]] == ["Brann", "narrator"]
    after = [transcript_path(cache.take_audio(project.root, t.key)).read_bytes() for t in plan]
    assert after == before


def test_past_the_boundary_the_voices_are_counted_only(tmp_path, capsys):
    project, _ = audited(tmp_path, read_up_to="vol00")
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    out = "".join(capsys.readouterr())
    assert "2 voice(s) measured" in out and "Brann" not in out
    assert not (project.root / "build" / "audit").exists()


# -- the index ----------------------------------------------------------------------------


def test_the_index_follows_the_records_and_names_nobody(tmp_path, monkeypatch):
    project, _ = work(tmp_path)
    earlier_takes(project, "Brann", around(0.25, 0.03))
    centre = centre_of(project, "Brann")
    index = project.root / voice_history.INDEX_FILE
    read = []
    kept = voice_history._distances
    monkeypatch.setattr(voice_history, "_distances", lambda raw: read.append(1) or kept(raw))

    def look():
        """As another process would: nothing in memory; (records read, takes counted)."""
        voice_history._kept.clear()
        read.clear()
        found = voice_history.history(project.root).bounds[centre]
        return len(read), found.takes

    assert look() == (40, 40)
    assert look() == (0, 40)
    assert "Brann" not in index.read_text("utf-8")
    folder = cache.take_audio(project.root, "x").parent
    (folder / f"{centre[:8]}0000.transcript.json").unlink()
    measured(project, f"{centre[:8]}0001", "Brann", 0.123456)
    assert look() == (1, 39)
    index.write_text("{broken", encoding="utf-8")
    assert look() == (39, 39)


def test_a_command_says_it_builds_the_index_and_nothing_once_it_is_there(
    tmp_path, monkeypatch, capsys
):
    project, _ = audited(tmp_path)
    monkeypatch.setattr(voice_history, "ANNOUNCED_FROM", 40)
    command = ["audit", "vol01", "--project", str(project.root)]
    assert cli.main(command) == 0
    said = capsys.readouterr()
    assert "note: reading the voice distances of 43 take record(s)" in said.err
    assert "reading the voice" not in said.out
    voice_history._kept.clear()  # as another process
    measured(project, f"{centre_of(project, 'Brann')[:8]}0001", "Brann", 0.123456)
    assert cli.main(command) == 0
    assert "reading the voice" not in capsys.readouterr().err


def test_the_page_never_waits_for_the_index_nor_writes_it(tmp_path, monkeypatch, capsys):
    project, _ = work(tmp_path)
    earlier_takes(project, "Brann", around(0.25, 0.03))
    started = []

    class Thread:
        def __init__(self, target, args, daemon):
            self.run = lambda: target(*args)

        def start(self):
            started.append(self.run)

    monkeypatch.setattr(voice_history, "ANNOUNCED_FROM", 1)
    monkeypatch.setattr(voice_history, "threading", SimpleNamespace(Thread=Thread))
    with filememo.keeping(once=True):
        assert voice_history.history(project.root) is None
        assert voice_history.token(project.root) == 0 and len(started) == 1
        started[0]()
        assert voice_history.token(project.root) != 0
    assert not (project.root / voice_history.INDEX_FILE).exists()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("field", ["x", {"whole": 0.3}, {"whole": "a", "worst_window": 1,
                         "seconds": 1, "centre": "c"}, [1]])  # fmt: skip
def test_malformed_distances_leave_the_rest_of_the_record_readable(tmp_path, field):
    audio = store(tmp_path, "k1", tone(1.0), text="Hello.")
    path = transcript_path(audio)
    data = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**data, "voice_distances": field}), encoding="utf-8")
    found = read_take_record(audio)
    assert found.voice_distances is None and found.verdict == Verdict(1.0)
