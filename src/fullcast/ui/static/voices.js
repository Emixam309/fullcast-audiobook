// The Voices view of a volume: its voices heard, approved or refused, and an audition launched.
//
// The volume is the address's, and so is the voice open, by its id (views.js shownVolume,
// shownVoice). A card per voice, those with the most lines first: its lines, its state in words,
// the emotions it has a reference for and what it lacks. A search and filters choose the cards
// shown; the filters' counts are those of the whole volume, as its tab and Home count them. The
// cards are one stop of the Tab key: the arrows move from voice to voice, Enter or a click opens
// one, in a panel at their right (under them in a narrow window: voices.css).
//
// The panel: the voice's state in a sentence (refused on a date, with the owner's remark, as long
// as that remark is open; approved on a date, to approve, changed since its approval, cannot be
// approved yet and why), its references by key, each with a player, its
// transcript and what `fullcast cast check` says of it; its audition examples with their
// players and an audition of this voice; one remark; Approve and Refuse, each confirmed on the
// page (a refusal needs the remark). Above the cards, an audition of every voice still to
// approve, with what it costs (the GPU, as the guard stands). Arriving from a request (the
// Requests view) opens that voice and says which requests its decision answers.
//
// Only the open voice has players: a cast of 60 voices builds no other <audio> element. A remark
// begun is kept in the page's memory, by volume and voice; loading the page again loses it. A
// volume past the owner's reading has no such view (its counts are on its Summary). Every text
// of the book or of the cast is set as text, never as HTML. The view fetches only while it is
// shown.

import { api, ApiError } from "./api.js";
import { pill, setPill } from "./components.js";
import { icon } from "./icons.js";
import { createPlayer, installShortcuts, markGroup, shortcutHelp } from "./player.js";
import { emotionName, format, refusalText, t, tn, volumeInline, volumeName } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, openView, registerSource, registerView,
  shownView, shownVoice, shownVolume, volumesOf } from "./views.js";

const MAX_TEXT = 10000; // the remark log's limit

const NARROW = "(max-width: 1199px)"; // the open voice is under the cards (voices.css)

const DECIDED = ["approved", "refused"]; // the states that wait for no approval

// Which voices each filter shows. To approve, and to complete: as the volume's card counts them
// (facts.py), so that the tab, Home and this view never disagree.
const FILTERS = {
  all: () => true,
  to_approve: (voice) => voice.required && !DECIDED.includes(voice.state),
  refused: (voice) => voice.state === "refused",
  incomplete: (voice) => voice.findings.some((f) => f.level === "error" && f.code !== "approval"),
  approved: (voice) => voice.state === "approved",
  optional: (voice) => !voice.required && !DECIDED.includes(voice.state),
};

const chosen = { volume: null, voice: null }; // what is shown (voice: its id)
let address = null; // the last address acted on
let filter = "all";
let search = "";
const drafts = new Map(); // the remarks begun, by volume and voice
let followed = null; // the last state.focus.voices acted on
let arrived = null; // the request the owner came from: { voice, volume, request }
let reveal = false; // a voice opened by its address, not brought into sight yet
let page = null;
let loading = null;
let asked = null;

// -- the data ------------------------------------------------------------------------------

// The volume and the voice of the address: acted on once per address, so that a voice opened
// without being named there stays.
function followAddress() {
  if (shownView() !== "voices") return; // left meanwhile: what is shown here stays
  const now = `${shownVolume()}/${shownVoice() ?? ""}`;
  if (now === address) return;
  address = now;
  if (shownVolume() !== chosen.volume) {
    chosen.volume = shownVolume();
    arrived = null;
    showEvery();
  }
  if (shownVoice() === chosen.voice) return; // named by this view itself
  chosen.voice = shownVoice();
  arrived = null; // a request's voice is opened once, not again over another address
  reveal = chosen.voice !== null;
}

// No filter and no search: every voice of the volume.
function showEvery() {
  filter = "all";
  search = "";
}

async function load(client) {
  const { volume } = chosen;
  if (!volume) return { volume: null };
  const data = await client.get(`/api/volumes/${volume}/voices`);
  return chosen.volume === volume ? { ...data, volume } : load(client);
}

registerSource("voices", async (client, previous, state) => {
  followAddress();
  followFocus(state);
  return loading ?? load(client); // the render may be fetching a choice already
}, { view: "voices" });

registerView("voices", render);

// What another view asked this one to show first (state.focus.voices): a voice of the volume and
// the request the owner came from, or the voices of a filter. Not what this one asked for itself.
function followFocus(state) {
  const focus = state.focus?.voices;
  if (!focus || focus === followed) return;
  followed = focus;
  if (focus.quiet) return;
  showEvery();
  if (focus.list in FILTERS) filter = focus.list;
  arrived = focus.voice ? focus : null;
  if (!arrived) return;
  chosen.voice = null; // found by its name once the volume is read
  if (page) page.focusDetail = true;
}

async function reload(state) {
  if (loading) await loading.catch(() => {});
  loading = load(api);
  try {
    state.voices = await loading;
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

function button(text, className = "action") {
  const node = element("button", className, text);
  node.type = "button";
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

function word(prefix, code, values = {}) {
  const key = `${prefix}.${code}`;
  const text = t(key, values);
  return text === key ? t(`${prefix}.unknown`, values) : text;
}

export function voiceName(voice) {
  return voice.narrator ? t("voice.narrator") : voice.name;
}

// Its name as a title: the narrator, who has none, with a capital.
export function titleOf(voice) {
  return voice.narrator ? t("voices.narrator") : voice.name;
}

// Its initial, in a disc beside its name.
function initialOf(voice) {
  const [first = ""] = /[\p{L}\p{N}]/u.exec(titleOf(voice)) ?? [];
  return first.toUpperCase();
}

const keyNames = (keys) => format.list(keys.map(emotionName));

// Without its capitals and accents: how a name is looked for.
export const plain = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

const dotted = (parts) => parts.filter((part) => part).join(t("music.transition.sep"));

let uid = 0;
function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

// A finding of `fullcast cast check` in words: its sentence, then how many lines it touches.
function findingText(finding) {
  const text = word("voices.finding", finding.code, { key: emotionName(finding.key) });
  const level = t(finding.level === "error" ? "voices.level.error" : "voices.level.warning");
  const said = format.sentences([level, text]);
  return typeof finding.count === "number" ? format.aside(said, tn("count.lines", finding.count))
    : said;
}

function blockedText(voice) {
  return format.items((voice.blocked ?? []).map((item) => word("voices.blocked", item.code,
    { key: emotionName(item.key) })));
}

// The state of a voice in a sentence; `part`: how an approval of the volume's block is said.
export function stateText(voice, part = t("voices.part.volume")) {
  if (voice.state === "refused") {
    return t("voices.state_long.refused", { date: format.day(voice.refusal?.at) });
  }
  if (voice.state === "approved") {
    if (!voice.approval?.recorded) return t("voices.state_long.approved_by_hand");
    return format.sentences([t("voices.state_long.approved_on", { date: voice.approval.date }),
      voice.approval?.part === "volume" ? part : ""]);
  }
  if (voice.state === "blocked") return t("voices.state_long.blocked", { reasons: blockedText(voice) });
  if (voice.state === "changed") {
    return t("voices.state_long.changed", { date: voice.approval?.date ?? "",
      keys: keyNames(voice.changed ?? []) });
  }
  return t(voice.required ? "voices.state_long.to_approve" : "voices.state_long.optional");
}

// What the owner wrote when they refused it; nothing for another voice.
export function refusalQuote(voice) {
  return voice.state === "refused" ? t("voices.refusal",
    { text: format.quoted(voice.refusal?.text ?? "") }) : "";
}

// -- the page -----------------------------------------------------------------------------

function buildPage(panel) {
  leaveEmptyState(panel);
  installShortcuts();
  page = { panel, listKey: null, detail: null, focusDetail: false };

  page.headError = element("p", "action-error");
  page.headError.setAttribute("role", "alert");
  page.headError.hidden = true;
  page.castNote = element("p", "action-error");
  page.castNote.hidden = true;
  page.castMessage = element("pre", "voices-cast-message");
  page.castMessage.hidden = true;

  // lines whose character has no voice, findings of the volume itself
  page.unvoiced = element("section", "card pad voices-unvoiced");
  page.unvoicedTitle = element("h3");
  page.unvoicedTitle.id = nextId("voices-unvoiced-title");
  page.unvoiced.setAttribute("aria-labelledby", page.unvoicedTitle.id);
  page.unvoicedList = element("ul");
  page.unvoiced.append(page.unvoicedTitle, page.unvoicedList);
  page.unvoiced.hidden = true;

  // the voices: a search and filters, then a card each, one tab stop, the arrows move
  page.list = element("section", "voices-list");
  page.listTitle = element("h2", "visually-hidden", t("voices.list.title"));
  page.listTitle.id = nextId("voices-list-title");
  page.list.setAttribute("aria-labelledby", page.listTitle.id);
  page.toolbar = element("div", "toolbar");
  const box = element("label", "search voice-search");
  page.search = element("input");
  page.search.type = "search";
  page.search.placeholder = t("voices.search");
  page.search.addEventListener("input", () => {
    search = page.search.value;
    render(page.panel, page.state);
  });
  box.append(icon("search"), element("span", "visually-hidden", t("voices.search")), page.search);
  const choices = element("div", "toolbar voice-filters");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", t("voices.filter"));
  page.chips = Object.keys(FILTERS).map((name) => {
    const chip = button("", "chip");
    chip.addEventListener("click", () => {
      filter = name;
      render(page.panel, page.state);
    });
    choices.append(chip);
    return chip;
  });
  page.toolbar.append(box, choices, element("span", "hint voices-sorted", t("voices.sorted")));
  // the audition of every voice still to approve, and the state of the last one
  page.audition = buildAudition(null);
  page.auditionState = element("p", "hint voices-audition-state");
  page.auditionState.setAttribute("role", "status");
  page.auditionState.hidden = true;
  page.listHelp = element("p", "hint", t("voices.list.help"));
  page.listHelp.id = nextId("voices-list-help");
  page.listEmpty = element("p", "empty", t("voices.list.empty"));
  page.noMatch = element("p", "card pad hint", t("voices.list.no_match"));
  page.noMatch.setAttribute("role", "status");
  page.listEmpty.hidden = page.noMatch.hidden = true;
  page.loading = element("p", "empty", t("follow.loading"));
  page.items = element("div", "voice-items");
  page.items.setAttribute("role", "group");
  page.items.setAttribute("aria-labelledby", page.listTitle.id);
  page.items.setAttribute("aria-describedby", page.listHelp.id);
  page.items.addEventListener("keydown", onListKey);
  page.items.addEventListener("click", onListClick);
  page.buttons = [];
  page.list.append(page.listTitle, page.toolbar, page.audition.root, page.auditionState,
    page.loading, page.listEmpty, page.noMatch, page.items, page.listHelp);

  // the open voice; none: what its place is for
  page.detailBox = element("section", "card voice-detail");
  page.detailBox.hidden = true;
  page.pick = element("p", "card pad hint voice-pick", t("voices.pick"));
  page.columns = element("div", "voices-columns");
  page.columns.append(page.list, page.detailBox, page.pick);

  panel.replaceChildren(page.headError, page.castNote, page.castMessage, page.unvoiced,
    page.columns, shortcutHelp());
}

// An audition: the button, then its confirmation with what it costs. `voice` null: every
// voice still to approve.
function buildAudition(voice) {
  const box = { root: element("div", "voices-audition"), voice };
  box.ask = button(t(voice ? "voices.audition.voice" : "voices.audition.all"));
  box.confirm = element("div", "confirm");
  box.confirm.setAttribute("role", "group");
  box.confirm.setAttribute("aria-label", t("voices.audition.confirm_label"));
  box.cost = element("p", null, t("voices.audition.cost.unknown"));
  box.cost.id = nextId("voices-audition-cost");
  box.confirm.setAttribute("aria-describedby", box.cost.id);
  box.yes = button(t("voices.audition.yes"));
  box.no = button(t("voices.audition.no"));
  box.confirm.append(box.cost, box.yes, box.no);
  box.confirm.hidden = true;
  box.said = element("p", "action-said");
  box.said.setAttribute("role", "status");
  box.said.hidden = true;
  box.error = element("p", "action-error");
  box.error.setAttribute("role", "alert");
  box.error.hidden = true;
  box.root.append(box.ask, box.confirm, box.said, box.error);
  box.ask.addEventListener("click", () => {
    box.confirm.hidden = false;
    box.ask.hidden = true;
    setText(box.said, "");
    setText(box.error, "");
    box.yes.focus();
    showCost(box.cost);
  });
  const cancel = () => {
    box.confirm.hidden = true;
    box.ask.hidden = false;
    box.ask.focus();
  };
  box.no.addEventListener("click", cancel);
  box.confirm.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      cancel();
    }
  });
  box.yes.addEventListener("click", () => launchAudition(box));
  return box;
}

// What an audition costs, as the GPU guard that applies to this work stands now.
async function showCost(node) {
  node.textContent = t("voices.audition.cost.unknown");
  try {
    const gpu = await api.get("/api/gpu");
    if (typeof gpu?.project_guarded === "boolean") {
      node.textContent = t(gpu.project_guarded ? "voices.audition.cost.guarded"
        : "voices.audition.cost.unguarded");
    }
  } catch {
    // the sentence that does not say
  }
}

async function launchAudition(box) {
  const data = page?.state?.voices;
  if (!data || box.busy) return;
  box.busy = true;
  box.yes.disabled = box.no.disabled = true;
  setText(box.error, "");
  try {
    await api.post(`/api/volumes/${data.volume}/audition`,
      box.voice ? { voices: [box.voice] } : {});
    box.confirm.hidden = true;
    box.ask.hidden = false;
    setText(box.said, t("voices.audition.said"));
    await reload(page.state);
  } catch (error) {
    box.confirm.hidden = true;
    box.ask.hidden = false;
    showError(box.error, error);
  } finally {
    box.busy = false;
    box.yes.disabled = box.no.disabled = false;
  }
}

// -- the head -----------------------------------------------------------------------------

function updateHead(data) {
  const unreadable = data.cast === "unreadable";
  setText(page.castNote, unreadable ? t("voices.cast_unreadable") : "");
  setText(page.castMessage, unreadable && !data.restricted ? data.message ?? "" : "");
}

function updateAuditionState(data) {
  const job = data.audition;
  let text = "";
  if (data.production) text = t("voices.production");
  else if (job?.running) {
    text = job.voices ? t("voices.audition.running", { voices: format.list(job.voices) })
      : t("voices.audition.running_all");
  } else if (job && job.code === 0) text = t("voices.audition.done");
  else if (job && typeof job.code === "number") text = t("voices.audition.failed", { code: job.code });
  setText(page.auditionState, text);
  const busy = Boolean(data.production || job?.running);
  for (const box of [page.audition, page.detail?.audition]) {
    if (box) box.ask.disabled = busy || data.restricted === true;
  }
  page.audition.root.hidden = data.restricted === true || !(data.voices ?? []).some(
    (v) => !DECIDED.includes(v.state));
}

function updateUnvoiced(data) {
  const unvoiced = data.unvoiced ?? [];
  const rows = [
    ...unvoiced.map((item) => format.aside(item.name
      ? t(`voices.unvoiced.${item.code}`, { name: item.name }) : t("voices.unvoiced.unnamed"),
    tn("count.lines", item.count))),
    ...(data.findings ?? []).map(findingText),
  ];
  fillList(page.unvoicedList, rows);
  page.unvoiced.hidden = rows.length === 0;
  setText(page.unvoicedTitle, unvoiced.length ? tn("count.voices_missing", unvoiced.length)
    : t("voices.findings.title"));
}

// A list of sentences, written again only when one changed; none: hidden.
function fillList(node, rows) {
  const key = JSON.stringify(rows);
  if (node.dataset.key !== key) {
    node.dataset.key = key;
    node.replaceChildren(...rows.map((text) => element("li", null, text)));
  }
  node.hidden = rows.length === 0;
}

// -- the list -----------------------------------------------------------------------------

// What a voice lacks, in short: an emotion with no reference, a file of one that is missing.
const MISSING = { family: "key", ref: "key", ref_file: "sound", ref_missing: "sound",
  bank_missing: "sound", transcript: "words", transcript_missing: "words",
  ref_not_playable: "unplayable", lora: "lora", no_reference: "any" };

function missingOf(voice) {
  const found = new Map(); // the sentence -> the key it speaks of
  for (const { code, key } of [...voice.findings, ...(voice.blocked ?? [])]) {
    if (!MISSING[code]) continue;
    const kind = !key && MISSING[code] === "key" ? "any" : MISSING[code];
    found.set(t(`voices.missing.${kind}`, { key: emotionName(key) }), key);
  }
  return found;
}

// Its state in short; to see (orange) when the volume waits for it, or it changed or lacks a
// file. "To approve" alone is what the volume waits for: an optional approval is said optional.
function itemState(voice) {
  const said = FILTERS.optional(voice) && voice.state === "to_approve"
    ? t("voices.item.optional") : word("voices.state", voice.state);
  const asked = FILTERS.to_approve(voice) && voice.state !== "to_approve";
  const parts = [asked ? format.list([said, t("voices.required")]) : said];
  if (FILTERS.incomplete(voice)) parts.push(t("voices.item.incomplete"));
  const warn = parts.length > 1 || FILTERS.to_approve(voice)
    || ["changed", "blocked", "refused"].includes(voice.state);
  return { parts, warn };
}

function itemLabel(voice) {
  return format.dashed([titleOf(voice), ...itemState(voice).parts,
    tn("count.lines", voice.lines), ...missingOf(voice).keys()]);
}

function initial(voice, className = "voice-initial") {
  const disc = element("span", className, initialOf(voice));
  disc.setAttribute("aria-hidden", "true");
  return disc;
}

function voiceItem(voice) {
  const item = button("", "card voice-item");
  const body = element("span", "voice-item-body");
  const { parts, warn } = itemState(voice);
  const facts = element("span", "voice-item-facts");
  facts.append(tn("count.lines", voice.lines), t("music.transition.sep"),
    voice.state === "refused" ? pill("warn", dotted(parts))
      : element("span", warn ? "voice-item-state warn" : "voice-item-state", dotted(parts)));
  const missing = missingOf(voice);
  const lacking = new Set(missing.values());
  const keys = element("span", "voice-item-keys");
  keys.append(...voice.refs.filter((ref) => !lacking.has(ref.key))
    .map((ref) => element("span", "voice-key", emotionName(ref.key))),
  ...[...missing.keys()].map((text) => element("span", "voice-key missing", text)));
  body.append(element("span", "voice-item-name", titleOf(voice)), facts, keys);
  item.append(initial(voice), body);
  item.setAttribute("aria-label", itemLabel(voice));
  item.dataset.id = voice.id;
  item.tabIndex = -1;
  return item;
}

function updateToolbar(voices) {
  page.toolbar.hidden = page.listHelp.hidden = voices.length === 0;
  if (page.search.value !== search) page.search.value = search;
  Object.keys(FILTERS).forEach((name, index) => {
    const chip = page.chips[index];
    const count = voices.filter(FILTERS[name]).length;
    const text = dotted([t(`voices.filter.${name}`), format.number(count)]);
    if (chip.textContent !== text) chip.textContent = text;
    chip.setAttribute("aria-pressed", String(name === filter));
    chip.hidden = count === 0 && name !== "all" && name !== filter; // no voice in that state
  });
}

function updateList(data) {
  const every = data.restricted ? [] : data.voices ?? [];
  const looked = plain(search.trim());
  const voices = every.filter(FILTERS[filter])
    .filter((voice) => plain(voiceName(voice)).includes(looked))
    .sort((one, other) => other.lines - one.lines);
  page.list.hidden = data.restricted === true;
  updateToolbar(every);
  // a cast that cannot be read says so above: not "not annotated"
  page.listEmpty.hidden = every.length > 0 || data.restricted === true
    || data.cast === "unreadable";
  page.noMatch.hidden = every.length === 0 || voices.length > 0;
  const key = JSON.stringify(voices.map((v) => [v.id, itemLabel(v), v.refs.map((r) => r.key)]));
  if (page.listKey !== key) {
    page.listKey = key;
    // the one that holds the focus keeps it
    const focused = page.buttons.find((item) => item === document.activeElement)?.dataset.id;
    page.buttons = voices.map(voiceItem);
    page.items.replaceChildren(...page.buttons);
    if (focused) page.buttons.find((item) => item.dataset.id === focused)?.focus();
  }
  const focusable = voices.some((v) => v.id === chosen.voice) ? chosen.voice : voices[0]?.id;
  for (const item of page.buttons) {
    const on = item.dataset.id === chosen.voice;
    if (item.getAttribute("aria-pressed") !== String(on)) item.setAttribute("aria-pressed", String(on));
    item.tabIndex = item.dataset.id === focusable ? 0 : -1;
  }
}

function onListClick(event) {
  const item = event.target?.closest?.(".voice-item");
  if (!item || !page.items.contains(item)) return;
  open(item.dataset.id);
}

function onListKey(event) {
  const index = Math.max(0, page.buttons.findIndex((b) => b === event.target));
  const last = page.buttons.length - 1;
  // up and down go by rows: as many cards further as the first row holds
  const row = Math.max(1, page.buttons.findIndex((b) => b.offsetTop > page.buttons[0].offsetTop));
  const moves = { ArrowDown: index + row, ArrowRight: index + 1, ArrowUp: index - row,
    ArrowLeft: index - 1, Home: 0, End: last };
  if (!(event.key in moves) || last < 0) return;
  event.preventDefault(); // the players' arrows (seek) stay for the rest of the page
  const next = Math.min(Math.max(moves[event.key], 0), last);
  for (const item of page.buttons) item.tabIndex = -1;
  page.buttons[next].tabIndex = 0;
  page.buttons[next].focus();
}

function open(id) {
  chosen.voice = id;
  page.focusDetail = true;
  render(page.panel, page.state);
  nameVoice(false);
}

// The open voice in the address, by its id; `replace`: nothing to go back to.
function nameVoice(replace) {
  if (shownView() !== "voices" || shownVoice() === chosen.voice) return;
  openView("voices", { volume: chosen.volume, id: chosen.voice, quiet: true, replace });
}

// -- the open voice -----------------------------------------------------------------------

// The open voice's players are let go when it closes: no sound goes on from a voice no longer
// shown, and no other voice has any.
function dropDetail() {
  if (!page?.detail) return;
  keepDraft(page.detail);
  for (const player of page.detail.players) player.destroy();
  page.detail = null;
  page.detailBox.replaceChildren();
}

// What was typed for a voice, kept before another is shown, or none.
function keepDraft(detail) {
  if (detail.input.value) drafts.set(detail.draft, detail.input.value);
  else drafts.delete(detail.draft);
}

function buildDetail(voice, volume) {
  const detail = { id: voice.id, draft: `${volume}/${voice.id}`, players: [], soundsKey: null,
    refNodes: [], exampleNotes: [] };
  const box = page.detailBox;
  detail.title = element("h2", "voice-title");
  detail.title.id = nextId("voice-title");
  detail.title.tabIndex = -1;
  box.setAttribute("aria-labelledby", detail.title.id);
  const head = element("div", "voice-head");
  const named = element("div");
  const facts = element("p", "voice-facts");
  detail.lines = element("span");
  detail.pill = element("span");
  facts.append(detail.lines, detail.pill);
  named.append(detail.title, facts);
  head.append(initial(voice), named);
  detail.state = element("p", "voice-state");
  detail.refusal = element("p", "voice-refusal");
  detail.notes = element("ul", "hint voice-notes");
  detail.requests = element("p", "action-said");
  detail.requests.hidden = true;
  detail.changed = element("p", "warning");
  detail.changed.setAttribute("role", "status");
  detail.changed.hidden = true;

  detail.refsTitle = element("h3", "visually-hidden", t("voices.refs.title"));
  detail.refs = element("div", "voice-refs");
  detail.findingsTitle = element("h3", null, t("voices.findings.title"));
  detail.findings = element("ul", "voice-findings");
  detail.fallbacksTitle = element("h3", null, t("voices.fallbacks.title"));
  detail.fallbacks = element("ul");
  detail.examplesTitle = element("h3", null, t("voices.examples.title"));
  detail.examples = element("div", "voice-examples");
  detail.examplesEmpty = element("p", "hint", t("voices.examples.none"));

  // the decision
  detail.form = element("div", "remark-form");
  const decision = element("h3", null, t("voices.decision.title"));
  const label = element("label", null, t("voices.remark.label"));
  detail.input = element("textarea");
  detail.input.id = nextId("voice-remark");
  detail.input.rows = 3;
  detail.input.maxLength = MAX_TEXT;
  detail.input.value = drafts.get(detail.draft) ?? "";
  label.htmlFor = detail.input.id;
  detail.remarkHint = element("p", "hint", t("voices.remark.hint"));
  const actions = element("div", "controls");
  detail.approve = button(t("voices.approve"));
  detail.refuse = button(t("voices.refuse"));
  actions.append(detail.approve, detail.refuse);
  detail.notOffered = element("p", "hint");
  detail.notOffered.hidden = true;
  detail.confirm = element("div", "confirm");
  detail.confirm.setAttribute("role", "group");
  detail.confirm.setAttribute("aria-label", t("voices.confirm_label"));
  detail.confirmText = element("p");
  detail.confirmText.id = nextId("voice-confirm");
  detail.confirm.setAttribute("aria-describedby", detail.confirmText.id);
  detail.yes = button(t("voices.confirm.yes"));
  detail.no = button(t("voices.confirm.no"));
  detail.confirm.append(detail.confirmText, detail.yes, detail.no);
  detail.confirm.hidden = true;
  detail.said = element("p", "action-said");
  detail.said.setAttribute("role", "status");
  detail.said.hidden = true;
  detail.error = element("p", "action-error");
  detail.error.setAttribute("role", "alert");
  detail.error.hidden = true;
  detail.form.append(decision, label, detail.input, detail.remarkHint, actions, detail.notOffered,
    detail.confirm, detail.said, detail.error);
  detail.approve.addEventListener("click", () => ask(detail, "approve"));
  detail.refuse.addEventListener("click", () => ask(detail, "refuse"));
  const cancel = () => {
    const back = detail.asking === "refuse" ? detail.refuse : detail.approve;
    detail.asking = null;
    detail.confirm.hidden = true;
    back.focus();
  };
  detail.no.addEventListener("click", cancel);
  detail.confirm.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      cancel();
    }
  });
  detail.yes.addEventListener("click", () => decide(detail));
  detail.audition = buildAudition(voice.id);

  const said = part(detail.state, detail.refusal, detail.notes, detail.requests, detail.changed);
  detail.findingsPart = part(detail.findingsTitle, detail.findings);
  detail.fallbacksPart = part(detail.fallbacksTitle, detail.fallbacks);
  box.replaceChildren(head, said, detail.refsTitle, detail.refs, detail.findingsPart,
    detail.fallbacksPart, part(detail.examplesTitle, detail.examplesEmpty), detail.examples,
    part(detail.audition.root), part(detail.form));
  box.scrollTop = 0; // it scrolls by itself: from the top, another voice
  markGroup(box, detail.players); // digits play the n-th sound of the open voice
  return detail;
}

// A part of the panel, a line above it (voices.css).
function part(...nodes) {
  const box = element("div", "voice-part");
  box.append(...nodes);
  return box;
}

function playerOf(detail, url, label, seconds) {
  const player = createPlayer({ url, label, seconds: seconds ?? NaN });
  detail.players.push(player);
  // a sound of the voice as it is now heard: the notice that it changed has done its work
  player.audio?.addEventListener("play", () => setText(detail.changed, ""));
  return player.element;
}

// The sounds of the open voice: built again only when one of them changes (a reference or an
// example written again gets a new address), so a poll never stops one playing.
function updateSounds(detail, voice) {
  const key = JSON.stringify([voice.revision, voice.sounds, voice.refs.map((r) => [r.key, r.audio]),
    voice.examples.map((e) => [e.key, e.from, e.reference, e.example])]);
  if (detail.soundsKey !== key) {
    // what the players are built from is what an approval names (the server refuses another):
    // built again under the owner's ears, the voice says so, and a pending approval is dropped
    const again = detail.soundsKey !== null;
    detail.soundsKey = key;
    detail.loaded = { revision: voice.revision, sounds: voice.sounds };
    setText(detail.changed, again ? t("voices.changed_since_opened") : "");
    if (again && detail.asking === "approve") {
      detail.asking = null;
      detail.confirm.hidden = true;
    }
    for (const player of detail.players) player.destroy();
    detail.players.length = 0;
    const name = voiceName(voice);
    detail.refNodes = [];
    detail.exampleNotes = [];
    detail.refs.replaceChildren(...voice.refs.map((ref) => {
      const item = element("section", "voice-part voice-ref");
      const nodes = { lines: element("span", "hint"), facts: element("p", "hint"),
        transcript: element("p", "line-text voice-transcript"),
        findings: element("ul", "voice-ref-findings") };
      detail.refNodes.push(nodes);
      const head = element("div", "voice-ref-head");
      head.append(element("h4", null, emotionName(ref.key)), nodes.lines);
      item.append(head, playerOf(detail, ref.audio,
        t("voices.ref.player", { key: emotionName(ref.key), name }), ref.seconds),
      nodes.transcript, nodes.facts, nodes.findings);
      return item;
    }));
    detail.examples.replaceChildren(...voice.examples.map((example) => {
      const item = element("section", "voice-part voice-example");
      const key = emotionName(example.key);
      const old = element("p", "hint voice-example-old");
      detail.exampleNotes.push(old);
      item.append(element("h4", null, key));
      if (example.from) { // the example of a fallback: a line of another key, read with this one
        const from = emotionName(example.from);
        item.append(element("p", "hint", t("voices.example.fallback", { from })),
          playerOf(detail, example.example, t("voices.example.fallback_player",
            { from, key, name }), example.example_seconds), old);
        return item;
      }
      for (const kind of ["reference", "example"]) {
        if (!example[kind]) continue;
        item.append(element("p", "hint", t(`voices.example.${kind}`)), playerOf(detail,
          example[kind], t(`voices.example.${kind}_player`, { key, name }),
          example[`${kind}_seconds`]));
      }
      item.append(old);
      return item;
    }));
  }
  // the words beside them, updated in place
  voice.refs.forEach((ref, index) => {
    const nodes = detail.refNodes[index];
    if (!nodes) return;
    setText(nodes.lines, tn("count.lines", ref.lines));
    setText(nodes.facts, format.sentences([t(`voices.ref.heard.${ref.heard}`),
      t(ref.heard_here ? "voices.ref.heard_here.yes" : "voices.ref.heard_here.no")]));
    setText(nodes.transcript, voice.timbre_only ? t("voices.timbre_only")
      : ref.transcript ? t("voices.ref.transcript", { text: ref.transcript })
        : t("voices.ref.no_transcript"));
    fillList(nodes.findings, ref.findings.map(findingText));
  });
  voice.examples.forEach((example, index) => {
    const note = detail.exampleNotes[index];
    if (note) {
      const why = { not_heard: "voices.example.not_heard",
        cannot_tell: "voices.example.cannot_tell" }[example.differs] ?? "voices.example.old";
      setText(note, example.current ? "" : t(why));
    }
  });
  detail.examplesEmpty.hidden = voice.examples.length > 0;
}

function updateDetail(data) {
  const voices = data.restricted ? [] : data.voices ?? [];
  const voice = voices.find((v) => v.id === chosen.voice) ?? null;
  page.detailBox.hidden = !voice;
  page.pick.hidden = Boolean(voice) || voices.length === 0;
  if (!voice) {
    dropDetail();
    return;
  }
  if (page.detail?.id !== voice.id) {
    dropDetail();
    page.detail = buildDetail(voice, data.volume);
  }
  const detail = page.detail;
  setText(detail.title, titleOf(voice));
  setText(detail.lines, tn("count.lines_here", voice.lines));
  const { parts, warn } = itemState(voice);
  setPill(detail.pill, voice.state === "approved" && !warn ? "ok" : warn ? "warn" : "none",
    dotted(parts));
  setText(detail.state, stateText(voice));
  setText(detail.refusal, refusalQuote(voice));
  const notes = [];
  if (voice.block && voice.state !== "approved") notes.push(t("voices.note.block"));
  if (voice.same_as) notes.push(t("voices.note.borrowed", { lender: voice.same_as }));
  if (voice.bank) notes.push(t("voices.note.bank"));
  if (!voice.required) notes.push(t("voices.note.optional"));
  fillList(detail.notes, notes);
  // the requests this decision answers; the one the owner came from, if it is no longer open
  const titles = (voice.requests ?? []).map((r) => format.quoted(r.title));
  let requests = titles.length ? tn("voices.requests", titles.length,
    { titles: format.list(titles) }) : "";
  if (arrived?.request && arrived.voice === voice.name
    && !(voice.requests ?? []).some((r) => r.id === arrived.request)) {
    requests = t("voices.request_gone");
  }
  setText(detail.requests, requests);
  updateSounds(detail, voice);
  fillList(detail.findings, voice.findings.map(findingText));
  detail.findingsPart.hidden = detail.findings.hidden;
  fillList(detail.fallbacks, voice.fallbacks.map((f) => format.aside(t("voices.fallback",
    { from: emotionName(f.from), to: emotionName(f.to) }), tn("count.lines", f.lines))));
  detail.fallbacksPart.hidden = detail.fallbacks.hidden;
  // approval is never offered for a voice whose references cannot be heard
  const blocked = (voice.blocked ?? []).length > 0;
  detail.approve.hidden = blocked;
  detail.approve.classList.toggle("action-submit", voice.state !== "approved");
  setText(detail.notOffered, blocked ? t("voices.not_offered", { reasons: blockedText(voice) })
    : "");
  if (blocked && detail.asking === "approve") {
    detail.asking = null;
    detail.confirm.hidden = true;
  }
  detail.audition.ask.disabled = Boolean(data.production || data.audition?.running);
  if ((page.focusDetail || reveal) && globalThis.matchMedia?.(NARROW).matches) {
    detail.title.scrollIntoView?.({ block: "start" });
  }
  reveal = false;
  if (page.focusDetail) {
    page.focusDetail = false;
    detail.title.focus({ preventScroll: true });
  }
}

// -- the owner's decisions ------------------------------------------------------------------

function ask(detail, what) {
  const voice = currentVoice();
  if (!voice) return;
  setText(detail.error, "");
  setText(detail.said, "");
  if (what === "refuse" && !detail.input.value.trim()) {
    setText(detail.error, t("voices.refuse.empty"));
    detail.input.focus();
    return;
  }
  detail.asking = what;
  // the sounds changed since the voice was opened, and none was played since: the notice
  // stays, and the confirmation says it again (it goes once a sound of the voice plays)
  detail.confirmText.textContent = what === "approve"
    ? format.sentences([detail.changed.textContent, approveQuestion(voice, page.state.voices)])
    : t("voices.confirm.refuse", { name: voiceName(voice) });
  detail.yes.textContent = t(what === "approve" ? "voices.confirm.yes_approve"
    : "voices.confirm.yes_refuse");
  detail.confirm.hidden = false;
  detail.yes.focus();
}

// The approval asked about, before anything is written: where it holds, and which references
// were not heard here as they are now (D/M-5).
function approveQuestion(voice, data) {
  const scope = voice.block ? t("voices.confirm.scope.volume",
    { volume: volumeInline(data.volume) })
    : t("voices.confirm.scope.shared");
  const unheard = voice.refs.filter((ref) => !ref.heard_here).map((ref) => ref.key);
  return format.sentences([t("voices.confirm.approve", { name: voiceName(voice),
    scope_text: scope }), unheard.length ? t("voices.confirm.unheard",
    { keys: keyNames(unheard) }) : ""]);
}

function currentVoice() {
  return (page?.state?.voices?.voices ?? []).find((v) => v.id === chosen.voice) ?? null;
}

function approvedText(answer) {
  const parts = [t("voices.approved.said", { date: answer.date }),
    answer.part === "volume" ? t("voices.part.volume") : ""];
  if (answer.unheard?.length) {
    parts.push(t("voices.approved.unheard", { keys: keyNames(answer.unheard) }));
  }
  if (answer.blocks?.length) {
    parts.push(t("voices.approved.blocks", { volumes: format.list(answer.blocks.map((name) => volumeName(name))) }));
  }
  // past the owner's reading: how many, never which (a spoiler)
  if (answer.blocks_past) {
    parts.push(t("voices.approved.blocks_past",
      { count_text: tn("count.volumes", answer.blocks_past) }));
  }
  if (answer.answered) parts.push(tn("count.requests_answered", answer.answered));
  return format.sentences(parts);
}

async function decide(detail) {
  const data = page?.state?.voices;
  const voice = currentVoice();
  const what = detail.asking;
  if (!data || !voice || !what || detail.busy) return;
  detail.busy = true;
  detail.yes.disabled = detail.no.disabled = true;
  try {
    if (what === "approve") {
      // what was played: the revision and the sounds the players were built from
      const answer = await api.post(`/api/volumes/${data.volume}/voices/${voice.id}/approve`,
        { revision: detail.loaded.revision, sounds: detail.loaded.sounds });
      setText(detail.said, approvedText(answer));
    } else {
      const answer = await api.post(`/api/volumes/${data.volume}/voices/${voice.id}/refuse`,
        { text: detail.input.value });
      detail.input.value = "";
      const parts = [t("voices.refused.said")];
      if (answer.answered) parts.push(tn("count.requests_answered", answer.answered));
      setText(detail.said, format.sentences(parts));
    }
    detail.asking = null;
    detail.confirm.hidden = true;
    await reload(page.state);
  } catch (error) {
    detail.asking = null;
    detail.confirm.hidden = true;
    showError(detail.error, error);
  } finally {
    detail.busy = false;
    detail.yes.disabled = detail.no.disabled = false;
  }
}

// -- the view -----------------------------------------------------------------------------

function dropPage() {
  if (!page) return;
  dropDetail();
  page = null;
}

function render(panel, state) {
  const data = state.voices;
  if (!volumesOf(state.overview).length) {
    dropPage();
    emptyState(panel, "empty.voices", awaiting(state, "overview"));
    return;
  }
  if (!page || !panel.contains(page.list)) {
    dropPage();
    buildPage(panel);
  }
  page.state = state;
  followAddress();
  followFocus(state);
  const other = data?.volume !== chosen.volume; // nothing fetched yet, or of the volume left
  page.loading.hidden = !other || Boolean(state.failures?.voices) || !page.headError.hidden;
  if (other) {
    if (!loading && asked !== chosen.volume) {
      asked = chosen.volume;
      reload(state);
    }
    // nothing of the volume left stays meanwhile
    dropDetail();
    page.detailBox.hidden = true;
    updateUnvoiced({});
    updateList({});
    page.listEmpty.hidden = true;
    setText(page.auditionState, "");
    page.toolbar.hidden = page.pick.hidden = true;
    page.audition.root.hidden = true; // shown once a voice is known to wait
    return;
  }
  asked = null;
  // arriving from a request: its voice, found by name in the volume read
  if (arrived && !chosen.voice && [data.volume, null, undefined].includes(arrived.volume)) {
    const found = (data.voices ?? []).find((v) => v.name === arrived.voice);
    if (found) {
      chosen.voice = found.id;
      nameVoice(true);
    }
  }
  setText(page.headError, "");
  updateHead(data);
  updateUnvoiced(data);
  updateList(data);
  updateDetail(data);
  updateAuditionState(data);
}
