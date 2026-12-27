// The Home view: what waits for the owner (requests, voices to approve, transitions, productions
// that ended early; then, on a quiet line, the takes to listen to if they like), the work under way with its buttons (volume_card.js), and one line per volume with its eight steps, its
// state and what is to be known of it (stages.js). Everything from the shared sources: no
// request of its own, however many volumes. Built once, updated in place.

import { setPill, stepMark } from "./components.js";
import { icon } from "./icons.js";
import { hashOf } from "./routes.js";
import { endedEarly, stagesOf, volumeState } from "./stages.js";
import { format, isCommonWork, oneBook, refusalText, t, tn, volumeName, whereName } from "./strings.js";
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

// The volumes read whose `name` (voices, listen) is known, those of them with some, and whether
// the others are still being counted ("partly") or cannot be ("failed").
function countedIn(state, name, countOf) {
  const read = Object.values(state.volumes ?? {}).filter((card) => !card.restricted && card[name]);
  const known = read.filter((card) => card[name].known === "known");
  const some = known.filter((card) => countOf(card) > 0);
  const partly = !state.volumes || known.length < read.length;
  return { some, partly, total: some.reduce((sum, card) => sum + countOf(card), 0),
    failed: Boolean(state.volumes) && partly
      && !read.some((card) => card[name].known === "checking") };
}

// What is said of a count not whole yet: beside a work, the volumes are looked at after it.
function pendingText(state, failed) {
  return t(failed ? "home.listen.unknown"
    : state.overview?.at_work ? "home.listen.later" : "home.listen.checking");
}

const partlyText = ({ partly, failed }) => (partly
  ? t(failed ? "home.listen.partly_unknown" : "home.listen.partly") : "");

function updateWaits(state) {
  const { requests, voices, transitions, ended } = page.waits;
  const asked = state.overview?.requests;
  const open = asked?.answerable ?? 0;
  updateWaiting(requests, !asked ? "none" : open ? "warn" : "ok",
    !asked ? t("follow.loading") : open ? tn("count.requests_waiting", open)
      : t("home.requests.none"),
    !asked ? "" : open && asked.transitions ? tn("count.with_transitions", asked.transitions)
      : open ? t("home.requests.some") : t("home.requests.done"),
    open ? t("home.requests.open") : "", () => openView("requests"));
  requests.button.classList.toggle("action-submit", open > 0);

  const approve = countedIn(state, "voices", (card) => card.voices.to_approve ?? 0);
  const first = approve.some[0]?.volume;
  const refused = countedIn(state, "voices", (card) => card.voices.refused ?? 0).total;
  const refusedText = refused ? tn("count.voices_refused", refused) : "";
  updateWaiting(voices, approve.total ? "warn" : approve.partly ? "none" : "ok",
    approve.total ? tn("home.voices.count", approve.total)
      : approve.partly ? t("home.voices.title") : t("home.voices.none"),
    approve.total ? dotted([tn("count.in_volumes", approve.some.length), refusedText,
      partlyText(approve)])
      : dotted([approve.partly ? pendingText(state, approve.failed) : t("home.voices.done"),
        refusedText]),
    first ? t("home.voices.open", { volume: volumeName(first) }) : "",
    () => openView("voices", { volume: first, list: "to_approve" }));

  const points = asked?.transitions ?? 0;
  updateWaiting(transitions, !asked ? "none" : points ? "warn" : "ok",
    !asked ? t("follow.loading") : points ? tn("music.count.to_hear", points)
      : t("home.transitions.none"),
    !asked ? "" : points ? t("home.transitions.some") : t("home.transitions.done"),
    points ? t("home.transitions.open") : "", () => openView("library"));

  // a card only when there is one: a production that stopped or failed before its end
  const over = Object.values(state.volumes ?? {}).filter(endedEarly).map((card) => card.volume);
  ended.root.hidden = over.length === 0;
  if (over.length) {
    updateWaiting(ended, "warn", tn("home.ended.count", over.length),
      format.list(over.map(whereName).filter(Boolean)), t("home.ended.open", { volume: volumeName(over[0]) }),
      () => openView("summary", { volume: over[0] }));
  }

  updateListen(state);
}

// The takes flagged, of the whole work: one quiet line under what really waits, with the way to
// the first volume that has some. The counts are those of the volumes' Takes tabs.
function updateListen(state) {
  const listen = countedIn(state, "listen", (card) => card.listen.count);
  const first = listen.some[0];
  setText(page.listen.text, listen.total
    ? dotted([format.list([tn("count.takes_flagged", listen.total),
      tn("count.in_volumes", listen.some.length)].filter(Boolean)), t("home.listen.optional"), partlyText(listen)])
    : listen.partly ? dotted([t("home.listen.title"), pendingText(state, listen.failed)])
      : t("home.listen.none"));
  setText(page.listen.link, first
    ? t("home.listen.open", { volume: volumeName(first.volume) }) : "");
  page.listen.first = first && { volume: first.volume, chapter: first.listen.chapter };
  if (first) {
    page.listen.link.setAttribute("href", hashOf({ view: "takes", ...page.listen.first }));
  }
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
  page.waits = { requests: buildWaiting("inbox"), voices: buildWaiting("mic"),
    transitions: buildWaiting("music"), ended: buildWaiting("pause") };
  const cards = element("div", "grid three");
  cards.append(...Object.values(page.waits).map((node) => node.root));
  page.listen = { root: element("p", "waiting-takes hint"), text: element("span"),
    link: element("a", "waiting-link") };
  // a plain click also has the Takes tab show its list, whatever filter was chosen there
  page.listen.link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || !page.listen.first) return;
    event.preventDefault();
    openView("takes", { ...page.listen.first, list: "to-listen" });
  });
  page.listen.root.append(icon("ear"), page.listen.text, page.listen.link);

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
  page.root.append(waits, cards, page.listen.root, heading("home.work", "home-work"), page.working,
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
  const made = oneBook()
    ? facts.length ? [t(books.length ? "home.meta.book_made" : "home.meta.book_to_make")] : []
    : [tn("count.volumes", facts.length), tn("count.books", books.length)];
  return dotted([...made,
    state.overview.at_work || state.overview.common_work ? t("home.meta.work") : ""]);
}

registerView("home", render, { live: true, meta });
