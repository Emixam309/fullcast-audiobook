// The Guard view: the machine's switch (on, off, or never set) beside where the GPU stands,
// the thresholds in force, what the guard reads now (which process uses the GPU, how much),
// the GPU lock and its queue, and the history of the guard's pauses. Names of processes come from the machine:
// they are shown as text, never read as HTML.

import { api, ApiError } from "./api.js";
import { pill, setPill, statCard } from "./components.js";
import { describe } from "./journal.js";
import { format, isCommonWork, t, tn, volumeName, whereName } from "./strings.js";
import { awaiting, leaveEmptyState, registerSource, registerView } from "./views.js";

// The server reads the probe and the lock only while this view is shown (live=1).
registerSource("gpu", (client) => client.get("/api/gpu", { live: 1 }), { view: "guard" });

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

// A part of the view: its title, then its card.
function section(parent, key, id) {
  const box = element("section");
  const title = element("h2", null, t(key));
  title.id = id;
  box.setAttribute("aria-labelledby", id);
  const card = element("div", "guard-section card pad");
  box.append(title, card);
  parent.append(box);
  return card;
}

let page = null;

function buildPage(panel) {
  leaveEmptyState(panel);
  page = { busy: false, data: null };
  const root = element("div", "guard");

  // the switch; while it was never set, a button for each choice: neither is the current one
  const switchBox = element("section", "guard-section card pad");
  switchBox.setAttribute("aria-label", t("guard.switch.legend"));
  const line = element("div", "guard-switch");
  page.toggle = element("button", "switch");
  page.toggle.type = "button";
  page.toggle.setAttribute("role", "switch");
  page.toggle.setAttribute("aria-label", t("guard.switch.legend"));
  page.toggle.addEventListener("click",
    () => setSwitch(page.toggle.getAttribute("aria-checked") !== "true"));
  const words = element("div", "guard-switch-words");
  page.switchWord = element("b", "switch-word");
  page.switchState = element("p", "switch-state");
  words.append(page.switchWord, page.switchState,
    element("p", "hint", t("guard.switch.hint")));
  page.gpu = element("span", "guard-gpu");
  line.append(page.toggle, words, page.gpu);
  page.choices = element("div", "toolbar");
  page.choices.append(...[["guard.switch.turn_on", true], ["guard.switch.turn_off", false]]
    .map(([key, value]) => {
      const button = element("button", "action", t(key));
      button.type = "button";
      button.addEventListener("click", () => setSwitch(value));
      return button;
    }));
  page.unreadable = element("p", "warning", t("guard.switch.unreadable"));
  page.switchSaid = element("p", "action-error");
  page.switchSaid.setAttribute("role", "alert");
  page.switchSaid.hidden = true;
  switchBox.append(line, page.choices, page.unreadable, page.switchSaid);
  root.append(switchBox);

  const ruleBox = element("section");
  const ruleTitle = element("h2", null, t("guard.rule.title"));
  ruleTitle.id = "guard-rule-title";
  ruleBox.setAttribute("aria-labelledby", ruleTitle.id);
  page.rule = element("div", "grid three");
  page.names = element("div", "guard-names");
  page.legacy = element("p", "warning");
  ruleBox.append(ruleTitle, page.rule, page.names, page.legacy);
  root.append(ruleBox);

  const readingBox = section(root, "guard.reading.title", "guard-reading-title");
  page.readingSource = element("p", "reading-source");
  page.readingState = element("p", "reading-state");
  page.blind = element("p", "warning");
  page.message = element("p", "hint");
  page.processes = element("table", "processes");
  const caption = element("caption", "visually-hidden", t("guard.reading.title"));
  const head = element("tr");
  for (const key of ["guard.process.name", "guard.process.pid", "guard.process.use",
    "guard.process.percent", "guard.process.memory", "guard.process.counted"]) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    head.append(cell);
  }
  const thead = element("thead");
  thead.append(head);
  page.processRows = element("tbody");
  page.processes.append(caption, thead, page.processRows);
  page.engine = element("p", "engine");
  readingBox.append(page.readingSource, page.readingState, page.blind, page.message,
    page.processes, page.engine);

  const lockBox = section(root, "guard.lock.title", "guard-lock-title");
  page.lock = element("p", "lock-state");
  page.work = element("p", "lock-work");
  page.queue = element("p", "lock-queue");
  lockBox.append(page.lock, page.work, page.queue);

  const historyBox = section(root, "guard.history.title", "guard-history-title");
  page.history = element("ol", "journal-lines");
  page.historyEmpty = element("p", "empty", t("guard.history.empty"));
  historyBox.append(page.historyEmpty, page.history);

  page.loading = element("p", "empty", t("follow.loading"));
  panel.replaceChildren(page.loading, root);
  page.root = root;
}

async function setSwitch(enabled) {
  if (page.busy) return;
  page.busy = true;
  showSwitch(page.data);
  setText(page.switchSaid, "");
  try {
    const answer = await api.post("/api/guard", { enabled });
    page.data = { ...page.data, switch: answer?.switch ?? enabled };
  } catch (error) {
    const code = error instanceof ApiError ? error.code : "unreachable";
    const key = `error.${code}`;
    setText(page.switchSaid, t(key) === key ? t("error.generic", { code }) : t(key));
  } finally {
    page.busy = false;
    showSwitch(page.data);
  }
}

// Where the switch stands. A settings file that cannot be read: the runs are guarded with the
// default rule, and the switch cannot be set.
function showSwitch(data) {
  const unreadable = data.settings_unreadable === true;
  const on = unreadable || data.switch === true;
  const never = !on && data.switch !== false;
  page.unreadable.hidden = !unreadable;
  page.toggle.hidden = never;
  page.choices.hidden = !never;
  page.toggle.setAttribute("aria-checked", String(on));
  page.toggle.disabled = page.busy || unreadable;
  for (const button of page.choices.children) button.disabled = page.busy;
  setText(page.switchWord, t(on ? "guard.switch.on" : never ? "guard.switch.never"
    : "guard.switch.off"));
  setText(page.switchState, t(on ? "guard.switch.is_on" : !never ? "guard.switch.is_off"
    : data.project_guarded ? "guard.switch.never_guarded" : "guard.switch.never_unguarded"));
}

function blindText(reason) {
  const key = `guard.blind.${reason}`;
  const text = t(key);
  return text === key ? t("guard.blind.unknown") : text;
}

// Where the GPU stands, in a pill beside the switch.
const GPU_PILLS = { clear: "ok", seen: "warn", busy: "warn", paused: "warn", blind: "warn",
  off: "none", skipped: "none" };

function gpuState(reading) {
  if (!reading) return null;
  if (reading.source === "skipped") return "skipped";
  if (reading.pause) return "paused";
  // clear so far, but a program over the thresholds in this reading: seen, not confirmed yet
  // (never "nothing else uses the GPU")
  if (reading.state === "clear" && reading.busy_process) return "seen";
  return reading.state in GPU_PILLS ? reading.state : "off";
}

function updateReading(reading) {
  const state = gpuState(reading);
  setPill(page.gpu, GPU_PILLS[state] ?? "none", state ? t(`guard.gpu.${state}`) : "");
  if (!reading || state === "skipped") {
    setText(page.readingSource, t(reading ? "guard.reading.skipped" : "guard.reading.none"));
    for (const node of [page.readingState, page.blind, page.message, page.engine]) {
      setText(node, "");
    }
    page.processes.hidden = true;
    return;
  }
  setText(page.readingSource, reading.source === "production"
    ? t(isCommonWork(reading.volume) ? "guard.reading.common" : "guard.reading.production", {
      volume: volumeName(reading.volume) })
    : t("guard.reading.server", { time: format.time(reading.at) }));
  const seen = state === "seen";
  const stateKey = `guard.state.${reading.state}`;
  setText(page.readingState, seen ? t("guard.state.seen", { name: reading.busy_process })
    : t(stateKey) === stateKey ? t("guard.state.off") : t(stateKey));
  setText(page.blind, reading.blind ? blindText(reading.blind) : "");
  setText(page.message, reading.message ?? "");
  const processes = reading.processes ?? [];
  page.processes.hidden = processes.length === 0;
  const key = JSON.stringify(processes);
  if (page.processKey !== key) {
    page.processKey = key;
    page.processRows.replaceChildren(...processes.map(processRow));
  }
  const parts = [];
  if (reading.busy_process && !seen) {
    parts.push(t("guard.reading.busy_process", { name: reading.busy_process }));
  }
  if (reading.engine) {
    parts.push(t("guard.reading.engine", { percent: format.number(reading.engine.percent),
      memory: format.number(reading.engine.memory_gb) }));
  }
  if (reading.pause) {
    const pause = reading.pause;
    parts.push(t("guard.reading.pause", {
      name: pause.name ?? t("journal.process_pid", { pid: pause.pid ?? "?" }),
      percent: format.number(pause.percent ?? 0),
      memory: format.number(pause.memory_gb ?? 0),
    }));
  }
  setText(page.engine, format.sentences(parts));
}

// One process of the reading: its name is the machine's, shown as text.
function processRow(process) {
  const row = element("tr");
  const name = element("th", null, process.name);
  name.scope = "row";
  row.append(name, element("td", null, String(process.pid)), element("td", null, process.kind),
    element("td", null, `${format.number(process.percent)}\u00a0%`),
    element("td", null, t("guard.gb", { value: format.number(process.memory_gb) })),
    element("td", null, t(process.counted ? "guard.process.yes" : "guard.process.left_out")));
  return row;
}

function updateRule(rule) {
  const key = JSON.stringify(rule);
  if (page.ruleKey === key) return;
  page.ruleKey = key;
  page.rule.replaceChildren(
    statCard(t("guard.rule.busy.name"), `${format.number(rule.busy_percent)}\u00a0%`,
      t("guard.rule.busy", { readings_text: tn("count.readings", rule.busy_readings),
        interval: format.duration(rule.interval_seconds) })),
    statCard(t("guard.rule.memory.name"),
      t("guard.gb", { value: format.number(rule.busy_memory_gb) }),
      t("guard.rule.memory", { percent: format.number(rule.busy_memory_percent) })),
    statCard(t("guard.rule.clear.name"), format.duration(rule.clear_seconds),
      t("guard.rule.clear")));
  page.names.replaceChildren(
    ...["ignore", "always_busy"].filter((list) => rule[list].length).map((list) =>
      element("p", null, t(`guard.rule.${list}`, { names: format.list(rule[list]) }))));
}

function updateLock(data) {
  const lock = data.lock;
  if (!lock) {
    setText(page.lock, "");
  } else if (lock.held === null) {
    setText(page.lock, t("guard.lock.unknown"));
  } else {
    setText(page.lock, t(lock.held ? "guard.lock.held" : "guard.lock.free"));
  }
  const work = data.work;
  setText(page.work, work ? t(isCommonWork(work.volume) ? "guard.lock.common" : "guard.lock.work", {
    volume: volumeName(work.volume),
    state: t(`state.${work.state}`) === `state.${work.state}` ? work.state : t(`state.${work.state}`),
  }) : "");
  const queue = lock?.queue ?? [];
  setText(page.queue, queue.length
    ? t("guard.lock.queue", { jobs_text: tn("count.jobs_waiting", queue.length),
      time: format.duration(queue[0].waiting_seconds) })
    : (lock ? t("guard.lock.no_queue") : ""));
}

function updateHistory(history) {
  const key = JSON.stringify(history.map((event) => [event.ts, event.kind, event.volume]));
  if (page.historyKey === key) return;
  page.historyKey = key;
  page.history.replaceChildren(...history.slice().reverse().map((event) => {
    const item = element("li", "log");
    const when = element("time", "when", format.time(event.ts));
    if (event.ts) when.dateTime = event.ts;
    item.append(when, " ", pill("none", whereName(event.volume), "where"), " ",
      element("span", "line-text", describe(event, t, format)));
    return item;
  }));
  page.historyEmpty.hidden = history.length > 0;
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  const data = state.gpu;
  page.loading.hidden = !awaiting(state, "gpu");
  page.root.hidden = !data;
  if (!data) return;
  page.data = data;
  showSwitch(data);
  const legacy = data.legacy_games ?? [];
  setText(page.legacy, legacy.length
    ? t("guard.rule.legacy_games", { names: format.list(legacy) }) : "");
  updateReading(data.reading);
  updateRule(data.rule);
  updateLock(data);
  updateHistory(data.history ?? []);
}

registerView("guard", render, { meta: () => t("guard.meta") });
