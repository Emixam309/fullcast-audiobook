// The page's shell: the tabs (ARIA tab pattern), the one polling loop, the connection state.
// The tabs' own modules are imported here, after tabs.js and sources.js (the overview and the
// events, fetched first in each turn), and register themselves.

import { api, ApiError, initToken, watchToken } from "./api.js";
import { createPoller } from "./poller.js";
import { t, tn, translatePage } from "./strings.js";
import { listSources, listTabs, setShownTab, setTabOpener } from "./tabs.js";
import "./sources.js";
import "./follow.js";
import "./requests.js";
import "./takes.js";
import "./voices.js";
import "./guard.js";

const POLL_MS = 2000;
const MAX_POLL_MS = 30000;
const TAB_STORAGE_KEY = "fullcast.tab";

const state = { overview: null, events: [], eventsNext: null, connection: "connecting" };
let active = null;

// -- tabs ---------------------------------------------------------------------------------

const tabButtons = new Map();
const panels = new Map();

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
    main.append(panel);
    panels.set(tab.name, panel);
  }
}

function select(name, focus) {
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

function renderActive() {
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

function showConnection(kind, seconds) {
  state.connection = kind;
  const box = document.getElementById("connection");
  box.dataset.state = kind;
  const text = document.getElementById("connection-text");
  text.textContent = t(`connection.${kind}`, { seconds });
  document.getElementById("retry").hidden = kind !== "disconnected";
}

function showWork() {
  const title = state.overview?.project?.title;
  const heading = document.getElementById("work-title");
  heading.textContent = title || t("app.title");
  document.title = title ? `${title} \u2013 ${t("app.title")}` : t("app.title");
}

// -- the polling loop ---------------------------------------------------------------------

async function turn() {
  for (const [key, fetch] of listSources()) {
    state[key] = await fetch(api, state[key], state);
  }
  showConnection("connected");
  showWork();
  renderBadges();
  renderActive();
}

function failed(error, delay) {
  if (error instanceof ApiError && error.status === 401) {
    showConnection("unauthorized");
    return "stop";
  }
  showConnection("disconnected", Math.round(delay / 1000));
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
  watchToken(() => {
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
