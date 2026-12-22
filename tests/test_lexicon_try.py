"""fullcast lexicon try on the fake engine image: the spellings sent as given, N takes each,
one choice request with one sound per spelling; a volume past the boundary refused."""

import json
import sys
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.container import ProcessLauncher
from fullcast.engine import cache, generate, wav
from fullcast.review.requests import RequestStore, check_answer
from fullcast.session import WorkerSession
from fullcast.text import lexicon_try
from fullcast.text.lexicon_try import LexiconTryError, run_try
from plan_builder import english_work
from session_builder import FAST, gpu_lock

FAKE = Path(__file__).resolve().parent / "fake_engine_worker.py"
SENTENCE = "She walked into the {} at dawn."


class Engine:
    def __init__(self, tmp_path):
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.locks = tmp_path / "lock"

    def session(self, project, volume, outside=()):
        command = [sys.executable, str(FAKE), "--state", str(self.state)]
        return WorkerSession(project, volume, launcher=ProcessLauncher(command, project.root),
                             lock=gpu_lock(self.locks), timings=FAST, outside=outside)  # fmt: skip

    def texts(self):
        path = self.state / "generated.jsonl"
        return [json.loads(x)["text"] for x in path.read_text().splitlines()]


def test_each_spelling_is_sent_as_given_and_asked_by_name(tmp_path):
    project = english_work(tmp_path, read_up_to="vol03")
    # a rule of the work that catches the word: not applied to the spellings tried
    (project.root / "lexicon.tsv").write_text("\\bgarden\\b\tgardn\n", encoding="utf-8")
    engine = Engine(tmp_path)
    result = run_try(project, SENTENCE, "garden", ["gar-den", "gahden"], session=engine.session)
    expected = {SENTENCE.replace("{}", s) for s in ("garden", "gar-den", "gahden")}
    assert set(engine.texts()) == expected
    files = sorted(p.name for p in result.folder.glob("*.wav"))
    assert len(files) == 9 and files[:3] == [
        "1-garden.take1.wav", "1-garden.take2.wav", "1-garden.wav"]  # fmt: skip
    assert result.folder == project.root / "build" / "lexicon" / "try" / "1"
    request = RequestStore(project).load(result.request)
    assert request.kind == "choice" and not request.blind and request.volume is None
    assert request.anonymous  # no volume while read_up_to is set
    assert (project.root / "lexicon.tsv").read_text(encoding="utf-8") == "\\bgarden\\b\tgardn\n"
    (item,) = request.items
    names = ["garden (as written)", "gar-den", "gahden"]
    assert [v.label for v in item.variants] == names
    assert [(o.id, o.text) for o in item.options] == [
        ("s1", names[0]), ("s2", names[1]), ("s3", names[2]),
        ("none", "None is said right")]  # fmt: skip
    assert item.select == "several" and not item.other and not item.defects
    assert result.asked == {"s1": names[0], "s2": names[1], "s3": names[2]}
    for chosen in (["s1", "s3"], ["none"]):
        answer = {"items": {item.id: {"chosen": chosen}}}
        assert check_answer(request, answer, complete=True)[1] == []
    text = "\n".join(lexicon_try.report(project, result))
    assert "  s1 = garden (as written)\n  s2 = gar-den\n  s3 = gahden\n" in text
    assert f"fullcast request show {result.request} --json" in text


def after_the_takes(monkeypatch, change):
    """Run ``change(project, takes)`` once the takes are made."""
    make = generate.make_takes

    def made(project, volume, takes, **more):
        make(project, volume, takes, **more)
        change(project, takes)

    monkeypatch.setattr(generate, "make_takes", made)


def joined(folder, name, *takes):
    """The joined file ``name`` is its ``takes``, 0.8 s of silence between two."""
    samples, rate = wav.read_samples(folder / name)
    expected = []
    for number, take in enumerate(takes):
        if number:
            expected += [0.0] * round(0.8 * rate)
        expected += wav.read_samples(folder / take)[0]
    assert list(samples) == expected


def test_a_sound_holds_the_takes_made_of_its_spelling(tmp_path, monkeypatch):
    project = english_work(tmp_path)

    def lose(project, takes):  # one take of gar-den, both of gahden
        for take in (takes[3], takes[4], takes[5]):
            cache.take_audio(project.root, take.key).unlink()

    after_the_takes(monkeypatch, lose)
    result = run_try(project, SENTENCE, "garden", ["gar-den", "gahden"],
                     session=Engine(tmp_path).session)  # fmt: skip
    joined(result.folder, "1-garden.wav", "1-garden.take1.wav", "1-garden.take2.wav")
    joined(result.folder, "2-gar-den.wav", "2-gar-den.take1.wav")
    assert not (result.folder / "3-gahden.wav").exists()
    (item,) = RequestStore(project).load(result.request).items
    assert [v.label for v in item.variants] == ["garden (as written)", "gar-den"]
    assert [o.id for o in item.options] == ["s1", "s2", "none"]
    text = "\n".join(lexicon_try.report(project, result))
    assert "2 spelling(s) to choose from, 3 take(s) in their sounds; 3 failed" in text
    assert "s3 =" not in text and "(failed)  gahden, take 1" in text


def test_takes_of_a_spelling_at_two_rates_are_refused(tmp_path, monkeypatch):
    project = english_work(tmp_path)

    def resample(project, takes):
        with wav.WavWriter(cache.take_audio(project.root, takes[1].key), 8000) as out:
            out.write_silence(10)

    after_the_takes(monkeypatch, resample)
    with pytest.raises(LexiconTryError) as caught:
        run_try(project, SENTENCE, "garden", ["gahden"], session=Engine(tmp_path).session)
    assert caught.value.code == "sample_rate"
    assert not RequestStore(project).ids()


SPELLINGS = ["garden", "gar-den", "gahden"]
SAID = {"garden": "tʃ i", "gar-den": "ʃ iː", "gahden": "ɡ ɑ"}


def measuring(tmp_path, said=SAID, **more):
    engine = Engine(tmp_path)
    # the word of the sentence is heard from 0.4 s to 0.48 s by the fake judge
    backend = {"words": True, "phonemes": {"at": 0.4, "said": said, **more}}
    (engine.state / "backend.json").write_text(json.dumps(backend), encoding="utf-8")
    return engine


def table(folder):
    lines = (folder / "phonemes.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"), strict=True)) for line in lines[1:]]


def test_each_take_is_measured_over_the_word(tmp_path):
    project = english_work(tmp_path)
    engine = measuring(tmp_path)
    result = run_try(project, SENTENCE, "garden", SPELLINGS[1:], session=engine.session)
    rows = table(result.folder)
    assert len(rows) == 6
    assert {(r["spelling"], r["phonemes"]) for r in rows} == set(SAID.items())
    first = rows[0]
    assert first["file"] == "1-garden.take1.wav" and first["take"] == "1"
    assert (first["start"], first["end"], first["expected"]) == ("0.380", "0.500", "")
    assert first["whole_take"] == SAID["garden"]
    text = "\n".join(lexicon_try.report(project, result))
    assert "1-garden.take1.wav  garden, take 1  [tʃ i]" in text
    assert "expected:" not in text and "before the owner's answer" in text


def test_expect_marks_the_takes_that_say_it(tmp_path, capsys, monkeypatch):
    project = english_work(tmp_path)
    engine = measuring(tmp_path)
    monkeypatch.setattr(lexicon_try, "default_session", lambda: engine.session)
    code = cli.main(["lexicon", "try", SENTENCE, *SPELLINGS, "--expect", "ʃ i",
                     "--project", str(project.root)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    assert "gar-den, take 1  [ʃ iː]  expected: yes" in out
    assert "garden, take 1  [tʃ i]  expected: no" in out  # not heard in tʃ
    assert "gahden, take 2  [ɡ ɑ]  expected: no" in out
    rows = table(project.root / "build" / "lexicon" / "try" / "1")
    assert {r["spelling"]: r["expected"] for r in rows} == {
        "garden": "no", "gar-den": "yes", "gahden": "no"}  # fmt: skip


def test_an_empty_expectation_is_refused_before_any_take(tmp_path):
    project = english_work(tmp_path)
    engine = measuring(tmp_path)
    with pytest.raises(LexiconTryError) as caught:
        run_try(project, SENTENCE, "garden", ["gahden"], expect=" ˈ ", session=engine.session)
    assert caught.value.code == "expect"
    assert not (engine.state / "generated.jsonl").exists()


def test_the_request_is_the_same_with_and_without_a_measure(tmp_path, monkeypatch):
    specs, shown = [], []
    create = RequestStore.create

    def keep(self, spec):
        specs.append(json.dumps(spec).replace(json.dumps(str(self.project.root))[1:-1], ""))
        request = create(self, spec)
        shown.append((self.base / request / "request.json").read_text(encoding="utf-8"))
        return request

    monkeypatch.setattr(RequestStore, "create", keep)
    for name, measured in (("with", True), ("without", False)):
        folder = tmp_path / name
        folder.mkdir()
        project = english_work(folder)
        engine = measuring(folder) if measured else Engine(folder)
        result = run_try(project, SENTENCE, "garden", SPELLINGS[1:], expect="ʃ i",
                         session=engine.session)  # fmt: skip
        assert (result.folder / "phonemes.tsv").exists() is measured
    assert specs[0] == specs[1]
    for stored in shown:
        assert "ʃ" not in stored and "phonem" not in stored and "expected" not in stored


def test_an_engine_without_the_model_leaves_the_measure_out(tmp_path, capsys, monkeypatch):
    project = english_work(tmp_path)
    engine = Engine(tmp_path)
    monkeypatch.setattr(lexicon_try, "default_session", lambda: engine.session)
    code = cli.main(["lexicon", "try", SENTENCE, "garden", "gahden", "--expect", "ʃ",
                     "--project", str(project.root)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    left = [x for x in out.splitlines() if "measure left out" in x]
    assert len(left) == 1 and "not_implemented" in left[0] and "rebuild" in left[0]
    assert "expected:" not in out and "request " in out
    assert not (project.root / "build" / "lexicon" / "try" / "1" / "phonemes.tsv").exists()
    assert len(RequestStore(project).ids()) == 1


def test_a_take_that_fails_alone_has_no_measure(tmp_path):
    project = english_work(tmp_path)
    engine = measuring(tmp_path, fail="gahden")
    result = run_try(project, SENTENCE, "garden", SPELLINGS[1:], expect="ʃ",
                     session=engine.session)  # fmt: skip
    rows = {r["spelling"]: r for r in table(result.folder)}
    assert rows["gahden"]["phonemes"] == "" and rows["gahden"]["expected"] == ""
    assert rows["gar-den"]["expected"] == "yes"
    text = "\n".join(lexicon_try.report(project, result))
    assert "gahden, take 1  not measured: failed: no phonemes for this take\n" in text


def test_no_take_measured_leaves_the_measure_out_and_says_why(tmp_path, capsys, monkeypatch):
    project = english_work(tmp_path)
    engine = measuring(tmp_path, fail="*")
    monkeypatch.setattr(lexicon_try, "default_session", lambda: engine.session)
    code = cli.main(["lexicon", "try", SENTENCE, "garden", "gahden", "--expect", "\u0283",
                     "--project", str(project.root)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    assert "phoneme measure left out: failed: no phonemes for this take\n" in out
    assert "phonemes heard" not in out and "not measured" not in out and "expected:" not in out
    assert not (project.root / "build" / "lexicon" / "try" / "1" / "phonemes.tsv").exists()


def test_a_take_whose_neighbours_are_not_heard_is_measured_whole(tmp_path):
    project = english_work(tmp_path)
    engine = measuring(tmp_path)
    backend = json.loads((engine.state / "backend.json").read_text(encoding="utf-8"))
    backend["heard"] = {SENTENCE.replace("{}", "gahden"): "Nothing of the kind"}
    (engine.state / "backend.json").write_text(json.dumps(backend), encoding="utf-8")
    result = run_try(project, SENTENCE, "garden", SPELLINGS[1:], expect="ɡ",
                     session=engine.session)  # fmt: skip
    rows = {r["spelling"]: r for r in table(result.folder)}
    assert (rows["gahden"]["start"], rows["gahden"]["end"]) == ("whole take", "")
    assert rows["gahden"]["expected"] == "yes"
    assert "[ɡ ɑ] (whole take)  expected: yes" in "\n".join(
        lexicon_try.report(project, result))  # fmt: skip


def test_a_volume_past_read_up_to_is_refused(tmp_path, capsys):
    project = english_work(tmp_path, read_up_to="vol01")
    with pytest.raises(LexiconTryError) as caught:
        run_try(project, SENTENCE, "garden", ["gahden"], volume="vol02", session=None)
    assert caught.value.code == "past_read_up_to"
    code = cli.main(["lexicon", "try", SENTENCE, "garden", "gahden", "--volume", "vol02",
                     "--project", str(project.root)])  # fmt: skip
    assert code == 1 and "past_read_up_to" in capsys.readouterr().err
