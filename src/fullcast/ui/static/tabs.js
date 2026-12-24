// The registry of the page's tabs and of the data the polling loop fetches.
//
// A tab module (static/<name>.js, imported by app.js) calls:
//   registerTab("takes", render, { badge, live })
//                                              render(panel, state): fill or update the panel
//                                              (emptyState / leaveEmptyState below)
//                                              badge(state): a number shown on the tab, or null
//                                              live: also rendered at each answer of a shared
//                                              source (else at the first one only)
//   registerSource("requests", fetch,         fetch(api, previous, state): the new value of
//                  { tab: "requests", flush }) state.requests. tab: the tab it belongs to; it
//                                              is fetched only while that tab is shown (its last
//                                              value is kept) and its failure is shown there. A
//                                              source with no tab is shared: fetched on every
//                                              turn, and its failure fails the turn; those
//                                              marked first: true answer before a tab's are
//                                              asked.
//                                              flush(): called on each turn while the tab is
//                                              closed, to save what was typed there
//                                              (fetchSources in poller.js holds these rules)
//   shownTab()                                the name of the tab shown
//   openTab("voices", { voice, volume })      show another tab, with what it should show
//                                              first: kept in the page's state as
//                                              state.focus.voices (never in the address)
// The six tabs exist from the start with an empty state; registering a tab of the same name
// replaces its render and keeps its place. render runs while its tab is shown, at each answer
// of the tab's sources, and when the tab is opened: some of its data may not have answered yet
// (awaiting below: that part says it is loading, never that there is nothing). It updates the
// panel in place (a player that is playing must not be rebuilt).

import { t } from "./strings.js";

const tabs = [];
const sources = new Map();
let shown = null;

export function registerTab(name, render, options = {}) {
  const tab = { name, render, badge: options.badge ?? null, live: options.live === true };
  const index = tabs.findIndex((item) => item.name === name);
  if (index >= 0) tabs[index] = tab;
  else tabs.push(tab);
}

export function registerSource(key, fetch, { tab = null, flush = null, first = false } = {}) {
  sources.set(key, { fetch, tab, flush, first });
}

// The tab that shows a failure of source `key`, or null for a shared source.
export function sourceTab(key) {
  return sources.get(key)?.tab ?? null;
}

let opener = null;

// app.js says how a tab is shown (it owns the tab list and the page's state).
export function setTabOpener(open) {
  opener = open;
}

export function openTab(name, focus = null) {
  if (opener) opener(name, focus);
}

export function setShownTab(name) {
  shown = name;
}

export function shownTab() {
  return shown;
}

export function listTabs() {
  return [...tabs];
}

// [key, fetch, { tab, flush, first }] of each source, in the order registered.
export function listSources() {
  return [...sources].map(([key, { fetch, ...options }]) => [key, fetch, options]);
}

// Whether source `key` is still to give its first answer. Not once it has failed: the page says
// so above the panel, and nothing is said to be loading below (state.failures: app.js).
export function awaiting(state, key) {
  return (state?.[key] ?? null) === null && !state?.failures?.[key];
}

// The words of a tab with nothing to show yet: what will appear there. A render that has
// real content to show calls leaveEmptyState(panel) first (or emptyState would believe the
// sentence is still there and never write it again). While `awaited` (its data has not
// answered): that it is loading (the string `loading`) instead. empty null: nothing is said
// (a failure is, above the panel).
export function emptyState(panel, empty, awaited = false, loading = "follow.loading") {
  const key = (awaited ? loading : empty) ?? "none";
  if (panel.dataset.empty === key) return;
  const text = document.createElement("p");
  text.className = "empty";
  if (key !== "none") text.textContent = t(key);
  panel.replaceChildren(text);
  panel.dataset.empty = key;
}

// Clear the empty-state sentence, if the panel shows one; the panel is then the render's.
export function leaveEmptyState(panel) {
  if (!panel.dataset.empty) return;
  panel.replaceChildren();
  delete panel.dataset.empty;
}

for (const name of ["followup", "requests", "takes", "voices", "music", "guard"]) {
  registerTab(name, (panel) => emptyState(panel, `empty.${name}`));
}
