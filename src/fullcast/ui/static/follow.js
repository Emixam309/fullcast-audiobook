// The Follow-up tab, the page's home: one block per volume of the work (its state: what the
// production reports, then what exists on the disk; the actions that apply to it, its progress
// or its totals and its book, how many takes were kept below the threshold with the way to the
// Takes tab, where they are heard), the name alone of a volume past the boundary with no news,
// a way to start one of those, then the journal of the work, folded by default.
// Everything is built once and updated in place; the journal only ever appends lines (a
// folded line of tries is updated in place, never written again).

import { api, ApiError } from "./api.js";
import { createFold, describe, describeFold, foldAdd, isAtBottom, journalUpdate,
  word } from "./journal.js";
import { format, isCommonWork, refusalText, t, tn, whereName } from "./strings.js";
import { awaiting, leaveEmptyState, openTab, registerSource, registerTab } from "./tabs.js";

const JOURNAL_LINES = 500;

// Every volume (one request for all), the one at work first.
registerSource("volumes", async (client) => {
  const { volumes } = await client.get("/api/volumes");
  const cards = [...volumes.filter((card) => card.at_work),
    ...volumes.filter((card) => !card.at_work)];
  return Object.fromEntries(cards.map((card) => [card.volume, card]));
}, { tab: "followup" });

// A volume past the boundary with no news: its name only.
const isBare = (card) => card.restricted && !card.followed;

// -- small builders -----------------------------------------------------------------------

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  const value = text ?? "";
  if (node.textContent !== value) node.textContent = value;
  node.hidden = value === "";
}

// A refusal in words: the server's own message when it gave one (a volume read), the
// sentence of its code otherwise.
function errorText(error) {
  if (error instanceof ApiError && error.serverMessage) return error.serverMessage;
  const code = error instanceof ApiError ? error.code : "unreachable";
  const key = `error.${code}`;
  const text = refusalText(key, error?.data);
  return text === key ? t("error.generic", { code }) : text;
}

function stepName(step) {
  if (!step) return null;
  const base = String(step).replace(/^produce\.?/, "").split(":")[0];
  return word(t, "step", base || "start");
}

// A definition list of [label key, value] rows: only rows with a value exist.
function updateFacts(list, rows) {
  const shown = rows.filter(([, value]) => value !== null && value !== undefined && value !== "");
  const key = shown.map(([label]) => label).join("|");
  if (list.dataset.rows !== key) {
    list.dataset.rows = key;
    list.replaceChildren(...shown.flatMap(([label]) => [element("dt", null, t(label)),
      element("dd")]));
  }
  shown.forEach(([, value], index) => {
    const detail = list.children[index * 2 + 1];
    if (typeof value === "string") {
      if (detail.textContent !== value) detail.textContent = value;
    } else if (detail.firstChild !== value) {
      detail.replaceChildren(value);
    }
  });
}

// -- one volume ---------------------------------------------------------------------------

const ACTIVE = ["running", "waiting_gpu", "paused", "paused_game"];

const outOf = (key, made, total) => (typeof total === "number"
  ? t(`follow.made.${key}`, { done: format.number(made), whole: format.number(total) })
  : t(`follow.made.${key}_only`, { done: format.number(made) }));

// How far the volume is, by what exists on the disk (the server's `standing`): the furthest
// thing made, and what is known to be missing before it. `alone`: no run's end is said first.
// A volume past the boundary, or beside another one at work, is not planned: its annotations
// and voices are not said to miss anything.
function standingText(data, alone) {
  const { exists } = data;
  const missing = exists.planned - exists.made; // 0 while the takes planned are not known
  const notPlanned = data.restricted || Boolean(data.elsewhere);
  switch (data.standing) {
    case "book":
      if (data.complete) return t(alone ? "follow.state.finished" : "follow.state.book");
      return format.sentences([t("follow.state.book"),
        missing > 0 ? tn("follow.missing.takes", missing) : "",
        exists.assembled < exists.chapters
          ? outOf("assembled", exists.assembled, exists.chapters) : "",
        exists.mixed < exists.to_mix ? outOf("mixed", exists.mixed, exists.to_mix) : "",
        exists.plan === "unknown" && !notPlanned ? t("follow.missing.no_plan") : "",
        exists.plan === "checking" || (exists.plan === "unknown" && notPlanned)
          ? t("follow.missing.unchecked") : ""]);
    case "mixed": return outOf("mixed", exists.mixed, exists.to_mix);
    case "assembled": return outOf("assembled", exists.assembled, exists.chapters);
    case "takes": return outOf("takes", exists.made, exists.planned);
    case "unknown": return t(notPlanned ? "follow.state.uncounted" : "follow.state.unknown");
    case "library": case "checking": return t(`follow.state.${data.standing}`);
    default:
      return alone ? t(hasRun(data) ? "follow.state.resting" : "follow.state.never") : "";
  }
}

const hasRun = (data) => Boolean(data.steps?.length || data.run?.started_at);

function stateText(data) {
  const state = data.activity?.state;
  const active = ACTIVE.includes(state);
  // a run going on, or ended before the end of the chain, is said first
  let run = "";
  if (state && (active ? data.at_work : !["idle", "finished"].includes(state))) {
    run = t(`state.${state}`);
    if (run === `state.${state}`) run = t("state.unknown");
  } else if (data.run?.ok === false || active) {
    run = t("follow.state.ended");
  }
  if (data.at_work) return run;
  return format.sentences([run, standingText(data, run === "")]);
}

// What can be done in the state the production reports, and the line that says what the
// start button will do. Another volume at work: no start (one volume of the work at a time),
// the line says which and why.
function actions(data) {
  const jobRunning = data.job?.running === true;
  if (data.at_work) {
    const state = data.activity?.state;
    const paused = state === "paused" || data.control === "pause";
    if (data.control === "stop") return { shown: [] };
    return { shown: paused ? ["run", "stop"] : ["pause", "stop"] };
  }
  if (jobRunning) return { shown: [] };
  if (data.elsewhere) {
    return { shown: [], hintText: refusalText("error.another_running", data.elsewhere) };
  }
  const label = data.standing === "book" ? "follow.action.again" : "follow.action.continue";
  // made by another tool, or by hand: no run here to go on from, so nothing is "unchanged"
  if (!hasRun(data)) {
    const made = ["book", "mixed", "assembled", "takes"].includes(data.standing);
    return made ? { shown: ["produce"], label, hint: "follow.hint.first_run" }
      : { shown: ["produce"], label: "follow.action.start", hint: "follow.hint.start" };
  }
  return { shown: ["produce"], label,
    hint: data.standing === "book" ? "follow.hint.again" : "follow.hint.continue" };
}

// What the block's actions depend on: a refusal shown stays only while it does not change.
function stateKey(data) {
  return JSON.stringify([data.at_work, data.activity?.state ?? null, data.control ?? null,
    data.job?.running ?? null, data.job?.started ?? null, data.elsewhere?.volume ?? null,
    data.standing ?? null]);
}

function progressNode(block, takes) {
  const made = takes.made ?? 0;
  const goal = takes.to_make;
  if (!block.progress) {
    block.progress = element("span", "progress-line");
    block.bar = element("progress");
    block.bar.setAttribute("aria-hidden", "true"); // the text beside it says the same
    block.barText = element("span");
    block.progress.append(block.bar, block.barText);
  }
  block.bar.max = Math.max(goal, 1);
  block.bar.value = Math.min(made, goal);
  let text = t("follow.takes.progress", { made_text: tn("count.takes_made", made),
    goal: format.number(goal) });
  if (takes.failed) {
    text = format.sentences([text, t("follow.takes.failed",
      { failed_text: tn("count.takes_failed", takes.failed) })]);
  }
  setText(block.barText, text);
  block.barText.hidden = false;
  return block.progress;
}

// The buttons of a block and what they answer (block.said, block.error); returns their row.
function buildControls(block, offered) {
  const controls = element("div", "controls");
  block.buttons = {};
  for (const [action, key] of offered) {
    const button = element("button", `action action-${action}`, t(key));
    button.type = "button";
    button.hidden = true;
    button.addEventListener("click", () => act(block, action));
    controls.append(button);
    block.buttons[action] = button;
  }
  block.said = element("p", "action-said");
  block.said.setAttribute("role", "status");
  block.error = element("p", "action-error");
  block.error.setAttribute("role", "alert");
  block.said.hidden = block.error.hidden = true;
  return controls;
}

const CONTROLS = [["pause", "follow.action.pause"], ["run", "follow.action.resume"],
  ["stop", "follow.action.stop"]];

function buildBlock(name) {
  const block = { name, busy: false };
  const root = element("article", "volume-block");
  const heading = element("h2", "volume-name");
  heading.id = `follow-${name}`;
  root.setAttribute("aria-labelledby", heading.id);
  block.tag = element("span", "tag", t("follow.restricted"));
  block.tag.hidden = true;
  heading.append(element("span", null, name), " ", block.tag);
  block.state = element("p", "volume-state");
  block.warning = element("p", "warning");
  block.warning.hidden = true;

  const controls = buildControls(block, [...CONTROLS, ["produce", "follow.action.start"]]);
  block.hint = element("p", "hint");
  block.hint.hidden = true;

  block.facts = element("dl", "facts");
  block.lastRun = element("p", "hint");
  block.lastRun.hidden = true;

  // the takes kept under the threshold are listened to in the Takes tab (its "to listen"
  // list, which holds them with the other places to hear): here, their count and the way
  block.below = element("div", "below");
  block.belowSummary = element("p");
  block.belowOpen = element("button", "action", t("follow.below.open"));
  block.belowOpen.type = "button";
  block.belowOpen.addEventListener("click", () =>
    openTab("takes", { volume: block.name, list: "to-listen" }));
  block.below.append(block.belowSummary, block.belowOpen);
  block.below.hidden = true;

  block.report = element("section", "report");
  const reportTitle = element("h3", null, t("follow.steps.title"));
  reportTitle.id = `follow-${name}-steps`;
  block.stepsTable = element("table", "steps");
  // named by the heading above it: the same words are not written twice (P-4)
  block.stepsTable.setAttribute("aria-labelledby", reportTitle.id);
  const head = element("tr");
  for (const key of ["follow.steps.step", "follow.steps.work", "follow.steps.wait"]) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    head.append(cell);
  }
  const thead = element("thead");
  thead.append(head);
  block.stepsBody = element("tbody");
  block.stepsTable.append(thead, block.stepsBody);
  block.log = element("p", "job-log");
  block.report.append(reportTitle, block.stepsTable, block.log);
  block.report.hidden = true;

  block.body = element("div");
  block.body.append(block.state, block.warning, controls, block.hint, block.said, block.error,
    block.lastRun, block.facts, block.below, block.report);
  root.append(heading, block.body);
  block.root = root;
  return block;
}

// The work common to all volumes, which has no block of its own: its sentence, its state and
// the same Pause, Resume and Stop as a volume's.
function buildCommon() {
  const block = { common: true, busy: false };
  block.root = element("section", "common-work");
  block.root.setAttribute("aria-label", t("common.job"));
  block.text = element("p", "hint", t("follow.start.busy.common"));
  block.state = element("p", "volume-state");
  const controls = buildControls(block, CONTROLS);
  block.root.append(block.text, block.state, controls, block.said, block.error);
  block.root.hidden = true;
  return block;
}

function updateCommon(block, overview) {
  const state = overview?.common_work ?? null;
  block.root.hidden = state === null;
  const data = { at_work: state !== null, activity: state && { state },
    control: overview?.control };
  if (state) setText(block.state, stateText(data));
  updateControls(block, data);
}

async function act(block, action) {
  if (block.busy) return;
  block.busy = true;
  block.pending = null;
  for (const button of Object.values(block.buttons)) button.disabled = true;
  setText(block.error, "");
  setText(block.said, "");
  try {
    if (action === "produce") {
      await api.post(`/api/volumes/${block.name}/produce`, {});
      setText(block.said, t("follow.said.produce"));
      // the job shown before the click (an earlier one, ended): not the one just started
      block.jobBefore = block.lastJob ?? null;
    } else {
      await api.post(block.common ? "/api/common/control" : `/api/volumes/${block.name}/control`,
        { command: action });
      setText(block.said, t(`follow.${block.common ? "common." : ""}said.${action}`));
    }
    block.pending = action;
  } catch (error) {
    setText(block.error, block.common && error?.code === "not_running"
      ? t("error.not_running.common") : errorText(error));
    block.errorKey = block.lastKey; // cleared once the state it refused changes
  } finally {
    block.busy = false;
    for (const button of Object.values(block.buttons)) button.disabled = false;
  }
}

// The buttons that apply to the state, and the refusal or the acknowledgement it ends;
// returns what ``actions`` offers.
function updateControls(block, data) {
  const activity = data.activity;
  const key = stateKey(data);
  block.lastKey = key;
  if (block.errorKey !== undefined && block.errorKey !== key) {
    block.errorKey = undefined;
    setText(block.error, "");
  }
  // a job newer than the one shown at the click: the production just started
  const newJob = Boolean(data.job) && (data.job.started ?? null) !== (block.jobBefore ?? null);
  // Keep the acknowledgement only until the production reports the requested state.
  if ((block.pending === "pause" && (activity?.state === "paused" || !data.at_work))
    || (block.pending === "stop" && !data.at_work)
    || (block.pending === "run" && activity?.state !== "paused")
    || (block.pending === "produce" && (data.at_work || (newJob && data.job.running === false)))) {
    block.pending = null;
    setText(block.said, "");
  }
  block.lastJob = data.job?.started ?? null;
  const offer = actions(data);
  for (const [action, button] of Object.entries(block.buttons)) {
    button.hidden = !offer.shown.includes(action);
  }
  return offer;
}

// What exists on the disk, whole or not: each count beside its total.
function existsText(exists) {
  const parts = [];
  if (exists.annotated < exists.chapters) {
    parts.push(outOf("annotated", exists.annotated, exists.chapters));
  }
  if (exists.planned) parts.push(outOf("takes", exists.made, exists.planned));
  else if (exists.planned === null) parts.push(t("follow.made.takes_unknown"));
  if (exists.chapters) parts.push(outOf("assembled", exists.assembled, exists.chapters));
  if (exists.to_mix || exists.mixed) parts.push(outOf("mixed", exists.mixed, exists.to_mix));
  return format.sentences(parts);
}

// The book made, and the library's beside it.
function bookText(data) {
  const { book } = data;
  const said = [];
  if (book.made) {
    said.push(data.restricted ? t("follow.book.at_restricted", { volume: data.volume })
      : t("follow.book.at", { path: book.path }));
  }
  if (book.library && (book.made || !["none", "checking"].includes(book.library))) {
    const key = !book.made && book.library !== "unreachable" ? "alone" : book.library;
    said.push(t(`follow.library.${key}`));
    if (book.library_path) said.push(t("follow.library.at", { path: book.library_path }));
  }
  // a chapter made again since (a retake from the Takes tab): rebuilding the book stays the
  // owner's own action
  if (book.stale) said.push(t("follow.book.stale"));
  return format.sentences(said);
}

function updateBlock(block, data) {
  block.tag.hidden = !data.restricted;
  const bare = isBare(data);
  block.root.classList.toggle("bare", bare);
  block.body.hidden = bare;
  if (bare) return;
  setText(block.state, stateText(data));
  const activity = data.activity;
  const offer = updateControls(block, data);
  const warnings = [];
  if (data.state_file === "unreadable") warnings.push(t("follow.warning.state_file"));
  if (activity && !data.at_work && ACTIVE.includes(activity.state)) {
    // a run that cannot be told alive (another machine, an older status) is not said dead:
    // it no longer holds back a start after ten minutes without news, its state is unknown
    warnings.push(t(activity.running === null ? "follow.warning.unknown_run"
      : "follow.warning.not_running"));
  }
  if (data.at_work && activity?.guard === "blind") warnings.push(t("follow.warning.guard_blind"));
  setText(block.warning, format.sentences(warnings));

  if (offer.label) block.buttons.produce.textContent = t(offer.label);
  setText(block.hint, offer.hintText ?? (offer.hint ? t(offer.hint) : ""));

  const takes = data.takes ?? {};
  const running = data.at_work && takes.generating && typeof takes.to_make === "number";
  const tries = takes.mean_attempts;
  // the volume's count (the relisten step's) is said once, above its button; a run's own
  // count only when the volume has none yet
  const runBelow = data.below?.count ? 0 : (takes.below_threshold || 0);
  updateFacts(block.facts, [
    ["follow.fact.step", data.at_work ? stepName(activity?.step) : null],
    ["follow.fact.takes", running ? progressNode(block, takes) : null],
    ["follow.fact.exists", existsText(data.exists)],
    ["follow.fact.below_run", runBelow ? tn("count.below", runBelow) : null],
    ["follow.fact.tries", typeof tries === "number" ? format.number(tries) : null],
    ["follow.fact.working", data.working_seconds ? format.duration(data.working_seconds) : null],
    ["follow.fact.waiting", data.waiting_seconds ? format.duration(data.waiting_seconds) : null],
    ["follow.fact.estimate", running && typeof data.estimate_seconds === "number"
      ? t("follow.estimate", { time: format.duration(data.estimate_seconds) }) : null],
    ["follow.fact.book", bookText(data)],
  ]);

  // the figures above are the last run's: a retake from the Takes tab made one take again
  setText(block.lastRun, data.job?.retake === true && !data.at_work
    ? t("follow.last_run.retake") : "");

  const count = data.below?.count ?? 0;
  // a restricted volume's takes cannot be heard on the page: the count only
  block.below.hidden = count === 0;
  setText(block.belowSummary, count ? tn("count.below", count) : "");
  block.belowOpen.hidden = data.restricted || count === 0;

  const steps = data.steps ?? [];
  const stepsKey = JSON.stringify(steps);
  if (block.stepsKey !== stepsKey) {
    block.stepsKey = stepsKey;
    block.stepsBody.replaceChildren(...steps.map((step) => {
      const row = element("tr");
      const name = element("th", null, stepName(`produce.${step.step}`));
      name.scope = "row";
      row.append(name,
        element("td", null, step.seconds === null ? "" : format.duration(step.seconds)),
        element("td", null, step.waited_seconds ? format.duration(step.waited_seconds) : ""));
      return row;
    }));
  }
  let jobText = "";
  if (data.job) {
    jobText = data.job.running ? t("follow.job.running")
      : t("follow.job.ended", { code: data.job.code ?? "?" });
    if (data.job.log) jobText = format.sentences([jobText, t("follow.job.log", { path: data.job.log })]);
  }
  setText(block.log, jobText);
  block.stepsTable.hidden = steps.length === 0;
  block.report.hidden = steps.length === 0 && !jobText;
}

// -- the tab ------------------------------------------------------------------------------

let page = null;
let journalView = { epoch: 0, last: 0 };
let fold = createFold();
const foldLines = new Map(); // id -> the <li> of a folded line, updated in place

function buildPage(panel) {
  leaveEmptyState(panel);
  page = { blocks: new Map() };
  page.volumes = element("div", "volumes");
  page.nothing = element("p", "empty", t("empty.followup"));
  page.loading = element("p", "empty", t("follow.loading"));

  // outside the start section, which is hidden when every volume has its own buttons
  page.common = buildCommon();
  page.start = element("section", "start");
  const startTitle = element("h2", null, t("follow.start.title"));
  startTitle.id = "follow-start-title";
  page.start.setAttribute("aria-labelledby", startTitle.id);
  const label = element("label", null, t("follow.start.label"));
  page.select = element("select");
  page.select.id = "follow-start-volume";
  label.htmlFor = page.select.id;
  page.startButton = element("button", "action", t("follow.action.start"));
  page.startButton.type = "button";
  page.startSaid = element("p", "action-said");
  page.startSaid.setAttribute("role", "status");
  page.startError = element("p", "action-error");
  page.startError.setAttribute("role", "alert");
  page.startSaid.hidden = page.startError.hidden = true;
  page.startButton.addEventListener("click", startChosen);
  page.startRow = element("div", "controls");
  page.startRow.append(label, page.select, page.startButton);
  page.startHint = element("p", "hint", t("follow.start.hint"));
  // another volume at work: no start offered meanwhile (one volume of the work at a time)
  page.startBusy = element("p", "hint");
  page.startBusy.hidden = true;
  page.start.append(startTitle, page.startHint, page.startBusy, page.startRow, page.startSaid,
    page.startError);

  const journal = element("section", "journal-section");
  const journalTitle = element("h2", null, t("follow.journal.title"));
  journalTitle.id = "follow-journal-title";
  journal.setAttribute("aria-labelledby", journalTitle.id);
  const toggle = element("label", "choice");
  page.showAll = element("input");
  page.showAll.type = "checkbox";
  page.showAll.addEventListener("change", () => {
    page.folded.hidden = page.showAll.checked;
    page.full.hidden = !page.showAll.checked;
    updateJournalEmpty();
    page.journalBox.scrollTop = page.journalBox.scrollHeight;
  });
  toggle.append(page.showAll, " ", t("follow.journal.all"));
  page.journalBox = element("div", "journal");
  page.journalBox.tabIndex = 0;
  page.journalBox.setAttribute("aria-labelledby", journalTitle.id);
  page.folded = element("ol", "journal-lines");
  page.full = element("ol", "journal-lines");
  page.full.hidden = true;
  page.journalEmpty = element("p", "empty", t("follow.journal.empty"));
  page.journalEarlier = element("p", "hint journal-earlier", t("follow.journal.earlier"));
  page.journalEarlier.hidden = true;
  page.journalBox.append(page.journalEarlier, page.folded, page.full);
  journal.append(journalTitle, toggle, page.journalEmpty, page.journalBox);

  panel.replaceChildren(page.volumes, page.common.root, page.start, journal);
}

async function startChosen() {
  const name = page.select.value;
  if (!name || page.starting === true) return;
  page.starting = true;
  page.startButton.disabled = true;
  setText(page.startError, "");
  setText(page.startSaid, "");
  try {
    await api.post(`/api/volumes/${name}/produce`, {});
    page.started = name;
    setText(page.startSaid, t("follow.said.produce"));
  } catch (error) {
    setText(page.startError, errorText(error));
    page.startErrorKey = page.startKey + JSON.stringify(page.atWork ?? null);
  } finally {
    page.starting = false;
    page.startButton.disabled = false;
  }
}

// The volumes that show their name only: one place to start any of them.
function updateStart(overview, shown, waiting) {
  if (shown.includes(page.started)) {
    page.started = null;
    setText(page.startSaid, "");
  }
  const atWork = overview?.at_work ?? null;
  page.atWork = atWork;
  setText(page.startBusy, atWork ? refusalText("follow.start.busy", atWork) : "");
  page.startRow.hidden = page.startHint.hidden = Boolean(atWork);
  const names = (overview?.volumes ?? []).map((volume) => volume.volume)
    .filter((name) => !shown.includes(name));
  // which volumes have their own button is not known yet: none is offered
  // the common work's own section says already why nothing can be started
  page.start.hidden = waiting || names.length === 0
    || (isCommonWork(atWork?.volume) && !page.common.root.hidden);
  const key = names.join(",");
  if (page.startErrorKey !== undefined && page.startErrorKey !== key + JSON.stringify(atWork)) {
    page.startErrorKey = undefined; // what it refused changed: the refusal goes
    setText(page.startError, "");
  }
  if (page.startKey === key) return;
  page.startKey = key;
  const chosen = page.select.value;
  page.select.replaceChildren(...names.map((name) => element("option", null, name)));
  if (names.includes(chosen)) page.select.value = chosen;
}

function lineOf(when, volume, text) {
  const item = element("li");
  const stamp = element("time", "when", format.time(when));
  if (when) stamp.dateTime = when;
  item.append(stamp, " ", element("span", "where", whereName(volume)), " ",
    element("span", "line-text", text));
  return item;
}

function updateFoldLine(entry) {
  const item = foldLines.get(entry.id);
  const text = item.querySelector(".line-text");
  const sentence = describeFold(entry, t, format);
  if (text.textContent !== sentence) text.textContent = sentence;
  const stamp = item.querySelector("time");
  stamp.textContent = format.time(entry.ts);
  if (entry.ts) stamp.dateTime = entry.ts;
}

function trim(list, box, stick) {
  while (list.childElementCount > JOURNAL_LINES) {
    const before = box.scrollHeight;
    list.firstElementChild.remove();
    if (!stick) box.scrollTop -= before - box.scrollHeight; // the line read stays in place
  }
}

// The list chosen has no line: a sentence says why, instead of an empty box.
function updateJournalEmpty() {
  const list = page.showAll.checked ? page.full : page.folded;
  const empty = list.childElementCount === 0;
  let said = "follow.journal.empty";
  if (page.journalWaiting) said = "follow.loading";
  else if (page.full.childElementCount > 0) said = "follow.journal.quiet";
  if (page.journalEmpty.textContent !== t(said)) page.journalEmpty.textContent = t(said);
  page.journalEmpty.hidden = !empty;
  page.journalBox.hidden = empty;
}

function updateJournal(state) {
  const box = page.journalBox;
  page.journalWaiting = awaiting(state, "events");
  updateJournalEmpty();
  const update = journalUpdate(journalView, state.events ?? [], state.eventsLog?.epoch ?? 0);
  journalView = update.view;
  if (!update.clear && update.add.length === 0) return;
  const stick = isAtBottom(box);
  const earlier = state.eventsLog?.earlier === true;
  if (update.clear || !fold.begun) {
    if (update.clear) {
      page.folded.replaceChildren();
      page.full.replaceChildren();
      foldLines.clear();
    }
    fold = createFold(earlier);
    fold.begun = true;
  }
  // the journal starts after the log's beginning (only its tail was read): said above it
  page.journalEarlier.hidden = !earlier;
  page.full.append(...update.add.map((event) =>
    lineOf(event.ts, event.volume, describe(event, t, format))));
  const folded = foldAdd(fold, update.add);
  for (const entry of folded.append) {
    if (entry.type === "event") {
      page.folded.append(lineOf(entry.event.ts, entry.volume, describe(entry.event, t, format)));
    } else {
      const item = lineOf(entry.ts, entry.volume, "");
      item.className = "tries";
      foldLines.set(entry.id, item);
      page.folded.append(item);
      updateFoldLine(entry);
    }
  }
  for (const entry of folded.update) {
    if (foldLines.get(entry.id)?.isConnected) updateFoldLine(entry);
  }
  trim(page.full, box, stick);
  trim(page.folded, box, stick);
  updateJournalEmpty(); // before the scroll: a hidden box does not scroll
  if (stick) box.scrollTop = box.scrollHeight;
}

function render(panel, state) {
  if (!page || !panel.contains(page.volumes)) buildPage(panel);
  const details = state.volumes;
  const names = details ? Object.keys(details) : [];
  for (const [name, block] of page.blocks) {
    if (!names.includes(name)) {
      block.root.remove();
      page.blocks.delete(name);
    }
  }
  let previous = null;
  for (const name of names) {
    let block = page.blocks.get(name);
    if (!block) {
      block = buildBlock(name);
      page.blocks.set(name, block);
    }
    const wanted = previous ? previous.nextSibling : page.volumes.firstChild;
    if (block.root !== wanted) page.volumes.insertBefore(block.root, wanted);
    updateBlock(block, details[name]);
    previous = block.root;
  }
  const waiting = awaiting(state, "volumes");
  if (waiting !== page.loading.isConnected) {
    if (waiting) page.volumes.append(page.loading);
    else page.loading.remove();
  }
  const nothing = Boolean(details) && names.length === 0;
  if (nothing !== page.nothing.isConnected) {
    if (nothing) page.volumes.append(page.nothing);
    else page.nothing.remove();
  }
  updateCommon(page.common, state.overview);
  updateStart(state.overview, names.filter((name) => !isBare(details[name])), waiting);
  updateJournal(state);
}

registerTab("followup", render, { live: true }); // the journal and the start row
