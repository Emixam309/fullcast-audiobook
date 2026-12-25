// The Requests view: what the AI asks the owner to hear or decide, answered on the page.
//
// Open requests first, each a folder (transition.js createFolder: its title, or its track for
// a transition request; how many of its items have an answer, as a pill; its kind, its volume
// and its sounds, in small), closed but for the first one still waiting at the first showing,
// and kept open or closed as the page updates. In a folder, its items in the AI's own words (shown as text, never as HTML); a listening item has
// its variants as players under neutral names (A, B, C... in the server's order), the choices
// the item allows, the defects heard in each variant and a remark; a transition item is kept
// or refused (transition.js, k and r); a choice item has its facts as a small table and its
// sounds, when it has some, as players named by their labels, and its options side by side,
// "other" with a text, a remark; a voice request sends the owner to the Voices view. Then the
// requests answered or closed, in one folder closed until opened, each a folder too, read-only,
// with the key beside the answer of a blind item. Requests about volumes past the owner's
// reading are only counted. At the bottom, always in view, a bar says how many answers are
// ready, and its one button sends every answered open request its own button would send; the
// folder of one that fails is opened.
//
// Drafts. Each answer is kept in the page and saved through one write path, save(): a choice
// at once, a text when the field is left, and the text typed meanwhile in the next turn of the
// page's polling loop (the source below saves before it reads): the view runs no timer of its
// own. A draft saved from another page is taken at the next poll unless the owner has changed
// something since that poll began, and never into the field the owner is typing in. A request
// answered elsewhere turns read-only.

import { choose, chooseOther, draftKey, draftMark, entriesFrom, letter, markDefect, payloadOf,
  problemOf, problemsOf, remoteEntries, withEntry } from "./answers.js";
import { api, ApiError } from "./api.js";
import { keyLine, pill } from "./components.js";
import { createPlayer, installShortcuts, markGroup, shortcutHelp } from "./player.js";
import { format, t, tn, volumeInline, whereName } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, openView, registerSource, registerView,
  shownView } from "./views.js";
import { answered, createFolder, defectLabel, headLine, renderTransitionItem, trackText,
  transitionKeys } from "./transition.js";

const MAX_TEXT = 10000; // the store's limit for a remark or another answer
const DONE_STATES = { answered: "ok", unreadable: "warn" }; // the others: none

const blocks = new Map(); // id -> the block of an open request
const doneRows = new Map(); // id -> the folder of a request answered or closed
const shownAfter = new Map(); // id -> its full view once no longer open (fetched once)
let view = null; // the panel's fixed parts
let folderOpened = false; // the first request waiting was opened once: never again by itself
let sendingAll = false; // "send all" is at work

// -- the data ------------------------------------------------------------------------------

registerSource("requests", async (client) => {
  await flushDrafts(); // what was typed since the last turn, before reading
  const seqs = {}; // what each block was at the read: a draft read then is taken only if
  for (const [id, block] of blocks) seqs[id] = mark(block); // nothing was written since
  const data = await client.get("/api/requests");
  return { ...data, seqs };
}, { view: "requests", flush: flushDrafts });

registerView("requests", render, { meta });

document.addEventListener("visibilitychange", () => {
  if (document.hidden) flushDrafts();
});

// -- small builders -----------------------------------------------------------------------

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function errorText(error) {
  const code = error instanceof ApiError ? error.code : "unreachable";
  const key = `error.${code}`;
  const text = t(key);
  return text === key ? t("error.generic", { code }) : text;
}

function kindWord(kind) {
  if (kind === "transition") return t("music.transition.kind");
  const key = `requests.kind.${kind}`;
  const text = t(key);
  return text === key ? t("requests.kind.unknown") : text;
}

function metaLine(request) {
  const values = { kind: kindWord(request.kind), volume: whereName(request.volume),
    time: format.time(request.created_at) };
  return t(request.volume ? "requests.meta" : "requests.meta_novolume", values);
}

// What a request is about, in its folder's head: its kind, its volume, how many sounds.
function aboutLine(request) {
  const sounds = request.kind === "transition" ? 0
    : (request.items ?? []).reduce((sum, item) => sum + (item.variants?.length ?? 0), 0);
  return [kindWord(request.kind), request.volume ? whereName(request.volume) : "",
    sounds ? tn("count.sounds", sounds) : ""].filter(Boolean).join(t("music.transition.sep"));
}

function factsTable(facts) {
  const table = element("table", "facts-table");
  table.append(element("caption", "visually-hidden", t("requests.facts")));
  const head = element("tr");
  for (const key of ["requests.fact.label", "requests.fact.value"]) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    head.append(cell);
  }
  const thead = element("thead");
  thead.append(head);
  const body = element("tbody");
  for (const fact of facts) {
    const row = element("tr");
    const label = element("th", null, fact.label);
    label.scope = "row";
    row.append(label, element("td", null, fact.value));
    body.append(row);
  }
  table.append(thead, body);
  return table;
}

let uid = 0;
function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

function labelled(input, text, className = "check") {
  const label = element("label", className);
  label.append(input, element("span", null, text));
  return label;
}

function checkbox(type, name) {
  const input = document.createElement("input");
  input.type = type;
  if (name) input.name = name;
  return input;
}

// -- an open request ----------------------------------------------------------------------

function buildBlock(request) {
  const block = { id: request.id, request, entries: entriesFrom(request.items, request.draft),
    remoteKey: draftKey(request.draft), savedAt: request.draft?.saved_at ?? null, dirty: false,
    saving: false, again: false, editSeq: 0, writes: 0, locked: false, sending: false,
    items: new Map(), controls: [] };
  const root = element("article", "request-block");
  block.root = root;
  // a folder, closed until opened (render opens the first one waiting, once); a transition
  // request is named by its track
  const transition = request.kind === "transition";
  block.folder = createFolder(transition ? request.track ?? null : null, request.title);
  if (transition) root.classList.add("track-request");
  root.setAttribute("aria-label", (transition && trackText(request.track)) || request.title);
  root.append(block.folder.root);
  const body = block.folder.body;
  const about = element("span", "request-about", aboutLine(request));
  about.setAttribute("title", about.textContent); // whole, when cut to a line
  block.folder.marks.append(about);
  body.append(element("p", "hint", t("requests.asked", { time: format.time(request.created_at) })));

  if (!request.displayable) {
    body.append(element("p", null, t("requests.not_displayable")));
    return block;
  }
  if (request.kind === "voice") {
    const text = request.volume
      ? t("requests.voice.sentence", { voice: request.voice, volume: volumeInline(request.volume) })
      : t("requests.voice.sentence_novolume", { voice: request.voice });
    const button = element("button", "action", t("requests.voice.open"));
    button.type = "button";
    button.addEventListener("click", () => openView("voices",
      { voice: request.voice, volume: request.volume, request: request.id }));
    body.append(element("p", null, text), button);
    block.folder.setCountText(t("requests.to_answer"), "warn");
    return block;
  }
  if (request.blind) body.append(element("p", "hint", t("requests.blind")));
  if (request.kind === "transition" && request.items.length) {
    body.append(element("p", "hint", t("music.transition.how")));
  }
  for (const item of request.items) body.append(buildItem(block, item));

  const footer = element("div", "request-footer");
  block.status = element("p", "hint");
  block.status.setAttribute("role", "status");
  block.error = element("p", "action-error");
  block.error.setAttribute("role", "alert");
  block.error.hidden = true;
  block.submit = element("button", "action action-submit", t("requests.submit"));
  block.submit.type = "button";
  block.submit.addEventListener("click", () => askToSubmit(block));
  block.confirm = element("div", "confirm");
  block.confirm.hidden = true;
  const question = element("p", null, t("requests.confirm.text"));
  question.id = nextId("confirm");
  block.confirm.setAttribute("role", "group");
  block.confirm.setAttribute("aria-labelledby", question.id);
  block.yes = element("button", "action action-submit", t("requests.confirm.yes"));
  block.yes.type = "button";
  block.no = element("button", "action", t("requests.confirm.no"));
  block.no.type = "button";
  block.yes.addEventListener("click", () => submit(block));
  block.no.addEventListener("click", () => closeConfirm(block, true));
  block.confirm.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeConfirm(block, true);
    }
  });
  block.confirm.append(question, block.yes, block.no);
  footer.append(block.status, block.error, block.submit, block.confirm);
  body.append(footer);
  block.controls.push(block.submit, block.yes, block.no);
  showDraftState(block);
  countFolder(block);
  return block;
}

// Whether an item has an answer: a transition kept, refused or put off; another item put
// off, or holding what its submission needs (for an item without choices: a remark or a
// defect heard).
function itemAnswered(block, item, entry) {
  if (!entry) return false;
  if (block.request.kind === "transition") return answered(entry);
  if (entry.skipped) return true;
  if (item.select === "none") return Boolean(entry.remark.trim() || Object.keys(entry.defects).length);
  return !problemOf(item, entry);
}

// How many of a request's items still wait for an answer.
function waitingIn(block) {
  let done = 0;
  for (const [itemId, parts] of block.items) {
    done += itemAnswered(block, parts.item, block.entries[itemId]) ? 1 : 0;
  }
  return block.items.size - done;
}

// How many of its items have an answer, in its folder's head; a request of one item is to be
// answered, or ready to be sent.
function countFolder(block) {
  const total = block.items.size;
  if (!total) return;
  const done = total - waitingIn(block);
  if (total > 1) block.folder.setCount(done, total, "requests.folder.count");
  else block.folder.setCountText(t(done ? "requests.to_send" : "requests.to_answer"), done ? "ok" : "warn");
}

// Above the folders, when several tracks wait: "N tracks, M transitions without an answer yet".
function showTransitionsLine() {
  if (!view) return;
  const folders = [...blocks.values()]
    .filter((block) => block.request.kind === "transition" && block.items.size);
  const waiting = folders.reduce((sum, block) => sum + waitingIn(block), 0);
  const text = folders.length > 1 ? t("music.folders.line", {
    tracks_text: tn("music.count.tracks", folders.length),
    transitions_text: tn("music.count.unanswered", waiting),
  }) : "";
  if (view.transitions.textContent !== text) view.transitions.textContent = text;
  view.transitions.hidden = !text;
}

// A transition item: rendered by transition.js, its answer kept and saved like the others.
function buildTransitionItem(block, item) {
  const node = renderTransitionItem(item, block.entries[item.id],
    (next, now) => edit(block, item.id, () => next, now));
  const parts = { item, box: node, problem: node.problem, transition: node };
  block.controls.push(...node.controls);
  block.items.set(item.id, parts);
  return node;
}

function buildItem(block, item) {
  if (block.request.kind === "transition") return buildTransitionItem(block, item);
  const parts = { item, choices: new Map(), defects: new Map(), other: null, otherText: null };
  const box = element("fieldset", "request-item");
  box.append(element("legend", "item-question", item.question));
  if (item.facts?.length) box.append(factsTable(item.facts));
  if (item.not_blind) box.append(element("p", "warning", t("requests.not_blind")));
  const group = `${block.id}-${item.id}`;
  const kind = item.select === "several" ? "checkbox" : "radio";

  // a choice (it has options) may have sounds too: only played, under their labels
  const choice = Boolean(item.options);
  if (item.variants) {
    const list = element("div", "variants");
    const players = [];
    item.variants.forEach((variant, index) => {
      const name = choice ? variant.label : letter(index);
      const row = element("div", "variant");
      const player = createPlayer({ url: variant.url, name, label: t("requests.variant", { name }) });
      players.push(player);
      row.append(element("span", "variant-name", name), player.element);
      if (!choice && item.select !== "none") {
        const input = checkbox(kind, group);
        input.value = variant.media;
        input.addEventListener("change", () => edit(block, item.id,
          (entry) => choose(item, entry, variant.media, input.checked), true));
        parts.choices.set(variant.media, input);
        block.controls.push(input);
        row.append(labelled(input, t("requests.choose", { name })));
      }
      if (item.defects?.length) {
        const defects = element("fieldset", "defects");
        defects.append(element("legend", null, t("requests.defects_of", { name })));
        const boxes = new Map();
        for (const label of item.defects) {
          const input = checkbox("checkbox");
          input.addEventListener("change", () => edit(block, item.id,
            (entry) => markDefect(entry, variant.media, label, input.checked), true));
          boxes.set(label, input);
          block.controls.push(input);
          defects.append(labelled(input, label));
        }
        parts.defects.set(variant.media, boxes);
        row.append(defects);
      }
      list.append(row);
    });
    markGroup(list, players);
    box.append(list);
  }
  if (choice) {
    const options = element("div", "options");
    options.setAttribute("role", "group");
    options.setAttribute("aria-label", t("requests.choices"));
    for (const option of item.options) {
      const input = checkbox(kind, group);
      input.value = option.id;
      input.addEventListener("change", () => edit(block, item.id,
        (entry) => choose(item, entry, option.id, input.checked), true));
      parts.choices.set(option.id, input);
      block.controls.push(input);
      options.append(labelled(input, option.text, "option-card"));
    }
    if (item.other) {
      const input = checkbox(kind, group);
      input.addEventListener("change", () => edit(block, item.id,
        (entry) => chooseOther(item, entry, input.checked), true));
      const text = document.createElement("input");
      text.type = "text";
      text.className = "other-text";
      text.maxLength = MAX_TEXT;
      text.setAttribute("aria-label", t("requests.other_text"));
      text.addEventListener("input", () => edit(block, item.id,
        (entry) => ({ ...chooseOther(item, entry, true), other: text.value }), false));
      text.addEventListener("change", () => save(block));
      text.dataset.field = "other";
      text.dataset.item = item.id;
      const card = labelled(input, t("requests.other_answer"), "option-card");
      card.append(text);
      options.append(card);
      parts.other = input;
      parts.otherText = text;
      block.controls.push(input, text);
    }
    box.append(options);
  }

  const skip = checkbox("checkbox");
  skip.addEventListener("change", () => edit(block, item.id,
    (entry) => ({ ...entry, skipped: skip.checked }), true));
  parts.skip = skip;
  const remarkId = nextId("remark");
  const remarkLabel = element("label", "remark-label", t("requests.remark"));
  remarkLabel.htmlFor = remarkId;
  const remark = document.createElement("textarea");
  remark.id = remarkId;
  remark.className = "remark";
  remark.rows = 2;
  remark.maxLength = MAX_TEXT;
  remark.dataset.field = "remark";
  remark.dataset.item = item.id;
  remark.addEventListener("input", () => edit(block, item.id,
    (entry) => ({ ...entry, remark: remark.value }), false));
  remark.addEventListener("change", () => save(block));
  parts.remark = remark;
  parts.problem = element("p", "action-error");
  parts.problem.setAttribute("role", "alert");
  parts.problem.hidden = true;
  block.controls.push(skip, remark);
  box.append(labelled(skip, t("requests.skip")), remarkLabel, remark, parts.problem);
  parts.box = box;
  block.items.set(item.id, parts);
  applyEntry(block, item.id);
  return box;
}

// The form shows the entry; the text field the owner is in is left alone.
function applyEntry(block, itemId) {
  const parts = block.items.get(itemId);
  const entry = block.entries[itemId];
  if (!parts || !entry) return;
  if (parts.transition) {
    parts.transition.applyEntry(entry, block.locked);
    if (!problemOf(parts.item, entry)) parts.problem.hidden = true;
    return;
  }
  for (const [name, input] of parts.choices) {
    input.checked = entry.chosen.includes(name);
    input.disabled = block.locked || entry.skipped;
  }
  for (const [media, boxes] of parts.defects) {
    for (const [label, input] of boxes) {
      input.checked = (entry.defects[media] ?? []).includes(label);
      input.disabled = block.locked || entry.skipped;
    }
  }
  if (parts.other) {
    parts.other.checked = entry.otherOn;
    parts.other.disabled = block.locked || entry.skipped;
    if (document.activeElement !== parts.otherText) parts.otherText.value = entry.other;
    parts.otherText.disabled = block.locked || entry.skipped;
  }
  parts.skip.checked = entry.skipped;
  if (document.activeElement !== parts.remark) parts.remark.value = entry.remark;
  if (!problemOf(parts.item, entry)) parts.problem.hidden = true;
}

function edit(block, itemId, change, now) {
  if (block.locked) return;
  block.entries = withEntry(block.entries, itemId, change(block.entries[itemId]));
  block.editSeq += 1;
  block.dirty = true;
  applyEntry(block, itemId);
  showDraftState(block);
  countFolder(block);
  showTransitionsLine();
  view.sendSaid.textContent = ""; // the last "send all" is past
  view.sendSaid.hidden = true;
  showSendAll();
  if (now) save(block);
}

function showDraftState(block) {
  if (!block.status) return;
  let text;
  if (block.saving) text = t("requests.draft.saving");
  else if (block.dirty) text = t("requests.draft.pending");
  else if (block.savedAt) text = t("requests.draft.saved", { time: format.time(block.savedAt) });
  else text = t("requests.draft.none");
  if (block.status.textContent !== text) block.status.textContent = text;
}

function lock(block) {
  block.locked = true;
  for (const control of block.controls) control.disabled = true;
  block.error.textContent = t("requests.locked");
  block.error.hidden = false;
  showSendAll();
}

// The one write path of a draft: one request at a time per block, the last state wins.
async function save(block) {
  if (block.locked || !block.request.answerable || block.request.kind === "voice") return;
  if (block.saving) {
    block.again = true;
    return;
  }
  block.saving = true;
  block.writes += 1;
  block.again = false;
  block.dirty = false;
  showDraftState(block);
  try {
    const answer = await api.put(`/api/requests/${block.id}/draft`,
      payloadOf(block.request.items, block.entries));
    block.remoteKey = draftKey(answer.draft);
    block.savedAt = answer.draft?.saved_at ?? null;
    block.error.hidden = true;
  } catch (error) {
    if (error instanceof ApiError && (error.status === 409 || error.status === 404)) lock(block);
    else {
      block.dirty = true; // tried again at the next turn
      block.error.textContent = errorText(error);
      block.error.hidden = false;
    }
  } finally {
    block.saving = false;
    showDraftState(block);
  }
  if (block.again && !block.locked) await save(block);
}

async function flushDrafts() {
  for (const block of blocks.values()) {
    if (block.dirty && !block.saving) await save(block);
  }
}

// A block's edits and writes, and whether one was pending, when a read of the server began.
function mark(block) {
  return draftMark(block);
}

function focusedField(block) {
  const active = document.activeElement;
  if (!active || !block.root.contains(active) || !active.dataset?.field) return null;
  return { item: active.dataset.item, field: active.dataset.field };
}

// The server's view of an open request: a draft saved from another page is taken only when
// the owner changed nothing and this page wrote nothing since this turn's read began, and
// nothing was waiting to be written then (the read could hold a draft older than ours).
function updateBlock(block, request, seq) {
  block.request = request;
  if (block.locked || !request.displayable || request.kind === "voice") return;
  const remote = remoteEntries(block, request.items, request.draft, seq, focusedField(block));
  if (!remote) return;
  block.entries = remote.entries;
  block.remoteKey = remote.key;
  block.savedAt = request.draft?.saved_at ?? null;
  for (const itemId of block.items.keys()) applyEntry(block, itemId);
  showDraftState(block);
  countFolder(block);
}

// -- keys k and r: keep or refuse a transition ---------------------------------------------

// The transition items of the open requests, in the page's order.
function transitionPoints() {
  const points = [];
  for (const block of blocks.values()) {
    if (block.locked || !block.request.answerable || block.request.kind !== "transition") continue;
    for (const [itemId, parts] of block.items) points.push({ block, itemId, parts });
  }
  return points;
}

// Only the item that holds the focus, in the Requests view shown: a transition is answered
// only where the owner is listening to it. Then the next one.
function onTransitionKey(event) {
  if (shownView() !== "requests") return;
  const points = transitionPoints();
  const active = document.activeElement;
  const at = points.findIndex((point) => point.parts.box.contains(active));
  if (at < 0) return;
  const { block, itemId } = points[at];
  transitionKeys(event, { entry: block.entries[itemId],
    onChange: (next, now) => edit(block, itemId, () => next, now),
    next: () => points[at + 1]?.parts.box.present() });
}

// The shortcuts of the page with this tab's own: k and r act here only.
function transitionHelp(help) {
  const list = [...help.children].find((node) => node.tagName === "UL");
  list?.append(keyLine(element("li"), t("music.transition.keys")));
  return help;
}

let keysInstalled = false;
function installTransitionKeys() {
  if (keysInstalled) return;
  keysInstalled = true;
  document.addEventListener("keydown", onTransitionKey);
}

// -- submitting ---------------------------------------------------------------------------

function askToSubmit(block) {
  const problems = problemsOf(block.request.items, block.entries);
  let first = null;
  for (const [itemId, parts] of block.items) {
    const problem = problems[itemId];
    parts.problem.hidden = !problem;
    if (problem) {
      parts.problem.textContent = t(`requests.problem.${problem}`);
      first ??= parts;
    }
  }
  if (first) {
    block.error.textContent = t("requests.problems");
    block.error.hidden = false;
    (first.box.querySelector("input:not([disabled]), textarea") ?? first.box).focus();
    return;
  }
  block.error.hidden = true;
  block.submit.hidden = true;
  block.confirm.hidden = false;
  block.yes.focus();
}

function closeConfirm(block, focus) {
  block.confirm.hidden = true;
  block.submit.hidden = false;
  if (focus) block.submit.focus();
}

// The one way a request is sent, by its own button or with all the others: the row of the
// answered request, or null when it failed (the error is then in the request's footer).
async function send(block) {
  block.sending = true;
  block.submit.disabled = block.yes.disabled = block.no.disabled = true;
  block.status.textContent = t("requests.submitting");
  try {
    const answered = await api.post(`/api/requests/${block.id}/submit`,
      payloadOf(block.request.items, block.entries));
    block.locked = true;
    shownAfter.set(block.id, answered);
    blocks.delete(block.id);
    block.root.remove();
    const row = doneRow(answered, true);
    view.doneList.prepend(row.root);
    showDoneCount();
    view.done.root.open = true; // the answer and its key, shown at once
    showSendAll();
    return row;
  } catch (error) {
    block.sending = false;
    block.submit.disabled = block.yes.disabled = block.no.disabled = false;
    closeConfirm(block, false);
    block.error.textContent = errorText(error);
    block.error.hidden = false;
    if (error instanceof ApiError && (error.status === 409 || error.status === 404)) lock(block);
    showDraftState(block);
    return null;
  }
}

async function submit(block) {
  const row = await send(block);
  if (row) row.summary.focus();
  else block.submit.focus();
}

// -- sending all the answers ----------------------------------------------------------------

// Whether "send all" takes a request: nothing waits in it, and its own button would send it
// now without a complaint.
function ready(block) {
  return Boolean(block.submit) && !block.locked && block.request.answerable && !waitingIn(block)
    && !Object.keys(problemsOf(block.request.items, block.entries)).length;
}

// The bar at the bottom: how many answers are ready, in how many requests; how many requests
// stay; the button.
function showSendAll() {
  if (!view) return;
  const waiting = [...blocks.values()].filter(ready);
  const count = waiting.length;
  const left = blocks.size - count;
  const answers = waiting.reduce((sum, block) => sum + block.items.size, 0);
  const said = count ? t("requests.ready", { answers_text: tn("count.answers_ready", answers),
    requests_text: tn("count.in_requests", count) }) : t("requests.ready.none");
  if (view.sendReady.textContent !== said) view.sendReady.textContent = said;
  view.sendReady.hidden = !blocks.size;
  view.sendButton.hidden = !blocks.size;
  view.sendButton.disabled = sendingAll || !count;
  const stay = blocks.size && left ? tn("requests.send_all.left", left) : "";
  if (view.sendLeft.textContent !== stay) view.sendLeft.textContent = stay;
  view.sendLeft.hidden = !stay;
  view.sendRow.hidden = !blocks.size && view.sendSaid.hidden;
}

// Every ready request, one after the other; one that fails does not stop the others.
async function sendAll() {
  const queue = [...blocks.values()].filter(ready);
  sendingAll = true;
  view.sendSaid.hidden = true;
  showSendAll();
  let sent = 0;
  let failed = 0;
  for (const block of queue) {
    // sent, closed or changed since the click, or being sent by its own button
    if (blocks.get(block.id) !== block || block.sending || !ready(block)) continue;
    if (await send(block)) sent += 1;
    else {
      failed += 1;
      block.folder.root.open = true; // its error is seen
    }
  }
  sendingAll = false;
  const sentText = tn("count.answers_sent", sent);
  view.sendSaid.textContent = failed
    ? t("requests.send_all.failed", { sent_text: sentText,
      failed_text: tn("count.answers_failed", failed) })
    : sentText;
  view.sendSaid.hidden = false;
  showSendAll();
}

// -- read-only: an answered or closed request ---------------------------------------------

function answeredView(request) {
  const box = element("div", "request-answered");
  if (request.state === "unreadable") {
    box.append(element("p", null, t("requests.unreadable", { id: request.id })));
    return box;
  }
  box.append(element("p", "hint", metaLine(request)));
  if (!request.displayable) {
    box.append(element("p", null, t("requests.not_displayable")));
    return box;
  }
  const answer = request.answer ?? null;
  if (!answer) box.append(element("p", null, t("requests.answer.none")));
  else if (!answer.readable) box.append(element("p", null, t("requests.answer.unreadable")));
  else if (answer.submitted_at) {
    box.append(element("p", null, t("requests.answer.submitted", { time: format.time(answer.submitted_at) })));
  }
  if (request.kind === "voice") {
    const text = request.volume
      ? t("requests.voice.sentence", { voice: request.voice, volume: volumeInline(request.volume) })
      : t("requests.voice.sentence_novolume", { voice: request.voice });
    box.append(element("p", null, text));
    if (answer?.decision) box.append(element("p", null, t(`requests.decision.${answer.decision}`)));
  }
  for (const item of request.items ?? []) {
    const entry = answer?.items?.[item.id] ?? null;
    const section = element("section", "request-item");
    const question = request.kind === "transition" ? headLine(item.facts) || item.question
      : item.question;
    section.append(element("h4", "item-question", question));
    if (item.facts?.length) section.append(factsTable(item.facts));
    if (item.variants) {
      const list = element("ul", "variants");
      const players = [];
      item.variants.forEach((variant, index) => {
        const name = item.options ? variant.label : letter(index); // a choice is never blind
        const row = element("li", "variant");
        const player = createPlayer({ url: variant.url, name, label: t("requests.variant", { name }) });
        players.push(player);
        const tracks = request.kind === "transition" && item.tracks?.length
          ? item.tracks.map(trackText).join(t("music.transition.arrow")) : null;
        const said = [tracks ?? (item.options || variant.label === undefined ? name
          : t("requests.answer.key", { name, label: variant.label }))];
        if (entry?.chosen?.includes(variant.media)) said.push(t("requests.answer.chosen"));
        const heard = entry?.defects?.[variant.media] ?? [];
        const defects = request.kind === "transition" ? heard.map(defectLabel) : heard;
        if (defects.length) said.push(t("requests.answer.defects", { defects: format.list(defects) }));
        row.append(element("span", "variant-said", format.dashed(said)), player.element);
        list.append(row);
      });
      markGroup(list, players);
      section.append(list);
      const decided = entry?.chosen?.find((choice) => choice === "keep" || choice === "refuse");
      if (request.kind === "transition" && decided) {
        section.append(element("p", null, t(`music.transition.answer.${decided}`)));
      }
    }
    if (item.options) {
      const list = element("ul", "options-said");
      for (const option of item.options ?? []) {
        const chosen = entry?.chosen?.includes(option.id);
        const line = element("li", chosen ? "chosen" : null, option.text);
        if (chosen) line.append(format.dashed(["", t("requests.answer.chosen")]));
        list.append(line);
      }
      section.append(list);
      if (typeof entry?.other === "string") {
        section.append(element("p", null, t("requests.answer.own", { text: entry.other })));
      }
    }
    if (entry?.skipped) section.append(element("p", null, t("requests.answer.skipped")));
    else if (entry && !entry.chosen?.length && typeof entry.other !== "string" && item.select !== "none") {
      section.append(element("p", null, t("requests.answer.nothing")));
    }
    if (entry?.remark) section.append(element("p", "remark-said", t("requests.answer.remark", { text: entry.remark })));
    box.append(section);
  }
  return box;
}

function stateWord(state) {
  const key = `requests.state.${state}`;
  const text = t(key);
  return text === key ? state : text;
}

function doneTitle(request) {
  if (request.state === "unreadable") return t("requests.unreadable", { id: request.id });
  return request.kind === "transition" && request.track
    ? t("music.transition.title", { track: trackText(request.track) }) : request.title;
}

// Beside its title: answered, closed or unreadable, then when it was asked.
function showDoneState({ folder, request }) {
  folder.setCountText(stateWord(request.state), DONE_STATES[request.state] ?? "none");
  folder.marks.replaceChildren(...(request.created_at
    ? [element("span", "request-about", format.time(request.created_at))] : []));
}

function doneRow(request, open = false) {
  const row = { id: request.id, request, loaded: false };
  row.folder = createFolder(null, doneTitle(request));
  row.root = row.folder.root;
  row.summary = row.folder.summary;
  row.body = row.folder.body;
  showDoneState(row);
  row.root.addEventListener("toggle", () => {
    if (row.root.open) loadDone(row);
  });
  doneRows.set(request.id, row);
  if (open) {
    row.root.open = true;
    loadDone(row);
  }
  return row;
}

// How many requests are answered or closed: the title of their folder.
function showDoneCount() {
  const count = view.doneList.children.length;
  view.done.root.hidden = count === 0;
  view.done.setTitle(tn("count.requests_done", count));
}

async function loadDone(row) {
  if (row.loaded) return;
  const known = shownAfter.get(row.id);
  if (known) {
    row.loaded = true;
    row.body.replaceChildren(answeredView(known));
    return;
  }
  if (row.request.state === "unreadable") {
    row.loaded = true;
    row.body.replaceChildren(answeredView(row.request));
    return;
  }
  row.body.replaceChildren(element("p", "hint", t("requests.done.loading")));
  try {
    const full = await api.get(`/api/requests/${row.id}`);
    shownAfter.set(row.id, full);
    row.loaded = true;
    row.body.replaceChildren(answeredView(full));
  } catch (error) {
    const text = element("p", "action-error", errorText(error));
    text.setAttribute("role", "alert");
    row.body.replaceChildren(text);
  }
}

// -- the panel ----------------------------------------------------------------------------

function buildView(panel) {
  const parts = { panel };
  parts.hidden = element("p", "hint");
  parts.hidden.hidden = true;
  parts.openNone = element("div", "card pad");
  parts.openNone.append(pill("ok", t("requests.open.none")));
  parts.transitions = element("p", "folders-line");
  parts.transitions.hidden = true;
  parts.openList = element("div", "request-list");
  const sendRow = element("div", "send-all card pad");
  parts.sendRow = sendRow;
  parts.sendReady = element("b");
  parts.sendButton = element("button", "action action-submit", t("requests.send_all"));
  parts.sendButton.type = "button";
  parts.sendButton.hidden = true;
  parts.sendButton.addEventListener("click", sendAll);
  parts.sendLeft = element("p", "hint");
  parts.sendLeft.hidden = true;
  parts.sendSaid = element("p", "hint");
  parts.sendSaid.setAttribute("role", "status");
  parts.sendSaid.hidden = true;
  sendRow.append(parts.sendReady, parts.sendLeft, parts.sendSaid, parts.sendButton);
  parts.done = createFolder(null, "");
  parts.done.root.classList.add("done-requests");
  parts.doneList = parts.done.body;
  panel.replaceChildren(parts.hidden, parts.openNone, parts.transitions, parts.openList,
    parts.done.root, transitionHelp(shortcutHelp()), sendRow);
  return parts;
}

function render(panel, state) {
  const data = state.requests;
  if (!data) {
    emptyState(panel, null, awaiting(state, "requests"), "requests.loading");
    return;
  }
  const nothing = !data.open.length && !data.done.length && !data.hidden.count;
  if (nothing && !blocks.size) {
    emptyState(panel, "empty.requests");
    view = null;
    return;
  }
  leaveEmptyState(panel);
  if (!view || view.panel !== panel || !panel.contains(view.openList)) view = buildView(panel);
  installShortcuts();
  installTransitionKeys();

  const hidden = data.hidden ?? { count: 0, open: 0 };
  const hiddenText = hidden.count
    ? t(hidden.open ? "requests.hidden_waiting" : "requests.hidden_only", {
      hidden_text: tn("count.requests_hidden", hidden.count),
      waiting_text: tn("count.requests_hidden_open", hidden.open),
    })
    : "";
  if (view.hidden.textContent !== hiddenText) view.hidden.textContent = hiddenText;
  view.hidden.hidden = !hiddenText;

  // open requests: built once, updated in place, in the server's order
  const openIds = new Set();
  let previous = null;
  for (const request of data.open) {
    openIds.add(request.id);
    let block = blocks.get(request.id);
    if (!block) {
      block = buildBlock(request);
      blocks.set(request.id, block);
    } else updateBlock(block, request, data.seqs?.[request.id]);
    const wanted = previous ? previous.root.nextSibling : view.openList.firstChild;
    if (wanted !== block.root) {
      if (previous) previous.root.after(block.root);
      else view.openList.prepend(block.root);
    }
    previous = block;
  }
  for (const [id, block] of blocks) {
    if (!openIds.has(id)) {
      blocks.delete(id);
      block.root.remove();
    }
  }
  view.openNone.hidden = data.open.length > 0;
  showTransitionsLine();
  showSendAll();
  // at the first showing only: the first request with items still waiting opens by itself
  if (!folderOpened && blocks.size) {
    folderOpened = true;
    const first = [...blocks.values()].find((block) => waitingIn(block) > 0);
    if (first) first.folder.root.open = true;
  }

  // answered, closed or unreadable: a folder each, newest first, never rebuilt
  let after = null;
  for (const request of data.done) {
    let row = doneRows.get(request.id);
    if (!row) row = doneRow(request);
    else if (row.request.state !== request.state) {
      row.request = request;
      showDoneState(row);
    }
    const wanted = after ? after.root.nextSibling : view.doneList.firstChild;
    if (wanted !== row.root) {
      if (after) after.root.after(row.root);
      else view.doneList.prepend(row.root);
    }
    after = row;
  }
  const doneIds = new Set(data.done.map((request) => request.id));
  for (const [id, row] of doneRows) {
    if (!doneIds.has(id) && !shownAfter.has(id)) {
      doneRows.delete(id);
      row.root.remove();
    }
  }
  showDoneCount();
}

// Beside the page's title: how many wait, how many are answered or closed.
function meta(state) {
  const data = state.requests;
  if (!data) return "";
  return [data.open.length ? tn("count.requests_open", data.open.length) : "",
    data.done.length ? tn("count.requests_past", data.done.length) : ""].filter(Boolean)
    .join(t("music.transition.sep"));
}
