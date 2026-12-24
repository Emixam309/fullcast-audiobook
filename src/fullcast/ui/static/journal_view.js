// The Journal view: the events of the work as they come, the engine's own lines folded until
// asked for. It only ever appends lines (a folded line of tries is updated in place, never
// written again). What a line says and how lines fold is in journal.js.

import { pill } from "./components.js";
import { createFold, describe, describeFold, foldAdd, isAtBottom, journalUpdate } from "./journal.js";
import { format, t, whereName } from "./strings.js";
import { awaiting, leaveEmptyState, registerView } from "./views.js";
import { element } from "./volume_card.js";

const JOURNAL_LINES = 500;

let page = null;
let journalView = { epoch: 0, last: 0 };
let fold = createFold();
const foldLines = new Map(); // id -> the <li> of a folded line, updated in place

function buildPage(panel) {
  leaveEmptyState(panel);
  page = {};
  const journal = element("section", "journal-section card");
  const journalTitle = element("h2", "visually-hidden", t("follow.journal.title"));
  journalTitle.id = "journal-title";
  journal.setAttribute("aria-labelledby", journalTitle.id);
  const toggle = element("label", "choice");
  page.showAll = element("input");
  page.showAll.type = "checkbox";
  page.showAll.addEventListener("change", () => {
    page.folded.hidden = page.showAll.checked;
    page.full.hidden = !page.showAll.checked;
    updateJournalEmpty();
    page.journalBox.scrollTop = page.journalBox.scrollHeight;
  });
  toggle.append(page.showAll, " ", t("follow.journal.all"));
  page.journalBox = element("div", "journal");
  page.journalBox.tabIndex = 0;
  page.journalBox.setAttribute("aria-labelledby", journalTitle.id);
  page.folded = element("ol", "journal-lines");
  page.full = element("ol", "journal-lines");
  page.full.hidden = true;
  page.journalEmpty = element("p", "empty", t("follow.journal.empty"));
  page.journalEarlier = element("p", "hint journal-earlier", t("follow.journal.earlier"));
  page.journalEarlier.hidden = true;
  page.journalBox.append(page.journalEarlier, page.folded, page.full);
  journal.append(journalTitle, toggle, page.journalEmpty, page.journalBox);

  page.root = journal;
  panel.replaceChildren(journal);
}

function lineOf(when, volume, text) {
  const item = element("li", "log");
  const stamp = element("time", "when", format.time(when));
  if (when) stamp.dateTime = when;
  item.append(stamp, " ", pill("none", whereName(volume), "where"), " ",
    element("span", "line-text", text));
  return item;
}

function updateFoldLine(entry) {
  const item = foldLines.get(entry.id);
  const text = item.querySelector(".line-text");
  const sentence = describeFold(entry, t, format);
  if (text.textContent !== sentence) text.textContent = sentence;
  const stamp = item.querySelector("time");
  stamp.textContent = format.time(entry.ts);
  if (entry.ts) stamp.dateTime = entry.ts;
}

function trim(list, box, stick) {
  while (list.childElementCount > JOURNAL_LINES) {
    const before = box.scrollHeight;
    list.firstElementChild.remove();
    if (!stick) box.scrollTop -= before - box.scrollHeight; // the line read stays in place
  }
}

// The list chosen has no line: a sentence says why, instead of an empty box.
function updateJournalEmpty() {
  const list = page.showAll.checked ? page.full : page.folded;
  const empty = list.childElementCount === 0;
  let said = "follow.journal.empty";
  if (page.journalWaiting) said = "follow.loading";
  else if (page.full.childElementCount > 0) said = "follow.journal.quiet";
  if (page.journalEmpty.textContent !== t(said)) page.journalEmpty.textContent = t(said);
  page.journalEmpty.hidden = !empty;
  page.journalBox.hidden = empty;
}

function updateJournal(state) {
  const box = page.journalBox;
  page.journalWaiting = awaiting(state, "events");
  updateJournalEmpty();
  const update = journalUpdate(journalView, state.events ?? [], state.eventsLog?.epoch ?? 0);
  journalView = update.view;
  if (!update.clear && update.add.length === 0) return;
  const stick = isAtBottom(box);
  const earlier = state.eventsLog?.earlier === true;
  if (update.clear || !fold.begun) {
    if (update.clear) {
      page.folded.replaceChildren();
      page.full.replaceChildren();
      foldLines.clear();
    }
    fold = createFold(earlier);
    fold.begun = true;
  }
  // the journal starts after the log's beginning (only its tail was read): said above it
  page.journalEarlier.hidden = !earlier;
  page.full.append(...update.add.map((event) =>
    lineOf(event.ts, event.volume, describe(event, t, format))));
  const folded = foldAdd(fold, update.add);
  for (const entry of folded.append) {
    if (entry.type === "event") {
      page.folded.append(lineOf(entry.event.ts, entry.volume, describe(entry.event, t, format)));
    } else {
      const item = lineOf(entry.ts, entry.volume, "");
      item.className = "log tries";
      foldLines.set(entry.id, item);
      page.folded.append(item);
      updateFoldLine(entry);
    }
  }
  for (const entry of folded.update) {
    if (foldLines.get(entry.id)?.isConnected) updateFoldLine(entry);
  }
  trim(page.full, box, stick);
  trim(page.folded, box, stick);
  updateJournalEmpty(); // before the scroll: a hidden box does not scroll
  if (stick) box.scrollTop = box.scrollHeight;
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  updateJournal(state);
}

registerView("journal", render, { live: true });
