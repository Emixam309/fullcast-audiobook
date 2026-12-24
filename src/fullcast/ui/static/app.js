// The page's shell: the tabs (ARIA tab pattern), the one polling loop, the connection state.
// The tabs' own modules are imported here, after tabs.js and sources.js (the overview and the
// events, fetched first in each turn), and register themselves.

import { api, ApiError, failureKind, initToken, watchToken } from "./api.js";
import { volumeControl } from "./player.js";
import { createPoller, fetchSources } from "./poller.js";
import { pageTitle, projectNotice, t, tn, translatePage } from "./strings.js";
import { listSources, listTabs, setShownTab, setTabOpener, shownTab, sourceTab } from "./tabs.js";
import "./sources.js";
import "./follow.js";
import "./requests.js";
import "./takes.js";
import "./voices.js";
import "./music.js";
import "./guard.js";

const POLL_MS = 2000;
const MAX_POLL_MS = 30000;
const TAB_STORAGE_KEY = "fullcast.tab";

const state = { overview: null, events: null, eventsNext: null, connection: "connecting",
  failures: {} }; // what a tab's source failed with in the last turn, by key (fetchSources)
let active = null;
const answered = new Set(); // the sources that have answered since the page was opened

// -- tabs ---------------------------------------------------------------------------------

const tabButtons = new Map();
const panels = new Map();
const failureBoxes = new Map(); // above each panel: why its data could not be brought up to date

function buildTabs() {
  const list = document.getElementById("tablist");
  const main = document.getElementById("panels");
  for (const tab of listTabs()) {
    const button = document.createElement("button");
    button.type = "button";
    button.id = `tab-${tab.name}`;
    button.className = "tab";
    button.setAttribute("role", "tab");
    button.setAttribute("aria-controls", `panel-${tab.name}`);
    const label = document.createElement("span");
    label.textContent = t(`tab.${tab.name}`);
    // the count is seen in the badge and read, as a sentence, from a visually hidden text
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.hidden = true;
    const shown = document.createElement("span");
    shown.className = "badge-count";
    shown.setAttribute("aria-hidden", "true");
    const spoken = document.createElement("span");
    spoken.className = "visually-hidden badge-text";
    badge.append(shown, spoken);
    button.append(label, badge);
    button.addEventListener("click", () => select(tab.name, false));
    button.addEventListener("keydown", onTabKey);
    list.append(button);
    tabButtons.set(tab.name, button);

    const panel = document.createElement("section");
    panel.id = `panel-${tab.name}`;
    panel.className = "panel";
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", button.id);
    panel.tabIndex = 0;
    panel.hidden = true;
    const failure = document.createElement("p");
    failure.className = "tab-failure";
    failure.setAttribute("role", "alert");
    failure.hidden = true;
    main.append(failure, panel);
    panels.set(tab.name, panel);
    failureBoxes.set(tab.name, failure);
  }
}

function select(name, focus) {
  const left = active;
  active = name;
  setShownTab(name);
  for (const [tabName, button] of tabButtons) {
    const chosen = tabName === name;
    button.setAttribute("aria-selected", String(chosen));
    button.tabIndex = chosen ? 0 : -1;
    panels.get(tabName).hidden = !chosen;
  }
  if (focus) tabButtons.get(name).focus();
  try {
    sessionStorage.setItem(TAB_STORAGE_KEY, name);
  } catch {
    // not kept: the first tab opens next time
  }
  renderActive();
  // the opened tab's data now, not at the next turn; what was typed in the one left is saved
  if (left !== null && left !== name) poller.soon();
}

function onTabKey(event) {
  const names = [...tabButtons.keys()];
  const here = names.indexOf(active);
  const moves = {
    ArrowRight: (here + 1) % names.length,
    ArrowLeft: (here - 1 + names.length) % names.length,
    Home: 0,
    End: names.length - 1,
  };
  if (!(event.key in moves)) return;
  event.preventDefault();
  select(names[moves[event.key]], true);
}

function errorText(error) {
  if (error instanceof ApiError && error.serverMessage) return error.serverMessage;
  const code = error instanceof ApiError ? error.code : "page_fault";
  const key = `error.${code}`;
  const text = t(key);
  return text === key ? t("error.generic", { code }) : text;
}

// A tab's own source failed: said above its panel, its last data still shown below.
function renderFailures() {
  for (const [name, box] of failureBoxes) {
    const failed = Object.entries(state.failures).find(([key]) => sourceTab(key) === name);
    const text = name === active && failed ? t("tab.failed", { reason: errorText(failed[1]) }) : "";
    if (box.textContent !== text) box.textContent = text;
    box.hidden = text === "";
  }
}

function renderActive() {
  renderFailures();
  const tab = listTabs().find((item) => item.name === active);
  if (tab) tab.render(panels.get(tab.name), state);
}

function renderBadges() {
  for (const tab of listTabs()) {
    const badge = tabButtons.get(tab.name)?.querySelector(".badge");
    if (!badge) continue;
    const count = tab.badge ? tab.badge(state) : null;
    badge.hidden = !count;
    badge.querySelector(".badge-count").textContent = count ? String(count) : "";
    badge.querySelector(".badge-text").textContent = count ? tn("tab.badge", count) : "";
  }
}

// -- the header and the connection --------------------------------------------------------

function showConnection(kind, seconds, code = "") {
  state.connection = kind;
  const box = document.getElementById("connection");
  box.dataset.state = kind;
  const text = document.getElementById("connection-text");
  text.textContent = t(`connection.${kind}`, { seconds, code });
  document.getElementById("retry").hidden = kind === "connected" || kind === "connecting"
    || kind === "unauthorized";
}

function showWork() {
  const project = state.overview?.project;
  const heading = document.getElementById("work-title");
  heading.textContent = project?.title || t("app.title");
  document.title = pageTitle(project?.title);
  const notice = document.getElementById("work-notice");
  const text = projectNotice(project);
  if (notice.textContent !== text) notice.textContent = text;
  notice.hidden = text === "";
}

// -- the polling loop ---------------------------------------------------------------------

// The shared sources (overview, events) and the server itself must answer; a tab's own
// source that fails is that tab's failure (fetchSources in poller.js). Each answer is shown as
// it comes; the tab shown is drawn again only for what it shows: its own sources, the first
// answer of a shared one, or each of them when it is a live tab.
async function turn() {
  const shared = new Set(listSources().map(([key]) => key).filter((key) => !sourceTab(key)));
  await fetchSources(listSources(), api, state, shared, state.failures, shownTab, (key) => {
    const first = !answered.has(key);
    answered.add(key);
    if (state.connection === "connecting" && [...shared].every((one) => answered.has(one))) {
      showConnection("connected"); // without waiting for a slow source of the tab
    }
    if (shared.has(key)) showWork();
    renderBadges();
    const live = listTabs().find((tab) => tab.name === active)?.live;
    if (shared.has(key) ? first || live : sourceTab(key) === active) renderActive();
  });
  showConnection("connected");
}

// "Disconnected" only when the server gave no answer (in time); an error answer says its code;
// a fault of the page's own code (while drawing a tab) is said as the page's.
function failed(error, delay) {
  const kind = failureKind(error);
  if (kind === "unauthorized") {
    showConnection("unauthorized");
    return "stop";
  }
  showConnection(kind, Math.round(delay / 1000), error?.code ?? "");
  return "again";
}

const poller = createPoller({
  turn,
  onError: failed,
  isHidden: () => document.hidden,
  base: POLL_MS,
  max: MAX_POLL_MS,
});

function start() {
  translatePage();
  document.getElementById("page-volume")?.append(volumeControl()); // every tab's players
  buildTabs();
  let first = listTabs()[0].name;
  try {
    const kept = sessionStorage.getItem(TAB_STORAGE_KEY);
    if (kept && tabButtons.has(kept)) first = kept;
  } catch {
    // the first tab
  }
  select(first, false);
  // another tab asks to show this one, with what it should show first (state.focus.<name>)
  setTabOpener((name, focus) => {
    if (!tabButtons.has(name)) return;
    state.focus = { ...(state.focus ?? {}), [name]: focus };
    select(name, true);
  });
  document.getElementById("retry").addEventListener("click", () => poller.retry());
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) poller.pause();
    else poller.run();
  });
  // A new key is a new run of the server, which may serve a newer page than the one loaded
  // here: an old page on a new server shows states that are no longer true. Load the page
  // again; where the browser did not keep the key, go on with the page as it is.
  watchToken((kept) => {
    if (kept) {
      location.reload();
      return;
    }
    showConnection("connecting");
    poller.restart();
  });
  if (!initToken()) {
    showConnection("unauthorized");
    return;
  }
  poller.run();
}

start();
