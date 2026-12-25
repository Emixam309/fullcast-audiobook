// What the page says and permits of a volume's production, shared by Home, a volume's head
// (volume_head.js) and its Summary: its state in a sentence (what the production reports, then
// what exists on the disk), the actions that apply to it and what they answer, the card of the
// volume at work, and that of a job common to the whole work.
//
//   const work = buildWork(name, { actions: true })   built once; work.root goes in the page
//   updateWork(work, card)                            updated in place from a card of `volumes`
//   buildCommon(), updateCommon(block, overview)      the same for the common work
//   buildControls(block, offered), updateControls(block, card)   the buttons alone, their
//                                                     answers in block.said and block.error

import { api, ApiError } from "./api.js";
import { setPill } from "./components.js";
import { baseStep, outOf, stepName } from "./stages.js";
import { format, refusalText, t, tn, volumeName } from "./strings.js";

// Whether the cards are still to come: not once their first request failed (the header says it).
export function awaitingCards(state) {
  return !state.volumes && ["connecting", "connected", undefined].includes(state.connection);
}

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

// A definition list of [label key, value] rows: only rows with a value exist.
export function updateFacts(list, rows) {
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

// -- the state in words ------------------------------------------------------------------

const STEPS = ["check", "plan", "generate", "audit", "retakes", "assemble", "relisten", "music",
  "m4b", "copy"];
const ACTIVE = ["running", "waiting_gpu", "paused", "paused_game"];

// How far the volume is, by what exists on the disk (the server's `standing`): the furthest
// thing made, and what is known to be missing before it. `alone`: no run's end is said first.
// A volume past the boundary, or beside another one at work, is not planned: its annotations
// and voices are not said to miss anything.
export function standingText(data, alone) {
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

export const hasRun = (data) => Boolean(data.steps?.length || data.run?.started_at);

export function stateText(data) {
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

// Whether a run, with its automatic retakes or without, would only copy the book, to a library
// that can be reached and has not this very book. The server looks again when it is asked for,
// and chooses which of the two.
export function canCopy(data) {
  return [data.next_step, data.next_step_no_retakes].includes("copy") && data.book.made
    && ["none", "older", "newer"].includes(data.book.library);
}

const makesTakes = (step) => STEPS.indexOf(step) <= STEPS.indexOf("retakes");

// Whether what a run would do again is still being looked at (never told past the reading).
const startUnknown = (data) => hasRun(data) && !data.restricted && !data.next_step;

// What is asked before an action of a volume whose book is made, as sentences; "" when it is
// done at once. A copy: where the book goes, what becomes of the one there, what is not done.
// A start: that takes can be made again, when they can.
export function questionOf(data, action) {
  if (action === "copy") {
    const { library } = data.book;
    return format.sentences([t("follow.copy.confirm", { path: data.book.copy_to }),
      library === "none" ? "" : t(`follow.copy.confirm.${library}`), t("follow.copy.confirm.only")]);
  }
  if (action !== "produce" || data.standing !== "book") return "";
  if (!startUnknown(data) && !(data.next_step && makesTakes(data.next_step))) return "";
  return format.sentences([t("follow.again.confirm"), startFrom(data)]);
}

// What can be done in the state the production reports, and the line that says what the
// start button will do. Another volume at work: no start (one volume of the work at a time),
// the line says which and why.
export function actions(data) {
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
  // the plain start would do the very same: one button, by the name of what it does
  if (canCopy(data) && data.next_step === "copy") return { shown: ["copy"] };
  const label = data.standing === "book" ? "follow.action.again" : "follow.action.continue";
  // made by another tool, or by hand: no run here to go on from, so nothing is "unchanged"
  if (!hasRun(data)) {
    const made = ["book", "mixed", "assembled", "takes"].includes(data.standing);
    return made ? { shown: ["produce"], label, hint: "follow.hint.first_run" }
      : { shown: ["produce"], label: "follow.action.start", hint: "follow.hint.start" };
  }
  return { shown: canCopy(data) ? ["copy", "produce"] : ["produce"], label,
    hint: data.standing === "book" ? "follow.hint.again" : "follow.hint.continue" };
}

// What the start would do, in full: on from which step, as far as the server knows it
// (`next_step`). A few seconds is promised only when nothing at all is left to do again.
export function startHint(data, offer = actions(data)) {
  return offer.hint ? format.sentences([t(offer.hint), startFrom(data)]) : "";
}

function startFrom(data) {
  const step = data.next_step;
  if (step === "copy") {
    return ["same", null].includes(data.book.library) ? t("follow.hint.nothing")
      : data.book.library === "checking" ? "" : t("follow.hint.copy");
  }
  if (step) {
    return t(`follow.hint.${makesTakes(step) ? "takes" : "from"}`, { step: stepName(step) });
  }
  return startUnknown(data) ? t("follow.hint.unknown") : "";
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
// `block.ask(block, action)`: what a click does instead of the action itself.
export function buildControls(block, offered) {
  const controls = element("div", "controls");
  block.buttons = {};
  for (const [action, key] of offered) {
    const button = element("button", `action action-${action}`, t(key));
    button.type = "button";
    button.hidden = true;
    button.addEventListener("click", () => (block.ask ?? act)(block, action));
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

export const CONTROLS = [["pause", "follow.action.pause"], ["run", "follow.action.resume"],
  ["stop", "follow.action.stop"]];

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

const STARTS = ["produce", "copy"];

export async function act(block, action) {
  if (block.busy) return;
  block.busy = true;
  block.pending = null;
  for (const button of Object.values(block.buttons)) button.disabled = true;
  setText(block.error, "");
  setText(block.said, "");
  try {
    if (STARTS.includes(action)) {
      await api.post(`/api/volumes/${block.name}/produce`, action === "copy" ? { copy: true } : {});
      setText(block.said, t(`follow.said.${action}`));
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
export function updateControls(block, data) {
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
    || (STARTS.includes(block.pending) && (data.at_work || (newJob && data.job.running === false)))) {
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
export function existsText(exists) {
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

// What is to be known of the last run besides its state.
export function warningsText(data) {
  const { activity } = data;
  const warnings = [];
  if (data.state_file === "unreadable") warnings.push(t("follow.warning.state_file"));
  if (activity && !data.at_work && ACTIVE.includes(activity.state)) {
    // a run that cannot be told alive (another machine, an older status) is not said dead:
    // it no longer holds back a start after ten minutes without news, its state is unknown
    warnings.push(t(activity.running === null ? "follow.warning.unknown_run"
      : "follow.warning.not_running"));
  }
  if (data.at_work && activity?.guard === "blind") warnings.push(t("follow.warning.guard_blind"));
  return format.sentences(warnings);
}

// The figures of the last run, as rows of ``updateFacts``.
export function runRows(data) {
  const takes = data.takes ?? {};
  const tries = takes.mean_attempts;
  // the volume's count (the relisten step's) is said once, beside the way to its takes; a
  // run's own count only when the volume has none yet
  const runBelow = data.below?.count ? 0 : (takes.below_threshold || 0);
  return [
    ["follow.fact.below_run", runBelow ? tn("count.below", runBelow) : null],
    ["follow.fact.tries", typeof tries === "number" ? format.number(tries) : null],
    ["follow.fact.working", data.working_seconds ? format.duration(data.working_seconds) : null],
    ["follow.fact.waiting", data.waiting_seconds ? format.duration(data.waiting_seconds) : null],
  ];
}

// -- the volume at work -------------------------------------------------------------------

// The card of a volume at work: its step, how far it is, when it started, what is left of it,
// its takes and its state; on Home with its buttons (in its own views they are in the head).
export function buildWork(name, { actions: withActions }) {
  const block = { name, busy: false, buttons: {} };
  block.root = element("article", "work-card card pad");
  block.root.setAttribute("aria-label", volumeName(name));
  const top = element("div", "work-top");
  block.tag = element("span");
  const said = element("p", "work-line");
  block.step = element("b", "work-step");
  block.about = element("span", "hint");
  said.append(block.step, " ", block.about);
  top.append(block.tag, said);
  block.state = element("p", "volume-state");
  block.warning = element("p", "warning");
  block.facts = element("dl", "facts");
  block.root.append(top);
  if (withActions) top.append(buildControls(block, CONTROLS));
  block.place = element("div");
  block.root.append(block.place, block.state, block.warning, block.facts);
  if (withActions) block.root.append(block.said, block.error);
  return block;
}

export function updateWork(block, data) {
  const { activity } = data;
  const state = activity?.state;
  const step = activity?.step;
  const rank = STEPS.indexOf(baseStep(step)) + 1;
  const inChain = String(step ?? "").startsWith("produce");
  setPill(block.tag, "run", volumeName(block.name));
  setText(block.step, stepName(step) ?? t("step.start"));
  setText(block.about, ["", ...[
    inChain && rank ? t("work.rank", { rank, steps: STEPS.length }) : "",
    data.run?.started_at ? t("work.started", { time: format.moment(data.run.started_at) }) : "",
    typeof data.estimate_seconds === "number"
      ? t("follow.estimate", { time: format.duration(data.estimate_seconds) }) : "",
  ].filter((part) => part)].join(t("music.transition.sep")));
  // the pill says "at work" already: only what holds it back is said in words
  setText(block.state, state === "running" ? "" : stateText(data));
  setText(block.warning, warningsText(data));
  const takes = data.takes ?? {};
  const going = takes.generating && typeof takes.to_make === "number";
  if (going) block.place.replaceChildren(progressNode(block, takes));
  else block.place.replaceChildren();
  updateFacts(block.facts, [["follow.fact.exists", existsText(data.exists)], ...runRows(data)]);
  if (block.said) updateControls(block, data);
}
