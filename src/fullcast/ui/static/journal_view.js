// The Journal view: the events of the work as they come, a heading per day; the engine's own
// lines left out, and runs of lines of one sort folded into one that opens in place, until every
// line is asked for. It only ever appends lines (the line of a stretch of tries or of a run is
// updated in place, never written again). What a line says and how lines fold is in journal.js.
//
// The list is the only thing that scrolls in the view (journal.css). It follows its newest line
// while the reader is there, and keeps the reader's place otherwise.

import { pill, setPill } from "./components.js";
import { createFold, dayOf, describe, describeFold, describeRun, entryState, eventState, foldAdd,
  isAtBottom, journalUpdate } from "./journal.js";
import { format, t, whereName } from "./strings.js";
import { awaiting, leaveEmptyState, registerView } from "./views.js";
import { buildCommon, element, setText, updateCommon } from "./volume_card.js";

const JOURNAL_LINES = 500;

let page = null;
let journalView = { epoch: 0, last: 0 };
let fold = createFold();
const foldLines = new Map(); // id -> the <li> of a line of the folded journal that may grow
let chip = null; // "Show every line", in the head of the page

function showAll() {
  return chip?.getAttribute("aria-pressed") === "true";
}

function chipOf() {
  if (chip) return chip;
  chip = element("button", "chip", t("follow.journal.all"));
  chip.type = "button";
  chip.title = t("follow.journal.all.title");
  chip.setAttribute("aria-pressed", "false");
  chip.addEventListener("click", () => {
    chip.setAttribute("aria-pressed", String(!showAll()));
    if (!page) return;
    showList();
    toEnd();
  });
  return chip;
}

// A list of lines: the day of its last heading, and how many lines it has.
function lineList() {
  return { node: element("ol", "journal-lines"), day: null, lines: 0 };
}

function buildPage(panel) {
  leaveEmptyState(panel);
  page = { atEnd: true, folded: lineList(), full: lineList() };
  page.root = element("section", "journal-section card");
  page.root.setAttribute("aria-labelledby", "page-title");
  page.box = element("div", "journal");
  page.box.tabIndex = 0;
  page.box.setAttribute("role", "group");
  page.box.setAttribute("aria-labelledby", "page-title");
  page.box.addEventListener("scroll", readPlace);
  page.empty = element("p", "empty", t("follow.journal.empty"));
  page.journalEarlier = element("p", "hint journal-earlier", t("follow.journal.earlier"));
  page.journalEarlier.hidden = true;
  page.box.append(page.journalEarlier, page.folded.node, page.full.node);
  page.root.append(page.empty, page.box);
  // a folder that holds music only has no Home: the job at work and its buttons are here
  page.common = buildCommon();
  setText(page.common.text, t("journal.music_job"));
  panel.replaceChildren(page.common.root, page.root);
}

function readPlace() {
  page.atEnd = isAtBottom(page.box);
}

function toEnd() {
  page.box.scrollTop = page.box.scrollHeight;
  page.atEnd = true;
}

// -- the lines -----------------------------------------------------------------------------

function setStamp(stamp, when) {
  stamp.textContent = format.clock(when);
  if (when) stamp.dateTime = when;
}

// An error and a warning differ by the colour of their pill only: the word is read.
function troubleWord(state) {
  return state === "bad" || state === "warn" ? t(`journal.state.${state}`) : "";
}

// The pill of a line: its volume, or the whole work (an event of no volume: answers filed), and
// beside it, read only, an error or a warning. In a work made of one book there is no volume to
// say: the pill then says the error or the warning itself, and another line has none.
function placeOf(volume, state) {
  const trouble = troubleWord(state);
  const where = volume ? whereName(volume) : t("common.where");
  return where || !trouble ? [where, trouble] : [t(`journal.pill.${state}`), ""];
}

function lineOf(when, volume, state, text, tag = "li") {
  const item = element(tag, "log");
  const stamp = element("time", "when");
  setStamp(stamp, when);
  const [where, trouble] = placeOf(volume, state);
  item.append(stamp, " ", pill(state, where, "where"), " ",
    element("span", "visually-hidden trouble", trouble), " ", text);
  return item;
}

function eventLine(event) {
  return lineOf(event.ts, event.volume, eventState(event),
    element("span", "line-text", describe(event, t, format)));
}

// A run opened near the bottom of the view: its lines come up, its own line staying in view
// (under the heading of the day).
function bringIn(item) {
  const { box } = page;
  const below = item.offsetTop + item.offsetHeight - box.scrollTop - box.clientHeight;
  const heading = item.parentElement.querySelector(".day")?.offsetHeight ?? 0;
  if (below > 0) box.scrollTop += Math.min(below, item.offsetTop - box.scrollTop - heading);
}

// The line of a run and, under it, its lines, shown once it is opened.
function runLine(run) {
  const item = element("li", "run");
  const open = element("button", "line-text run-open");
  open.type = "button";
  open.setAttribute("aria-expanded", "false");
  const lines = element("ol", "journal-lines run-lines");
  lines.hidden = true;
  open.addEventListener("click", () => {
    lines.hidden = !lines.hidden;
    open.setAttribute("aria-expanded", String(!lines.hidden));
    if (!lines.hidden) bringIn(item);
    readPlace(); // what was opened may still go below the view: it is not scrolled away
  });
  const head = lineOf(null, run.volume, "none", open, "div");
  head.classList.add("run-head");
  item.append(head, lines);
  return item;
}

function updateLine(item, entry) {
  const sentence = entry.type === "run" ? describeRun(entry, t, format)
    : describeFold(entry, t, format);
  const text = item.querySelector(".line-text");
  if (text.textContent !== sentence) text.textContent = sentence;
  const where = item.querySelector(".where");
  const state = entryState(entry);
  const [place, trouble] = placeOf(entry.volume, state);
  setPill(where, state, place);
  item.querySelector(".trouble").textContent = trouble;
  const last = entry.events?.[entry.events.length - 1];
  setStamp(item.querySelector(".when"), last ? last.ts : entry.ts);
  if (!last) return;
  const lines = item.querySelector(".run-lines");
  lines.append(...entry.events.slice(lines.childElementCount).map(eventLine));
}

function entryLine(entry) {
  if (entry.type === "event") return eventLine(entry.event);
  const item = entry.type === "run" ? runLine(entry)
    : lineOf(entry.ts, entry.volume, "none", element("span", "line-text"));
  if (entry.type === "tries") item.classList.add("tries");
  updateLine(item, entry);
  return item;
}

function addLine(list, when, item) {
  const day = dayOf(when);
  if (when && day !== list.day) {
    list.node.append(element("li", "day", format.day(when)));
    list.day = day;
  }
  list.node.append(item);
  list.lines += 1;
}

// The oldest lines past the bound, and the headings left without lines.
function trim(list, stick) {
  const { box } = page;
  while (list.lines > JOURNAL_LINES) {
    const before = box.scrollHeight;
    const [first, second] = list.node.children;
    if (!first.classList.contains("day")) {
      first.remove();
      list.lines -= 1;
    } else if (second.classList.contains("day")) {
      first.remove();
    } else {
      second.remove();
      list.lines -= 1;
    }
    if (!stick) box.scrollTop -= before - box.scrollHeight; // the line read stays in place
  }
}

// The list chosen; if it has no line, a sentence says why, instead of an empty box.
function showList() {
  const all = showAll();
  page.folded.node.hidden = all;
  page.full.node.hidden = !all;
  const empty = (all ? page.full : page.folded).lines === 0;
  let said = "follow.journal.empty";
  if (page.waiting) said = "follow.loading";
  else if (page.full.lines > 0) said = "follow.journal.quiet";
  if (page.empty.textContent !== t(said)) page.empty.textContent = t(said);
  page.empty.hidden = !empty;
  page.box.hidden = empty;
}

// -- the events ----------------------------------------------------------------------------

function clearLines() {
  for (const list of [page.folded, page.full]) {
    list.node.replaceChildren();
    list.day = null;
    list.lines = 0;
  }
  foldLines.clear();
}

function addEvents(events, stick) {
  for (const event of events) addLine(page.full, event.ts, eventLine(event));
  const folded = foldAdd(fold, events);
  for (const entry of folded.append) {
    const item = entryLine(entry);
    foldLines.set(entry.id, item);
    addLine(page.folded, entry.ts ?? entry.event.ts, item);
  }
  for (const entry of folded.update) {
    let item = foldLines.get(entry.id);
    if (!item?.isConnected) continue;
    if (entry.type === "run" && !item.classList.contains("run")) {
      const single = item; // the second line of its sort: the first one becomes a run
      item = runLine(entry);
      single.after(item);
      single.remove();
      foldLines.set(entry.id, item);
    }
    updateLine(item, entry);
  }
  trim(page.full, stick);
  trim(page.folded, stick);
  for (const [id, item] of foldLines) if (!item.isConnected) foldLines.delete(id);
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  updateCommon(page.common, state.overview?.project?.music_only === true ? state.overview : null);
  page.waiting = awaiting(state, "events");
  const update = journalUpdate(journalView, state.events ?? [], state.eventsLog?.epoch ?? 0);
  journalView = update.view;
  const stick = page.atEnd;
  if (update.clear || update.add.length) {
    const earlier = state.eventsLog?.earlier === true;
    if (update.clear) clearLines();
    if (update.clear || !fold.begun) {
      fold = createFold(earlier);
      fold.begun = true;
    }
    // the journal starts after the log's beginning (only its tail was read): said above it
    page.journalEarlier.hidden = !earlier;
    addEvents(update.add, stick);
  }
  showList(); // before the scroll: a hidden box does not scroll
  if (stick) toEnd(); // at each turn: the window may have changed its height
}

// Beside the title: when the last line was written.
function meta(state) {
  const last = state.events?.[state.events.length - 1];
  return last?.ts ? t("follow.journal.last", { time: format.moment(last.ts) }) : "";
}

registerView("journal", render, { live: true, meta, actions: chipOf });
