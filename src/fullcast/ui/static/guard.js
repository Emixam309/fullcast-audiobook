// The Guard view: the machine's switch (on, off, or never set), what the guard reads now
// (which process uses the GPU, how much), the thresholds in force, the GPU lock and its
// queue, and the history of the guard's pauses. Names of processes come from the machine:
// they are shown as text, never read as HTML.

import { api, ApiError } from "./api.js";
import { pill, setPill } from "./components.js";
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

function section(parent, key, id) {
  const box = element("section", "guard-section card pad");
  const title = element("h2", null, t(key));
  title.id = id;
  box.setAttribute("aria-labelledby", id);
  box.append(title);
  parent.append(box);
  return box;
}

let page = null;

function buildPage(panel) {
  leaveEmptyState(panel);
  page = { busy: false };
  const root = element("div", "guard");

  const switchBox = section(root, "guard.switch.title", "guard-switch-title");
  page.switchState = element("p", "switch-state");
  const group = element("fieldset", "switch");
  const legend = element("legend", "visually-hidden", t("guard.switch.legend"));
  group.append(legend);
  page.radios = {};
  for (const [value, key] of [["on", "guard.switch.on"], ["off", "guard.switch.off"]]) {
    const label = element("label", "choice");
    const input = element("input");
    input.type = "radio";
    input.name = "guard-switch";
    input.value = value;
    input.addEventListener("change", () => setSwitch(value === "on"));
    label.append(input, " ", t(key));
    group.append(label);
    page.radios[value] = input;
  }
  page.unreadable = element("p", "warning", t("guard.switch.unreadable"));
  page.unreadable.hidden = true;
  page.switchSaid = element("p", "action-error");
  page.switchSaid.setAttribute("role", "alert");
  page.switchSaid.hidden = true;
  switchBox.append(page.switchState, page.unreadable, group,
    element("p", "hint", t("guard.switch.hint")), page.switchSaid);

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

  const ruleBox = section(root, "guard.rule.title", "guard-rule-title");
  page.rule = element("ul", "rule");
  page.legacy = element("p", "warning");
  ruleBox.append(page.rule, page.legacy);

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
  for (const radio of Object.values(page.radios)) radio.disabled = true;
  setText(page.switchSaid, "");
  try {
    await api.post("/api/guard", { enabled });
  } catch (error) {
    const code = error instanceof ApiError ? error.code : "unreachable";
    const key = `error.${code}`;
    setText(page.switchSaid, t(key) === key ? t("error.generic", { code }) : t(key));
  } finally {
    page.busy = false;
    for (const radio of Object.values(page.radios)) radio.disabled = false;
  }
}

function switchText(data) {
  // a settings file that cannot be read: the runs are guarded with the default rule
  if (data.switch === true || data.settings_unreadable === true) return t("guard.switch.is_on");
  if (data.switch === false) return t("guard.switch.is_off");
  return t(data.project_guarded ? "guard.switch.never_guarded" : "guard.switch.never_unguarded");
}

function blindText(reason) {
  const key = `guard.blind.${reason}`;
  const text = t(key);
  return text === key ? t("guard.blind.unknown") : text;
}

const READING_STATES = { clear: "ok", busy: "warn", blind: "warn" }; // the others: none

function updateReading(reading) {
  if (!reading) {
    setText(page.readingSource, t("guard.reading.none"));
    setPill(page.readingState, "none", "");
    for (const node of [page.blind, page.message, page.engine]) setText(node, "");
    page.processes.hidden = true;
    return;
  }
  if (reading.source === "skipped") {
    setText(page.readingSource, t("guard.reading.skipped"));
    setPill(page.readingState, "none", "");
    for (const node of [page.blind, page.message, page.engine]) setText(node, "");
    page.processes.hidden = true;
    return;
  }
  setText(page.readingSource, reading.source === "production"
    ? t(isCommonWork(reading.volume) ? "guard.reading.common" : "guard.reading.production", {
      volume: volumeName(reading.volume) })
    : t("guard.reading.server", { time: format.time(reading.at) }));
  const stateKey = `guard.state.${reading.state}`;
  // clear so far, but a program over the thresholds in this reading: seen, not confirmed yet
  // (never "nothing else uses the GPU")
  const seen = reading.state === "clear" && reading.busy_process;
  setPill(page.readingState, seen ? "warn" : READING_STATES[reading.state] ?? "none",
    seen ? t("guard.state.seen", { name: reading.busy_process })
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
  const lines = [
    t("guard.rule.busy", { percent: format.number(rule.busy_percent),
      readings_text: tn("count.readings", rule.busy_readings),
      interval: format.duration(rule.interval_seconds) }),
    t("guard.rule.memory", { memory: format.number(rule.busy_memory_gb),
      percent: format.number(rule.busy_memory_percent) }),
    t("guard.rule.clear", { time: format.duration(rule.clear_seconds) }),
  ];
  if (rule.ignore.length) lines.push(t("guard.rule.ignore", { names: format.list(rule.ignore) }));
  if (rule.always_busy.length) {
    lines.push(t("guard.rule.always_busy", { names: format.list(rule.always_busy) }));
  }
  const key = lines.join("\n");
  if (page.ruleKey === key) return;
  page.ruleKey = key;
  page.rule.replaceChildren(...lines.map((line) => element("li", null, line)));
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
  setText(page.switchState, switchText(data));
  page.unreadable.hidden = data.settings_unreadable !== true;
  const legacy = data.legacy_games ?? [];
  setText(page.legacy, legacy.length
    ? t("guard.rule.legacy_games", { names: format.list(legacy) }) : "");
  if (!page.busy) {
    page.radios.on.checked = data.switch === true;
    page.radios.off.checked = data.switch === false;
  }
  updateReading(data.reading);
  updateRule(data.rule);
  updateLock(data);
  updateHistory(data.history ?? []);
}

registerView("guard", render);
