// The Takes tab: a chapter heard take by take, what the tool says deserves an ear, a remark
// left on a take, a take made again.
//
// A volume and one of its chapters are chosen at the top. Then "To listen": lot 1's three
// lists in one (extracts to relisten, takes kept under the threshold, speech tags spoken
// alone), each place with why it is there and a player that plays it in context. Then the
// chapter: one player for the whole chapter file (served in parts: seeking fetches only what
// is needed) and one cell per take in reading order. The take playing is highlighted and kept
// in view, unless the owner is scrolling the list by hand; only the two cells concerned
// change at each tick of the sound. A click on a cell plays the take alone (a region of the
// chapter, stopped on a timer: playback.createRegionStop) and shows it: its text, voice,
// emotion, verdict and tries, the remarks left on it, a remark to leave, "Make it again now".
//
// A volume past the owner's reading shows its chapters and counts only. The tab fetches only
// while it is shown; a chapter is fetched again only when it was assembled again (its
// version) or after a remark. Every text of the book is set as text, never as HTML.

import { api, ApiError } from "./api.js";
import { indexAt, mayFollow } from "./playback.js";
import { createPlayer, installShortcuts, shortcutHelp } from "./player.js";
import { format, refusalValues, t, tn } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, openTab, registerSource, registerTab } from "./tabs.js";

const MAX_TEXT = 10000; // the remark log's limit
const SHORT_TEXT = 120; // characters of a line shown in the "to listen" list
const LONG_PAUSE = 1.5; // seconds of silence before a take that the strip shows as a gap
const LISTEN_SHOWN = 5; // places to listen to shown with their player; the others folded

const chosen = { volume: null, chapter: null, take: null }; // what the owner chose
const stale = { listen: false, chapter: false }; // fetch again at the next load
let followed = null; // the last state.focus.takes acted on
let scrollTo = null; // a place of the tab to bring into view at the next render
let page = null;
let loading = null; // the load in flight (selection changes wait for it)
let asked = null; // the volume the render last fetched by itself (once per choice)

// -- the data ------------------------------------------------------------------------------

function volumesOf(overview) {
  return (overview?.volumes ?? []).map((volume) => ({ name: volume.volume,
    restricted: volume.restricted === true }));
}

// The volume to show, with its chapters when choosing it fetched them. Without a choice yet:
// the first volume read with something to listen to, else the last one with an assembled
// chapter, else the last one. A volume past the reading has nothing to hear here: never asked.
async function pickVolume(client, overview) {
  const volumes = volumesOf(overview);
  if (!volumes.length) return { volume: null };
  const made = () => volumes.some((v) => v.name === chosen.volume);
  if (made()) return { volume: chosen.volume };
  let assembled = null;
  let last = { volume: volumes[0].name };
  for (const { name } of volumes.filter((v) => !v.restricted)) {
    const chapters = await client.get(`/api/volumes/${name}/chapters`);
    if (made()) return { volume: chosen.volume }; // chosen while this was fetched
    last = { volume: name, chapters };
    const list = chapters.chapters ?? [];
    if (list.some((c) => c.state === "assembled")) assembled = last;
    if (list.some((c) => c.to_listen > 0)) break;
  }
  const found = assembled ?? last;
  chosen.volume = found.volume;
  return found;
}

function pickChapter(chapters) {
  const list = chapters?.chapters ?? [];
  if (chosen.chapter && list.some((c) => c.chapter === chosen.chapter)) return chosen.chapter;
  const first = list.find((c) => c.state === "assembled") ?? list[0];
  chosen.chapter = first ? first.chapter : null;
  chosen.take = null;
  return chosen.chapter;
}

async function load(client, previous, overview) {
  const picked = await pickVolume(client, overview);
  const volume = picked.volume;
  if (!volume) return { volume: null };
  const kept = previous && previous.volume === volume ? previous : {};
  const chapters = picked.chapters ?? await client.get(`/api/volumes/${volume}/chapters`);
  // a chapter assembled again (version), or what its view shows changed (revision)
  const versions = (chapters.chapters ?? [])
    .map((c) => `${c.chapter}:${c.version}:${c.revision}`).join(",");
  let listen = kept.listen;
  if (!chapters.restricted && (!listen || kept.versions !== versions || stale.listen)) {
    stale.listen = false;
    listen = await client.get(`/api/volumes/${volume}/to-listen`);
  }
  const name = chapters.restricted ? null : pickChapter(chapters);
  const listed = (chapters.chapters ?? []).find((c) => c.chapter === name);
  let chapter = kept.chapter ?? null;
  if (!name) chapter = null;
  else if (!chapter || chapter.chapter !== name || chapter.version !== listed?.version
    || chapter.revision !== listed?.revision || stale.chapter) {
    stale.chapter = false;
    chapter = await client.get(`/api/volumes/${volume}/chapters/${name}`);
  }
  return { volume, chapters, versions, listen: chapters.restricted ? null : listen, chapter };
}

registerSource("takes", async (client, previous, state) => {
  followFocus(state);
  return loading ?? load(client, previous, state.overview); // the render may be fetching a choice already
}, { tab: "takes" });

registerTab("takes", render, {
  badge: (state) => (state.takes?.listen?.count || null),
});

// What another tab asked this one to show first (state.focus.takes): a volume, its list.
function followFocus(state) {
  const focus = state.focus?.takes;
  if (!focus || focus === followed) return;
  followed = focus;
  if (typeof focus.volume === "string" && focus.volume !== chosen.volume) {
    chosen.volume = focus.volume;
    chosen.chapter = null;
    chosen.take = null;
  }
  if (focus.list === "to-listen") scrollTo = "to-listen";
}

// A choice of the owner: fetch what it needs now, then show it (no wait for the next turn).
async function reload(state) {
  if (loading) await loading.catch(() => {});
  loading = load(api, state.takes, state.overview);
  try {
    state.takes = await loading;
  } catch (error) {
    showError(page?.headError, error);
  } finally {
    loading = null;
  }
  if (page && page.panel.isConnected) render(page.panel, state);
}

// -- small builders -----------------------------------------------------------------------

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  const value = text ?? "";
  if (node.textContent !== value) node.textContent = value;
  node.hidden = value === "";
}

function errorText(error) {
  if (error instanceof ApiError && error.serverMessage) return error.serverMessage;
  const code = error instanceof ApiError ? error.code : "unreachable";
  const key = `error.${code}`;
  const text = t(key, refusalValues(error?.data));
  return text === key ? t("error.generic", { code }) : text;
}

function showError(node, error) {
  if (node) setText(node, errorText(error));
}

function word(prefix, code) {
  const key = `${prefix}.${code}`;
  const text = t(key);
  return text === key ? code : text;
}

function voiceName(voice) {
  if (!voice) return t("takes.unknown");
  return voice === "narrator" ? t("voice.narrator") : voice;
}

function clock(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const minutes = Math.floor(total / 60);
  const hours = Math.floor(minutes / 60);
  const rest = String(total % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes % 60).padStart(2, "0")}:${rest}`
    : `${minutes}:${rest}`;
}

function reasonsText(reasons) {
  return format.list((reasons ?? []).map((reason) => word("takes.reason", reason)));
}

function short(text) {
  if (!text) return t("takes.no_text");
  return text.length <= SHORT_TEXT ? text : `${text.slice(0, SHORT_TEXT).trimEnd()}\u2026`;
}

let uid = 0;
function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

// -- the page -----------------------------------------------------------------------------

function buildPage(panel) {
  leaveEmptyState(panel);
  installShortcuts();
  page = { panel, chapterKey: null, listenKey: null, restKey: null, listenAudio: new Map(),
    cells: [], starts: [], playing: -1, lastManual: 0, players: [], restPlayers: [] };

  const head = element("section", "takes-head");
  const volumeLabel = element("label", null, t("takes.volume"));
  page.volumeSelect = element("select");
  page.volumeSelect.id = nextId("takes-volume");
  volumeLabel.htmlFor = page.volumeSelect.id;
  const chapterLabel = element("label", null, t("takes.chapter"));
  page.chapterSelect = element("select");
  page.chapterSelect.id = nextId("takes-chapter");
  chapterLabel.htmlFor = page.chapterSelect.id;
  const row = element("div", "controls");
  row.append(volumeLabel, page.volumeSelect, chapterLabel, page.chapterSelect);
  page.headError = element("p", "action-error");
  page.headError.setAttribute("role", "alert");
  page.headError.hidden = true;
  page.restrictedNote = element("p", "hint", t("takes.restricted"));
  page.restrictedNote.hidden = true;
  page.chapterState = element("p", "hint");
  page.chapterState.hidden = true;
  page.loading = element("p", "empty", t("follow.loading"));
  head.append(row, page.headError, page.restrictedNote, page.chapterState, page.loading);
  page.volumeSelect.addEventListener("change", () => {
    page.listenOpen = false;
    chosen.volume = page.volumeSelect.value;
    chosen.chapter = null;
    chosen.take = null;
    reload(page.state);
  });
  page.chapterSelect.addEventListener("change", () => {
    chosen.chapter = page.chapterSelect.value;
    chosen.take = null;
    reload(page.state);
  });

  // a restricted volume: its chapters as counts
  page.counts = element("table", "steps takes-counts");
  page.counts.append(element("caption", "visually-hidden", t("takes.counts.caption")));
  const countsHead = element("tr");
  for (const key of ["takes.counts.chapter", "takes.counts.takes", "takes.counts.length",
    "takes.counts.listen"]) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    countsHead.append(cell);
  }
  const thead = element("thead");
  thead.append(countsHead);
  page.countsBody = element("tbody");
  page.counts.append(thead, page.countsBody);
  page.counts.hidden = true;

  // to listen
  page.listen = element("section", "to-listen");
  page.listenTitle = element("h2", null, t("takes.listen.title"));
  page.listenTitle.id = nextId("takes-listen-title");
  page.listenTitle.tabIndex = -1;
  page.listen.setAttribute("aria-labelledby", page.listenTitle.id);
  page.listenHint = element("p", "hint", t("takes.listen.hint"));
  page.listenWhole = element("p", "hint");
  page.listenWhole.hidden = true;
  page.listenAgain = element("p", "action-said listen-again");
  page.listenAgain.setAttribute("role", "status");
  page.listenAgain.hidden = true;
  page.listenEmpty = element("p", "empty", t("takes.listen.empty"));
  // what the marks on the words of the takes mean: said once for the whole list
  page.checkLegend = element("p", "hint check-legend", t("takes.check.legend"));
  page.checkExcused = element("p", "hint check-legend", t("takes.check.excused"));
  page.checkLegend.hidden = page.checkExcused.hidden = true;
  // the first places, then the others (in the page only once asked for), then the control
  // that shows or folds them
  page.listenList = element("ol", "listen-list");
  page.listenRest = element("ol", "listen-list listen-rest");
  page.listenRest.setAttribute("start", String(LISTEN_SHOWN + 1));
  page.listenRest.id = nextId("takes-listen-rest");
  page.listenRest.hidden = true;
  page.listenOpen = false;
  page.listenMore = element("button", "action listen-more");
  page.listenMore.type = "button";
  page.listenMore.hidden = true;
  page.listenMore.setAttribute("aria-expanded", "false");
  page.listenMore.setAttribute("aria-controls", page.listenRest.id);
  page.listenMore.addEventListener("click", () => {
    page.listenOpen = !page.listenOpen;
    page.listenFocus = page.listenOpen; // the first place just shown takes the focus
    render(page.panel, page.state);
    if (!page.listenOpen) page.listenMore.focus(); // folded: the focus stays on the control
  });
  page.listen.append(page.listenTitle, page.listenHint, page.listenWhole, page.listenAgain,
    page.listenEmpty, page.checkLegend, page.checkExcused, page.listenList, page.listenRest, page.listenMore);

  // the chapter
  page.chapter = element("section", "chapter");
  page.chapterTitle = element("h2");
  page.chapterTitle.id = nextId("takes-chapter-title");
  page.chapter.setAttribute("aria-labelledby", page.chapterTitle.id);
  page.chapterFacts = element("p", "hint");
  page.chapterNote = element("p", "action-said");
  page.chapterNote.setAttribute("role", "status");
  page.chapterNote.hidden = true;
  page.player = createPlayer({ url: null, label: t("takes.player") });
  page.player.audio.addEventListener("timeupdate", follow);
  page.player.audio.addEventListener("seeked", follow);
  page.player.audio.addEventListener("play", follow);
  page.stripHelp = element("p", "hint", t("takes.strip.help"));
  page.stripHelp.id = nextId("takes-strip-help");
  page.strip = element("div", "take-strip");
  page.strip.setAttribute("role", "group");
  page.strip.setAttribute("aria-labelledby", page.chapterTitle.id);
  page.strip.setAttribute("aria-describedby", page.stripHelp.id);
  for (const type of ["wheel", "touchmove", "pointerdown", "keydown"]) {
    page.strip.addEventListener(type, () => {
      page.lastManual = Date.now();
    }, { passive: true });
  }
  page.strip.addEventListener("keydown", onStripKey);
  page.strip.addEventListener("click", onStripClick);
  page.legend = element("p", "hint take-legend", t("takes.strip.legend"));
  page.detail = buildDetail();
  page.others = element("section", "other-remarks");
  const othersTitle = element("h3", null, t("takes.remarks.others"));
  othersTitle.id = nextId("takes-other-remarks");
  page.others.setAttribute("aria-labelledby", othersTitle.id);
  page.othersList = element("ul", "remarks");
  page.others.append(othersTitle, element("p", "hint", t("takes.remarks.others_hint")),
    page.othersList);
  page.others.hidden = true;
  page.chapter.append(page.chapterTitle, page.chapterFacts, page.chapterNote, page.player.element,
    page.stripHelp,
    page.strip, page.legend, page.detail.root, page.others);

  // the remarks of chapters the list no longer holds (not kept, or no longer annotated)
  page.elsewhere = element("section", "elsewhere-remarks");
  const elsewhereTitle = element("h2", null, t("takes.remarks.elsewhere"));
  elsewhereTitle.id = nextId("takes-elsewhere-remarks");
  page.elsewhere.setAttribute("aria-labelledby", elsewhereTitle.id);
  page.elsewhereList = element("ul", "remarks");
  page.elsewhere.append(elsewhereTitle, element("p", "hint", t("takes.remarks.elsewhere_hint")),
    page.elsewhereList);
  page.elsewhere.hidden = true;

  panel.replaceChildren(head, page.counts, page.listen, page.chapter, page.elsewhere,
    shortcutHelp());
}

function buildDetail() {
  const detail = { root: element("section", "take-detail") };
  detail.title = element("h3");
  detail.title.id = nextId("takes-detail-title");
  detail.title.tabIndex = -1;
  detail.root.setAttribute("aria-labelledby", detail.title.id);
  const actions = element("div", "controls");
  detail.playTake = element("button", "action", t("takes.play.take"));
  detail.playTake.type = "button";
  detail.playFrom = element("button", "action", t("takes.play.from"));
  detail.playFrom.type = "button";
  actions.append(detail.playTake, detail.playFrom);
  detail.playTake.addEventListener("click", () => playTake(chosen.take, "take"));
  detail.playFrom.addEventListener("click", () => playTake(chosen.take, "from"));
  detail.text = element("p", "take-text");
  detail.facts = element("dl", "facts");

  detail.remarksTitle = element("h4", null, t("takes.remarks.title"));
  detail.remarks = element("ul", "remarks");
  detail.form = element("div", "remark-form");
  const label = element("label", null, t("takes.remark.label"));
  detail.input = element("textarea");
  detail.input.id = nextId("takes-remark");
  detail.input.rows = 3;
  detail.input.maxLength = MAX_TEXT;
  label.htmlFor = detail.input.id;
  detail.send = element("button", "action", t("takes.remark.send"));
  detail.send.type = "button";
  detail.remarkHint = element("p", "hint", t("takes.remark.hint"));
  detail.remarkSaid = element("p", "action-said");
  detail.remarkSaid.setAttribute("role", "status");
  detail.remarkError = element("p", "action-error");
  detail.remarkError.setAttribute("role", "alert");
  detail.remarkSaid.hidden = detail.remarkError.hidden = true;
  detail.form.append(label, detail.input, detail.remarkHint, detail.send, detail.remarkSaid,
    detail.remarkError);
  detail.send.addEventListener("click", sendRemark);

  detail.retake = element("div", "retake");
  detail.retakeButton = element("button", "action", t("takes.retake.ask"));
  detail.retakeButton.type = "button";
  detail.confirm = element("div", "confirm");
  detail.confirm.setAttribute("role", "group");
  detail.confirmText = element("p", null, t("takes.retake.cost.unknown"));
  detail.confirmText.id = nextId("takes-retake-cost");
  detail.confirm.setAttribute("aria-describedby", detail.confirmText.id);
  detail.confirm.setAttribute("aria-label", t("takes.retake.confirm_label"));
  detail.confirmYes = element("button", "action", t("takes.retake.yes"));
  detail.confirmYes.type = "button";
  detail.confirmNo = element("button", "action", t("takes.retake.no"));
  detail.confirmNo.type = "button";
  detail.confirm.append(detail.confirmText, detail.confirmYes, detail.confirmNo);
  detail.confirm.hidden = true;
  detail.retakeSaid = element("p", "action-said");
  detail.retakeSaid.setAttribute("role", "status");
  detail.retakeFollow = element("button", "action", t("takes.retake.follow"));
  detail.retakeFollow.type = "button";
  detail.retakeFollow.hidden = true;
  detail.retakeError = element("p", "action-error");
  detail.retakeError.setAttribute("role", "alert");
  detail.retakeSaid.hidden = detail.retakeError.hidden = true;
  detail.retake.append(detail.retakeButton, detail.confirm, detail.retakeSaid,
    detail.retakeFollow, detail.retakeError);
  detail.retakeButton.addEventListener("click", () => {
    detail.confirm.hidden = false;
    detail.retakeButton.hidden = true;
    // not confirmable until the confirmation says what else runs (showCost)
    detail.confirmYes.disabled = true;
    detail.confirmNo.focus();
    showCost(detail);
  });
  const cancel = () => {
    detail.confirm.hidden = true;
    detail.retakeButton.hidden = false;
    detail.retakeButton.focus();
  };
  detail.confirmNo.addEventListener("click", cancel);
  detail.confirm.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      cancel();
    }
  });
  detail.confirmYes.addEventListener("click", askRetake);
  detail.retakeFollow.addEventListener("click", () => openTab("followup", null));

  detail.root.append(detail.title, actions, detail.text, detail.facts, detail.remarksTitle,
    detail.remarks, detail.form, detail.retake);
  detail.root.hidden = true;
  return detail;
}

// -- the head -----------------------------------------------------------------------------

function fillSelect(select, options, value) {
  const key = JSON.stringify(options);
  if (select.dataset.key !== key) {
    select.dataset.key = key;
    select.replaceChildren(...options.map(([optionValue, text]) => {
      const option = element("option", null, text);
      option.value = optionValue;
      return option;
    }));
  }
  if (value !== null && select.value !== value) select.value = value;
}

function chapterOption(chapter) {
  const name = t("takes.chapter_name", { chapter: chapter.chapter });
  if (chapter.state !== "assembled") return format.dashed([name, word("takes.state", chapter.state)]);
  const parts = [tn("count.takes", chapter.takes), format.duration(chapter.seconds)];
  if (chapter.to_listen) parts.push(tn("count.to_listen", chapter.to_listen));
  return format.dashed([name, format.list(parts)]);
}

function updateHead(state, data) {
  const volumes = volumesOf(state.overview);
  fillSelect(page.volumeSelect, volumes.map((v) => [v.name, v.restricted
    ? t("takes.volume_restricted", { volume: v.name }) : v.name]), data.volume);
  const chapters = data.chapters?.chapters ?? [];
  fillSelect(page.chapterSelect, chapters.map((c) => [c.chapter, chapterOption(c)]),
    chosen.chapter);
  page.chapterSelect.disabled = data.chapters?.restricted === true || chapters.length === 0;
  page.restrictedNote.hidden = data.chapters?.restricted !== true;
}

function updateCounts(data) {
  const restricted = data.chapters?.restricted === true;
  page.counts.hidden = !restricted;
  if (!restricted) return;
  const rows = data.chapters.chapters ?? [];
  const key = JSON.stringify(rows);
  if (page.countsKey === key) return;
  page.countsKey = key;
  page.countsBody.replaceChildren(...rows.map((c) => {
    const row = element("tr");
    const name = element("th", null, t("takes.chapter_name", { chapter: c.chapter }));
    name.scope = "row";
    const assembled = c.state === "assembled";
    row.append(name,
      element("td", null, assembled ? format.number(c.takes) : word("takes.state", c.state)),
      element("td", null, assembled ? format.duration(c.seconds) : ""),
      element("td", null, assembled ? format.number(c.to_listen ?? 0) : ""));
    return row;
  }));
}

// -- to listen ----------------------------------------------------------------------------

// A place to listen to, with its player. Only the first LISTEN_SHOWN are in the page until
// the owner asks for the others.
function listenItem(entry, players) {
  const item = element("li", "listen-entry");
  const time = clock(entry.at ?? entry.start); // the take's own start, where "show" leads
  const why = element("p", "listen-why", reasonsText(entry.reasons));
  const where = element("p", "hint", t("takes.listen.where", {
    chapter: entry.chapter, time, voice: voiceName(entry.voice) }));
  const text = element("p", "line-text", short(entry.text));
  const show = element("button", "action", t("takes.listen.show"));
  show.type = "button";
  show.addEventListener("click", () => showInChapter(entry.chapter, entry.takes[0]));
  const player = createPlayer({ url: entry.audio, region: entry.region,
    label: t("takes.listen.player", { chapter: entry.chapter, time }) });
  players.push(player);
  item.append(why, where, text, player.element);
  // beside the player, without a click: each take of the place, why the tool sent it here
  for (const check of entry.checks ?? []) item.append(checkBlock(check));
  item.append(show);
  return item;
}

function reasonValue(reason) {
  const value = format.number(reason.value);
  const key = `takes.unit.${reason.unit}`;
  const text = t(key, { value });
  return text === key ? value : text;
}

// A word as written, with its marks: a class per mark (underlined, struck through, dotted:
// never colour alone) and a title that says them.
function wordNode(word) {
  const marks = (word.marks ?? []).filter((mark) => mark !== "equal");
  const node = element("span", "check-word", word.text);
  if (!marks.length) return node;
  for (const mark of marks) node.classList.add(`word-${mark}`);
  node.title = format.list(marks.map((mark) => t(`takes.word.${mark}`, {
    probability: format.number(word.probability ?? 0) })));
  return node;
}

// Whisper splits "it's" in "it" and "'s", "half-open" in "half" and "-open": in the words
// heard, such an end sticks to the word before it (display only: each keeps its own marks).
const WORD_END = /^['\u2019\u2010\u2011-]/;

function wordsLine(label, words, joinEnds = false) {
  const line = element("p", "check-line");
  line.append(element("span", "check-label", label));
  words.forEach((word, i) => {
    if (i && !(joinEnds && WORD_END.test(word.text))) line.append(" ");
    line.append(wordNode(word));
  });
  return line;
}

// One take of a place to listen to: its number, score and threshold, tries, each reason with
// its value, then the words expected and the words heard, their differences marked.
function checkBlock(check) {
  const block = element("div", "take-check");
  const head = [t("takes.check.take", { number: check.index + 1 })];
  if (typeof check.score === "number") {
    head.push(t("takes.check.score", { score: format.number(check.score),
      threshold: format.number(check.threshold) }));
  }
  if (typeof check.tries === "number" && check.tries > 0) head.push(tn("takes.check.tries", check.tries));
  block.append(element("p", "check-head", format.list(head)));
  const reasons = (check.reasons ?? []).map((reason) => t("takes.check.reason", {
    reason: word("refusal", reason.code), value: reasonValue(reason) }));
  if (reasons.length) block.append(element("p", "check-reasons", format.items(reasons)));
  if (check.suspicion) {
    const parts = (check.suspicion.parts ?? []).map((part) => t("takes.check.reason", {
      reason: word("takes.suspect", part.code), value: format.number(part.value) }));
    block.append(element("p", "check-suspicion", t("takes.check.suspicion", {
      value: format.number(check.suspicion.value), parts: format.items(parts) })));
  }
  const words = check.words;
  if (!words) {
    block.append(element("p", "hint", t("takes.check.no_words")));
    return block;
  }
  block.append(
    wordsLine(t(words.as_sent ? "takes.check.expected_sent" : "takes.check.expected"),
      words.expected ?? []),
    wordsLine(t("takes.check.heard"), words.heard ?? [], true));
  return block;
}

// The marks the words of these places carry, besides "equal".
function marksOf(entries) {
  return new Set(entries.flatMap((entry) => entry.checks ?? [])
    .flatMap((check) => [...(check.words?.expected ?? []), ...(check.words?.heard ?? [])])
    .flatMap((word) => word.marks ?? []).filter((mark) => mark !== "equal"));
}

function dropPlayers(players) {
  for (const player of players) player.destroy();
  players.length = 0;
}

function dropListenPlayers() {
  dropPlayers(page.players);
  dropPlayers(page.restPlayers);
}

// What a place is, apart from the address of its sound: the same place with a new address
// had its extract written again (an address names a file as it was: files.py).
function placeOf(entry) {
  const { audio, ...rest } = entry;
  return JSON.stringify(rest);
}

// Builds a part of the list (its players in ``players``); counts the places whose player is
// rebuilt only because their sound was written again.
function buildListen(list, entries, players) {
  dropPlayers(players);
  let again = 0;
  for (const entry of entries) {
    const before = page.listenAudio.get(placeOf(entry));
    if (before !== undefined && before !== entry.audio) again += 1;
  }
  list.replaceChildren(...entries.map((entry) => listenItem(entry, players)));
  return again;
}

function updateListen(data) {
  const listen = data.listen;
  page.listen.hidden = !listen;
  if (!listen) { // a restricted volume, or none: nothing of another volume stays in the page
    if (page.listenKey !== null) {
      dropListenPlayers();
      page.listenList.replaceChildren();
      page.listenRest.replaceChildren();
      page.listenAudio = new Map();
      page.listenKey = null;
      page.restKey = null;
      page.listenOpen = false;
      setText(page.listenAgain, "");
    }
    page.listenMore.hidden = true;
    page.listenRest.hidden = true;
    return;
  }
  const entries = listen.entries ?? [];
  const head = entries.slice(0, LISTEN_SHOWN);
  const others = entries.slice(LISTEN_SHOWN);
  if (!others.length) page.listenOpen = false;
  const rest = page.listenOpen ? others : [];
  // each part is rebuilt only when its own places change: unfolding the others keeps the
  // first ones and their players (one may be playing)
  const sameVolume = page.listenKey?.startsWith(`${data.volume}|`) === true;
  const headKey = `${data.volume}|${JSON.stringify(head)}`;
  const restKey = `${data.volume}|${JSON.stringify(rest)}`;
  let again = 0;
  let built = false;
  if (page.listenKey !== headKey) {
    page.listenKey = headKey;
    again += buildListen(page.listenList, head, page.players);
    built = true;
  }
  if (page.restKey !== restKey) {
    page.restKey = restKey;
    again += buildListen(page.listenRest, rest, page.restPlayers);
    built = built || rest.length > 0;
  }
  if (built) {
    if (!sameVolume) page.listenAudio = new Map();
    for (const entry of entries) page.listenAudio.set(placeOf(entry), entry.audio);
    // said once, at the list's head, as the chapter player says it of its own file
    setText(page.listenAgain, sameVolume && again ? tn("takes.listen.again", again) : "");
  }
  page.listenRest.hidden = rest.length === 0;
  page.listenMore.textContent = others.length
    ? tn(page.listenOpen ? "takes.listen.fewer" : "takes.listen.more", others.length) : "";
  page.listenMore.setAttribute("aria-expanded", String(page.listenOpen));
  page.listenMore.hidden = others.length === 0;
  if (page.listenFocus) { // just unfolded: the first place shown takes the focus
    page.listenFocus = false;
    page.restPlayers[0]?.button.focus(); // its first control: the player's play button
  }
  page.listenEmpty.hidden = entries.length > 0;
  const marks = marksOf(entries);
  page.checkLegend.hidden = marks.size === 0;
  page.checkExcused.hidden = !marks.has("excused");
  page.listenList.hidden = entries.length === 0;
  const whole = (listen.chapters ?? []).filter((c) => c.whole).map((c) => c.chapter);
  setText(page.listenWhole, whole.length
    ? tn("takes.listen.whole", whole.length, { chapters: format.list(whole) }) : "");
}

async function showInChapter(name, index) {
  chosen.take = index;
  scrollTo = "take";
  if (chosen.chapter !== name) {
    chosen.chapter = name;
    await reload(page.state);
  } else render(page.panel, page.state);
}

// -- the chapter --------------------------------------------------------------------------

function cellLabel(take, all) {
  const parts = [t("takes.cell", { number: take.index + 1, all, time: clock(take.start) })];
  if (take.verdict && !take.verdict.accepted) parts.push(t("takes.cell.below"));
  if (take.listen?.length) parts.push(t("takes.cell.listen"));
  if (take.remarks?.length) parts.push(tn("count.remarks", take.remarks.length));
  return format.list(parts);
}

function buildStrip(chapter) {
  const takes = chapter.takes ?? [];
  page.cells = takes.map((take, index) => {
    const cell = element("button", "take-cell", String(index + 1));
    cell.type = "button";
    cell.tabIndex = -1;
    cell.dataset.index = String(index);
    return cell;
  });
  page.starts = takes.map((take) => take.start);
  page.cellState = []; // what each cell shows: touched only when it changes
  page.playing = -1;
  page.strip.replaceChildren(...page.cells);
}

function onStripClick(event) {
  const cell = event.target?.closest?.(".take-cell");
  if (!cell || !page.strip.contains(cell)) return;
  const index = Number(cell.dataset.index);
  select(index);
  playTake(index, "take");
}

function onStripKey(event) {
  const index = chosen.take ?? 0;
  const last = page.cells.length - 1;
  const moves = { ArrowRight: index + 1, ArrowDown: index + 1, ArrowLeft: index - 1,
    ArrowUp: index - 1, Home: 0, End: last };
  if (!(event.key in moves) || last < 0) return;
  event.preventDefault(); // the player's own arrows (seek) stay for the rest of the page
  const next = Math.min(Math.max(moves[event.key], 0), last);
  select(next);
  page.cells[next].focus();
}

// Each cell's marks, name, selection and place in the tab order, written only when they
// change (a render of 5,000 cells compares 5,000 short strings and writes nothing).
function updateCells(chapter) {
  const takes = chapter.takes ?? [];
  const focusable = chosen.take ?? 0;
  takes.forEach((take, index) => {
    const cell = page.cells[index];
    if (!cell) return;
    const below = Boolean(take.verdict && !take.verdict.accepted);
    const listen = Boolean(take.listen?.length);
    const remarks = take.remarks?.length ?? 0;
    const selected = index === chosen.take;
    const gap = index > 0 && take.pause >= LONG_PAUSE;
    const label = cellLabel(take, takes.length);
    // keyed on all the cell shows: its name as read out, its marks, its selection
    const state = [label, below, listen, remarks > 0, gap, selected, index === focusable]
      .join("|");
    if (page.cellState[index] === state) return;
    page.cellState[index] = state;
    const marks = { "mark-below": below, "mark-listen": listen, "mark-remark": remarks > 0,
      "after-gap": gap };
    for (const [name, on] of Object.entries(marks)) {
      if (cell.classList.contains(name) !== on) cell.classList.toggle(name, on);
    }
    cell.setAttribute("aria-label", label);
    cell.setAttribute("aria-pressed", String(selected));
    cell.tabIndex = index === focusable ? 0 : -1;
  });
}

// The take chosen before the chapter was assembled again, in the new timeline: the same take
// (its key), else the one now reading its line (its first segment, the same part), else none:
// never the take that merely sits at the same place.
function sameTake(takes, was) {
  if (!was) return null;
  const same = takes.findIndex((take) => take.key === was.key);
  if (same >= 0) return same;
  const reading = takes.filter((take) => take.segments?.[0] === was.segment);
  const found = reading[Math.min(was.part, reading.length) - 1];
  return found ? found.index : null;
}

// What the take chosen is, beyond its place: found again after a reassembly (``sameTake``).
function remember(chapter) {
  const picked = chapter?.takes?.[chosen.take];
  chosen.was = picked ? { key: picked.key, segment: picked.segments?.[0],
    part: picked.part?.[0] ?? 1 } : null;
}

function select(index) {
  chosen.take = index;
  const chapter = page.state?.takes?.chapter;
  remember(chapter);
  if (chapter) {
    updateCells(chapter);
    updateDetail(chapter);
  }
}

// The take playing, from the chapter player's position: only the two cells concerned
// change, and the strip follows unless the owner scrolls it by hand.
function follow() {
  if (!page || !page.cells.length) return;
  const index = indexAt(page.starts, page.player.audio.currentTime || 0);
  if (index === page.playing) return;
  page.cells[page.playing]?.removeAttribute("aria-current");
  page.cells[page.playing]?.classList.remove("playing");
  page.playing = index;
  const cell = page.cells[index];
  if (!cell) return;
  cell.setAttribute("aria-current", "true");
  cell.classList.add("playing");
  if (mayFollow(page.lastManual, Date.now())) keepInView(cell);
}

// Scrolls the strip (never the page) so that `cell` is seen (the strip is the cells' offset
// parent: style.css places it).
function keepInView(cell) {
  const strip = page.strip;
  const top = cell.offsetTop;
  const bottom = top + cell.offsetHeight;
  if (top < strip.scrollTop) strip.scrollTop = top;
  else if (bottom > strip.scrollTop + strip.clientHeight) {
    strip.scrollTop = bottom - strip.clientHeight;
  }
}

function playTake(index, how) {
  const take = page.state?.takes?.chapter?.takes?.[index];
  if (!take) return;
  if (how === "from") page.player.playFrom(take.start);
  else page.player.playRegion(take.start, take.end);
}

function verdictText(take) {
  const verdict = take.verdict;
  if (!verdict) return t("takes.verdict.none");
  const head = verdict.accepted ? t("takes.verdict.kept", { score: format.number(verdict.score) })
    : t("takes.verdict.below", { score: format.number(verdict.score) });
  const reasons = (verdict.reasons ?? []).map((code) => word("refusal", code));
  return reasons.length ? t("takes.verdict.with", { head, reasons: format.list(reasons) }) : head;
}

function updateFacts(list, rows) {
  const shown = rows.filter(([, value]) => value !== null && value !== undefined && value !== "");
  const key = JSON.stringify(shown);
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...shown.flatMap(([label, value]) =>
    [element("dt", null, t(label)), element("dd", null, String(value))]));
}

function updateDetail(chapter) {
  const detail = page.detail;
  const takes = chapter.takes ?? [];
  const take = takes[chosen.take];
  detail.root.hidden = !take;
  if (!take) return;
  // another take (or this one made again): its own draft, its own messages
  if (detail.shown !== `${chapter.chapter}:${take.key}`) {
    detail.shown = `${chapter.chapter}:${take.key}`;
    detail.input.value = "";
    for (const node of [detail.remarkSaid, detail.remarkError, detail.retakeSaid,
      detail.retakeError]) setText(node, "");
    detail.confirm.hidden = true;
    detail.retakeButton.hidden = false;
    detail.retakeFollow.hidden = true;
  }
  setText(detail.title, t("takes.detail.title", { number: take.index + 1, all: takes.length,
    time: clock(take.start) }));
  detail.title.hidden = false;
  setText(detail.text, take.text ?? t("takes.no_text"));
  detail.text.hidden = false;
  const emotion = take.emotion ? (take.nuance ? format.aside(take.emotion, take.nuance)
    : take.emotion) : null;
  updateFacts(detail.facts, [
    ["takes.fact.voice", voiceName(take.voice)],
    ["takes.fact.emotion", emotion],
    ["takes.fact.part", take.part ? t("takes.part", { number: take.part[0], all: take.part[1] })
      : null],
    ["takes.fact.tag", take.tag ? t("takes.tag") : null],
    ["takes.fact.verdict", verdictText(take)],
    ["takes.fact.tries", typeof take.tries === "number" && take.tries > 0
      ? format.number(take.tries) : null],
    ["takes.fact.pause", take.index > 0 ? format.duration(take.pause) : null],
    ["takes.fact.listen", take.listen?.length ? reasonsText(take.listen) : null],
    ["takes.fact.segments", format.list(take.segments ?? [])],
  ]);
  const remarks = take.remarks ?? [];
  const key = JSON.stringify(remarks);
  if (detail.remarksKey !== key) {
    detail.remarksKey = key;
    detail.remarks.replaceChildren(...remarks.map((remark) => remarkItem(remark)));
  }
  detail.remarksTitle.hidden = detail.remarks.hidden = remarks.length === 0;
}

// A remark as the take's detail and the list apart show it: when, its text, whether the AI
// dealt with it, whether the take changed since (made again: the remark was about the earlier
// one).
function remarkItem(remark, where = null) {
  const item = element("li");
  const when = element("time", "when", format.time(remark.at));
  if (remark.at) when.dateTime = remark.at;
  item.append(when, " ");
  if (where) item.append(element("span", "hint", where), " ");
  item.append(element("span", "line-text", remark.text));
  if (remark.changed) item.append(" ", element("span", "hint", t("takes.remark.changed")));
  if (remark.done) item.append(" ", element("span", "hint", t("takes.remark.done")));
  return item;
}

function segmentWords(remark) {
  return remark.segment ? t("takes.remark.segment", { segment: remark.segment })
    : t("takes.remark.segment_unknown");
}

// The remarks of the chapter that fit none of its takes now (its lines merged or split since,
// or the chapter no longer assembled): listed apart under the chapter, with the segment they
// named, never hidden.
function updateOtherRemarks(chapter) {
  const others = chapter?.other_remarks ?? [];
  const key = JSON.stringify(others);
  if (page.othersKey === key) return;
  page.othersKey = key;
  page.othersList.replaceChildren(...others.map((remark) => remarkItem(remark,
    segmentWords(remark))));
  page.others.hidden = others.length === 0;
}

// The remarks of chapters the list no longer holds: under the volume, with their chapter.
function updateElsewhere(data) {
  const found = data.chapters?.restricted ? [] : data.chapters?.elsewhere_remarks ?? [];
  const key = JSON.stringify(found);
  if (page.elsewhereKey === key) return;
  page.elsewhereKey = key;
  page.elsewhereList.replaceChildren(...found.map((remark) => remarkItem(remark,
    remark.segment ? t("takes.remark.chapter_segment", { chapter: remark.chapter,
      segment: remark.segment }) : t("takes.remark.chapter", { chapter: remark.chapter }))));
  page.elsewhere.hidden = found.length === 0;
}

function clearDetail() {
  const detail = page.detail;
  detail.root.hidden = true;
  detail.shown = null;
  detail.remarksKey = null;
  detail.facts.dataset.key = "";
  for (const node of [detail.title, detail.text, detail.facts, detail.remarks]) {
    node.replaceChildren();
  }
  detail.input.value = "";
}

function updateChapter(data) {
  const chapter = data.chapter;
  const assembled = chapter?.state === "assembled";
  page.chapter.hidden = !chapter;
  if (!chapter) { // a restricted volume, or none: nothing of another chapter stays in the page
    if (page.chapterKey !== null) {
      page.chapterKey = null;
      page.player.load(null);
      setText(page.chapterNote, "");
      buildStrip({ takes: [] });
      clearDetail();
    }
    return;
  }
  setText(page.chapterTitle, t("takes.chapter_name", { chapter: chapter.chapter }));
  page.chapterTitle.hidden = false;
  setText(page.chapterState, assembled ? "" : t(`takes.state_long.${chapter.state}`));
  for (const node of [page.player.element, page.strip, page.stripHelp, page.legend]) {
    node.hidden = !assembled;
  }
  page.player.setUrl(assembled ? chapter.audio : null); // the same address: nothing happens
  setText(page.chapterFacts, assembled ? format.list([tn("count.takes", chapter.takes.length),
    format.duration(chapter.seconds)]) : "");
  const key = `${data.volume}/${chapter.chapter}/${chapter.version}`;
  if (page.chapterKey !== key) {
    // another chapter, or this one assembled again (a retake): the player loads the new file
    // (a new address: the old one is no longer served), its region dropped; the take chosen
    // stays chosen when it still exists
    const again = page.chapterKey?.startsWith(`${data.volume}/${chapter.chapter}/`) === true;
    page.chapterKey = key;
    page.player.load(assembled ? chapter.audio : null);
    setText(page.chapterNote, again ? t("takes.chapter.again") : "");
    buildStrip(assembled ? chapter : { takes: [] });
    if (again) chosen.take = sameTake(chapter.takes ?? [], chosen.was);
    else if (chosen.take !== null && chosen.take >= (chapter.takes ?? []).length) chosen.take = null;
  }
  remember(chapter);
  updateOtherRemarks(chapter);
  if (!assembled) {
    clearDetail();
    return;
  }
  updateCells(chapter);
  updateDetail(chapter);
  follow();
}

// -- the owner's actions ------------------------------------------------------------------

// What a retake costs, as the GPU guard that applies to this work stands now (the Guard tab's
// own read, without a live probe): it pauses for other programs only when the guard is on.
// Then what else it makes: the chapter's other takes whose plan changed since it was
// assembled (the server counts them; none: nothing more is said).
async function showCost(detail) {
  const data = page.state?.takes;
  const take = data?.chapter?.takes?.[chosen.take];
  const values = { chapter: data?.chapter?.chapter ?? "" };
  const opening = {}; // this opening of the confirmation: a later one makes it stale
  detail.costOpening = opening;
  let cost = "takes.retake.cost.unknown";
  let waiting = t("takes.retake.waiting_counting");
  const show = () => {
    detail.confirmText.textContent = format.sentences([t(cost, values), waiting]);
  };
  show();
  const segment = encodeURIComponent(take?.segments?.[0] ?? "");
  const [gpu, retake] = await Promise.allSettled([api.get("/api/gpu"),
    api.get(`/api/volumes/${data?.volume}/chapters/${values.chapter}/retake?segment=${segment}`)]);
  if (typeof gpu.value?.project_guarded === "boolean") {
    cost = gpu.value.project_guarded ? "takes.retake.cost.guarded" : "takes.retake.cost.unguarded";
  }
  if (detail.costOpening !== opening) return; // an answer for an earlier opening
  const count = retake.value?.waiting;
  if (Number.isInteger(count)) waiting = count > 0 ? tn("takes.retake.waiting", count) : "";
  else waiting = t("takes.retake.waiting_unknown");
  show();
  detail.confirmYes.disabled = false;
  if (!detail.confirm.hidden) detail.confirmYes.focus();
}

async function sendRemark() {
  const detail = page.detail;
  const data = page.state?.takes;
  const take = data?.chapter?.takes?.[chosen.take];
  const text = detail.input.value;
  if (!take || detail.busy) return;
  if (!text.trim()) {
    setText(detail.remarkError, t("takes.remark.empty"));
    detail.input.focus();
    return;
  }
  detail.busy = true;
  detail.send.disabled = true;
  setText(detail.remarkError, "");
  setText(detail.remarkSaid, "");
  try {
    await api.post("/api/remarks", { volume: data.volume, chapter: data.chapter.chapter,
      segment: take.segments[0], take: take.key, text });
    detail.input.value = "";
    setText(detail.remarkSaid, t("takes.remark.said"));
    stale.chapter = true;
    await reload(page.state);
  } catch (error) {
    showError(detail.remarkError, error);
  } finally {
    detail.busy = false;
    detail.send.disabled = false;
  }
}

async function askRetake() {
  const detail = page.detail;
  const data = page.state?.takes;
  const take = data?.chapter?.takes?.[chosen.take];
  if (!take || detail.busy || detail.confirmYes.disabled) return; // the count not shown yet
  detail.busy = true;
  detail.confirmYes.disabled = detail.confirmNo.disabled = true;
  setText(detail.retakeError, "");
  try {
    await api.post(`/api/volumes/${data.volume}/retake`, { chapter: data.chapter.chapter,
      segment: take.segments[0] });
    detail.confirm.hidden = true;
    setText(detail.retakeSaid, t("takes.retake.said"));
    detail.retakeFollow.hidden = false;
    detail.retakeFollow.focus();
  } catch (error) {
    detail.confirm.hidden = true;
    detail.retakeButton.hidden = false;
    showError(detail.retakeError, error);
  } finally {
    detail.busy = false;
    detail.confirmYes.disabled = detail.confirmNo.disabled = false;
  }
}

// -- the tab ------------------------------------------------------------------------------

// The page dropped (rebuilt, or the tab emptied): its players are stopped and let go, so that
// none goes on sounding detached from the page.
function dropPage() {
  if (!page) return;
  page.player.destroy();
  dropListenPlayers();
  page = null;
}

function render(panel, state) {
  const data = state.takes;
  if (!volumesOf(state.overview).length) {
    dropPage();
    emptyState(panel, "empty.takes", awaiting(state, "overview"));
    return;
  }
  if (!page || !panel.contains(page.chapter)) {
    dropPage();
    buildPage(panel);
  }
  page.state = state;
  followFocus(state);
  page.loading.hidden = !awaiting(state, "takes");
  if (!data) page.listen.hidden = page.chapter.hidden = true; // nothing to say of them yet
  if (!data || (chosen.volume && data.volume !== chosen.volume)) {
    // a choice made elsewhere (another tab), or nothing fetched yet: fetch it now, once
    // (a failure waits for the next turn of the loop)
    if (!loading && asked !== (chosen.volume ?? "")) {
      asked = chosen.volume ?? "";
      reload(state);
    }
    if (!data) return;
  }
  setText(page.headError, "");
  updateHead(state, data);
  updateCounts(data);
  updateListen(data);
  updateChapter(data);
  updateElsewhere(data);
  if (data.chapters && !data.chapters.restricted && (data.chapters.chapters ?? []).length
    && (data.chapters.chapters ?? []).every((c) => c.state === "not_assembled")) {
    setText(page.chapterState, t("takes.none_assembled"));
  }
  if (scrollTo === "to-listen" && !page.listen.hidden) {
    scrollTo = null;
    page.listenTitle.scrollIntoView?.({ block: "start" });
    page.listenTitle.focus();
  } else if (scrollTo === "take" && page.cells[chosen.take]) {
    scrollTo = null;
    keepInView(page.cells[chosen.take]);
    page.detail.title.scrollIntoView?.({ block: "nearest" });
    page.cells[chosen.take].focus();
  }
}
