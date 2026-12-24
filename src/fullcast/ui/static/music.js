// The Music view of a volume (the address says which: views.js shownVolume): a folder per
// chapter, its head saying the state of its plan, its coverage and its warnings and errors
// (closed when the volume has many chapters); inside, its cues (the track by its label and id,
// where it starts in the mix, how it ends; a chapter of music/bookends.toml says which one it
// is and the state of its music), its extracts to hear again (a player made at the first
// click: the page's one volume) and "Remix this chapter". The tracks of the work and the
// transitions to hear are in library.js.

import { api, ApiError } from "./api.js";
import { pill, playButton } from "./components.js";
import { createPlayer } from "./player.js";
import { format, refusalValues, t, tn } from "./strings.js";
import { createFolder, trackNode } from "./transition.js";
import { awaiting, registerSource, registerView, shownVolume } from "./views.js";

registerSource("musicVolume", loadVolume, { view: "music" });

const OPEN_UP_TO = 4; // a volume of more chapters shows them closed

const chapterFolders = new Map(); // "vol:chapter" -> { folder, sign, ... }
let view = null;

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

function errorText(error) {
  const code = error instanceof ApiError ? error.code : "page_fault";
  const text = t(`error.${code}`);
  return text === `error.${code}` ? t("error.generic", { code }) : text;
}

const PLAN_STATES = { rendered: "ok", written: "warn", stale: "warn" }; // the others: none

// A chapter's head: its coverage, then as pills its errors and warnings, which bookend it is
// and the state of its plan.
function updateHead(folder, chapter) {
  folder.setCountText(chapter.coverage == null ? "" : t("music.volume.coverage",
    { percent: format.number(Math.round(chapter.coverage * 100)) }));
  const marks = [];
  if (chapter.errors) marks.push(["bad", tn("music.count.errors", chapter.errors)]);
  if (chapter.warnings) marks.push(["warn", tn("music.count.warnings", chapter.warnings)]);
  if (chapter.bookend) marks.push(["none", t(`music.bookend.${chapter.bookend}`)]);
  marks.push(chapter.problem ? ["warn", t(`music.problem.${chapter.problem}`)]
    : [PLAN_STATES[chapter.plan] ?? "none", t(`music.plan.${chapter.plan}`)]);
  const key = JSON.stringify(marks);
  if (folder.marks.dataset.key === key) return;
  folder.marks.dataset.key = key;
  folder.marks.replaceChildren(...marks.map(([state, text]) => pill(state, text)));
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
  const play = playButton(t("music.library.play"), "music-extract-play");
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

function clearChapters() {
  view.chapters.replaceChildren();
  chapterFolders.clear();
}

function renderVolume(data) {
  const chapters = data.chapters ?? [];
  setText(view.counts, chapters.length ? [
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
    updateHead(entry.folder, chapter);
    fillChapter(entry, data.volume, chapter);
  }
  for (const [id, entry] of chapterFolders) {
    if (!seen.has(id)) {
      entry.folder.root.remove();
      chapterFolders.delete(id);
    }
  }
}

function buildView(panel) {
  view = { root: element("section", "music-volume") };
  view.root.setAttribute("aria-label", t("music.volume.title"));
  view.counts = element("p", "music-counts");
  view.chapters = element("div", "music-chapters");
  view.root.append(view.counts, view.chapters);
  panel.replaceChildren(view.root);
  chapterFolders.clear();
}

function render(panel, state) {
  if (!view || !panel.contains(view.root)) buildView(panel);
  const data = state.musicVolume;
  const volume = shownVolume();
  if (data?.volume === volume && Array.isArray(data?.chapters)) {
    renderVolume(data);
    return;
  }
  clearChapters(); // on its way, or it failed: never another volume's chapters
  const failed = Boolean(state.failures?.musicVolume);
  const waiting = awaiting(state, "musicVolume") || (Boolean(data?.volume) && !failed);
  setText(view.counts, waiting ? t("follow.loading") : "");
}

registerView("music", render);
