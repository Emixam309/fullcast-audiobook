// The Home view: what waits for the owner (requests, takes to listen to, transitions), the work
// under way with its buttons (volume_card.js), and one line per volume with its eight steps, its
// state and what is to be known of it (stages.js). Everything from the shared sources: no
// request of its own, however many volumes. Built once, updated in place.

import { setPill, stepMark } from "./components.js";
import { icon } from "./icons.js";
import { hashOf } from "./routes.js";
import { stagesOf, volumeState } from "./stages.js";
import { format, isCommonWork, refusalText, t, tn, volumeName } from "./strings.js";
import { leaveEmptyState, openView, registerView, volumesOf } from "./views.js";
import { awaitingCards, buildCommon, buildWork, element, setText, updateCommon,
  updateWork } from "./volume_card.js";

const STAGES = ["text", "annotation", "voices", "takes", "assembly", "music", "book", "library"];
const dotted = (parts) => parts.filter((part) => part).join(t("music.transition.sep"));

let page = null;

function heading(key, id) {
  const node = element("h2", null, t(key));
  node.id = id;
  return node;
}

// -- what waits ---------------------------------------------------------------------------

function buildWaiting(drawing) {
  const node = { root: element("div", "waiting card pad"), sign: element("span", "waiting-sign"),
    title: element("b", "waiting-title"), about: element("p", "hint"),
    button: element("button", "action small") };
  node.sign.append(icon(drawing));
  node.button.type = "button";
  node.button.addEventListener("click", () => node.open());
  const words = element("div");
  words.append(node.title, node.about, node.button);
  node.root.append(node.sign, words);
  return node;
}

// `state`: warn (an answer is awaited), none (optional, or not known yet), ok (nothing left).
function updateWaiting(node, state, title, about, action, open) {
  node.sign.dataset.state = state;
  setText(node.title, title);
  setText(node.about, about);
  setText(node.button, action);
  node.open = open;
}

function updateWaits(state) {
  const { requests, listen, transitions } = page.waits;
  const asked = state.overview?.requests;
  const open = asked?.answerable ?? 0;
  updateWaiting(requests, !asked ? "none" : open ? "warn" : "ok",
    !asked ? t("follow.loading") : open ? tn("count.requests_waiting", open)
      : t("home.requests.none"),
    !asked ? "" : open && asked.transitions ? tn("count.with_transitions", asked.transitions)
      : open ? t("home.requests.some") : t("home.requests.done"),
    open ? t("home.requests.open") : "", () => openView("requests"));
  requests.button.classList.toggle("action-submit", open > 0);

  const read = Object.values(state.volumes ?? {}).filter((card) => !card.restricted && card.listen);
  const known = read.filter((card) => card.listen.known === "known");
  const some = known.filter((card) => card.listen.count > 0);
  const total = some.reduce((sum, card) => sum + card.listen.count, 0);
  const most = some.reduce((best, card) => (best && best.listen.count >= card.listen.count
    ? best : card), null);
  const partly = !state.volumes || known.length < read.length;
  // some could not be counted, and nothing is still being counted
  const failed = Boolean(state.volumes) && partly
    && !read.some((card) => card.listen.known === "checking");
  // beside a work, the takes are not looked at: the count comes after it
  const pending = t(failed ? "home.listen.unknown"
    : state.overview?.at_work ? "home.listen.later" : "home.listen.checking");
  updateWaiting(listen, total || partly ? "none" : "ok",
    total ? tn("count.places_to_listen", total)
      : partly ? pending : t("home.listen.none"),
    total ? dotted([tn("count.in_volumes", some.length), t("home.listen.optional"),
      partly ? t(failed ? "home.listen.partly_unknown" : "home.listen.partly") : ""]) : partly ? "" : t("home.listen.done"),
    most ? t("home.listen.open", { volume: volumeName(most.volume) }) : "",
    () => openView("takes", { volume: most.volume, chapter: most.listen.chapter,
      list: "to-listen" }));

  const points = asked?.transitions ?? 0;
  updateWaiting(transitions, !asked ? "none" : points ? "warn" : "ok",
    !asked ? t("follow.loading") : points ? tn("music.count.to_hear", points)
      : t("home.transitions.none"),
    !asked ? "" : points ? t("home.transitions.some") : t("home.transitions.done"),
    points ? t("home.transitions.open") : "", () => openView("library"));
}

// -- the table of the volumes -------------------------------------------------------------

function buildTable() {
  const table = element("table", "volumes-table");
  table.setAttribute("aria-labelledby", "home-volumes");
  const row = element("tr");
  const column = (key, className) => {
    const cell = element("th", className, t(key));
    cell.scope = "col";
    row.append(cell);
  };
  column("home.column.volume");
  column("home.column.chapters", "number");
  column("home.column.length", "number");
  for (const key of STAGES) column(`stage.${key}`, "stage");
  column("home.column.state");
  const head = element("thead");
  head.append(row);
  const body = element("tbody");
  table.append(head, body);
  return { table, body };
}

function buildRow(name) {
  const node = { root: element("tr", "volume-row"), name: element("a", "volume-link", volumeName(name)),
    lock: element("span", "volume-lock"), chapters: element("td", "number"),
    length: element("td", "number"), stages: element("td"), state: element("td", "volume-state-cell"),
    pill: element("span"), note: element("span", "volume-note"), marks: [], key: null };
  const address = hashOf({ view: "summary", volume: name });
  node.name.setAttribute("href", address);
  const first = element("th");
  first.scope = "row";
  node.lock.append(icon("lock"), element("span", "visually-hidden", t("follow.restricted")));
  node.lock.title = t("follow.restricted");
  first.append(node.name, node.lock);
  node.marks = STAGES.map(() => element("td", "stage"));
  node.state.append(node.pill, node.note);
  node.root.append(first, node.chapters, node.length, ...node.marks, node.state);
  // the whole line opens the volume; its name is the link, for the keyboard
  node.root.addEventListener("click", (event) => {
    if (event.target === node.name || event.target?.closest?.("a")) return;
    openView("summary", { volume: name });
  });
  return node;
}

function updateRow(node, card, fact, atWork) {
  const { state, label, note, late } = volumeState(card, fact, atWork);
  node.root.classList.toggle("far", (card ?? fact)?.restricted === true);
  node.lock.hidden = (card ?? fact)?.restricted !== true;
  node.chapters.textContent = card?.exists?.chapters ? format.number(card.exists.chapters) : "";
  node.length.textContent = card?.book?.seconds ? format.length(card.book.seconds) : "";
  setPill(node.pill, state === "unknown" ? "none" : state, label);
  setText(node.note, note);
  node.note.classList.toggle("warning", late === true);
  const stages = card ? stagesOf(card) : [];
  const key = JSON.stringify(stages);
  if (node.key === key) return;
  node.key = key;
  node.marks.forEach((cell, index) => {
    const stage = stages[index];
    cell.replaceChildren(...(stage ? [stepMark(stage.state, stage.text)] : []));
  });
}

// -- the view -----------------------------------------------------------------------------

function buildPage(panel) {
  leaveEmptyState(panel);
  page = { root: element("div", "home"), rows: new Map(), work: new Map() };
  const waits = heading("home.waits", "home-waits");
  waits.append(element("small", "hint", t("home.waits.hint")));
  page.waits = { requests: buildWaiting("inbox"), listen: buildWaiting("ear"),
    transitions: buildWaiting("music") };
  const cards = element("div", "grid three");
  cards.append(...Object.values(page.waits).map((node) => node.root));

  page.working = element("div");
  page.common = buildCommon();
  page.elsewhere = element("p", "card pad hint work-elsewhere");
  page.idle = element("p", "card pad hint work-none", t("home.work.none"));

  page.title = heading("home.volumes", "home-volumes");
  page.legend = element("span", "legend");
  for (const state of ["ok", "run", "warn", "none", "checking", "unknown", "absent"]) {
    const one = element("span");
    const mark = stepMark(state, t(`stage.state.${state}`));
    mark.setAttribute("aria-hidden", "true"); // the word beside it says the same
    one.append(mark, element("span", null, t(`stage.state.${state}`)));
    page.legend.append(one);
  }
  page.titleRow = element("div", "title-row");
  page.titleRow.append(page.title, page.legend);
  page.table = buildTable();
  page.card = element("div", "card volumes-card");
  page.card.append(page.table.table);
  page.nothing = element("p", "empty", t("empty.home"));
  page.loading = element("p", "empty", t("follow.loading"));
  page.root.append(waits, cards, heading("home.work", "home-work"), page.working,
    page.common.root, page.elsewhere, page.idle, page.titleRow, page.nothing, page.loading,
    page.card);
  panel.replaceChildren(page.root);
}

function updateWorking(state) {
  const cards = Object.values(state.volumes ?? {}).filter((card) => card.at_work);
  const names = cards.map((card) => card.volume);
  for (const card of cards) {
    if (!page.work.has(card.volume)) {
      page.work.set(card.volume, buildWork(card.volume, { actions: true }));
    }
    updateWork(page.work.get(card.volume), card);
  }
  if (page.workShown !== names.join()) {
    page.workShown = names.join();
    page.working.replaceChildren(...names.map((name) => page.work.get(name).root));
  }
  updateCommon(page.common, state.overview);
  // at work without a card that says how far: just started, or its own state is not known
  const work = state.overview?.at_work;
  const told = !work || names.includes(work.volume)
    || (isCommonWork(work.volume) && !page.common.root.hidden);
  setText(page.elsewhere, told ? "" : refusalText("follow.start.busy", work));
  page.idle.hidden = Boolean(work) || names.length > 0 || !page.common.root.hidden
    || !state.overview;
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  updateWaits(state);
  updateWorking(state);
  const facts = new Map((state.overview?.volumes ?? []).map((fact) => [fact.volume, fact]));
  const names = state.volumes ? Object.keys(state.volumes) : volumesOf(state.overview)
    .map((one) => one.name);
  const key = names.join();
  for (const name of names) {
    if (!page.rows.has(name)) page.rows.set(name, buildRow(name));
    updateRow(page.rows.get(name), state.volumes?.[name] ?? null, facts.get(name),
      state.overview?.at_work?.volume === name);
  }
  if (page.listed !== key) {
    page.listed = key;
    page.table.body.replaceChildren(...names.map((name) => page.rows.get(name).root));
  }
  const waiting = awaitingCards(state);
  page.loading.hidden = !waiting;
  page.nothing.hidden = !state.volumes || names.length > 0;
  page.card.hidden = page.titleRow.hidden = names.length === 0;
  setText(page.title, tn("count.all_volumes", names.length));
}

function meta(state) {
  const facts = state.overview?.volumes;
  if (!facts) return "";
  const books = facts.filter((fact) => state.volumes?.[fact.volume]?.book?.made ?? fact.book_made);
  return dotted([tn("count.volumes", facts.length), tn("count.books", books.length),
    state.overview.at_work || state.overview.common_work ? t("home.meta.work") : ""]);
}

registerView("home", render, { live: true, meta });
