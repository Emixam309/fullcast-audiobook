// The Music tab: the transitions waiting to be heard, the music of a volume's chapters, then
// the library of tracks.
//
// To listen: the open transition requests by track, one folder per track (transition.js:
// createFolder and renderTransitionItem, the Requests tab's rendering), answered here through
// the requests' API (drafts, then submission); k and r keep or refuse the item in focus. A
// draft saved from another page (the Requests tab) is taken as that tab takes one
// (answers.js: draftMark, remoteEntries), so an answer given there is never written over from
// here. A button starts `fullcast music record`, which files the answers submitted.
// Library: its counts, a text filter and quick filters (all, to hear, analyzed, with kept
// transitions), then one compact line per track (its label by the titles rule and its id in
// small, length, state of its analysis, transitions kept / refused / to hear again, uses, a
// button that plays it); a track with transitions to hear leads to its folder above in one
// click. With more than one collection (the folder that directly holds a track's file under a
// [[tracks]] entry of music/music.toml), a folder per collection, closed until opened, opened by
// a filter that finds something in it; its name is the server's (the titles rule), else
// "Collection N".
// A track is named by the label the server gives; a request's track without one takes the
// library's label, else its id.
// Volume (between the two, chosen at its head; the last volume read first): a folder per
// chapter, its head saying the state of its plan, its coverage and its warnings and errors
// (closed when the volume has many chapters); inside, its cues (the track by its label and id,
// where it starts in the mix, how it ends; a chapter of music/bookends.toml says which one it
// is and the state of its music), its extracts to hear again (a player made at the
// first click: the page's one volume) and "Remix this chapter". A volume past the owner's
// reading shows its counts only.

import { draftKey, draftMark, entriesFrom, payloadOf, remoteEntries, withEntry } from "./answers.js";
import { api, ApiError } from "./api.js";
import { createPlayer } from "./player.js";
import { format, refusalValues, t, tn } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, registerSource, registerTab, shownTab } from "./tabs.js";
import { answered, createFolder, renderTransitionItem, trackNode, transitionKeys } from "./transition.js";

registerSource("musicLibrary", (client) => client.get("/api/music/library"), { tab: "music" });
registerSource("musicToListen", async (client) => {
  await flushDrafts(); // what was typed since the last turn, before reading
  const seqs = {}; // where each block stood at the read (answers.js remoteEntries)
  for (const block of allBlocks()) seqs[block.id] = draftMark(block);
  const data = await client.get("/api/music/to-listen");
  return { ...data, seqs };
}, { tab: "music", flush: flushDrafts });

registerSource("musicVolume", (client, previous, state) => loadVolume(client, state.overview),
  { tab: "music" });

registerTab("music", render);

const QUICK = ["all", "to_hear", "analyzed", "kept"];
const OPEN_UP_TO = 4; // a volume of more chapters shows them closed

const chosenVolume = { name: null };
const chapterFolders = new Map(); // "vol:chapter" -> { folder, sign, ... }
let lastState = null;

let view = null;
const rows = new Map(); // track id -> its line in the library
const shelves = new Map(); // collection number (or "all") -> { folder or null, list }
const folders = new Map(); // track id -> { folder, blocks: Map(request id -> block) }
let quick = "all"; // the quick filter pressed
let keysInstalled = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function errorText(error) {
  const code = error instanceof ApiError ? error.code : "page_fault";
  const text = t(`error.${code}`);
  return text === `error.${code}` ? t("error.generic", { code }) : text;
}

// -- the library ---------------------------------------------------------------------------

function countsText(counts) {
  return [
    tn("music.count.tracks", counts.tracks ?? 0),
    tn("music.library.analyzed", counts.analyzed ?? 0),
    tn("music.library.degraded", counts.degraded ?? 0),
    tn("music.library.with_sheet", counts.with_sheet ?? 0),
    tn("music.library.sung", counts.sung ?? 0),
  ].join(t("music.transition.sep"));
}

function transitionsText(track) {
  const parts = [];
  if (track.kept) parts.push(tn("music.count.kept", track.kept));
  if (track.refused) parts.push(tn("music.count.refused", track.refused));
  if (track.to_relisten) parts.push(tn("music.library.to_relisten", track.to_relisten));
  if (track.uses) parts.push(tn("music.library.uses", track.uses));
  return parts.join(t("music.transition.sep"));
}

function buildRow(track) {
  const row = { node: element("li", "music-track"), track };
  row.name = element("span", "music-track-name");
  row.length = element("span", "music-track-length");
  row.analysis = element("span", "music-track-analysis");
  row.facts = element("span", "music-track-facts");
  row.hear = element("button", "action music-track-hear");
  row.hear.type = "button";
  row.hear.addEventListener("click", () => openFolder(row.track.id));
  row.slot = element("span", "music-track-sound");
  row.play = element("button", "action music-track-play", t("music.library.play"));
  row.play.type = "button";
  row.play.addEventListener("click", () => {
    // the player made at the first click: a long list does not hold a player per track
    const player = createPlayer({ url: row.track.url, label: t("music.library.player") });
    row.slot.replaceChildren(player.element);
    player.button.click();
  });
  row.slot.append(row.play);
  row.node.append(row.name, row.length, row.analysis, row.facts, row.hear, row.slot);
  return row;
}

function updateRow(row, track) {
  row.track = track;
  const name = trackNode(track);
  if (row.name.textContent !== name.textContent) row.name.replaceChildren(...name.childNodes);
  setText(row.length, track.seconds == null ? "" : format.duration(track.seconds));
  setText(row.analysis, t(`music.analysis.${track.analysis}`));
  row.analysis.dataset.state = track.analysis;
  setText(row.facts, transitionsText(track));
  setText(row.hear, tn("music.count.to_hear", track.to_listen ?? 0));
  row.hear.hidden = !track.to_listen;
  row.play.hidden = !track.url;
}

function matches(track, text) {
  if (quick === "to_hear" && !track.to_listen) return false;
  if (quick === "analyzed" && (track.analysis ?? "none") === "none") return false;
  if (quick === "kept" && !track.kept) return false;
  if (!text) return true;
  const wanted = text.toLowerCase();
  return String(track.label ?? "").toLowerCase().includes(wanted)
    || String(track.id).toLowerCase().includes(wanted);
}

function collectionTitle(library, number) {
  if (!number) return t("music.collection.rest");
  const found = (library.collections ?? []).find((item) => item.number === number);
  return found?.label || t("music.collection.numbered", { number: format.number(number) });
}

// The collections the tracks sit in, in their order (none last); null: a single one.
function collectionsOf(library) {
  const found = [...new Set((library.tracks ?? []).map((track) => track.collection ?? 0))];
  if (found.length < 2) return null;
  return found.sort((a, b) => (a === 0) - (b === 0) || a - b);
}

// The lists of the library, built again only when its collections change.
function layOut(library) {
  const numbers = collectionsOf(library);
  const sign = JSON.stringify(numbers?.map((n) => [n, collectionTitle(library, n)]) ?? null);
  if (sign === view.layout) return;
  view.layout = sign;
  rows.clear();
  shelves.clear();
  view.shelf.replaceChildren();
  for (const number of numbers ?? ["all"]) {
    const list = element("ul", "music-tracks");
    let folder = null;
    if (numbers) {
      folder = createFolder(null, collectionTitle(library, number));
      folder.root.classList.add("music-collection");
      folder.body.append(list);
      view.shelf.append(folder.root);
    } else view.shelf.append(list);
    shelves.set(number, { folder, list });
  }
}

// filtered: the owner changed a filter (folders open where it finds something, close when
// every filter is cleared); a turn of the loop leaves them as they are.
function renderLibrary(library, filtered = false) {
  setText(view.counts, countsText(library.counts ?? {}));
  layOut(library);
  const text = view.filter.value.trim();
  const active = Boolean(text) || quick !== "all";
  const seen = new Set();
  const tally = new Map(); // shelf -> [shown, total]
  for (const track of library.tracks ?? []) {
    seen.add(track.id);
    const key = shelves.has("all") ? "all" : (track.collection ?? 0);
    const shelf = shelves.get(key);
    let row = rows.get(track.id);
    if (!row) {
      row = buildRow(track);
      rows.set(track.id, row);
    }
    if (row.node.parentElement !== shelf.list) shelf.list.append(row.node);
    updateRow(row, track);
    row.node.hidden = !matches(track, text);
    const [shown, total] = tally.get(key) ?? [0, 0];
    tally.set(key, [shown + (row.node.hidden ? 0 : 1), total + 1]);
  }
  for (const [id, row] of rows) {
    if (!seen.has(id)) {
      row.node.remove();
      rows.delete(id);
    }
  }
  let shownAll = 0;
  for (const [key, shelf] of shelves) {
    const [shown, total] = tally.get(key) ?? [0, 0];
    shownAll += shown;
    shelf.list.hidden = !shown;
    if (!shelf.folder) continue;
    shelf.folder.setCountText(active ? t("music.collection.matching", {
      shown: format.number(shown), tracks_text: tn("music.count.tracks", total),
    }) : tn("music.count.tracks", total));
    shelf.folder.root.hidden = active && !shown;
    if (filtered) shelf.folder.root.open = active && shown > 0;
  }
  setText(view.none, (library.tracks ?? []).length && !shownAll ? t("music.library.no_match") : "");
  view.none.hidden = !view.none.textContent;
}

function pressQuick(name) {
  quick = name;
  for (const [key, button] of view.quickButtons) button.setAttribute("aria-pressed", String(key === quick));
  if (view.library) renderLibrary(view.library, true);
}

// -- the volume ----------------------------------------------------------------------------

function volumesOf(overview) {
  return (overview?.volumes ?? []).map((volume) => ({ name: volume.volume,
    restricted: volume.restricted === true }));
}

function pickVolume(overview) {
  const volumes = volumesOf(overview);
  if (!volumes.length) return null;
  if (chosenVolume.name && volumes.some((v) => v.name === chosenVolume.name)) return chosenVolume.name;
  const read = volumes.filter((v) => !v.restricted);
  chosenVolume.name = (read.length ? read[read.length - 1] : volumes[0]).name;
  return chosenVolume.name;
}

async function loadVolume(client, overview) {
  for (;;) {
    const volume = pickVolume(overview);
    if (!volume) return { volume: null };
    const data = await client.get(`/api/volumes/${volume}/music`);
    if (volume === chosenVolume.name) return data; // else another was chosen meanwhile
  }
}

function chapterHead(chapter) {
  const parts = chapter.bookend ? [t(`music.bookend.${chapter.bookend}`)] : [];
  parts.push(t(chapter.problem ? `music.problem.${chapter.problem}` : `music.plan.${chapter.plan}`));
  if (chapter.coverage != null) {
    parts.push(t("music.volume.coverage", { percent: format.number(Math.round(chapter.coverage * 100)) }));
  }
  if (chapter.errors) parts.push(tn("music.count.errors", chapter.errors));
  if (chapter.warnings) parts.push(tn("music.count.warnings", chapter.warnings));
  return parts.join(t("music.transition.sep"));
}

function cueLine(cue) {
  const node = element("li", "music-cue");
  node.append(trackNode({ id: cue.track, label: cue.label }),
    element("span", "music-cue-start", cue.start_s == null ? t("music.volume.no_start")
      : format.duration(cue.start_s)),
    element("span", "music-cue-end", t(`music.end.${cue.end}`)));
  return node;
}

function extractLine(extract) {
  const node = element("li", "music-extract");
  const slot = element("span", "music-track-sound");
  const play = element("button", "action music-extract-play", t("music.library.play"));
  play.type = "button";
  play.hidden = !extract.url;
  play.addEventListener("click", () => {
    const player = createPlayer({ url: extract.url, label: t("music.volume.extract_player",
      { name: extract.name }) });
    slot.replaceChildren(player.element);
    player.button.click();
  });
  slot.append(play);
  node.append(element("span", "music-extract-name", extract.name), slot);
  return node;
}

async function remix(volume, chapter, entry) {
  entry.remix.disabled = true;
  setText(entry.status, "");
  try {
    await api.post(`/api/volumes/${volume}/music/render`, { chapter });
    setText(entry.status, t("music.volume.render_started"));
  } catch (error) {
    const code = error instanceof ApiError ? error.code : "";
    if (code === "another_running") {
      setText(entry.status, t("music.volume.render_busy", refusalValues(error.data)));
    } else if (code === "already_running") setText(entry.status, t("music.volume.render_twice"));
    else setText(entry.status, errorText(error));
  }
  entry.remix.disabled = false;
}

// The body of a chapter's folder, made again only when what it shows changed.
function fillChapter(entry, volume, chapter) {
  const sign = JSON.stringify({ ...chapter, relisten: (chapter.relisten ?? []).map((e) => e.name) });
  if (entry.sign === sign) return;
  entry.sign = sign;
  const body = [];
  const cues = chapter.cues ?? [];
  if (chapter.problem) body.push(element("p", "hint", t("music.volume.bookend_problem")));
  if (chapter.plan === "none") body.push(element("p", "hint", t("music.volume.no_plan")));
  else if (chapter.plan === "silent") body.push(element("p", "hint", t("music.volume.silent")));
  else if (!cues.length && !chapter.problem) {
    body.push(element("p", "hint", t("music.volume.no_cue")));
  } else if (cues.length) {
    const list = element("ul", "music-cues");
    list.append(...cues.map(cueLine));
    body.push(list);
  }
  const extracts = chapter.relisten ?? [];
  if (extracts.length) {
    body.push(element("h4", "music-extracts-title", t("music.volume.extracts")));
    const list = element("ul", "music-extracts");
    list.append(...extracts.map(extractLine));
    body.push(list);
  }
  const actions = element("div", "music-record");
  entry.remix = element("button", "action", t("music.volume.render"));
  entry.remix.type = "button";
  entry.remix.disabled = ["none", "written", "silent"].includes(chapter.plan);
  entry.remix.addEventListener("click", () => remix(volume, chapter.chapter, entry));
  entry.status = element("p", "hint");
  entry.status.setAttribute("role", "status");
  actions.append(entry.remix, entry.status);
  body.push(actions);
  entry.folder.body.replaceChildren(...body);
}

function chaptersText(chapters, bookends) {
  const text = tn("music.count.chapters", chapters);
  return bookends ? t("music.count.with_bookends", { chapters_text: text,
    bookends_text: tn("music.count.bookends", bookends) }) : text;
}

function renderVolume(data) {
  const volumes = volumesOf(lastState?.overview);
  const options = volumes.map((v) => [v.name, v.restricted
    ? t("takes.volume_restricted", { volume: v.name }) : v.name]);
  const key = JSON.stringify(options);
  if (view.volumeSelect.dataset.key !== key) {
    view.volumeSelect.dataset.key = key;
    view.volumeSelect.replaceChildren(...options.map(([value, text]) => {
      const option = element("option", null, text);
      option.value = value;
      return option;
    }));
  }
  // what was chosen, even while its data is on its way
  const shown = chosenVolume.name ?? data?.volume;
  if (shown && view.volumeSelect.value !== shown) view.volumeSelect.value = shown;
  // the part shows only once a volume exists (no heading without content)
  const waiting = volumes.length > 0 && awaiting(lastState, "musicVolume");
  if (!data?.volume && !waiting) {
    view.volumeSection.remove();
    return;
  }
  if (view.volumeSection.parentElement !== view.root) {
    view.root.insertBefore(view.volumeSection, view.librarySection);
  }
  if (waiting) {
    setText(view.volumeCounts, t("follow.loading"));
    return;
  }
  if (data.volume !== shown) { // on its way, or it failed: never another volume's chapters
    setText(view.volumeCounts, view.volumeError.textContent ? "" : t("follow.loading"));
    view.volumeNote.hidden = true;
    view.chapters.replaceChildren();
    chapterFolders.clear();
    return;
  }
  setText(view.volumeError, "");
  view.volumeError.hidden = true;
  const restricted = data.restricted === true;
  view.volumeNote.hidden = !restricted;
  if (restricted) {
    setText(view.volumeCounts, [chaptersText(data.chapters ?? 0, data.bookends),
      tn("music.count.plans", data.plans ?? 0), tn("music.count.mixed", data.mixed ?? 0),
      tn("music.count.fresh", data.fresh ?? 0)].join(t("music.transition.sep")));
    view.chapters.replaceChildren();
    chapterFolders.clear();
    return;
  }
  const chapters = data.chapters ?? [];
  setText(view.volumeCounts, chapters.length ? [
    chaptersText(chapters.length, chapters.filter((c) => c.bookend).length),
    tn("music.count.plans", chapters.filter((c) => !c.bookend && c.plan !== "none").length),
    tn("music.count.mixed", chapters.filter((c) => c.plan === "rendered").length),
  ].join(t("music.transition.sep")) : t("music.volume.empty"));
  const seen = new Set();
  for (const chapter of chapters) {
    const id = `${data.volume}:${chapter.chapter}`;
    seen.add(id);
    let entry = chapterFolders.get(id);
    if (!entry) {
      const folder = createFolder(null, t("takes.chapter_name", { chapter: chapter.chapter }));
      folder.root.classList.add("music-chapter");
      folder.root.open = chapters.length <= OPEN_UP_TO;
      entry = { folder, sign: null };
      chapterFolders.set(id, entry);
    }
    if (entry.folder.root.parentElement !== view.chapters) view.chapters.append(entry.folder.root);
    entry.folder.root.dataset.state = chapter.plan;
    entry.folder.setCountText(chapterHead(chapter));
    fillChapter(entry, data.volume, chapter);
  }
  for (const [id, entry] of chapterFolders) {
    if (!seen.has(id)) {
      entry.folder.root.remove();
      chapterFolders.delete(id);
    }
  }
}

async function chooseVolume(name) {
  chosenVolume.name = name;
  if (!lastState) return;
  setText(view.volumeError, "");
  view.volumeError.hidden = true;
  renderVolume(lastState.musicVolume); // the chapters of the one before leave at once
  let failed = "";
  try {
    lastState.musicVolume = await loadVolume(api, lastState.overview);
  } catch (error) {
    failed = errorText(error);
  }
  if (!view || chosenVolume.name !== name) return; // the last one chosen says how it went
  setText(view.volumeError, failed);
  view.volumeError.hidden = !failed;
  renderVolume(lastState.musicVolume);
}

function buildVolume() {
  const section = element("section", "music-volume");
  section.append(element("h2", null, t("music.volume.title")));
  const row = element("div", "controls");
  const label = element("label", null, t("takes.volume"));
  view.volumeSelect = element("select");
  view.volumeSelect.id = "music-volume-pick";
  label.htmlFor = view.volumeSelect.id;
  view.volumeSelect.addEventListener("change", () => chooseVolume(view.volumeSelect.value));
  row.append(label, view.volumeSelect);
  view.volumeCounts = element("p", "music-counts");
  view.volumeNote = element("p", "hint", t("music.volume.restricted"));
  view.volumeNote.hidden = true;
  view.volumeError = element("p", "action-error");
  view.volumeError.setAttribute("role", "alert");
  view.volumeError.hidden = true;
  view.chapters = element("div", "music-chapters");
  section.append(row, view.volumeCounts, view.volumeNote, view.volumeError, view.chapters);
  view.volumeSection = section;
  return section;
}

// -- the transitions to hear ---------------------------------------------------------------

function libraryLabel(id) {
  return rows.get(id)?.track.label ?? id;
}

function openFolder(id) {
  const found = folders.get(id);
  if (!found) return;
  found.folder.root.open = true;
  found.folder.root.scrollIntoView?.({ block: "start" });
  const first = [...found.blocks.values()].flatMap((block) => [...block.nodes.values()])
    .find((node) => !answered(node.entry));
  first?.present();
}

function countFolder(found) {
  let done = 0;
  let total = 0;
  for (const block of found.blocks.values()) {
    for (const node of block.nodes.values()) {
      total += 1;
      done += answered(node.entry) ? 1 : 0;
    }
  }
  found.folder.setCount(done, total);
}

function allBlocks() {
  return [...folders.values()].flatMap((found) => [...found.blocks.values()]);
}

function lock(block) {
  block.locked = true;
  block.send.disabled = true;
  for (const node of block.nodes.values()) node.applyEntry(node.entry, true);
}

// The one write path of a block's draft: one request at a time, the last state wins.
async function save(block) {
  if (block.locked || block.done) return;
  if (block.saving) {
    block.again = true;
    return;
  }
  block.saving = true;
  block.writes += 1;
  block.again = false;
  block.dirty = false;
  try {
    const answer = await api.put(`/api/requests/${block.id}/draft`, payloadOf(block.items, block.entries));
    block.remoteKey = draftKey(answer?.draft);
    setText(block.error, "");
  } catch (error) {
    if (error instanceof ApiError && (error.status === 409 || error.status === 404)) {
      lock(block); // answered or gone elsewhere
      setText(block.error, t("requests.locked"));
    } else {
      block.dirty = true; // tried again at the next turn
      setText(block.error, errorText(error));
    }
  } finally {
    block.saving = false;
  }
  block.error.hidden = !block.error.textContent;
  if (block.again && !block.locked) await save(block);
}

async function flushDrafts() {
  for (const block of allBlocks()) {
    if (block.dirty && !block.saving) await save(block);
  }
}

async function submit(block) {
  block.send.disabled = true;
  try {
    await api.post(`/api/requests/${block.id}/submit`, payloadOf(block.items, block.entries));
    block.done = true;
    setText(block.status, t("music.listen.sent"));
    setText(block.error, "");
    for (const node of block.nodes.values()) node.applyEntry(node.entry, true);
  } catch (error) {
    block.send.disabled = false;
    setText(block.error, errorText(error));
  }
  block.error.hidden = !block.error.textContent;
}

// The owner changed an item's answer (now: save at once; false while a remark is typed, sent
// at the next turn).
function edit(block, itemId, next, now) {
  if (block.locked || block.done) return;
  block.entries = withEntry(block.entries, itemId, next);
  block.editSeq += 1;
  block.dirty = true;
  block.nodes.get(itemId).entry = next;
  countFolder(block.found);
  if (now) save(block);
}

function focusedField(block) {
  const active = document.activeElement;
  if (!active || !block.node.contains(active) || !active.dataset?.field) return null;
  return { item: active.dataset.item, field: active.dataset.field };
}

// The server's view of an open request: a draft saved from another page, when nothing of this
// page is pending (answers.js remoteEntries).
function updateBlock(block, request, seq) {
  if (block.locked || block.done) return;
  const remote = remoteEntries(block, block.items, request.draft, seq, focusedField(block));
  if (!remote) return;
  block.entries = remote.entries;
  block.remoteKey = remote.key;
  for (const [itemId, node] of block.nodes) {
    node.entry = block.entries[itemId];
    node.applyEntry(node.entry, false);
  }
}

function buildBlock(found, request) {
  const block = { id: request.id, items: request.items ?? [], nodes: new Map(), found,
    entries: entriesFrom(request.items, request.draft), remoteKey: draftKey(request.draft),
    editSeq: 0, writes: 0, dirty: false, saving: false, again: false, done: false, locked: false };
  block.node = element("div", "music-request");
  const list = [];
  for (const item of block.items) {
    const node = renderTransitionItem(item, block.entries[item.id],
      (next, now) => edit(block, item.id, next, now));
    node.entry = block.entries[item.id];
    node.dataset.item = item.id;
    block.nodes.set(item.id, node);
    list.push(node);
  }
  const footer = element("div", "request-footer");
  block.status = element("p", "hint");
  block.status.setAttribute("role", "status");
  block.error = element("p", "action-error");
  block.error.setAttribute("role", "alert");
  block.error.hidden = true;
  block.send = element("button", "action action-submit", t("requests.submit"));
  block.send.type = "button";
  block.send.addEventListener("click", () => submit(block));
  footer.append(block.status, block.error, block.send);
  block.node.append(...list, footer);
  return block;
}

function renderToListen(data) {
  const seen = new Set();
  let waiting = 0;
  for (const track of data.tracks ?? []) {
    seen.add(track.id);
    let found = folders.get(track.id);
    const label = track.label && track.label !== track.id ? track.label : libraryLabel(track.id);
    if (!found) {
      found = { folder: createFolder({ id: track.id, label }), blocks: new Map(), label };
      folders.set(track.id, found);
      view.folders.append(found.folder.root);
    } else if (found.label !== label) { // the library answered after the transitions
      found.label = label;
      found.folder.setTrack({ id: track.id, label });
    }
    const ids = new Set();
    for (const request of track.requests ?? []) {
      ids.add(request.id);
      const block = found.blocks.get(request.id);
      if (!block) {
        const made = buildBlock(found, request);
        found.blocks.set(request.id, made);
        found.folder.body.append(made.node);
      } else updateBlock(block, request, data.seqs?.[request.id]);
    }
    for (const [id, block] of found.blocks) {
      if (!ids.has(id) && !block.done) { // answered elsewhere: gone
        block.node.remove();
        found.blocks.delete(id);
      }
    }
    countFolder(found);
    for (const block of found.blocks.values()) {
      for (const node of block.nodes.values()) waiting += answered(node.entry) ? 0 : 1;
    }
  }
  for (const [id, found] of folders) {
    if (!seen.has(id) && ![...found.blocks.values()].some((block) => block.done)) {
      found.folder.root.remove();
      folders.delete(id);
    }
  }
  setText(view.waiting, folders.size ? t("music.folders.line", {
    tracks_text: tn("music.count.tracks", folders.size),
    transitions_text: tn("music.count.to_hear", waiting),
  }) : t("music.listen.none"));
}

// -- k and r -------------------------------------------------------------------------------

function points() {
  const found = [];
  for (const { blocks } of folders.values()) {
    for (const block of blocks.values()) {
      if (block.done || block.locked) continue;
      for (const node of block.nodes.values()) found.push({ block, node });
    }
  }
  return found;
}

function onKey(event) {
  if (shownTab() !== "music") return;
  const all = points();
  const here = all.findIndex(({ node }) => node.contains(event.target));
  if (here < 0) return;
  const { block, node } = all[here];
  transitionKeys(event, {
    entry: node.entry,
    onChange: (next, now) => {
      node.applyEntry(next, false);
      edit(block, node.dataset.item, next, now);
    },
    next: () => all[here + 1]?.node.present(),
  });
}

// -- the tab -------------------------------------------------------------------------------

async function recordAnswers() {
  view.record.disabled = true;
  setText(view.recordStatus, "");
  try {
    await api.post("/api/music/record");
    setText(view.recordStatus, t("music.record.started"));
  } catch (error) {
    const busy = error instanceof ApiError && error.code === "another_running";
    setText(view.recordStatus, busy
      ? t("music.record.busy", refusalValues(error.data)) : errorText(error));
  }
  view.record.disabled = false;
}

function buildView(panel) {
  view = {};
  const listen = element("section", "music-listen");
  listen.append(element("h2", null, t("music.listen.title")));
  view.waiting = element("p", "folders-line");
  view.folders = element("div", "music-folders");
  for (const found of folders.values()) view.folders.append(found.folder.root); // kept answers
  const record = element("div", "music-record");
  view.record = element("button", "action", t("music.record.button"));
  view.record.type = "button";
  view.record.addEventListener("click", recordAnswers);
  view.recordStatus = element("p", "hint");
  view.recordStatus.setAttribute("role", "status");
  record.append(view.record, view.recordStatus);
  listen.append(view.waiting, element("p", "hint", t("music.transition.how")), view.folders,
    record);

  const library = element("section", "music-library");
  library.append(element("h2", null, t("music.library.title")));
  view.counts = element("p", "music-counts");
  const tools = element("div", "music-toolbar");
  const search = element("label", "music-search");
  view.filter = element("input", "music-filter");
  view.filter.type = "search";
  view.filter.placeholder = t("music.library.filter");
  view.filter.addEventListener("input", () => {
    if (view.library) renderLibrary(view.library, true);
  });
  search.append(element("span", "music-search-label", t("music.library.search")), view.filter);
  const buttons = element("div", "music-quick");
  buttons.setAttribute("role", "group");
  buttons.setAttribute("aria-label", t("music.filter.label"));
  view.quickButtons = new Map();
  for (const name of QUICK) {
    const button = element("button", "music-quick-button", t(`music.filter.${name}`));
    button.type = "button";
    button.dataset.filter = name;
    button.setAttribute("aria-pressed", String(name === quick));
    button.addEventListener("click", () => pressQuick(name));
    view.quickButtons.set(name, button);
    buttons.append(button);
  }
  tools.append(search, buttons);
  view.shelf = element("div", "music-shelf");
  view.layout = undefined;
  view.none = element("p", "hint");
  view.none.hidden = true;
  library.append(view.counts, tools, view.shelf, view.none);

  view.root = element("div", "music-tab");
  chapterFolders.clear();
  buildVolume();
  view.librarySection = library;
  view.root.append(listen, library);
  panel.replaceChildren(view.root);
  rows.clear();
  shelves.clear();
  if (!keysInstalled) {
    document.addEventListener("keydown", onKey);
    keysInstalled = true;
  }
}

function render(panel, state) {
  const library = state.musicLibrary;
  const toListen = state.musicToListen;
  const volume = state.musicVolume;
  lastState = state;
  const planned = Array.isArray(volume?.chapters) ? volume.chapters.some((c) => c.plan !== "none")
    : Boolean(volume?.plans);
  const empty = !library?.tracks?.length && !toListen?.tracks?.length && !planned;
  if (empty) {
    // "no music" only once all three have answered; one that failed is said above the panel
    emptyState(panel, library && toListen && volume ? "empty.music" : null,
      ["musicLibrary", "musicToListen", "musicVolume"].some((key) => awaiting(state, key)),
      "music.loading");
    view = null;
    rows.clear();
    shelves.clear();
    folders.clear();
    chapterFolders.clear();
    return;
  }
  leaveEmptyState(panel);
  if (!view || !panel.contains(view.root)) buildView(panel);
  view.library = library ?? null;
  if (library) renderLibrary(library);
  else setText(view.counts, awaiting(state, "musicLibrary") ? t("follow.loading") : "");
  if (toListen) renderToListen(toListen);
  else setText(view.waiting, awaiting(state, "musicToListen") ? t("follow.loading") : "");
  renderVolume(volume);
}
