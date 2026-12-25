// The Music view of a volume (the address says which volume, and which chapter to open: views.js
// shownVolume, shownChapter): how much of it is mixed and under music, two filters, then a
// folder per chapter. Its head: the part covered, how many tracks, its errors and warnings, the
// state of its plan; the opening and the ending have a line of the same kind, marked as such.
//
// Inside, made when the folder is first opened:
// - the frieze: a block per track where it plays in the chapter, a line per splice, the time;
// - a row per track: its colour, from when to when, its name, how it is laid, a player for each
//   of its splices (the time in the chapter beside it), whether you kept its transitions;
// - what the check says, in sentences;
// - the extracts written with the mix, each said in words (a player at the first click: the
//   page's one volume), and "Remix this chapter".
// What the server cannot tell (a chapter not mixed, a plan changed since) is not shown. The
// tracks of the work and the transitions to hear are in library.js.

import { api, ApiError } from "./api.js";
import { pill, playButton } from "./components.js";
import { formatClock } from "./playback.js";
import { createPlayer } from "./player.js";
import { format, refusalValues, t, tn } from "./strings.js";
import { createFolder, spliceTimes, trackNode } from "./transition.js";
import { awaiting, openView, registerSource, registerView, shownChapter,
  shownVolume } from "./views.js";

registerSource("musicVolume", loadVolume, { view: "music" });

const OPEN_UP_TO = 4; // a volume of more chapters shows them closed
const FILTERS = ["all", "warned"];
const TONES = 8; // the colours of the frieze (music.css)
const AXIS_STEPS = [15, 30, 60, 120, 300, 420, 600, 900, 1200, 1800, 3600]; // seconds
const AXIS_PARTS = 5; // at most, the end aside

const chapterFolders = new Map(); // "vol:chapter" -> { folder, chapter, sign, players, ... }
let view = null;
let filter = "all";

// The music of the volume shown, never of the one left while it was fetched.
async function loadVolume(client) {
  for (;;) {
    const volume = shownVolume();
    if (!volume) return { volume: null };
    const data = await client.get(`/api/volumes/${volume}/music`);
    if (volume === shownVolume() || shownVolume() === null) return data;
  }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

// A value the style sheet draws from: a share from 0 to 1.
function vary(node, name, share) {
  const { style } = node;
  style?.setProperty(name, String(Math.min(Math.max(share, 0), 1)));
}

function errorText(error) {
  const code = error instanceof ApiError ? error.code : "page_fault";
  const text = t(`error.${code}`);
  return text === `error.${code}` ? t("error.generic", { code }) : text;
}

const joined = (parts) => parts.filter(Boolean).join(t("music.transition.sep"));
const percent = (share) => format.number(Math.round(share * 100));
const warned = (chapter) => chapter.warnings > 0 || chapter.errors > 0;

// -- the head of a chapter ------------------------------------------------------------------

// Made, or something to do: a plan not mixed yet is to see, as a mix out of date.
const PLAN_STATES = { rendered: "ok", written: "warn", checked: "warn", stale: "warn" };

function chapterFolder(chapter) {
  const number = t("takes.chapter_name", { chapter: chapter.chapter });
  const folder = createFolder(null, chapter.bookend ? t(`music.bookend.${chapter.bookend}`)
    : number);
  folder.root.classList.add("music-chapter");
  const [name, count, marks] = folder.summary.children;
  const cover = element("span", "music-cover");
  cover.setAttribute("aria-hidden", "true"); // the words beside it say the same
  folder.summary.append(name, cover, count, marks);
  if (chapter.bookend) name.setAttribute("title", joined([name.textContent, number]));
  return { folder, cover };
}

function updateHead({ folder, cover }, chapter) {
  const cues = chapter.cues ?? [];
  const covered = chapter.coverage == null ? "" : t("music.volume.coverage",
    { percent: percent(chapter.coverage) });
  // a bookend: its one track by its name
  folder.setCountText(joined(chapter.bookend ? [...cues.map((cue) => cue.label), covered]
    : [covered, cues.length ? tn("music.count.tracks", cues.length) : ""]));
  cover.hidden = Boolean(chapter.bookend) || !covered;
  vary(cover, "--share", chapter.coverage ?? 0);
  const marks = [];
  if (chapter.errors) marks.push(["bad", tn("music.count.errors", chapter.errors)]);
  if (chapter.warnings) marks.push(["warn", tn("music.count.warnings", chapter.warnings)]);
  if (chapter.bookend) marks.push(["none", t("music.volume.bookend")]);
  marks.push(chapter.problem ? ["warn", t(`music.problem.${chapter.problem}`)]
    : [PLAN_STATES[chapter.plan] ?? "none", t(`music.plan.${chapter.plan}`)]);
  const key = JSON.stringify(marks);
  if (folder.marks.dataset.key === key) return;
  folder.marks.dataset.key = key;
  folder.marks.replaceChildren(...marks.map(([state, text]) => pill(state, text)));
}

// -- the frieze -----------------------------------------------------------------------------

// The colour of each track, by its first place in the chapter.
function tonesOf(cues) {
  const order = [...new Set(cues.map((cue) => cue.track))];
  return cues.map((cue) => String(order.indexOf(cue.track) % TONES));
}

function spanText(cue) {
  return t("music.volume.span", { start: formatClock(cue.start_s), end: formatClock(cue.end_s) });
}

function axis(seconds) {
  const line = element("div", "music-axis");
  const step = AXIS_STEPS.find((one) => seconds / one <= AXIS_PARTS) ?? AXIS_STEPS.at(-1);
  // the last one leaves room for the end
  for (let at = 0; at < seconds - step / 2; at += step) {
    const mark = element("span", null, formatClock(at));
    vary(mark, "--at", at / seconds);
    line.append(mark);
  }
  line.append(element("span", "music-axis-end", formatClock(seconds)));
  return line;
}

function frieze(chapter, tones) {
  const length = chapter.seconds;
  const band = element("div", "music-frieze");
  const laid = chapter.cues.filter((cue) => cue.start_s != null && cue.end_s != null);
  band.setAttribute("role", "img");
  band.setAttribute("aria-label", t("music.volume.frieze", { length: formatClock(length),
    tracks_text: laid.map((cue) => t("music.volume.block", { track: cue.label,
      start: formatClock(cue.start_s), end: formatClock(cue.end_s) })).join(t("music.transition.sep")) }));
  chapter.cues.forEach((cue, index) => {
    if (!laid.includes(cue)) return;
    const block = element("span", "music-block");
    block.dataset.tone = tones[index];
    block.title = joined([cue.label, spanText(cue)]);
    vary(block, "--at", cue.start_s / length);
    vary(block, "--len", (cue.end_s - cue.start_s) / length);
    band.append(block);
  });
  for (const at of laid.flatMap((cue) => cue.splices ?? [])) {
    const line = element("span", "music-splice");
    vary(line, "--at", at / length);
    band.append(line);
  }
  const box = element("div", "music-time");
  box.append(band, axis(length));
  return box;
}

// -- a track of the chapter -----------------------------------------------------------------

const KEPT_STATES = { ok: "ok", to_verify: "warn", to_relisten: "warn", not_kept: "bad" };
const SPLICED = ["splice", "cross", "enter", "stop"]; // an extract on a transition

// How it is laid: whole or by its transitions, those it starts and stops by among them (each
// has its player below), a song, how it ends.
function manner(cue) {
  const taken = cue.taken ?? [];
  const kinds = [...new Set(taken)].map((kind) => t(`music.cue.kind.${kind}`)).join(", ");
  return joined([cue.sung ? t("music.cue.sung") : "", taken.length
    ? t("music.cue.kinds", { splices_text: tn("music.count.splices", taken.length), kinds })
    : cue.kept ? "" : t("music.cue.whole"), t(`music.end.${cue.end}`)]);
}

function extractPlayer(entry, extract, label) {
  const player = createPlayer({ url: extract.url, label, seconds: extract.seconds ?? NaN,
    marks: SPLICED.includes(extract.kind) ? [extract.mark_s] : null });
  entry.players.push(player);
  return player;
}

function spliceRow(entry, extract) {
  const row = element("div", "splice-row");
  const player = extractPlayer(entry, extract, t("music.volume.splice_player",
    { time: formatClock(extract.at_s), track: extract.label }));
  row.append(player.element,
    spliceTimes(player, [{ at: extract.mark_s, shown: extract.at_s }]));
  return row;
}

function cueRow(entry, cue, tone, extracts) {
  const node = element("li", "music-cue");
  const swatch = element("span", "music-swatch");
  swatch.dataset.tone = tone;
  const what = element("div", "music-cue-what");
  what.append(trackNode({ id: cue.track, label: cue.label }),
    element("p", "music-cue-manner", manner(cue)),
    ...extracts.map((extract) => spliceRow(entry, extract)));
  node.append(swatch, element("span", "music-cue-start", cue.start_s == null
    ? t("music.volume.no_start") : spanText(cue)), what);
  if (cue.kept) node.append(pill(KEPT_STATES[cue.kept], t(`music.kept.${cue.kept}`)));
  return node;
}

// -- what the check says --------------------------------------------------------------------

// What is true of a track wherever it is laid: said once, without its time.
const OF_TRACK = new Set(["vocals_unknown", "track_unknown", "track_length_unknown"]);

// A sentence per kind of finding, with the tracks it is about; the errors first.
function findingLines(chapter) {
  const cues = chapter.cues ?? [];
  const kinds = new Map(); // level and code -> the tracks
  for (const { level, code, cue } of chapter.findings ?? []) {
    const key = `${level} ${code}`;
    if (!kinds.has(key)) kinds.set(key, new Set());
    const about = cues[cue];
    if (about) kinds.get(key).add(about.start_s == null || OF_TRACK.has(code) ? about.label
      : t("music.volume.finding.track", { track: about.label, start: formatClock(about.start_s) }));
  }
  const lines = [...kinds].map(([kind, tracks]) => {
    const [level, code] = kind.split(" ");
    // those of an opening or an ending have their words in its head too
    const known = ["check", "problem"].map((kind) => `music.${kind}.${code}`)
      .find((key) => t(key) !== key);
    const text = known ? t(known) : t("music.volume.finding.unknown", { code });
    const line = element("li", null, tracks.size
      ? t("music.volume.finding", { text, tracks: [...tracks].join(", ") })
      : t("music.volume.finding.alone", { text }));
    line.dataset.level = level;
    return line;
  });
  if (chapter.errors && !lines.length) {
    lines.push(element("li", null, t("music.volume.finding.alone",
      { text: t("music.volume.unread") })));
    lines[0].dataset.level = "error";
  }
  return lines.sort((a, b) => (b.dataset.level === "error") - (a.dataset.level === "error"));
}

// -- the extracts ---------------------------------------------------------------------------

function extractLine(entry, extract, index) {
  const node = element("li", "music-extract");
  const name = extract.kind ? t(`music.extract.${extract.kind}`, { track: extract.label,
    time: formatClock(extract.at_s), number: format.number(index + 1) }) : extract.name;
  const slot = element("span", "music-track-sound");
  const play = playButton(t("music.library.play"), "music-extract-play");
  play.hidden = !extract.url;
  play.addEventListener("click", () => {
    const player = extractPlayer(entry, extract, t("music.volume.extract_player", { name }));
    slot.replaceChildren(player.element);
    player.button.click();
  });
  slot.append(play);
  const said = element("span", "music-extract-name", name);
  if (extract.kind) said.append(element("span", "track-id", extract.name));
  node.append(slot, said);
  return node;
}

// -- the body of a chapter ------------------------------------------------------------------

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

function listOf(className, items) {
  const list = element("ul", className);
  list.append(...items);
  return list;
}

function letGo(entry) {
  for (const player of entry.players) player.destroy();
  entry.players = [];
}

// Made again only when what it shows changed; the status of a remix stays.
function fillChapter(entry) {
  const { chapter, volume } = entry;
  const sign = JSON.stringify(chapter);
  if (entry.sign === sign) return;
  entry.sign = sign;
  letGo(entry);
  const body = [];
  const cues = chapter.cues ?? [];
  const extracts = chapter.relisten ?? [];
  if (chapter.problem) body.push(element("p", "hint", t("music.volume.bookend_problem")));
  if (chapter.plan === "none") body.push(element("p", "hint", t("music.volume.no_plan")));
  else if (chapter.plan === "silent") body.push(element("p", "hint", t("music.volume.silent")));
  else if (!cues.length && !chapter.problem && !chapter.errors) {
    body.push(element("p", "hint", t("music.volume.no_cue")));
  } else if (cues.length) {
    const tones = tonesOf(cues);
    if (chapter.seconds) body.push(frieze(chapter, tones));
    body.push(listOf("music-cues", cues.map((cue, index) => cueRow(entry, cue, tones[index],
      extracts.filter((e) => e.url && e.cue === index && SPLICED.includes(e.kind))))));
  }
  const findings = findingLines(chapter);
  if (findings.length) {
    body.push(element("h4", "music-part", t("music.volume.findings")),
      listOf("music-findings", findings));
  }
  if (extracts.length) {
    body.push(element("h4", "music-part", t("music.volume.extracts")),
      listOf("music-extracts", extracts.map((one, index) => extractLine(entry, one, index))));
  }
  const actions = element("div", "music-record");
  entry.remix = element("button", "action", t("music.volume.render"));
  entry.remix.type = "button";
  entry.remix.disabled = ["none", "written", "silent"].includes(chapter.plan);
  entry.remix.addEventListener("click", () => remix(volume, chapter.chapter, entry));
  const said = entry.status?.textContent ?? "";
  entry.status = element("p", "hint", said);
  entry.status.setAttribute("role", "status");
  actions.append(entry.remix, entry.status);
  body.push(actions);
  entry.folder.body.replaceChildren(...body);
}

// The folder opened or closed by the owner: the address names the last one opened.
function pressed(entry) {
  const { chapter, volume } = entry;
  const opening = !entry.folder.root.open; // it changes after the click
  if (opening) fillChapter(entry);
  else if (shownChapter() !== chapter.chapter) return;
  view.named = opening ? `${volume}:${chapter.chapter}` : null;
  openView("music", { volume, chapter: opening ? chapter.chapter : null, quiet: true,
    replace: true });
}

function newEntry(volume, chapter, open) {
  const entry = { ...chapterFolder(chapter), volume, chapter, sign: null, players: [],
    remix: null, status: null };
  entry.folder.root.open = open;
  entry.folder.summary.addEventListener("click", () => pressed(entry));
  entry.folder.root.addEventListener("toggle", () => {
    if (entry.folder.root.open) fillChapter(entry);
  });
  return entry;
}

// -- the volume -----------------------------------------------------------------------------

function countsText(chapters, card) {
  const bookends = chapters.filter((chapter) => chapter.bookend).length;
  const text = tn("music.count.chapters", chapters.length);
  const withMusic = card?.exists?.to_mix; // as the tab's badge
  const coverage = card?.music?.coverage;
  return [
    bookends ? t("music.count.with_bookends", { chapters_text: text,
      bookends_text: tn("music.count.bookends", bookends) }) : text,
    typeof withMusic === "number" ? tn("music.count.with_music", withMusic) : "",
    tn("music.count.plans", chapters.filter((c) => !c.bookend && c.plan !== "none").length),
    tn("music.count.mixed", chapters.filter((c) => c.plan === "rendered").length),
    typeof coverage === "number" ? t("music.volume.covered", { percent: percent(coverage) }) : "",
  ];
}

function clearChapters() {
  for (const entry of chapterFolders.values()) letGo(entry);
  view.chapters.replaceChildren();
  chapterFolders.clear();
  view.filters.hidden = view.none.hidden = true;
  view.named = null;
  filter = "all";
}

function applyFilter() {
  const all = [...chapterFolders.values()];
  const count = all.filter((entry) => warned(entry.chapter)).length;
  for (const entry of all) {
    entry.folder.root.hidden = filter === "warned" && !warned(entry.chapter);
  }
  for (const [name, chip] of view.chips) chip.setAttribute("aria-pressed", String(name === filter));
  setText(view.chips.get("warned"), t("music.volume.filter.warned",
    { number: format.number(count) }));
  view.filters.hidden = all.length === 0;
  view.none.hidden = filter !== "warned" || count > 0;
}

// The chapter the address names, opened and brought into view once; one the volume does not
// have is taken off the address.
function openNamed(volume) {
  const chapter = shownChapter();
  const id = chapter === null ? null : `${volume}:${chapter}`;
  if (view.named === id) return;
  view.named = id;
  if (id === null) return;
  const entry = chapterFolders.get(id);
  if (!entry) {
    openView("music", { volume, quiet: true, replace: true });
    return;
  }
  if (entry.folder.root.hidden) {
    filter = "all";
    applyFilter();
  }
  entry.folder.root.open = true;
  fillChapter(entry);
  entry.folder.root.scrollIntoView?.({ block: "start" });
}

function renderVolume(data, card) {
  const { chapters, volume } = data;
  const [first, ...others] = chapters.length ? countsText(chapters, card) : [t("music.volume.empty")];
  setText(view.first, first);
  setText(view.others, others.filter(Boolean).map((text) => t("music.transition.sep") + text)
    .join(""));
  const seen = new Set();
  for (const chapter of chapters) {
    const id = `${volume}:${chapter.chapter}`;
    seen.add(id);
    let entry = chapterFolders.get(id);
    if (!entry) {
      entry = newEntry(volume, chapter, chapters.length <= OPEN_UP_TO);
      chapterFolders.set(id, entry);
    }
    entry.chapter = chapter;
    const { root } = entry.folder;
    if (root.parentElement !== view.chapters) view.chapters.append(root);
    root.dataset.state = chapter.plan;
    updateHead(entry, chapter);
    if (root.open) fillChapter(entry);
  }
  for (const [id, entry] of chapterFolders) {
    if (!seen.has(id)) {
      letGo(entry);
      entry.folder.root.remove();
      chapterFolders.delete(id);
    }
  }
  applyFilter();
  openNamed(volume);
}

function buildView(panel) {
  view = { root: element("section", "music-volume"), named: null };
  view.root.setAttribute("aria-label", t("music.volume.title"));
  const head = element("div", "toolbar");
  const counts = element("p", "music-counts");
  view.first = element("b");
  view.others = element("span");
  counts.append(view.first, view.others);
  view.filters = element("div", "music-quick");
  view.filters.setAttribute("role", "group");
  view.filters.setAttribute("aria-label", t("music.filter.label"));
  view.chips = new Map(FILTERS.map((name) => {
    const chip = element("button", "chip", name === "all" ? t("music.volume.filter.all") : "");
    chip.type = "button";
    chip.addEventListener("click", () => {
      filter = name;
      applyFilter();
    });
    view.filters.append(chip);
    return [name, chip];
  }));
  head.append(counts, view.filters);
  view.none = element("p", "hint", t("music.volume.none_warned"));
  view.chapters = element("div");
  view.root.append(head, view.none, view.chapters);
  panel.replaceChildren(view.root);
  clearChapters();
}

function render(panel, state) {
  if (!view || !panel.contains(view.root)) buildView(panel);
  const data = state.musicVolume;
  const volume = shownVolume();
  if (data?.volume === volume && Array.isArray(data?.chapters)) {
    renderVolume(data, state.volumes?.[volume]);
    return;
  }
  clearChapters(); // on its way, or it failed: never another volume's chapters
  const failed = Boolean(state.failures?.musicVolume);
  const waiting = awaiting(state, "musicVolume") || (Boolean(data?.volume) && !failed);
  setText(view.first, waiting ? t("follow.loading") : "");
  setText(view.others, "");
}

registerView("music", render, { live: true });
