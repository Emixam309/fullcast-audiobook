"""The Follow-up tab's journal logic run under plain ``node`` (skipped without it): events
numbered as they come, lines already shown never shown again, a log replaced starts the
journal over, a sentence for every event, and the reader's place kept unless at the bottom.

``journal.js`` imports nothing: it is copied as an ``.mjs`` module beside a small driver.
"""

import json
import shutil
import subprocess

import pytest

from fullcast.ui.server import static_files
from fullcast.ui.vocabulary import EVENT_KINDS

DRIVER = r"""
import { readFileSync } from "node:fs";
import { mergeEvents, journalUpdate, describe, isAtBottom, createFold, foldAdd,
  describeFold } from "./journal.mjs";

const seen = {};
const ev = (kind, fields = {}, extra = {}) => ({ ts: "2026-12-19T10:00:00.000+00:00", kind,
  volume: "vol01", hidden: false, fields, ...extra });

// the events source: numbered as they come, kept to the last `keep`
let state = { seq: 0, epoch: 0 };
let events = [];
const turn = (answer) => {
  const merged = mergeEvents(events, answer, state, 4);
  events = merged.events;
  state = merged.state;
};
turn({ events: [ev("produce_start"), ev("generate_start", { takes: 3 })], next: 10, reset: false });
seen.firstSeqs = events.map((e) => e.seq);
let view = { epoch: 0, last: 0 };
let update = journalUpdate(view, events, state.epoch);
seen.firstAdd = update.add.map((e) => e.seq);
view = update.view;
update = journalUpdate(view, events, state.epoch);
seen.sameAgain = update.add.length;
seen.sameAgainClear = update.clear;
turn({ events: [ev("take_kept", { attempts: 2, accepted: true })], next: 20, reset: false });
update = journalUpdate(view, events, state.epoch);
seen.oneMore = update.add.map((e) => e.seq);
view = update.view;
turn({ events: [ev("take_kept"), ev("take_kept"), ev("take_kept"), ev("take_kept")], next: 30,
  reset: false });
seen.kept = events.map((e) => e.seq);
update = journalUpdate(view, events, state.epoch);
seen.afterTrim = update.add.map((e) => e.seq);
view = update.view;
turn({ events: [ev("produce_start")], next: 5, reset: true });
update = journalUpdate(view, events, state.epoch);
seen.resetClear = update.clear;
seen.resetAdd = update.add.map((e) => e.seq);

// sentences
const table = JSON.parse(readFileSync("table.json", "utf-8"));
const t = (key, values = {}) => {
  const text = table[key] ?? key;
  return text.replace(/\{([a-z_]+)\}/g, (w, n) => (n in values ? String(values[n]) : w));
};
const lang = readFileSync("language.txt", "utf-8");
const rules = new Intl.PluralRules(lang);
const format = { number: (n) => String(n), duration: (s) => `${s} s`,
  plural: (n) => rules.select(n), list: (items) => items.join(t("separator.list")),
  sentences: (parts) => parts.filter((p) => p).join(t("separator.sentence")) };
seen.sentences = {};
for (const kind of JSON.parse(readFileSync("kinds.json", "utf-8"))) {
  seen.sentences[kind] = describe(ev(kind, { attempts: 2, accepted: false, ok: true, ran: true,
    seconds: 5, step: "generate", takes: 3, made: 3, errors: 0, reason: "too_long",
    code: "timeout", percent: 61.5, memory_gb: 3, pid: 42, left: 2 }), t, format);
}
seen.hiddenPause = describe(ev("guard_paused", { pid: 42, percent: 61.5, memory_gb: 3 },
  { hidden: true }), t, format);
seen.readPause = describe(ev("guard_paused", { pid: 42, percent: 61.5, memory_gb: 3 },
  { details: { program: "zq.exe" } }), t, format);
seen.strange = describe(ev("unknown"), t, format);
seen.oneTake = describe(ev("generate_end", { made: 1, errors: 0, seconds: 3 }), t, format);
seen.manyTakes = describe(ev("generate_end", { made: 2, errors: 5, seconds: 3 }), t, format);
seen.oneToMake = describe(ev("generate_start", { takes: 1 }), t, format);
seen.step = describe(ev("produce_step", { step: "generate", ran: true, seconds: 3 }), t, format);
seen.refusal = describe(ev("take_refused", { reason: "cut_end", value: 1 }), t, format);
seen.newCode = describe(ev("take_refused", { reason: "brand_new_code" }), t, format);
seen.blind = describe(ev("guard_blind", { reason: "probe_failed" }), t, format);
seen.blindWords = t("guard.blind.probe_failed");
seen.words = { generate: t("step.generate"), cut_end: t("refusal.cut_end"),
  text_mismatch: t("refusal.text_mismatch") };

// the journal folded: the course of the production, one line per stretch of tries
const fold = createFold();
const batches = [
  [ev("produce_start"), ev("produce_step", { step: "check", ran: true, seconds: 1 }),
   ev("generate_start", { takes: 4 }), ev("take_refused", { reason: "cut_end" }),
   ev("take_refused", { reason: "cut_end" }), ev("take_refused", { reason: "text_mismatch" }),
   ev("take_kept", { attempts: 3, accepted: true })],
  [ev("take_kept", { attempts: 1, accepted: false }), ev("take_failed", { code: "failed" })],
  [ev("generate_end", { made: 2, errors: 1, seconds: 9 }), ev("take_kept", { attempts: 1 })],
  [ev("take_kept", { attempts: 1 }, { volume: "vol03", hidden: true })],
];
seen.fold = batches.map((batch) => {
  const step = foldAdd(fold, batch);
  return { append: step.append.map((e) => [e.id, e.type]), update: step.update.map((e) => e.id),
    lines: step.append.concat(step.update).filter((e) => e.type === "tries")
      .map((e) => [e.id, describeFold(e, t, format)]) };
});

// the engine's sessions in the middle of a stretch: no line, the stretch goes on; a hang shows
const quietFold = createFold(true);
const engine = ["session_end", "session_start", "worker_start", "worker_ready"].map((k) => ev(k));
const quiet = foldAdd(quietFold, [...engine, ev("take_kept"), ...engine, ev("take_kept")]);
seen.quiet = quiet.append.map((e) => [e.type, e.kept, e.partial]);
seen.trouble = foldAdd(quietFold, ["worker_hang", "worker_crash", "worker_close_failed",
  "worker_cuda_leak"].map((k) => ev(k))).append.map((e) => e.event.kind);

// a journal that starts with the log's tail: said, and the first stretch never a total
let tail = mergeEvents([], { events: [ev("take_kept", { attempts: 1 })], next: 9, reset: false,
  earlier: true }, { seq: 0, epoch: 0 }, 10);
seen.earlier = tail.state.earlier;
tail = mergeEvents(tail.events, { events: [ev("take_kept")], next: 19, reset: false,
  earlier: false }, tail.state, 10);
seen.earlierKept = tail.state.earlier; // only the first answer tells
seen.earlierAfterReset = mergeEvents(tail.events, { events: [], next: 0, reset: true },
  tail.state, 10).state.earlier;
seen.wholeLog = mergeEvents([], { events: [ev("produce_start")], next: 9, reset: false,
  earlier: false }, { seq: 0, epoch: 0 }, 10).state.earlier;
const partFold = createFold(true);
const part = foldAdd(partFold, [ev("take_kept", { attempts: 1 }), ev("take_kept"),
  ev("take_kept", {}, { volume: "vol03" }), ev("produce_step", { step: "audit", ran: true },
    { volume: "vol03" }), ev("take_kept", {}, { volume: "vol03" })]);
const stretches = part.append.filter((e) => e.type === "tries");
seen.partial = stretches.map((e) => [e.partial, describeFold(e, t, format)]);
seen.partialWord = t("journal.tries.partial", { text: "X" });
seen.fromStart = createFold(false).earlier;

seen.bottom = isAtBottom({ scrollTop: 600, clientHeight: 400, scrollHeight: 1000 });
seen.nearBottom = isAtBottom({ scrollTop: 598, clientHeight: 400, scrollHeight: 1000 });
seen.reading = isAtBottom({ scrollTop: 100, clientHeight: 400, scrollHeight: 1000 });
console.log(JSON.stringify(seen));
"""


def string_table():
    text = static_files()["strings.js"].decode("utf-8")
    body = text.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    return json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's journal logic")
@pytest.mark.parametrize("language", ["en", "fr"])
def test_the_journal_shows_each_event_once_in_a_sentence(tmp_path, language):
    (tmp_path / "journal.mjs").write_bytes(static_files()["journal.js"])
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    (tmp_path / "table.json").write_text(json.dumps(string_table()[language]), "utf-8")
    (tmp_path / "kinds.json").write_text(json.dumps(sorted(EVENT_KINDS)), "utf-8")
    (tmp_path / "language.txt").write_text(language, "utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        timeout=60,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["firstSeqs"] == [1, 2]
    assert seen["firstAdd"] == [1, 2]
    assert seen["sameAgain"] == 0 and seen["sameAgainClear"] is False  # never shown twice
    assert seen["oneMore"] == [3]
    assert seen["kept"] == [4, 5, 6, 7]  # the oldest left the source, numbers go on
    assert seen["afterTrim"] == [4, 5, 6, 7]
    assert seen["resetClear"] is True and seen["resetAdd"] == [8]
    for kind, sentence in seen["sentences"].items():
        assert sentence and "{" not in sentence and "journal." not in sentence, (kind, sentence)
    assert "zq.exe" in seen["readPause"]
    assert "zq.exe" not in seen["hiddenPause"] and "42" in seen["hiddenPause"]
    assert seen["strange"] and "journal." not in seen["strange"]
    assert seen["bottom"] is True and seen["nearBottom"] is True and seen["reading"] is False
    # plurals chosen by the language's rules (French: 0 and 1 singular), never "(s)"
    if language == "fr":
        assert "1 prise faite" in seen["oneTake"] and "0 erreur" in seen["oneTake"]
        assert "0 erreurs" not in seen["oneTake"]
        assert "2 prises faites" in seen["manyTakes"] and "5 erreurs" in seen["manyTakes"]
        assert "1 prise à faire" in seen["oneToMake"]
    else:
        assert "1 take made" in seen["oneTake"] and "0 errors" in seen["oneTake"]
        assert "2 takes made" in seen["manyTakes"] and "5 errors" in seen["manyTakes"]
        assert "1 take to make" in seen["oneToMake"]
    # lot 1's codes in words; a code the page does not know stays as it is
    words = seen["words"]
    assert words["generate"] in seen["step"] and "generate" not in seen["step"]
    assert words["cut_end"] in seen["refusal"] and "cut_end" not in seen["refusal"]
    assert "brand_new_code" in seen["newCode"]
    # a blind reason in the Guard tab's own words, never its code (ledger, area B)
    assert seen["blindWords"] in seen["blind"] and "probe_failed" not in seen["blind"]
    # folded: course events once each; the tries of a stretch in one line updated in place
    first, second, third, fourth = seen["fold"]
    assert [kind for _, kind in first["append"]] == ["event", "event", "event", "tries"]
    tries_id = first["append"][3][0]
    assert first["update"] == []
    assert second["append"] == [] and second["update"] == [tries_id]
    line = second["lines"][0][1]
    assert words["cut_end"] in line and words["text_mismatch"] in line
    assert line.index(words["cut_end"]) < line.index(words["text_mismatch"])  # most first
    assert "2" in line and "3" in line  # 2 takes kept, 3 tries refused
    assert [kind for _, kind in third["append"]] == ["event", "tries"]
    assert third["append"][1][0] != tries_id  # a new stretch after a course event
    assert third["update"] == []
    assert [kind for _, kind in fourth["append"]] == ["tries"]  # another volume's stretch
    assert seen["quiet"] == [["tries", 2, True]]
    assert seen["trouble"] == ["worker_hang", "worker_crash", "worker_close_failed",
                               "worker_cuda_leak"]  # fmt: skip
    # the log's tail only: said once, and a stretch begun before it is never a total
    assert seen["earlier"] is True and seen["earlierKept"] is True
    assert seen["earlierAfterReset"] is False and seen["wholeLog"] is False
    (vol01, partial01), (vol03_before, partial03), (vol03_after, plain03) = seen["partial"]
    marker = seen["partialWord"].replace("X", "").strip()
    assert vol01 is True and marker in partial01  # vol01: begun before the first line shown
    assert vol03_before is True and marker in partial03
    assert vol03_after is False and marker not in plain03  # after a course event: whole
    assert seen["fromStart"] is False
