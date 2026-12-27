// The page's shell: the view the address names (routes.js), the left column (rail.js), the head
// of the page and a volume's tabs (ARIA tab pattern), the one polling loop, the connection
// state. The views' own modules are imported here, after views.js and sources.js (what every
// view shares, fetched first in each turn), and register themselves.
//
// The address decides what is shown, and every way to a view goes through it: a link of the
// column, a tab, openView, the browser's Back and Forward. An address that names nothing, or a
// volume the work does not have, becomes Home; a volume past the owner's reading has its
// Summary only. A folder that holds music only has MUSIC_VIEWS (routes.js), and opens on Tracks.

import { api, ApiError, failureKind, initToken, watchToken } from "./api.js";
import { icon } from "./icons.js";
import { volumeControl } from "./player.js";
import { createPoller, fetchSources } from "./poller.js";
import { buildRail } from "./rail.js";
import { hashOf, HOME, MUSIC_VIEWS, parseRoute, VOLUME_VIEWS } from "./routes.js";
import { tabCount } from "./stages.js";
import { pageTitle, projectNotice, setOneBook, t, translatePage, volumeName } from "./strings.js";
import { listSources, listViews, setShownView, setViewOpener, shownView, sourceView,
  volumesOf } from "./views.js";
import { updateVolumeHead } from "./volume_head.js";
import "./sources.js";
import "./home.js";
import "./requests.js";
import "./guard.js";
import "./journal_view.js";
import "./library.js";
import "./media_voices.js";
import "./all_voices.js";
import "./bank.js";
import "./summary.js";
import "./takes.js";
import "./voices.js";
import "./music.js";

const POLL_MS = 2000;
const MAX_POLL_MS = 30000;

const state = { overview: null, volumes: null, events: null, eventsNext: null,
  connection: "connecting",
  failures: {} }; // what a view's source failed with in the last turn, by key (fetchSources)
let route = null; // the address shown: { view, volume, chapter, voice }
let volumeShown = null; // the last volume shown: its data stays while a view of the work is
let arriving = null; // the address openView asked for: its view then takes the focus
let rail = null;
let leaving = false; // the page is being loaded again: nothing more is asked
// "volume/view" -> the address last shown there: Takes and Music open again on their chapter,
// Voices on its voice
const places = new Map();
const answered = new Set(); // the sources that have answered since the page was opened

const part = (id) => document.getElementById(id);
// where the head of a volume says its state and offers its actions
const HEAD = { get pill() { return part("page-pill"); }, get meta() { return part("page-meta"); },
  get actions() { return part("page-actions"); }, get said() { return part("page-said"); } };

// -- the views -----------------------------------------------------------------------------

const tabButtons = new Map(); // a volume's views
const panels = new Map();
const failureBoxes = new Map(); // above each panel: why its data could not be brought up to date

function buildTab(name) {
  const button = document.createElement("button");
  button.type = "button";
  button.id = `tab-${name}`;
  button.className = "tab";
  button.setAttribute("role", "tab");
  button.setAttribute("aria-controls", `panel-${name}`);
  const label = document.createElement("span");
  label.textContent = t(`view.${name}`);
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
  button.addEventListener("click", () => goTab(name));
  button.addEventListener("keydown", onTabKey);
  return button;
}

function buildViews() {
  for (const { name } of listViews()) {
    const panel = document.createElement("section");
    panel.id = `panel-${name}`;
    panel.className = "panel";
    panel.hidden = true;
    const failure = document.createElement("p");
    failure.className = "view-failure";
    failure.setAttribute("role", "alert");
    failure.hidden = true;
    part("panels").append(failure, panel);
    panels.set(name, panel);
    failureBoxes.set(name, failure);
    panel.setAttribute("aria-labelledby", "page-title");
  }
  for (const name of VOLUME_VIEWS) {
    const button = buildTab(name);
    part("volume-tabs").append(button);
    tabButtons.set(name, button);
    const panel = panels.get(name);
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", button.id);
    panel.tabIndex = 0;
  }
}

const isRestricted = (volume) => volumesOf(state.overview)
  .find((one) => one.name === volume)?.restricted === true;

function onTabKey(event) {
  const names = [...tabButtons.keys()].filter((name) => !tabButtons.get(name).hidden);
  const here = names.indexOf(route.view);
  const moves = {
    ArrowRight: (here + 1) % names.length,
    ArrowLeft: (here - 1 + names.length) % names.length,
    Home: 0,
    End: names.length - 1,
  };
  if (!(event.key in moves)) return;
  event.preventDefault();
  const name = names[moves[event.key]];
  goTab(name);
  tabButtons.get(name).focus();
}

function errorText(error) {
  if (error instanceof ApiError && error.serverMessage) return error.serverMessage;
  const code = error instanceof ApiError ? error.code : "page_fault";
  const key = `error.${code}`;
  const text = t(key);
  return text === key ? t("error.generic", { code }) : text;
}

// A view's own source failed: said above its panel, its last data still shown below.
function renderFailures() {
  for (const [name, box] of failureBoxes) {
    const failed = Object.entries(state.failures).find(([key]) => sourceView(key) === name);
    const text = name === route.view && failed
      ? t("view.failed", { reason: errorText(failed[1]) }) : "";
    if (box.textContent !== text) box.textContent = text;
    box.hidden = text === "";
  }
}

function renderActive() {
  renderFailures();
  const view = listViews().find((item) => item.name === route.view);
  view?.render(panels.get(view.name), state);
  renderHead();
}

// The head of the page: what is shown, its words beside it, a volume's tabs with their counts.
function renderHead() {
  const { volume } = route;
  const title = volume ? volumeName(volume) : t(`view.${route.view}`);
  if (part("page-title").textContent !== title) part("page-title").textContent = title;
  updateVolumeHead(HEAD, state, volume);
  if (!volume) {
    const view = listViews().find((item) => item.name === route.view);
    const own = view?.meta?.(state) ?? "";
    if (part("page-meta").textContent !== own) part("page-meta").textContent = own;
    const actions = view?.actions?.() ?? null;
    const [there = null] = part("page-actions").children;
    if (there !== actions) part("page-actions").replaceChildren(...(actions ? [actions] : []));
  }
  part("volume-tabs").hidden = !volume;
  for (const [name, button] of tabButtons) {
    button.setAttribute("aria-selected", String(name === route.view));
    button.tabIndex = name === route.view ? 0 : -1;
    button.hidden = name !== "summary" && isRestricted(volume);
  }
  renderBadges();
  measureHead();
}

// The counts of a volume's tabs, from its card: right without opening any of them.
function renderBadges() {
  for (const [name, button] of tabButtons) {
    const badge = button.querySelector(".badge");
    const found = tabCount(name, state.volumes?.[route.volume]);
    badge.hidden = !found;
    badge.classList.toggle("quiet", found?.waits === false);
    badge.querySelector(".badge-count").textContent = found ? String(found.count) : "";
    badge.querySelector(".badge-text").textContent = found?.text ?? "";
  }
}

// What sticks under the head of the page (the heads of open folders) needs its height.
let headHeight = null;
function measureHead() {
  const height = part("page-head").offsetHeight;
  if (height === headHeight) return;
  headHeight = height;
  const { style } = part("main");
  style?.setProperty("--head", `${height}px`);
}

// -- the address ---------------------------------------------------------------------------

// What an address may show, of what is known of the work so far.
function allowed(wanted) {
  if (state.overview?.project?.music_only === true) {
    return MUSIC_VIEWS.includes(wanted?.view) ? wanted : { ...HOME, view: MUSIC_VIEWS[0] };
  }
  if (!wanted) return HOME;
  if (!wanted.volume || !state.overview) return wanted;
  if (!volumesOf(state.overview).some((one) => one.name === wanted.volume)) return HOME;
  if (wanted.view !== "summary" && isRestricted(wanted.volume)) {
    return { ...HOME, view: "summary", volume: wanted.volume };
  }
  return wanted;
}

// A tab of the volume shown: its address, then onAddress shows it, as for Back and Forward.
function goTab(view) {
  const { volume } = route;
  location.hash = hashOf(allowed(places.get(`${volume}/${view}`) ?? { ...HOME, view, volume }));
}

// The address as it is now, shown; one that cannot be shown is replaced by what is.
function onAddress() {
  if (leaving) return;
  const wanted = allowed(parseRoute(location.hash));
  const hash = hashOf(wanted);
  if (location.hash !== "" && location.hash !== hash) {
    history.replaceState(null, "", location.pathname + location.search + hash);
  }
  const focus = arriving === hash;
  arriving = null;
  if (route && hashOf(route) === hash && !focus) return;
  show(wanted, focus);
}

function show(wanted, focus) {
  const left = route;
  route = wanted;
  if (route.volume) places.set(`${route.volume}/${route.view}`, route);
  setShownView(route.view, route);
  const elsewhere = left?.view !== route.view || left?.volume !== route.volume;
  if (route.volume && route.volume !== volumeShown) {
    if (volumeShown) forgetVolume();
    volumeShown = route.volume;
  }
  for (const [name, panel] of panels) panel.hidden = name !== route.view;
  closeRail();
  if (elsewhere) part("main").scrollTop = 0; // before the render, which may go further down
  renderHead();
  if (focus) part("page-title").focus();
  renderActive();
  rail.update(state, route);
  // the opened view's data now, not at the next turn; what was typed in the one left is saved
  if (left) poller.soon();
}

// Another volume (never a view of the work: what was typed, open or playing in a volume is found
// again on coming back): nothing of the one left is shown, nor said to have failed, in its place.
function forgetVolume() {
  for (const [key] of listSources()) {
    if (!VOLUME_VIEWS.includes(sourceView(key))) continue;
    state[key] = null;
    delete state.failures[key];
  }
}

// openView (views.js): another view asks for this one. A volume's view without a volume is that
// of the volume shown, else of the last one read.
function openView(name, focus) {
  const read = volumesOf(state.overview).filter((one) => !one.restricted);
  const volume = VOLUME_VIEWS.includes(name)
    ? focus?.volume ?? route.volume ?? read[read.length - 1]?.name ?? null : null;
  if (VOLUME_VIEWS.includes(name) && !volume) return;
  const wanted = allowed({ view: name, volume, chapter: focus?.chapter ?? null,
    voice: focus?.id ?? null });
  state.focus = { ...(state.focus ?? {}), [name]: focus };
  if (focus?.quiet !== true) arriving = hashOf(wanted);
  if (focus?.replace === true) { // the same place, named right: nothing to go back to
    history.replaceState(null, "", location.pathname + location.search + hashOf(wanted));
  }
  if (hashOf(wanted) === location.hash) onAddress();
  else location.hash = hashOf(wanted);
}

// -- the header and the connection --------------------------------------------------------

function showConnection(kind, seconds, code = "") {
  state.connection = kind;
  part("connection").dataset.state = kind;
  part("connection-text").textContent = t(`connection.${kind}`, { seconds, code });
  part("retry").hidden = kind === "connected" || kind === "connecting" || kind === "unauthorized";
}

function showWork() {
  const project = state.overview?.project;
  part("work-title").textContent = project?.title || t("app.title");
  document.title = pageTitle(project?.title);
  const notice = part("work-notice");
  const text = projectNotice(project);
  if (notice.textContent !== text) notice.textContent = text;
  notice.hidden = text === "";
}

const THEME_ICONS = { auto: "auto", light: "sun", dark: "moon" };

function showTheme(choice) {
  const button = part("theme");
  button.replaceChildren(icon(THEME_ICONS[choice]));
  button.title = t(`theme.${choice}`);
  button.setAttribute("aria-label", t(`theme.${choice}`));
}

// In a narrow window the column is behind a button of the header (style.css).
function closeRail() {
  part("rail").classList.remove("open");
  part("menu").setAttribute("aria-expanded", "false");
}

function closeByEscape(event) {
  if (event.key !== "Escape" || !part("rail").classList.contains("open")) return;
  closeRail();
  part("menu").focus();
}

function buildHeader() {
  part("page-volume").append(volumeControl()); // every view's players
  const theme = globalThis.fullcastTheme;
  showTheme(theme.choice());
  part("theme").addEventListener("click", () => showTheme(theme.next()));
  part("menu").append(icon("menu"));
  part("rail").addEventListener("click", closeRail); // the entry of the view shown, too
  part("menu").addEventListener("click", () => {
    const open = !part("rail").classList.contains("open");
    part("rail").classList.toggle("open", open);
    part("menu").setAttribute("aria-expanded", String(open));
  });
  part("main").addEventListener("click", closeRail);
  part("rail").addEventListener("keydown", closeByEscape);
  part("menu").addEventListener("keydown", closeByEscape);
}

// The work turned out to be one book, or a series again (its second volume came): what was
// written in the other words is built again. Known at the first answer, before anything was
// typed or played.
function followWording() {
  if (!setOneBook(state.overview?.project?.one_book === true)) return;
  part("volume-tabs").setAttribute("aria-label", t("volume.tabs"));
  rail = buildRail(part("rail"));
  for (const panel of panels.values()) {
    panel.replaceChildren();
    delete panel.dataset.empty;
  }
  renderActive();
}

// -- the polling loop ---------------------------------------------------------------------

// The shared sources (overview, volumes, events) and the server itself must answer; a view's
// own source that fails is that view's failure (fetchSources in poller.js). Each answer is shown
// as it comes; the view shown is drawn again only for what it shows: its own sources, the first
// answer of a shared one, or each of them when it is a live view.
async function turn() {
  const shared = new Set(listSources().map(([key]) => key).filter((key) => !sourceView(key)));
  await fetchSources(listSources(), api, state, shared, state.failures, shownView, (key) => {
    const first = !answered.has(key);
    answered.add(key);
    if (state.connection === "connecting" && [...shared].every((one) => answered.has(one))) {
      showConnection("connected"); // without waiting for a slow source of the view
    }
    if (key === "overview") followWording();
    if (key === "overview") onAddress(); // a volume gone, or now past the reading: not asked
    if (shared.has(key)) {
      showWork();
      rail.update(state, route);
      renderHead();
    }
    const live = listViews().find((view) => view.name === route.view)?.live;
    if (shared.has(key) ? first || live : sourceView(key) === route.view) renderActive();
  });
  showConnection("connected");
}

// "Disconnected" only when the server gave no answer (in time); an error answer says its code;
// a fault of the page's own code (while drawing a view) is said as the page's.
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
  buildHeader();
  buildViews();
  rail = buildRail(part("rail"));
  const keyed = initToken(); // the key leaves the address, the view stays in it
  onAddress();
  setViewOpener(openView);
  part("retry").addEventListener("click", () => poller.retry());
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) poller.pause();
    else poller.run();
  });
  // A new key is a new run of the server, which may serve a newer page than the one loaded
  // here: an old page on a new server shows states that are no longer true. Load the page
  // again; where the browser did not keep the key, go on with the page as it is.
  watchToken((kept) => {
    if (kept) {
      leaving = true;
      location.reload();
      return;
    }
    showConnection("connecting");
    poller.restart();
  });
  addEventListener("hashchange", onAddress); // after watchToken: the key is out of the address
  addEventListener("resize", measureHead);
  if (!keyed) {
    showConnection("unauthorized");
    return;
  }
  poller.run();
}

start();
