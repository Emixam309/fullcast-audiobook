// The registry of the page's views and of the data the polling loop fetches.
//
// A view module (static/<name>.js, imported by app.js) calls:
//   registerView("takes", render, { meta, actions, live })
//                                              render(panel, state): fill or update the panel
//                                              (emptyState / leaveEmptyState below)
//                                              meta(state): the words beside the page's title
//                                              actions(): what stands at the other end of the
//                                              page's head, the same node each time (a view of
//                                              the work: a volume's head has its own)
//                                              live: also rendered at each answer of a shared
//                                              source (else at the first one only)
//   registerSource("requests", fetch,         fetch(api, previous, state): the new value of
//                  { view: "requests", flush }) state.requests. view: the view it belongs to; it
//                                              is fetched only while that view is shown (its last
//                                              value is kept) and its failure is shown there. A
//                                              source with no view is shared: fetched on every
//                                              turn, and its failure fails the turn; those
//                                              marked first: true answer before a view's are
//                                              asked.
//                                              flush(): called on each turn while the view is
//                                              left, to save what was typed there
//                                              (fetchSources in poller.js holds these rules)
//   shownView(), shownVolume(),               the view shown, the volume, the chapter and the
//   shownChapter(), shownVoice()              voice (its id) its address names (null: none)
//   openView("voices", { volume, voice })     go to another view (its address: routes.js), with
//                                              what it should show first: kept in the page's
//                                              state as state.focus.voices, never in the address,
//                                              which holds the volume, the chapter and the
//                                              voice (focus.id) only
// render runs while its view is shown, at each answer of the view's sources, and when the view
// is opened: some of its data may not have answered yet (awaiting below: that part says it is
// loading, never that there is nothing). It updates the panel in place (a player that is playing
// must not be rebuilt).
//
// A volume's views keep one panel for all volumes: on another volume the shell forgets the data
// of their sources (app.js), but an answer asked for the volume left may still come in. A render
// shows its data only when it is of shownVolume().

import { t } from "./strings.js";

const views = [];
const sources = new Map();
let shown = { name: null, volume: null, chapter: null, voice: null };

export function registerView(name, render, options = {}) {
  const view = { name, render, meta: options.meta ?? null, actions: options.actions ?? null,
    live: options.live === true };
  const index = views.findIndex((item) => item.name === name);
  if (index >= 0) views[index] = view;
  else views.push(view);
}

export function registerSource(key, fetch, { view = null, flush = null, first = false } = {}) {
  sources.set(key, { fetch, view, flush, first });
}

// The view that shows a failure of source `key`, or null for a shared source.
export function sourceView(key) {
  return sources.get(key)?.view ?? null;
}

let opener = null;

// app.js says how a view is reached (it owns the address and the page's state).
export function setViewOpener(open) {
  opener = open;
}

export function openView(name, focus = null) {
  if (opener) opener(name, focus);
}

export function setShownView(name, { volume = null, chapter = null, voice = null } = {}) {
  shown = { name, volume, chapter, voice };
}

export function shownView() {
  return shown.name;
}

export function shownVolume() {
  return shown.volume;
}

export function shownChapter() {
  return shown.chapter;
}

export function shownVoice() {
  return shown.voice;
}

export function listViews() {
  return [...views];
}

// [key, fetch, { view, flush, first }] of each source, in the order registered.
export function listSources() {
  return [...sources].map(([key, { fetch, ...options }]) => [key, fetch, options]);
}

// The volumes of the work, in their order, as the overview names them.
export function volumesOf(overview) {
  return (overview?.volumes ?? []).map((volume) => ({ name: volume.volume,
    restricted: volume.restricted === true }));
}

// Whether source `key` is still to give its first answer. Not once it has failed: the page says
// so above the view, and nothing is said to be loading below (state.failures: app.js).
export function awaiting(state, key) {
  return (state?.[key] ?? null) === null && !state?.failures?.[key];
}

// The words of a view with nothing to show yet: what will appear there. A render that has
// real content to show calls leaveEmptyState(panel) first (or emptyState would believe the
// sentence is still there and never write it again). While `awaited` (its data has not
// answered): that it is loading (the string `loading`) instead. empty null: nothing is said
// (a failure is, above the view).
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
