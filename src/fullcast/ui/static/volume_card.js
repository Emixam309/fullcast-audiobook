// What the page says of a volume's production, in one block: its state (what the production
// reports, then what exists on the disk), the actions that apply to it, its progress or its
// totals and its book, how many takes were kept below the threshold with the way to the
// volume's Takes, where they are heard. And the block of a job common to the whole work.
//
//   const block = buildBlock(name, place)   built once; block.root goes in the page (place: a
//                                           word that keeps its ids apart from another view's)
//   updateBlock(block, card)                updated in place from a card of `volumes`
//   buildCommon(), updateCommon(block, overview)
// Home shows one per volume, a volume's Summary its own.

import { api, ApiError } from "./api.js";
import { pill } from "./components.js";
import { word } from "./journal.js";
import { format, refusalText, t, tn, volumeName } from "./strings.js";
import { openView } from "./views.js";

// Whether the cards are still to come: not once their first request failed (the header says it).
export function awaitingCards(state) {
  return !state.volumes && ["connecting", "connected", undefined].includes(state.connection);
}

// A volume past the boundary with no news: its name only.
export const isBare = (card) => card.restricted && !card.followed;

// -- small builders -----------------------------------------------------------------------

export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function setText(node, text) {
  const value = text ?? "";
  if (node.textContent !== value) node.textContent = value;
  node.hidden = value === "";
}

// A refusal in words: the server's own message when it gave one (a volume read), the
// sentence of its code otherwise.
export function errorText(error) {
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

export function buildBlock(name, place) {
  const block = { name, busy: false };
  const root = element("article", "volume-block card pad");
  const heading = element("h2", "volume-name");
  heading.id = `${place}-${name}`;
  root.setAttribute("aria-labelledby", heading.id);
  block.tag = pill("none", t("follow.restricted"));
  block.tag.hidden = true;
  heading.append(element("span", null, volumeName(name)), " ", block.tag);
  block.state = element("p", "volume-state");
  block.warning = element("p", "warning");
  block.warning.hidden = true;

  const controls = buildControls(block, [...CONTROLS, ["produce", "follow.action.start"]]);
  block.hint = element("p", "hint");
  block.hint.hidden = true;

  block.facts = element("dl", "facts");
  block.lastRun = element("p", "hint");
  block.lastRun.hidden = true;

  // the takes kept under the threshold are listened to in the Takes view (its "to listen"
  // list, which holds them with the other places to hear): here, their count and the way
  block.below = element("div", "below");
  block.belowSummary = element("p");
  block.belowOpen = element("button", "action small", t("follow.below.open"));
  block.belowOpen.type = "button";
  block.belowOpen.addEventListener("click", () =>
    openView("takes", { volume: block.name, list: "to-listen" }));
  block.below.append(block.belowSummary, block.belowOpen);
  block.below.hidden = true;

  block.report = element("section", "report");
  const reportTitle = element("h3", null, t("follow.steps.title"));
  reportTitle.id = `${place}-${name}-steps`;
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
export function buildCommon() {
  const block = { common: true, busy: false };
  block.root = element("section", "common-work card pad");
  block.root.setAttribute("aria-label", t("common.job"));
  block.text = element("p", "hint", t("follow.start.busy.common"));
  block.state = element("p", "volume-state");
  const controls = buildControls(block, CONTROLS);
  block.root.append(block.text, block.state, controls, block.said, block.error);
  block.root.hidden = true;
  return block;
}

export function updateCommon(block, overview) {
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
  // a chapter made again since (a retake from the Takes view): rebuilding the book stays the
  // owner's own action
  if (book.stale) said.push(t("follow.book.stale"));
  return format.sentences(said);
}

export function updateBlock(block, data) {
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

  // the figures above are the last run's: a retake from the Takes view made one take again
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
