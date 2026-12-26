// The Takes view of a volume: a chapter heard take by take, what the tool says deserves an ear,
// a remark left on a take, a take made again.
//
// The volume is the address's, and so is the chapter, chosen in the list at the left (views.js
// shownVolume, shownChapter); none named, or one the volume does not have: the first one made.
// At the right, of that chapter: the places to listen to (lot 1's three lists in one: extracts to
// relisten, takes kept under the threshold, speech tags spoken alone), or those under the
// threshold, or the takes with a remark, each with a player that plays it in context, the book's
// words, why it is there in plain sentences, and its measures folded under "Details". Then the whole of it: one player for the
// chapter file (served in parts: seeking fetches only what is needed) and one cell per take in
// reading order. The take playing is highlighted and kept in view, unless the owner is scrolling
// the cells by hand; only the two cells concerned change at each tick of the sound. A click on a
// cell plays the take alone (a region of the chapter, stopped on a timer:
// playback.createRegionStop) and shows it: its text, voice, emotion, verdict and tries, the
// remarks left on it, a remark to leave, "Make it again now".
//
// The counts are those the server gives with the chapters: takes, as on the view's tab. A remark
// begun is kept in the page's memory, by the line its take reads, with the take last chosen in
// each chapter: both are found again on coming back; loading the page again loses them.
//
// A volume past the owner's reading has no such view (its counts are on its Summary). The view
// fetches only while it is shown; a chapter is fetched again only when it was assembled again (its
// version) or after a remark. Every text of the book is set as text, never as HTML.

import { api, ApiError } from "./api.js";
import { keyLine, pill } from "./components.js";
import { icon } from "./icons.js";
import { indexAt, mayFollow } from "./playback.js";
import { createPlayer, installShortcuts, shortcutHelp } from "./player.js";
import { hashOf } from "./routes.js";
import { emotionName, format, refusalText, t, tn } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, openView, registerSource, registerView,
  shownChapter, shownView, shownVolume, volumesOf } from "./views.js";

const MAX_TEXT = 10000; // the remark log's limit
const SHORT_TEXT = 120; // characters of a line shown in the "to listen" list
const SHORT_TAKE_WORDS = 2; // a take of so few words, or shorter than this in seconds: the
const SHORT_TAKE_SECONDS = 1; // listening model is often wrong on it
const RUNS_SAID = 3; // differences of one take said in full; the others counted
const LONG_PAUSE = 1.5; // seconds of silence before a take that the strip shows as a gap
const LISTEN_SHOWN = 5; // places to listen to shown with their player; the others folded
const TIME_EXAMPLE = "3:12:40"; // an instant of the book, as a player shows it
const FILTERS = ["listen", "below", "remarks"]; // which places the list holds

const chosen = { volume: null, chapter: null, take: null }; // what is shown (followAddress)
let address = null; // the last address acted on
const drafts = new Map(); // the remarks begun, by the line of their take (draftKey)
const lastTakes = new Map(); // "volume/chapter" -> the take last chosen there (chosen.was)
let filter = "listen";
let stale = false; // fetch the chapter again at the next load
let followed = null; // the last state.focus.takes acted on
let scrollTo = null; // a place of the tab to bring into view at the next render
let jump = null; // the take an instant of the book fell on, until its chapter is shown
let page = null;
let loading = null; // the load in flight (selection changes wait for it)
let asked = null; // what the render last fetched by itself (once per choice)

// -- the data ------------------------------------------------------------------------------

// The volume of the address and its chapter (none named: the first one made): acted on once per
// address, so that the chapter shown without being named there stays.
function followAddress() {
  if (shownView() !== "takes") return; // left meanwhile: what is shown here stays
  const now = `${shownVolume()}/${shownChapter() ?? ""}`;
  if (now === address) return;
  address = now;
  if (jump && (shownVolume() !== jump.volume || shownChapter() !== jump.chapter)) jump = null;
  if (shownVolume() === chosen.volume && shownChapter() === chosen.chapter) return;
  if (shownVolume() === chosen.volume) scrollTo = "top"; // elsewhere the shell does it
  chosen.volume = shownVolume();
  chosen.chapter = shownChapter();
  chosen.take = null;
}

function pickChapter(chapters) {
  const list = chapters?.chapters ?? [];
  if (chosen.chapter && list.some((c) => c.chapter === chosen.chapter)) return chosen.chapter;
  const first = list.find((c) => c.state === "assembled") ?? list[0];
  chosen.chapter = first ? first.chapter : null;
  chosen.take = null;
  return chosen.chapter;
}

async function load(client, previous) {
  const { volume } = chosen;
  if (!volume) return { volume: null };
  const kept = previous && previous.volume === volume ? previous : {};
  const chapters = await client.get(`/api/volumes/${volume}/chapters`);
  if (chosen.volume !== volume) return load(client, previous); // another one meanwhile
  const name = chapters.restricted ? null : pickChapter(chapters);
  const listed = (chapters.chapters ?? []).find((c) => c.chapter === name);
  let { chapter = null, listen = null } = kept;
  if (!name) chapter = listen = null;
  // another chapter, or this one assembled again (version), or what its view shows changed
  // (revision)
  else if (chapter?.chapter !== name || chapter.version !== listed.version
    || chapter.revision !== listed.revision || stale) {
    stale = false;
    [listen, chapter] = await Promise.all([listed.state === "assembled"
      ? client.get(`/api/volumes/${volume}/to-listen`, { chapter: name }) : null,
    client.get(`/api/volumes/${volume}/chapters/${name}`)]);
  }
  return { volume, chapters, listen, chapter };
}

registerSource("takes", async (client, previous, state) => {
  followAddress();
  followFocus(state);
  return loading ?? load(client, previous); // the render may be fetching a choice already
}, { view: "takes" });

registerView("takes", render);

// What another view asked this one to show first (state.focus.takes): its list.
function followFocus(state) {
  const focus = state.focus?.takes;
  if (!focus || focus === followed) return;
  followed = focus;
  if (focus.list === "to-listen") {
    scrollTo = "to-listen";
    filter = "listen";
  }
}

// A choice of the owner: fetch what it needs now, then show it (no wait for the next turn).
async function reload(state) {
  if (loading) await loading.catch(() => {});
  loading = load(api, state.takes);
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
  const text = refusalText(key, error?.data);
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

const dotted = (parts) => parts.filter((part) => part).join(t("music.transition.sep"));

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
  page = { panel, chapterKey: null, listenScope: null, listenKey: null, restKey: null,
    listenAudio: new Map(), listenOpen: false, detailsOpen: new Set(), cells: [], starts: [], playing: -1, lastManual: 0,
    players: [], restPlayers: [] };

  // the chapters of the volume
  page.side = element("nav", "chapter-list card");
  page.side.setAttribute("aria-label", t("takes.chapters"));
  page.links = [];

  page.headError = element("p", "action-error");
  page.headError.setAttribute("role", "alert");
  page.headError.hidden = true;
  page.time = buildTime();
  page.chapterState = element("p", "card pad chapter-state");
  page.chapterState.hidden = true;
  page.loading = element("p", "empty", t("follow.loading"));

  // which places the list holds, and the keys
  page.toolbar = element("div", "toolbar");
  const choices = element("div", "toolbar take-filters");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", t("takes.filter"));
  page.chips = FILTERS.map((name) => {
    const chip = element("button", "chip");
    chip.type = "button";
    chip.addEventListener("click", () => {
      filter = name;
      render(page.panel, page.state);
    });
    choices.append(chip);
    return chip;
  });
  const keys = element("p", "hint take-keys");
  keys.append(keyLine(element("span"), t("takes.keys.space")),
    keyLine(element("span"), t("takes.keys.arrows")));
  page.toolbar.append(choices, keys);

  // to listen
  page.listen = element("section", "to-listen");
  page.listenTitle = element("h2", "visually-hidden", t("takes.listen.title"));
  page.listenTitle.id = nextId("takes-listen-title");
  page.listenTitle.tabIndex = -1;
  page.listen.setAttribute("aria-labelledby", page.listenTitle.id);
  page.listenHint = element("p", "hint", t("takes.listen.hint"));
  page.listenWhole = element("p", "hint", t("takes.listen.whole"));
  page.listenWhole.hidden = true;
  page.listenAgain = element("p", "action-said listen-again");
  page.listenAgain.setAttribute("role", "status");
  page.listenAgain.hidden = true;
  page.listenEmpty = element("p", "card pad hint listen-empty");
  // the first places, then the others (in the page only once asked for), then the control
  // that shows or folds them
  page.listenCard = element("div", "card listen-card");
  page.listenList = element("ol", "listen-list");
  page.listenRest = element("ol", "listen-list listen-rest");
  page.listenRest.setAttribute("start", String(LISTEN_SHOWN + 1));
  page.listenRest.id = nextId("takes-listen-rest");
  page.listenRest.hidden = true;
  page.listenMore = element("button", "listen-more");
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
  page.listenCard.append(page.listenList, page.listenRest, page.listenMore);
  page.listen.append(page.listenTitle, page.listenWhole, page.listenAgain, page.listenEmpty,
    page.listenHint, page.listenCard);

  // the chapter
  page.chapter = element("section", "chapter");
  page.chapterTitle = element("h2");
  page.chapterTitle.id = nextId("takes-chapter-title");
  page.chapter.setAttribute("aria-labelledby", page.chapterTitle.id);
  page.chapterFacts = element("span", "hint");
  page.legend = element("span", "legend");
  for (const [mark, sign, key] of [["mark-listen", "\u2022", "listen"],
    ["mark-listen mark-below", "", "below"], ["mark-remark", "", "remark"],
    ["playing", "", "playing"]]) {
    const one = element("span");
    const cell = element("span", `take-sign ${mark}`, sign);
    cell.setAttribute("aria-hidden", "true"); // the word beside it says the same
    one.append(cell, element("span", null, t(`takes.legend.${key}`)));
    page.legend.append(one);
  }
  page.chapterHead = element("div", "title-row chapter-head");
  const title = element("div", "chapter-title");
  title.append(page.chapterTitle, page.chapterFacts);
  page.chapterHead.append(title, page.legend);
  page.chapterNote = element("p", "action-said");
  page.chapterNote.setAttribute("role", "status");
  page.chapterNote.hidden = true;
  page.timeSaid = element("p", "action-said"); // beside the take shown: what the instant fell on
  page.timeSaid.setAttribute("role", "status");
  page.timeSaid.hidden = true;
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
  page.chapterCard = element("div", "card pad chapter-card");
  page.chapterCard.append(page.player.element, page.strip, page.stripHelp);
  page.detail = buildDetail();
  page.others = element("section", "other-remarks card pad");
  const othersTitle = element("h3", null, t("takes.remarks.others"));
  othersTitle.id = nextId("takes-other-remarks");
  page.others.setAttribute("aria-labelledby", othersTitle.id);
  page.othersList = element("ul", "remarks");
  page.others.append(othersTitle, element("p", "hint", t("takes.remarks.others_hint")),
    page.othersList);
  page.others.hidden = true;
  page.chapter.append(page.chapterHead, page.chapterNote, page.timeSaid, page.chapterCard,
    page.detail.root, page.others);

  // the remarks of chapters the list no longer holds (not kept, or no longer annotated)
  page.elsewhere = element("section", "elsewhere-remarks card pad");
  const elsewhereTitle = element("h2", null, t("takes.remarks.elsewhere"));
  elsewhereTitle.id = nextId("takes-elsewhere-remarks");
  page.elsewhere.setAttribute("aria-labelledby", elsewhereTitle.id);
  page.elsewhereList = element("ul", "remarks");
  page.elsewhere.append(elsewhereTitle, element("p", "hint", t("takes.remarks.elsewhere_hint")),
    page.elsewhereList);
  page.elsewhere.hidden = true;

  page.main = element("div", "takes-main");
  page.main.append(page.time.root, page.headError, page.chapterState, page.loading, page.toolbar,
    page.listen, page.chapter, page.elsewhere, shortcutHelp());
  const columns = element("div", "takes-columns");
  columns.append(page.side, page.main);
  panel.replaceChildren(columns);
}

// "Go to an instant of the book": what the owner heard in the finished book, found here.
function buildTime() {
  const time = { root: element("form", "toolbar book-time"), volume: null };
  time.label = element("label", null, t("takes.time.label"));
  time.input = element("input");
  time.input.type = "text";
  time.input.id = nextId("takes-time");
  time.input.maxLength = 20;
  time.input.autocomplete = "off";
  time.input.placeholder = TIME_EXAMPLE;
  time.label.htmlFor = time.input.id;
  time.send = element("button", "action", t("takes.time.go"));
  time.send.type = "submit";
  time.error = element("p", "action-error");
  time.error.setAttribute("role", "alert");
  time.error.hidden = true;
  time.root.append(time.label, time.input, time.send, time.error);
  time.root.addEventListener("submit", (event) => {
    event.preventDefault();
    goToTime();
  });
  return time;
}

function buildDetail() {
  const detail = { root: element("section", "take-detail card pad") };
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
  detail.retakeFollow.addEventListener("click", () => openView("summary", { volume: page.state?.takes?.volume }));

  detail.root.append(detail.title, actions, detail.text, detail.facts, detail.remarksTitle,
    detail.remarks, detail.form, detail.retake);
  detail.root.hidden = true;
  return detail;
}

// -- the chapters ---------------------------------------------------------------------------

// A chapter of the list: its name, how long it is, how many of its takes are to listen to (a
// check when nothing is, never for one to be heard whole, which says so); one that cannot be
// heard says why instead.
function chapterLink(volume, chapter) {
  const link = element("a", "chapter-link");
  link.setAttribute("href", hashOf({ view: "takes", volume, chapter: chapter.chapter }));
  link.append(element("span", "chapter-name", t("takes.chapter_name",
    { chapter: chapter.chapter })));
  if (chapter.state !== "assembled") {
    link.append(element("span", "chapter-why", word("takes.state", chapter.state)));
    return link;
  }
  const length = element("span", "chapter-length", clock(chapter.seconds));
  length.setAttribute("aria-hidden", "true"); // said in full below
  const listen = chapter.to_listen ? tn("count.to_listen", chapter.to_listen)
    : chapter.whole ? "" : t("takes.nothing_to_listen");
  const badge = element("span", chapter.to_listen ? "badge" : "badge quiet",
    chapter.to_listen ? String(chapter.to_listen) : undefined);
  if (!chapter.to_listen) badge.append(icon(chapter.whole ? "ear" : "check"));
  badge.setAttribute("aria-hidden", "true");
  const facts = format.list([tn("count.takes", chapter.takes), format.duration(chapter.seconds),
    listen].filter((part) => part));
  link.title = facts;
  link.append(length, badge, element("span", "visually-hidden", facts));
  if (chapter.whole) link.append(element("span", "chapter-why", t("takes.whole")));
  return link;
}

function updateChapters(data) {
  const chapters = data.chapters?.restricted ? [] : data.chapters?.chapters ?? [];
  const key = JSON.stringify([data.volume, chapters]);
  if (page.chaptersKey !== key) {
    page.chaptersKey = key;
    // the one that holds the focus keeps it
    const focused = page.links.findIndex((link) => link === document.activeElement);
    page.links = chapters.map((chapter) => chapterLink(data.volume, chapter));
    page.side.replaceChildren(...page.links);
    page.names = chapters.map((chapter) => chapter.chapter);
    if (focused >= 0) page.links[focused]?.focus();
  }
  page.links.forEach((link, index) => {
    if (page.names[index] === chosen.chapter) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  });
  page.side.hidden = chapters.length === 0;
}

// An address that names a chapter the volume does not have: it names the one shown instead.
function nameChapter(data) {
  const names = data.chapters?.chapters?.map((chapter) => chapter.chapter);
  if (!names || shownChapter() === null || names.includes(shownChapter())) return;
  if (shownView() !== "takes" || shownVolume() !== data.volume) return;
  openView("takes", { volume: data.volume, chapter: chosen.chapter, quiet: true, replace: true });
}

// -- to listen ----------------------------------------------------------------------------

// The number of a take, its score and its threshold, its tries.
function checkFacts(check) {
  return [t("takes.check.take", { number: check.index + 1 }),
    typeof check.score === "number" ? t("takes.check.score", {
      score: format.number(check.score), threshold: format.number(check.threshold) }) : "",
    typeof check.tries === "number" && check.tries > 0 ? tn("takes.check.tries", check.tries)
      : ""];
}

// What a word or a run of words is, without the punctuation around it.
const trimmed = (text) => text.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{M}\p{N}]+$/gu, "");

// The words expected, or heard, of a run of differing words: the book's, never those sent to
// the engine.
function runWords(words, run, side) {
  if (side === "expected" && run.book) return trimmed(run.book);
  return trimmed(joined((words[side] ?? []).slice(...run[side]), side === "heard"));
}

const runsOf = (check) => check.words?.runs ?? [];

// Too short for the listening model to be trusted: two words, or less than a second.
function isShort(check) {
  const words = (check.words?.expected ?? []).filter((word) => trimmed(word.text));
  return words.length <= SHORT_TAKE_WORDS || check.take?.seconds < SHORT_TAKE_SECONDS;
}

// What was heard instead of what, in one take: a sentence per run of differing words.
function differences(check) {
  const runs = runsOf(check);
  if (!runs.length) return [];
  if (isShort(check)) {
    const heard = trimmed(joined(check.words.heard ?? [], true));
    return [heard ? t("takes.say.short", { heard: short(heard) }) : t("takes.say.short_nothing")];
  }
  const said = runs.slice(0, RUNS_SAID).map((run) => t(`takes.say.${run.op}`, {
    heard: short(runWords(check.words, run, "heard")),
    expected: short(runWords(check.words, run, "expected")) }));
  const more = runs.length - said.length;
  return more ? [...said, tn("takes.say.more", more)] : said;
}

const unique = (items) => [...new Set(items)];

// Why a place is to listen to, in plain sentences: the words, then what the place is, then
// what else the checks found; no figure (the details hold them).
function sentences(entry) {
  const checks = entry.checks ?? [];
  const reasons = entry.reasons ?? [];
  const said = checks.flatMap(differences);
  for (const reason of ["tag", "tag_alone", "changed"]) {
    if (reasons.includes(reason)) said.push(t(`takes.say.${reason}`));
  }
  const parts = !reasons.includes("suspect") ? []
    : unique(checks.flatMap((check) => check.suspicion?.parts ?? []).map((part) => part.code));
  if (reasons.includes("suspect")) {
    said.push(parts.length ? t("takes.say.suspect",
      { parts: format.list(parts.map((code) => word("takes.suspect", code))) })
      : t("takes.say.suspect_only"));
  }
  // said above already: the words that differ, a tag spoken alone, what makes a take suspect
  const others = unique(checks.flatMap((check) => check.reasons ?? []).map((one) => one.code))
    .filter((code) => code !== "text_mismatch" && !reasons.includes(code)
      && !parts.includes(code));
  if (others.length) {
    said.push(t("takes.say.reasons",
      { reasons: format.list(others.map((code) => word("refusal", code))) }));
  }
  if (!said.length && isBelow(reasons)) { // no words kept with the take: none were compared
    said.push(t(checks.some((check) => check.words) ? "takes.say.below"
      : "takes.say.below_unheard"));
  }
  return said;
}

// Where the first differing word of the take that is found in the book's text stands there: of
// several places, the one nearest to the word's own rank. A word heard in excess: the word
// before it.
function placeInText(text, check) {
  const expected = check.words.expected ?? [];
  for (const run of runsOf(check)) {
    const [from] = run.expected;
    const words = run.op === "extra" ? expected[Math.max(0, from - 1)]?.text ?? ""
      : runWords(check.words, run, "expected");
    const first = trimmed(words.split(/\s+/)[0]);
    if (!first) continue;
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])${first.replace(/[^\p{L}\p{M}\p{N}\s]/gu,
      "\\$&")}(?![\\p{L}\\p{N}])`, "giu");
    const near = (from / expected.length) * text.length;
    const found = [...text.matchAll(pattern)].map((match) => match.index)
      .sort((a, b) => Math.abs(a - near) - Math.abs(b - near));
    if (found.length) return { at: found[0], length: first.length };
  }
  return null;
}

// The book's own words of a take, shortened around its first differing word.
function excerpt(text, check) {
  const place = text && text.length > SHORT_TEXT && check ? placeInText(text, check) : null;
  let start = place ? Math.min(place.at + Math.round((place.length - SHORT_TEXT) / 2),
    text.length - SHORT_TEXT) : 0;
  if (start <= 0) return short(text);
  // whole words at both ends
  const space = text.slice(start - 1, place.at).search(/\s/);
  start = space < 0 ? place.at : start + space;
  let end = Math.min(start + SHORT_TEXT, text.length);
  if (end < text.length) {
    const cut = text.slice(0, end + 1).search(/\s\S*$/);
    if (cut >= place.at + place.length) end = cut;
  }
  return `\u2026${text.slice(start, end).trim()}${end < text.length ? "\u2026" : ""}`;
}

// A place to listen to: its player, the book's words, why it is here in plain sentences, and
// the measures folded under "Details". Only the first LISTEN_SHOWN are in the page until the
// owner asks for the others.
function listenItem(entry, players) {
  const item = element("li", "listen-entry");
  const checks = entry.checks ?? [];
  // the take concerned: the first whose words differ (none: the place's first take, whose own
  // start, voice and text the place gives); the button leads to it
  const wrong = checks.find((check) => runsOf(check).length);
  const time = clock(wrong?.take?.start ?? entry.at ?? entry.start);
  const head = element("div", "listen-head");
  const show = element("button", "action small", t("takes.listen.show"));
  show.type = "button";
  show.addEventListener("click", () => showInChapter(wrong?.index ?? entry.takes[0]));
  head.append(element("b", "listen-at", time), element("span", "listen-facts",
    voiceName(wrong?.take ? wrong.take.voice : entry.voice)), show);
  const player = createPlayer({ url: entry.audio, region: entry.region,
    seconds: entry.end - entry.start,
    label: t("takes.listen.player", { chapter: entry.chapter, time }) });
  players.push(player);
  item.append(head, player.element,
    element("p", "line-text", excerpt(wrong?.take?.text ?? entry.text, wrong)));
  const said = sentences(entry);
  if (said.length) {
    const box = element("div", "listen-say");
    box.append(...said.map((sentence) => element("p", null, sentence)));
    item.append(box);
  }
  item.append(detailsOf(entry));
  if (entry.remarks?.length) {
    const remarks = element("ul", "remarks");
    remarks.append(...entry.remarks.map((remark) => remarkItem(remark)));
    item.append(remarks);
  }
  return item;
}

// All that was measured on a place, folded: the reasons it is here, then each of its takes.
// Open, it stays so when the list is built again.
function detailsOf(entry) {
  const box = element("details", "listen-details fold");
  const place = entry.takes.join("+");
  box.open = page.detailsOpen.has(place);
  box.addEventListener("toggle", () => {
    if (box.open) page.detailsOpen.add(place);
    else page.detailsOpen.delete(place);
  });
  box.append(element("summary", null, t("takes.listen.details")));
  if (entry.reasons?.length) {
    const why = element("div", "listen-why");
    why.append(...entry.reasons.map((reason) => pill(
      reason === "below_threshold" ? "warn" : "none", word("takes.reason", reason))));
    box.append(why);
  }
  const checks = entry.checks ?? [];
  if (checks.length) box.append(...checks.map(checkBlock));
  else { // a take with a remark, not to listen to
    box.append(element("p", "check-head", format.list(entry.takes.map((index) =>
      t("takes.check.take", { number: index + 1 })))));
  }
  // what the marks on these words mean
  const marks = marksOf(checks);
  if (marks.size) box.append(element("p", "hint check-legend", t("takes.check.legend")));
  if (marks.has("excused")) {
    box.append(element("p", "hint check-legend", t("takes.check.excused")));
  }
  return box;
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

const spaced = (word, i, joinEnds) => i > 0 && !(joinEnds && WORD_END.test(word.text));

function wordsLine(words, joinEnds = false) {
  const line = element("div", "check-line");
  words.forEach((word, i) => {
    if (spaced(word, i, joinEnds)) line.append(" ");
    line.append(wordNode(word));
  });
  return line;
}

// The same words as plain text.
function joined(words, joinEnds = false) {
  return words.map((word, i) => (spaced(word, i, joinEnds) ? " " : "") + word.text).join("");
}

const DIFFERENCES = ["replaced", "missing", "extra"];

// Whether all that differs is Whisper's spelling of words said right.
function onlySpelling(words) {
  const differ = [...(words.expected ?? []), ...(words.heard ?? [])]
    .filter((word) => (word.marks ?? []).some((mark) => DIFFERENCES.includes(mark)
      || mark === "excused"));
  return differ.length > 0 && differ.every((word) => word.marks.includes("excused"));
}

// One take of a place to listen to: the words expected and the words heard, their differences
// marked, then each reason with its value, under its number, score and tries.
function checkBlock(check) {
  const block = element("div", "take-check");
  block.append(element("p", "check-head", dotted(checkFacts(check))));
  const rows = element("dl", "check-rows");
  const row = (label, ...nodes) => {
    const value = element("dd");
    value.append(...nodes);
    rows.append(element("dt", null, t(label)), value);
  };
  const { words } = check;
  if (words) {
    row("takes.check.expected", wordsLine(words.expected ?? []),
      ...(words.as_sent ? [element("p", "hint", t("takes.check.as_sent"))] : []));
    row("takes.check.heard", wordsLine(words.heard ?? [], true),
      ...(onlySpelling(words) ? [element("p", "hint", t("takes.check.only_spelling"))] : []));
  }
  const reasons = (check.reasons ?? []).map((reason) => t("takes.check.reason", {
    reason: word("refusal", reason.code), value: reasonValue(reason) }));
  const said = reasons.length ? [element("p", "check-reasons", format.items(reasons))] : [];
  if (check.suspicion) {
    const parts = (check.suspicion.parts ?? []).map((part) => t("takes.check.reason", {
      reason: word("takes.suspect", part.code), value: format.number(part.value) }));
    said.push(element("p", "check-suspicion", t("takes.check.suspicion", {
      value: format.number(check.suspicion.value), parts: format.items(parts) })));
  }
  if (said.length) row("takes.check.why", ...said);
  if (rows.children.length) block.append(rows);
  if (!words) block.append(element("p", "hint", t("takes.check.no_words")));
  return block;
}

// The marks the words of these takes carry, besides "equal".
function marksOf(checks) {
  return new Set(checks.flatMap((check) => [...(check.words?.expected ?? []), ...(check.words?.heard ?? [])])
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

const isBelow = (reasons) => (reasons ?? []).includes("below_threshold");
const takesOf = (entries) => entries.reduce((sum, entry) => sum + entry.takes.length, 0);

// The takes with a remark, each as a place of its own: the take alone, with what is said of it
// when it is to listen to.
function remarkedPlaces({ listen, chapter }) {
  const checks = new Map((listen.entries ?? []).flatMap((entry) => entry.checks ?? [])
    .map((check) => [check.index, check]));
  return (chapter.takes ?? []).filter((take) => take.remarks?.length).map((take) => ({
    chapter: chapter.chapter, takes: [take.index], reasons: take.listen, at: take.start,
    audio: chapter.audio, region: { start: take.start, end: take.end }, text: take.text,
    voice: take.voice, checks: checks.has(take.index) ? [checks.get(take.index)] : [],
    remarks: take.remarks }));
}

const PLACES = {
  listen: ({ listen }) => listen.entries ?? [],
  below: ({ listen }) => (listen.entries ?? []).filter((entry) => isBelow(entry.reasons)),
  remarks: remarkedPlaces,
};

// The places, each check with what the chapter says of its take: the book's words, the voice,
// where it starts, how long it is.
function withTakes(entries, chapter) {
  const takes = new Map((chapter.takes ?? []).map((take) => [take.index, take]));
  return entries.map((entry) => ({ ...entry, checks: (entry.checks ?? []).map((check) => {
    const take = takes.get(check.index);
    // the chapter gives each part of a line cut into several takes the whole line's text
    const text = (take?.part && check.book) || take?.text;
    return take ? { ...check, take: { text, voice: take.voice, start: take.start,
      seconds: take.end - take.start } } : check;
  }) }));
}

// How many takes each filter holds.
function countsOf({ chapter }) {
  const takes = chapter.takes ?? [];
  return { listen: takes.filter((take) => take.listen?.length).length,
    below: takes.filter((take) => isBelow(take.listen)).length,
    remarks: takes.filter((take) => take.remarks?.length).length };
}

function updateListen(data) {
  const shown = Boolean(data.listen) && data.chapter?.state === "assembled";
  page.listen.hidden = page.toolbar.hidden = !shown;
  // of another chapter, or by another filter: a list of its own
  const scope = shown ? `${data.volume}/${data.chapter.chapter}/${filter}` : null;
  const sameScope = page.listenScope === scope;
  if (!sameScope) {
    page.listenScope = scope;
    page.listenOpen = false;
    page.detailsOpen = new Set(); // the places whose details the owner opened
    page.listenAudio = new Map();
    page.listenKey = page.restKey = null;
    setText(page.listenAgain, "");
  }
  if (!shown) { // nothing of another chapter stays in the page
    if (sameScope) return;
    dropListenPlayers();
    page.listenList.replaceChildren();
    page.listenRest.replaceChildren();
    return;
  }
  const counts = countsOf(data);
  FILTERS.forEach((name, index) => {
    const chip = page.chips[index];
    const text = dotted([t(`takes.filter.${name}`), format.number(counts[name])]);
    if (chip.textContent !== text) chip.textContent = text;
    chip.setAttribute("aria-pressed", String(name === filter));
  });
  const entries = withTakes(PLACES[filter](data), data.chapter);
  const head = entries.slice(0, LISTEN_SHOWN);
  const others = entries.slice(LISTEN_SHOWN);
  if (!others.length) page.listenOpen = false;
  const rest = page.listenOpen ? others : [];
  // each part is rebuilt only when its own places change: unfolding the others keeps the
  // first ones and their players (one may be playing)
  const headKey = JSON.stringify(head);
  const restKey = JSON.stringify(rest);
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
    for (const entry of entries) page.listenAudio.set(placeOf(entry), entry.audio);
    // said once, at the list's head, as the chapter player says it of its own file
    setText(page.listenAgain, again ? tn("takes.listen.again", again) : "");
  }
  page.listenRest.hidden = rest.length === 0;
  page.listenMore.textContent = others.length
    ? tn(page.listenOpen ? "takes.listen.fewer" : "takes.listen.more", takesOf(others)) : "";
  page.listenMore.setAttribute("aria-expanded", String(page.listenOpen));
  page.listenMore.hidden = others.length === 0;
  if (page.listenFocus) { // just unfolded: the first place shown takes the focus
    page.listenFocus = false;
    page.restPlayers[0]?.button.focus(); // its first control: the player's play button
  }
  setText(page.listenEmpty, entries.length ? "" : t(`takes.empty.${filter}`));
  page.listenCard.hidden = entries.length === 0;
  page.listenHint.hidden = entries.length === 0 || filter === "remarks";
  page.listenWhole.hidden = !(data.listen.chapters ?? []).some((one) => one.whole
    && one.chapter === data.chapter.chapter);
}

function showInChapter(index) {
  chosen.take = index;
  scrollTo = "take";
  render(page.panel, page.state);
}

// The instant typed: its chapter opened (the address follows), its take chosen and shown as
// "Show in the chapter" does, once that chapter is there (render).
async function goToTime() {
  const { time } = page;
  const { volume } = chosen;
  if (time.send.disabled) return;
  setText(time.error, "");
  setText(page.timeSaid, "");
  time.send.disabled = true;
  try {
    const found = await api.get(`/api/volumes/${volume}/book-time`,
      { time: time.input.value.trim() });
    if (shownView() !== "takes" || shownVolume() !== volume) return; // left meanwhile
    jump = { volume, chapter: found.chapter, take: found.take, said: format.sentences([
      t("takes.time.said", { time: clock(found.seconds), chapter: found.chapter,
        at: clock(found.at), number: found.take + 1 }),
      found.approximate ? t("takes.time.approximate")
        : found.inside ? "" : t("takes.time.nearest"),
      found.older ? t("takes.time.older") : ""].filter((part) => part)) };
    openView("takes", { volume, chapter: found.chapter, quiet: true });
    if (page) render(page.panel, page.state); // the chapter shown already: nothing else would
  } catch (error) {
    showError(time.error, error);
  } finally {
    time.send.disabled = false;
  }
}

// Before the chapter is shown: the take the instant fell on becomes the one chosen in it. What
// was said of an instant goes with its chapter.
function followJump(data) {
  const name = data.chapter?.chapter;
  if (jump && data.volume === jump.volume && name === jump.chapter) {
    chosen.take = jump.take;
    scrollTo = "take";
    setText(page.timeSaid, jump.said);
    page.timeChapter = `${data.volume}/${name}`;
    jump = null;
  } else if (page.timeChapter !== `${data.volume}/${name}`) setText(page.timeSaid, "");
}

function updateTime(data) {
  const { time } = page;
  time.root.hidden = !(data.chapters?.chapters ?? []).length;
  if (time.volume === data.volume) return;
  time.volume = data.volume;
  time.input.value = "";
  setText(time.error, "");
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
// (its key; of several that share it, the one that reads its line, else the one at its place),
// else the one now reading its line (its first segment, the same part), else none:
// never the take that merely sits at the same place.
function sameTake(takes, was) {
  if (!was) return null;
  const same = takes.filter((take) => take.key === was.key);
  if (same.length) {
    return (same.find((take) => take.segments?.[0] === was.segment
      && (take.part?.[0] ?? 1) === was.part) ?? same.find((take) => take.index === was.index)
      ?? same[0]).index;
  }
  const reading = takes.filter((take) => take.segments?.[0] === was.segment);
  const found = reading[Math.min(was.part, reading.length) - 1];
  return found ? found.index : null;
}

// What the take chosen is, beyond its place: found again after a reassembly (``sameTake``).
function remember(chapter) {
  const picked = chapter?.takes?.[chosen.take];
  chosen.was = picked ? { key: picked.key, index: picked.index, segment: picked.segments?.[0],
    part: picked.part?.[0] ?? 1 } : null;
  if (picked) lastTakes.set(`${page.state.takes.volume}/${chapter.chapter}`, chosen.was);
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

// The take playing, from the chapter player's position (none before it was ever played): only
// the two cells concerned change, and the strip follows unless the owner scrolls it by hand.
function follow() {
  if (!page || !page.cells.length) return;
  const { audio } = page.player;
  const index = audio.paused && !audio.currentTime ? -1
    : indexAt(page.starts, audio.currentTime);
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

// The line a take reads, whatever take reads it: a remark begun stays with it once it is made
// again.
function draftKey(chapter, take) {
  return [page.state.takes.volume, chapter.chapter, take.segments?.[0], take.part?.[0] ?? 1]
    .join("/");
}

// Before another take is shown, or none: what was typed for this one.
function keepDraft(detail) {
  if (!detail.draft) return;
  if (detail.input.value) drafts.set(detail.draft, detail.input.value);
  else drafts.delete(detail.draft);
}

function updateDetail(chapter) {
  const detail = page.detail;
  const takes = chapter.takes ?? [];
  const take = takes[chosen.take];
  detail.root.hidden = !take;
  if (!take) return;
  // another take (or this one made again, or moved): its own draft, its own messages; two takes
  // of a chapter can share a key
  const shown = `${chapter.chapter}:${take.index}:${take.key}`;
  if (detail.shown !== shown) {
    detail.shown = shown;
    keepDraft(detail);
    detail.draft = draftKey(chapter, take);
    detail.input.value = drafts.get(detail.draft) ?? "";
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
  const emotion = take.emotion ? (take.nuance
    ? format.aside(emotionName(take.emotion), take.nuance) : emotionName(take.emotion)) : null;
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
// one), why its take is not certain (left at an instant of the finished book).
function remarkItem(remark, where = null) {
  const item = element("li");
  const when = element("time", "when", format.time(remark.at));
  if (remark.at) when.dateTime = remark.at;
  item.append(when, " ");
  if (where) item.append(element("span", "hint", where), " ");
  item.append(element("span", "line-text", remark.text));
  if (remark.changed) item.append(" ", element("span", "hint", t("takes.remark.changed")));
  if (remark.doubts?.length) {
    const why = remark.doubts.map((doubt) => t(`takes.remark.doubt.${doubt}`));
    item.append(" ", element("span", "hint",
      t("takes.remark.doubts", { why: format.items(why) })));
  }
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
  keepDraft(detail);
  detail.shown = detail.draft = null;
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
  setText(page.chapterTitle, t("takes.whole_chapter", { chapter: chapter.chapter }));
  page.chapterTitle.hidden = false;
  setText(page.chapterState, assembled ? "" : t(`takes.state_long.${chapter.state}`));
  page.chapterHead.hidden = page.chapterCard.hidden = !assembled;
  setText(page.chapterFacts, assembled ? dotted([tn("count.takes", chapter.takes.length),
    format.duration(chapter.seconds)]) : "");
  const key = `${data.volume}/${chapter.chapter}/${chapter.version}`;
  if (page.chapterKey !== key) {
    // another chapter, or this one assembled again (a retake): the player loads the new file
    // (a new address: the old one is no longer served), its region dropped; the take chosen
    // stays chosen when it still exists
    const again = page.chapterKey?.startsWith(`${data.volume}/${chapter.chapter}/`) === true;
    page.chapterKey = key;
    page.player.load(assembled ? chapter.audio : null, chapter.seconds ?? NaN);
    setText(page.chapterNote, again ? t("takes.chapter.again") : "");
    buildStrip(assembled ? chapter : { takes: [] });
    if (again) chosen.take = sameTake(chapter.takes ?? [], chosen.was);
    else if (chosen.take === null) { // the one chosen when this chapter was left
      chosen.take = sameTake(chapter.takes ?? [], lastTakes.get(`${data.volume}/${chapter.chapter}`));
    } else if (chosen.take >= (chapter.takes ?? []).length) chosen.take = null;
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

// What a retake costs, as the GPU guard that applies to this work stands now (the Guard view's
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
  const { draft } = detail; // another take may be shown when the answer comes
  detail.busy = true;
  detail.send.disabled = true;
  setText(detail.remarkError, "");
  setText(detail.remarkSaid, "");
  try {
    await api.post("/api/remarks", { volume: data.volume, chapter: data.chapter.chapter,
      segment: take.segments[0], take: take.key, text });
    drafts.delete(draft);
    if (detail.draft === draft) {
      detail.input.value = "";
      setText(detail.remarkSaid, t("takes.remark.said"));
    }
    stale = true;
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

// -- the view -----------------------------------------------------------------------------

// The page dropped (rebuilt, or the view emptied): its players are stopped and let go, so that
// none goes on sounding detached from the page.
function dropPage() {
  if (!page) return;
  keepDraft(page.detail);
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
  followAddress();
  followFocus(state);
  page.loading.hidden = !awaiting(state, "takes");
  const other = data?.volume !== chosen.volume; // nothing fetched yet, or of the volume left
  const wanted = `${chosen.volume}/${chosen.chapter ?? ""}`;
  if (other || (chosen.chapter && data.chapter && data.chapter.chapter !== chosen.chapter)) {
    // chosen by the address: fetched now, once (a failure waits for the next turn of the loop)
    if (!loading && asked !== wanted) {
      asked = wanted;
      reload(state);
    }
  } else asked = null;
  if (other) {
    // never another volume's takes, nor its sound
    page.loading.hidden = Boolean(state.failures?.takes) || !page.headError.hidden;
    updateChapters({});
    updateTime({});
    updateListen({ listen: null });
    updateChapter({ chapter: null });
    updateElsewhere({});
    return;
  }
  setText(page.headError, "");
  updateChapters(data);
  updateTime(data);
  followJump(data);
  updateListen(data);
  updateChapter(data);
  updateElsewhere(data);
  if (data.chapters && !data.chapters.restricted && (data.chapters.chapters ?? []).length
    && (data.chapters.chapters ?? []).every((c) => c.state === "not_assembled")) {
    setText(page.chapterState, t("takes.none_assembled"));
  }
  if (scrollTo === "top" && data.chapter?.chapter === chosen.chapter) {
    scrollTo = null;
    page.main.scrollIntoView?.({ block: "start" });
  } else if (scrollTo === "to-listen" && !page.listen.hidden) {
    scrollTo = null;
    page.listenTitle.scrollIntoView?.({ block: "start" });
    page.listenTitle.focus();
  } else if (scrollTo === "take" && page.cells[chosen.take]) {
    scrollTo = null;
    keepInView(page.cells[chosen.take]);
    page.chapterHead.scrollIntoView?.({ block: "start" }); // the cells, and the take under them
    page.cells[chosen.take].focus({ preventScroll: true });
  }
  nameChapter(data);
}
