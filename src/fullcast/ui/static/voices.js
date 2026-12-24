// The Voices tab: the voices of a volume heard, approved or refused, and an audition launched.
//
// A volume is chosen at the top. Its voices come in the order of the cast, each with its state
// in words (approved on a date, to approve, changed since its approval, cannot be approved yet
// and why). The list is one stop of the Tab key: the arrows move from voice to voice, Enter or
// a click opens one. An open voice shows its references by key, each with a player, its
// transcript and what `fullcast cast check` says of it; its audition examples with their
// players; one remark; Approve and Refuse, each confirmed on the page (a refusal needs the
// remark); and an audition of this voice. Above the list, an audition of every voice still to
// approve, with what it costs (the GPU, as the guard stands). Arriving from a request (the
// Requests tab) opens that voice and says which requests its decision answers.
//
// Only the open voice has players: a cast of 60 voices builds no other <audio> element. A
// volume past the owner's reading shows its voices as counts only. Every text of the book or
// of the cast is set as text, never as HTML. The tab fetches only while it is shown.

import { api, ApiError } from "./api.js";
import { mountMediaVoices, renderMediaVoices } from "./media_voices.js";
import { createPlayer, installShortcuts, markGroup, shortcutHelp } from "./player.js";
import { format, refusalValues, t, tn } from "./strings.js";
import { awaiting, emptyState, leaveEmptyState, registerSource, registerTab } from "./tabs.js";

const MAX_TEXT = 10000; // the remark log's limit

const chosen = { volume: null, voice: null }; // what the owner chose (voice: its id)
let followed = null; // the last state.focus.voices acted on
let arrived = null; // the request the owner came from: { voice, volume, request }
let page = null;
let loading = null;
let asked = null;

// -- the data ------------------------------------------------------------------------------

function volumesOf(overview) {
  return (overview?.volumes ?? []).map((volume) => ({ name: volume.volume,
    restricted: volume.restricted === true }));
}

function pickVolume(overview) {
  const volumes = volumesOf(overview);
  if (!volumes.length) return null;
  if (chosen.volume && volumes.some((v) => v.name === chosen.volume)) return chosen.volume;
  const read = volumes.filter((v) => !v.restricted);
  chosen.volume = (read.length ? read[read.length - 1] : volumes[0]).name;
  return chosen.volume;
}

async function load(client, overview) {
  const volume = pickVolume(overview);
  if (!volume) return { volume: null };
  const data = await client.get(`/api/volumes/${volume}/voices`);
  return { ...data, volume };
}

registerSource("voices", async (client, previous, state) => {
  followFocus(state);
  return loading ?? load(client, state.overview); // the render may be fetching a choice already
}, { tab: "voices" });

registerTab("voices", render, {
  badge: (state) => {
    const list = state.voices?.voices ?? [];
    return list.filter((v) => v.required && v.state !== "approved").length || null;
  },
});

// What another tab asked this one to show first (state.focus.voices): a voice of a volume,
// and the request the owner came from.
function followFocus(state) {
  const focus = state.focus?.voices;
  if (!focus || focus === followed) return;
  followed = focus;
  arrived = focus;
  if (typeof focus.volume === "string" && focus.volume !== chosen.volume) {
    chosen.volume = focus.volume;
  }
  chosen.voice = null; // found by its name once the volume is read
  if (page) page.focusDetail = true;
}

async function reload(state) {
  if (loading) await loading.catch(() => {});
  loading = load(api, state.overview);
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
  const text = t(key, refusalValues(error?.data));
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

function voiceName(voice) {
  return voice.narrator ? t("voice.narrator") : voice.name;
}

let uid = 0;
function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

// A finding of `fullcast cast check` in words: its sentence, then how many lines it touches.
function findingText(finding) {
  const text = word("voices.finding", finding.code, { key: finding.key ?? "" });
  const level = t(finding.level === "error" ? "voices.level.error" : "voices.level.warning");
  const said = format.sentences([level, text]);
  return typeof finding.count === "number" ? format.aside(said, tn("count.lines", finding.count))
    : said;
}

function blockedText(voice) {
  return format.items((voice.blocked ?? []).map((item) => word("voices.blocked", item.code,
    { key: item.key ?? "" })));
}

// The state of a voice in a sentence.
function stateText(voice) {
  if (voice.state === "approved") {
    if (!voice.approval?.recorded) return t("voices.state_long.approved_by_hand");
    return format.sentences([t("voices.state_long.approved_on", { date: voice.approval.date }),
      voice.approval?.part === "volume" ? t("voices.part.volume") : ""]);
  }
  if (voice.state === "blocked") return t("voices.state_long.blocked", { reasons: blockedText(voice) });
  if (voice.state === "changed") {
    return t("voices.state_long.changed", { date: voice.approval?.date ?? "",
      keys: format.list(voice.changed ?? []) });
  }
  return t(voice.required ? "voices.state_long.to_approve" : "voices.state_long.optional");
}

// -- the page -----------------------------------------------------------------------------

function buildPage(panel) {
  leaveEmptyState(panel);
  installShortcuts();
  page = { panel, listKey: null, countsKey: null, detail: null, focusDetail: false };

  const head = element("section", "voices-head");
  const volumeLabel = element("label", null, t("voices.volume"));
  page.volumeSelect = element("select");
  page.volumeSelect.id = nextId("voices-volume");
  volumeLabel.htmlFor = page.volumeSelect.id;
  const row = element("div", "controls");
  row.append(volumeLabel, page.volumeSelect);
  page.headError = element("p", "action-error");
  page.headError.setAttribute("role", "alert");
  page.headError.hidden = true;
  page.restrictedNote = element("p", "hint", t("voices.restricted"));
  page.restrictedNote.hidden = true;
  page.castNote = element("p", "action-error");
  page.castNote.hidden = true;
  page.castMessage = element("pre", "voices-cast-message");
  page.castMessage.hidden = true;
  head.append(row, page.headError, page.restrictedNote, page.castNote, page.castMessage);
  page.volumeSelect.addEventListener("change", () => {
    chosen.volume = page.volumeSelect.value;
    chosen.voice = null;
    arrived = null;
    reload(page.state);
  });

  // a restricted volume: its voices as counts
  page.counts = element("table", "steps voices-counts");
  page.counts.append(element("caption", "visually-hidden", t("voices.counts.caption")));
  const countsHead = element("tr");
  for (const key of ["voices.counts.state", "voices.counts.voices"]) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    countsHead.append(cell);
  }
  const thead = element("thead");
  thead.append(countsHead);
  page.countsBody = element("tbody");
  page.counts.append(thead, page.countsBody);
  page.counts.hidden = true;

  // the audition of every voice still to approve, and the state of the last one
  page.audition = buildAudition(null);
  page.auditionState = element("p", "hint");
  page.auditionState.setAttribute("role", "status");
  page.auditionState.hidden = true;

  // lines whose character has no voice, findings of the volume itself
  page.unvoiced = element("ul", "voices-unvoiced");
  page.unvoiced.hidden = true;

  // the list of voices: one tab stop, the arrows move
  page.list = element("section", "voices-list");
  page.listTitle = element("h2", null, t("voices.list.title"));
  page.listTitle.id = nextId("voices-list-title");
  page.list.setAttribute("aria-labelledby", page.listTitle.id);
  page.listHelp = element("p", "hint", t("voices.list.help"));
  page.listHelp.id = nextId("voices-list-help");
  page.listEmpty = element("p", "empty", t("voices.list.empty"));
  page.listEmpty.hidden = true;
  page.loading = element("p", "empty", t("follow.loading"));
  page.items = element("div", "voice-items");
  page.items.setAttribute("role", "group");
  page.items.setAttribute("aria-labelledby", page.listTitle.id);
  page.items.setAttribute("aria-describedby", page.listHelp.id);
  page.items.addEventListener("keydown", onListKey);
  page.items.addEventListener("click", onListClick);
  page.buttons = [];
  page.list.append(page.listTitle, page.listHelp, page.auditionState, page.audition.root,
    page.loading, page.listEmpty, page.items);

  page.detailBox = element("section", "voice-detail");
  page.detailBox.hidden = true;

  panel.replaceChildren(head, page.counts, page.unvoiced, page.list, page.detailBox,
    shortcutHelp());
  panel.append(mountMediaVoices());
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

function updateHead(state, data) {
  const volumes = volumesOf(state.overview);
  fillSelect(page.volumeSelect, volumes.map((v) => [v.name, v.restricted
    ? t("voices.volume_restricted", { volume: v.name }) : v.name]), data.volume);
  page.restrictedNote.hidden = data.restricted !== true;
  const unreadable = data.cast === "unreadable";
  setText(page.castNote, unreadable ? t("voices.cast_unreadable") : "");
  setText(page.castMessage, unreadable && !data.restricted ? data.message ?? "" : "");
}

function updateCounts(data) {
  const restricted = data.restricted === true;
  page.counts.hidden = !restricted;
  if (!restricted) return;
  const rows = Object.entries(data.states ?? {});
  const key = JSON.stringify(rows);
  if (page.countsKey === key) return;
  page.countsKey = key;
  page.countsBody.replaceChildren(...rows.map(([state, count]) => {
    const row = element("tr");
    const name = element("th", null, word("voices.state", state));
    name.scope = "row";
    row.append(name, element("td", null, format.number(count)));
    return row;
  }));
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
    (v) => v.state !== "approved");
}

function updateUnvoiced(data) {
  const rows = [
    ...(data.unvoiced ?? []).map((item) => format.aside(item.name
      ? t(`voices.unvoiced.${item.code}`, { name: item.name }) : t("voices.unvoiced.unnamed"),
    tn("count.lines", item.count))),
    ...(data.findings ?? []).map(findingText),
  ];
  const key = JSON.stringify(rows);
  if (page.unvoicedKey === key) return;
  page.unvoicedKey = key;
  page.unvoiced.replaceChildren(...rows.map((text) => element("li", null, text)));
  page.unvoiced.hidden = rows.length === 0;
}

// -- the list -----------------------------------------------------------------------------

function itemLabel(voice) {
  const parts = [voiceName(voice), word("voices.state", voice.state)];
  if (voice.required && voice.state !== "approved") parts.push(t("voices.required"));
  parts.push(tn("count.lines", voice.lines));
  return format.dashed(parts);
}

function updateList(data) {
  const voices = data.restricted ? [] : data.voices ?? [];
  page.list.hidden = data.restricted === true;
  // a cast that cannot be read says so above: not "not annotated"
  page.listEmpty.hidden = voices.length > 0 || data.restricted === true
    || data.cast === "unreadable";
  const key = JSON.stringify(voices.map((v) => [v.id, itemLabel(v), v.state]));
  if (page.listKey !== key) {
    page.listKey = key;
    page.buttons = voices.map((voice) => {
      const item = button(itemLabel(voice), `voice-item state-${voice.state}`);
      item.dataset.id = voice.id;
      item.tabIndex = -1;
      return item;
    });
    page.items.replaceChildren(...page.buttons);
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
  const moves = { ArrowDown: index + 1, ArrowRight: index + 1, ArrowUp: index - 1,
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
}

// -- the open voice -----------------------------------------------------------------------

// The open voice's players are let go when it closes: no sound goes on from a voice no longer
// shown, and no other voice has any.
function dropDetail() {
  if (!page?.detail) return;
  for (const player of page.detail.players) player.destroy();
  page.detail = null;
  page.detailBox.replaceChildren();
}

function buildDetail(voice) {
  const detail = { id: voice.id, players: [], soundsKey: null, refNodes: [], exampleNotes: [] };
  const box = page.detailBox;
  detail.title = element("h2");
  detail.title.id = nextId("voice-title");
  detail.title.tabIndex = -1;
  box.setAttribute("aria-labelledby", detail.title.id);
  detail.state = element("p", "voice-state");
  detail.notes = element("ul", "hint voice-notes");
  detail.requests = element("p", "action-said");
  detail.requests.hidden = true;
  detail.changed = element("p", "warning");
  detail.changed.setAttribute("role", "status");
  detail.changed.hidden = true;

  detail.refsTitle = element("h3", null, t("voices.refs.title"));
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
  const label = element("label", null, t("voices.remark.label"));
  detail.input = element("textarea");
  detail.input.id = nextId("voice-remark");
  detail.input.rows = 3;
  detail.input.maxLength = MAX_TEXT;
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
  detail.form.append(label, detail.input, detail.remarkHint, actions, detail.notOffered,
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

  box.replaceChildren(detail.title, detail.state, detail.notes, detail.requests, detail.changed,
    detail.refsTitle, detail.refs, detail.findingsTitle, detail.findings,
    detail.fallbacksTitle, detail.fallbacks, detail.examplesTitle, detail.examplesEmpty,
    detail.examples, detail.form, detail.audition.root);
  markGroup(box, detail.players); // digits play the n-th sound of the open voice
  return detail;
}

function playerOf(detail, url, label) {
  const player = createPlayer({ url, label });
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
      const item = element("section", "voice-ref");
      const nodes = { facts: element("p", "voice-ref-facts"),
        transcript: element("p", "line-text voice-transcript"),
        findings: element("ul", "voice-ref-findings") };
      detail.refNodes.push(nodes);
      item.append(element("h4", null, ref.key), playerOf(detail, ref.audio,
        t("voices.ref.player", { key: ref.key, name })), nodes.facts, nodes.transcript,
      nodes.findings);
      return item;
    }));
    detail.examples.replaceChildren(...voice.examples.map((example) => {
      const item = element("section", "voice-example");
      item.append(element("h4", null, example.key));
      if (example.from) { // the example of a fallback: a line of another key, read with this one
        item.append(element("p", "hint", t("voices.example.fallback", { from: example.from })),
          playerOf(detail, example.example, t("voices.example.fallback_player",
            { from: example.from, key: example.key, name })));
        const old = element("p", "hint voice-example-old");
        detail.exampleNotes.push(old);
        item.append(old);
        return item;
      }
      if (example.reference) {
        item.append(element("p", "hint", t("voices.example.reference")),
          playerOf(detail, example.reference, t("voices.example.reference_player",
            { key: example.key, name })));
      }
      if (example.example) {
        item.append(element("p", "hint", t("voices.example.example")),
          playerOf(detail, example.example, t("voices.example.example_player",
            { key: example.key, name })));
      }
      const old = element("p", "hint voice-example-old");
      detail.exampleNotes.push(old);
      item.append(old);
      return item;
    }));
  }
  // the words beside them, updated in place
  voice.refs.forEach((ref, index) => {
    const nodes = detail.refNodes[index];
    if (!nodes) return;
    setText(nodes.facts, format.sentences([tn("count.ref_lines", ref.lines),
      t(`voices.ref.heard.${ref.heard}`),
      t(ref.heard_here ? "voices.ref.heard_here.yes" : "voices.ref.heard_here.no")]));
    setText(nodes.transcript, voice.timbre_only ? t("voices.timbre_only")
      : ref.transcript ? t("voices.ref.transcript", { text: ref.transcript })
        : t("voices.ref.no_transcript"));
    const rows = ref.findings.map(findingText);
    if (nodes.findings.dataset.key !== JSON.stringify(rows)) {
      nodes.findings.dataset.key = JSON.stringify(rows);
      nodes.findings.replaceChildren(...rows.map((text) => element("li", null, text)));
    }
    nodes.findings.hidden = rows.length === 0;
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
  if (!voice) {
    dropDetail();
    return;
  }
  if (page.detail?.id !== voice.id) {
    dropDetail();
    page.detail = buildDetail(voice);
  }
  const detail = page.detail;
  setText(detail.title, voiceName(voice));
  setText(detail.state, stateText(voice));
  const notes = [];
  if (voice.block && voice.state !== "approved") notes.push(t("voices.note.block"));
  if (voice.same_as) notes.push(t("voices.note.borrowed", { lender: voice.same_as }));
  if (!voice.required) notes.push(t("voices.note.optional"));
  const noteKey = JSON.stringify(notes);
  if (detail.notes.dataset.key !== noteKey) {
    detail.notes.dataset.key = noteKey;
    detail.notes.replaceChildren(...notes.map((text) => element("li", null, text)));
  }
  detail.notes.hidden = notes.length === 0;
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
  const rows = voice.findings.map(findingText);
  if (detail.findings.dataset.key !== JSON.stringify(rows)) {
    detail.findings.dataset.key = JSON.stringify(rows);
    detail.findings.replaceChildren(...rows.map((text) => element("li", null, text)));
  }
  detail.findings.hidden = detail.findingsTitle.hidden = rows.length === 0;
  const fallbacks = voice.fallbacks.map((f) => format.aside(t("voices.fallback",
    { from: f.from, to: f.to }), tn("count.lines", f.lines)));
  if (detail.fallbacks.dataset.key !== JSON.stringify(fallbacks)) {
    detail.fallbacks.dataset.key = JSON.stringify(fallbacks);
    detail.fallbacks.replaceChildren(...fallbacks.map((text) => element("li", null, text)));
  }
  detail.fallbacks.hidden = detail.fallbacksTitle.hidden = fallbacks.length === 0;
  // approval is never offered for a voice whose references cannot be heard
  const blocked = voice.state === "blocked";
  detail.approve.hidden = blocked;
  setText(detail.notOffered, blocked ? t("voices.not_offered", { reasons: blockedText(voice) })
    : "");
  if (blocked && detail.asking === "approve") {
    detail.asking = null;
    detail.confirm.hidden = true;
  }
  detail.audition.ask.disabled = Boolean(data.production || data.audition?.running);
  if (page.focusDetail) {
    page.focusDetail = false;
    detail.title.scrollIntoView?.({ block: "start" });
    detail.title.focus();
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
  const scope = voice.block ? t("voices.confirm.scope.volume", { volume: data.volume })
    : t("voices.confirm.scope.shared");
  const unheard = voice.refs.filter((ref) => !ref.heard_here).map((ref) => ref.key);
  return format.sentences([t("voices.confirm.approve", { name: voiceName(voice),
    scope_text: scope }), unheard.length ? t("voices.confirm.unheard",
    { keys: format.list(unheard) }) : ""]);
}

function currentVoice() {
  return (page?.state?.voices?.voices ?? []).find((v) => v.id === chosen.voice) ?? null;
}

function approvedText(answer) {
  const parts = [t("voices.approved.said", { date: answer.date }),
    answer.part === "volume" ? t("voices.part.volume") : ""];
  if (answer.unheard?.length) {
    parts.push(t("voices.approved.unheard", { keys: format.list(answer.unheard) }));
  }
  if (answer.blocks?.length) {
    parts.push(t("voices.approved.blocks", { volumes: format.list(answer.blocks) }));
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

// -- the tab ------------------------------------------------------------------------------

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
  followFocus(state);
  renderMediaVoices(state);
  page.loading.hidden = !awaiting(state, "voices");
  if (!data) page.audition.root.hidden = true; // shown once a voice is known to wait
  if (!data || (chosen.volume && data.volume !== chosen.volume)) {
    if (!loading && asked !== (chosen.volume ?? "")) {
      asked = chosen.volume ?? "";
      reload(state);
    }
    if (!data) return;
    // another volume is on its way: nothing of the one shown stays meanwhile
    dropDetail();
    page.detailBox.hidden = true;
    return;
  }
  // arriving from a request: its voice, found by name in the volume read
  if (arrived && !chosen.voice && data.volume === arrived.volume) {
    const found = (data.voices ?? []).find((v) => v.name === arrived.voice);
    if (found) chosen.voice = found.id;
  }
  setText(page.headError, "");
  updateHead(state, data);
  updateCounts(data);
  updateUnvoiced(data);
  updateList(data);
  updateDetail(data);
  updateAuditionState(data);
}
