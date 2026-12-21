"""fullcast lexicon try on the fake engine image: the spellings sent as given, N takes each,
one blind listen request with one sound per item; a volume past the boundary refused."""

import json
import sys
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.container import ProcessLauncher
from fullcast.review.requests import RequestStore, check_answer
from fullcast.session import WorkerSession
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


def test_each_spelling_is_sent_as_given_and_heard_blind(tmp_path):
    project = english_work(tmp_path, read_up_to="vol03")
    # a rule of the work that catches the word: not applied to the spellings tried
    (project.root / "lexicon.tsv").write_text("\\bgarden\\b\tgardn\n", encoding="utf-8")
    engine = Engine(tmp_path)
    result = run_try(project, SENTENCE, "garden", ["gar-den", "gahden"], session=engine.session)
    expected = {SENTENCE.replace("{}", s) for s in ("garden", "gar-den", "gahden")}
    assert set(engine.texts()) == expected
    files = sorted(p.name for p in result.folder.glob("*.wav"))
    assert len(files) == 6 and files[0] == "1-garden.take1.wav"
    assert result.folder == project.root / "build" / "lexicon" / "try" / "1"
    request = RequestStore(project).load(result.request)
    assert request.kind == "listen" and request.blind and request.volume is None
    assert request.anonymous  # no volume while read_up_to is set
    assert len(request.items) == 1 and len(request.items[0].variants) == 6
    assert request.items[0].select == "several"
    assert (project.root / "lexicon.tsv").read_text(encoding="utf-8") == "\\bgarden\\b\tgardn\n"
    # two sounds right of six, or none (the item skipped with a remark): both accepted
    item = request.items[0]
    names = [v.media for v in item.variants]
    two = {"items": {item.id: {"chosen": names[:2], "defects": {names[3]: ["wrong sound"]}}}}
    none = {"items": {item.id: {"skipped": True, "remark": "every take says it wrong"}}}
    for answer in (two, none):
        assert check_answer(request, answer, complete=True)[1] == []


def test_a_volume_past_read_up_to_is_refused(tmp_path, capsys):
    project = english_work(tmp_path, read_up_to="vol01")
    with pytest.raises(LexiconTryError) as caught:
        run_try(project, SENTENCE, "garden", ["gahden"], volume="vol02", session=None)
    assert caught.value.code == "past_read_up_to"
    code = cli.main(["lexicon", "try", SENTENCE, "garden", "gahden", "--volume", "vol02",
                     "--project", str(project.root)])  # fmt: skip
    assert code == 1 and "past_read_up_to" in capsys.readouterr().err
