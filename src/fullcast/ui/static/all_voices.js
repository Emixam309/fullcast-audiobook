// The Voices view of the work (#/voices): every voice, under the character it reads
// (ui/all_voices_api.py).
//
// A folder per character (transition.js createFolder), the narrator first, then the main
// characters, then the others by name; the variants of a name ("Ilse", "Ilse (child)") share one
// (the server puts them together), where each voice says whom it reads and when. In its head,
// how many voices and references they have, how many are approved, how many are refused and how
// many the owner has to listen to. In it, a folder per voice, in the order of the volumes it reads, those volumes in
// its head with its state; a few open with their character. A folder of one voice alone has no
// folder in it: its head gives that voice's volumes and state, and it opens on the voice itself.
// Open, a voice says where its approval stands, whom it borrows from, its LoRA, its fallbacks,
// has one player per reference (never joined into one sound), built the first time it is opened,
// and a link to the Voices tab of a volume where it speaks: approving is done
// there, and nothing is written here. A last folder holds the voices no character reads.
//
// What lies past the owner's reading is a count alone. Every text of the server is set as text.
// The view fetches only while it is shown; a poll changes the words in place and builds a player
// again only when its sound changed.

import { pill, setPill } from "./components.js";
import { icon } from "./icons.js";
import { createPlayer, installShortcuts, markGroup, shortcutHelp } from "./player.js";
import { hashOf } from "./routes.js";
import { emotionName, format, t, tn, volumeInline } from "./strings.js";
import { createFolder } from "./transition.js";
import { awaiting, registerSource, registerView } from "./views.js";
import { plain, refusalQuote, stateText, titleOf, voiceName } from "./voices.js";

const OPEN_WITH = 4; // the voices of a character opened with it, when it has no more than these
const OTHERS = "others"; // the folder of the voices no character reads (no character's key)

const view = { root: null, data: null, folders: new Map(), order: null, search: "" };

registerSource("all_voices", (client) => client.get("/api/voices"), { view: "cast" });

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

// -- words -------------------------------------------------------------------------------

// The volumes a voice reads: "volumes 1 to 6", "from volume 7".
function spanText({ from, to }, bounded) {
  if (from === null && to === null) return t(bounded ? "cast.span.read" : "cast.span.all");
  if (to === null) return t("cast.span.from", { from });
  if (from === null) return t("cast.span.to", { to });
  return from === to ? t("cast.span.single", { from }) : t("cast.span.between", { from, to });
}

function whereText({ voice, reads }, bounded) {
  if (reads?.length > 1) return format.list(reads.map((one) => one.character));
  if (reads) {
    return format.list(reads[0].spans.map((span) => spanText(span, bounded)).filter(Boolean));
  }
  return voice.lent.length ? t("cast.lent", { names: format.list(voice.lent) })
    : t("cast.read_by_none");
}

// The same inside a sentence: "in volumes 1 to 6"; nothing for every volume.
function whenText({ from, to }) {
  if (from === null && to === null) return "";
  if (to === null) return t("cast.span.from", { from });
  if (from === null) return t("cast.span.to", { to });
  return from === to ? t("cast.when.single", { from }) : t("cast.when.between", { from, to });
}

// Whom a voice reads, in a folder of several characters: "Reads Ilse in volumes 1 to 3, and
// Ilse (child)."
function readsText({ reads }) {
  const said = reads.map(({ character, spans }) => {
    const when = format.list(spans.map(whenText).filter((text) => text));
    return when ? t("cast.reads.when", { name: character, when }) : character;
  });
  const last = said.pop();
  return t("cast.reads", { names: said.length
    ? t("cast.reads.and", { names: format.list(said), last }) : last });
}

const approved = (voice) => voice.state === "approved";
// what the owner has to hear: an approval the volumes wait for, of a voice that can be heard
const toListen = (voice) => voice.required && ["to_approve", "changed"].includes(voice.state);

function pillOf(voice) {
  if (voice.state === "to_approve") {
    return voice.required ? ["warn", t("cast.state.to_listen")] : ["none", t("voices.item.optional")];
  }
  if (voice.state === "missing") return ["warn", t("cast.state.missing")];
  return [approved(voice) ? "ok" : "warn", t(`voices.state.${voice.state}`)];
}

function sentenceOf(voice) {
  if (voice.state === "missing") return t("cast.missing");
  if (approved(voice) && !voice.approval?.recorded) return t("cast.by_hand");
  const { volume } = voice;
  return stateText(voice, volume ? t("cast.part.volume", { volume: volumeInline(volume) }) : "");
}

function notesOf(voice) {
  return [
    voice.same_as ? t("voices.note.borrowed", { lender: voice.same_as }) : "",
    voice.lent.length ? t("cast.note.lent", { names: format.list(voice.lent) }) : "",
    voice.bank ? t("voices.note.bank") : "",
    voice.lora ? t("cast.note.lora") : "",
    voice.timbre_only ? t("voices.timbre_only") : "",
    ...voice.fallbacks.map((f) => t("cast.note.fallback",
      { from: emotionName(f.from), to: emotionName(f.to) })),
  ].filter((text) => text);
}

// -- a voice -------------------------------------------------------------------------------

function buildVoice(folder, id) {
  const item = { id, folder: createFolder(null, " "), pill: element("span"), players: [],
    soundsKey: null, linksKey: null, notesKey: null, built: false, words: [] };
  item.folder.root.classList.add("cast-voice");
  item.folder.marks.append(item.pill);
  item.content = element("div", "cast-voice-content"); // in its folder, or its character's
  item.name = element("p", "cast-voice-name");
  item.reads = element("p", "cast-voice-reads");
  item.state = element("p", "cast-voice-state");
  item.refusal = element("p", "voice-refusal");
  item.notes = element("ul", "hint cast-voice-notes");
  item.links = element("p", "cast-voice-links");
  item.refs = element("div", "cast-refs");
  item.content.append(item.name, item.reads, item.state, item.refusal, item.links, item.notes,
    item.refs);
  item.folder.body.append(item.content);
  item.folder.root.addEventListener("toggle", () => {
    if (item.folder.root.open) buildSounds(item);
  });
  folder.voices.set(id, item);
  return item;
}

function openVoice(item) {
  item.folder.root.open = true;
  buildSounds(item);
}

function volumeLink(volume, id, text) {
  const link = element("a", null, text);
  link.setAttribute("href", hashOf({ view: "voices", volume, voice: id }));
  return link;
}

function updateVoice(folder, entry, bounded, several) {
  const { voice } = entry;
  const item = folder.voices.get(voice.id) ?? buildVoice(folder, voice.id);
  item.voice = voice;
  // what it is looked for by, besides the name of its folder
  item.names = [titleOf(voice), ...(several ? entry.reads.map((one) => one.character) : [])];
  setText(item.reads, several ? readsText(entry) : "");
  item.folder.setTitle(titleOf(voice));
  item.folder.setCountText(whereText(entry, bounded));
  setPill(item.pill, ...pillOf(voice));
  setText(item.state, sentenceOf(voice));
  setText(item.refusal, refusalQuote(voice));
  const notes = notesOf(voice);
  const notesKey = JSON.stringify(notes);
  if (item.notesKey !== notesKey) {
    item.notesKey = notesKey;
    item.notes.replaceChildren(...notes.map((text) => element("li", null, text)));
    item.notes.hidden = notes.length === 0;
  }
  // where it is approved: the tab of the last volume read where it speaks, then those of the
  // volumes that give it other recordings or an approval of their own
  const linksKey = JSON.stringify([voice.volume, voice.elsewhere]);
  if (item.linksKey !== linksKey) {
    item.linksKey = linksKey;
    item.links.replaceChildren(
      ...(voice.volume ? [volumeLink(voice.volume, voice.id,
        t("cast.open", { volume: volumeInline(voice.volume) }))] : []),
      ...voice.elsewhere.map((other) => volumeLink(other.volume, voice.id,
        t(other.state === "refused" ? "cast.refused_in" : "cast.open_other",
          { volume: volumeInline(other.volume), state: t(`voices.state.${other.state}`) }))),
    );
    item.links.hidden = item.links.children.length === 0;
  }
  if (item.built) updateSounds(item);
  return item;
}

// Its players: built the first time it is opened, not for every voice of the work.
function buildSounds(item) {
  if (item.built) return;
  item.built = true;
  updateSounds(item);
}

function dropSounds(item) {
  for (const player of item.players) player.destroy();
  item.players.length = 0;
}

function updateSounds(item) {
  const { voice } = item;
  const key = JSON.stringify(voice.refs.map((ref) => [ref.key, ref.audio]));
  if (item.soundsKey !== key) {
    item.soundsKey = key;
    dropSounds(item);
    item.words = [];
    item.refs.replaceChildren(...voice.refs.map((ref) => {
      const box = element("section", "cast-ref");
      const player = createPlayer({ url: ref.audio, seconds: ref.seconds ?? NaN,
        label: t("voices.ref.player", { key: emotionName(ref.key), name: voiceName(voice) }) });
      const words = { transcript: element("p", "line-text cast-ref-words"),
        heard: element("p", "hint") };
      item.players.push(player);
      item.words.push(words);
      box.append(element("h4", null, emotionName(ref.key)), player.element, words.transcript,
        words.heard);
      return box;
    }));
    markGroup(item.refs, item.players);
  }
  voice.refs.forEach((ref, index) => {
    const { transcript, heard } = item.words[index];
    setText(transcript, ref.transcript ? format.quoted(ref.transcript)
      : voice.timbre_only ? "" : t("voices.ref.no_transcript"));
    // an approved voice was judged: whether an audition made it heard matters no more
    setText(heard, approved(voice) ? "" : t(`voices.ref.heard.${ref.heard}`));
  });
}

// -- a character ---------------------------------------------------------------------------

function buildFolder(key) {
  const folder = { key, folder: createFolder(null, " "), voices: new Map(), order: null,
    opened: false, tells: pill("none", t("cast.narrates")), approved: element("span"),
    refused: element("span"), listen: element("span"), state: element("span"), single: false };
  folder.folder.root.classList.add("cast-character");
  folder.folder.marks.append(folder.tells, folder.approved, folder.refused, folder.listen,
    folder.state);
  folder.folder.root.addEventListener("toggle", () => {
    if (!folder.folder.root.open) return;
    if (folder.single) {
      for (const item of folder.voices.values()) buildSounds(item);
      return;
    }
    openVoices(folder);
  });
  view.folders.set(key, folder);
  return folder;
}

// The voices of a folder open with it once; then they stay as the owner leaves them.
function openVoices(folder) {
  if (folder.opened) return;
  folder.opened = true;
  if (folder.key === OTHERS || folder.voices.size > OPEN_WITH) return;
  for (const item of folder.voices.values()) openVoice(item);
}

// The head of a folder: how far its voices are, or, of one voice alone, its volumes (when it
// reads several characters, its own sentence says them) and its state.
function updateHead(folder, group, bounded) {
  const voices = group.entries.map((entry) => entry.voice);
  const refs = tn("cast.references", voices.reduce((sum, voice) => sum + voice.refs.length, 0));
  const [first] = group.entries;
  if (folder.single) {
    folder.folder.setCountText(group.several ? refs
      : [whereText(first, bounded), refs].filter(Boolean).join(t("music.transition.sep")));
    setPill(folder.state, ...pillOf(first.voice));
    setPill(folder.approved, "none", "");
    setPill(folder.refused, "warn", "");
    setPill(folder.listen, "warn", "");
    return;
  }
  folder.folder.setCountText(format.list([tn("count.voices", voices.length), refs]));
  const done = voices.filter(approved).length;
  const refused = voices.filter((voice) => voice.state === "refused").length;
  const waiting = voices.filter(toListen).length;
  setPill(folder.state, "none", "");
  setPill(folder.approved, done === voices.length ? "ok" : "none",
    tn("cast.approved", voices.length, { approved: format.number(done) }));
  setPill(folder.refused, "warn", refused ? tn("count.voices_refused", refused) : "");
  setPill(folder.listen, "warn", waiting ? tn("count.to_listen", waiting) : "");
}

function updateFolder(group, bounded) {
  const folder = view.folders.get(group.key) ?? buildFolder(group.key);
  folder.group = group;
  folder.single = group.entries.length === 1;
  folder.folder.setTitle(group.title);
  updateHead(folder, group, bounded);
  folder.tells.hidden = !group.narrates;
  const items = group.entries.map((entry) => updateVoice(folder, entry, bounded,
    group.several));
  for (const [id, item] of folder.voices) {
    if (items.includes(item)) continue;
    dropSounds(item);
    folder.voices.delete(id);
  }
  if (folder.single) { // its own name, where no head of its own gives it
    const name = titleOf(items[0].voice);
    setText(items[0].name, name === group.title ? "" : t("cast.voice_name", { name }));
  } else {
    for (const item of items) setText(item.name, "");
  }
  const order = JSON.stringify(items.map((item) => item.id));
  if (folder.order !== order) {
    folder.order = order;
    if (folder.single) {
      folder.folder.body.replaceChildren(items[0].content);
    } else {
      for (const item of items) item.folder.body.replaceChildren(item.content);
      folder.folder.body.replaceChildren(...items.map((item) => item.folder.root));
    }
    if (folder.folder.root.open) { // it was, and another voice came or one left
      if (folder.single) buildSounds(items[0]);
      else openVoices(folder);
    }
  }
  return folder;
}

// The folders of the view, from the server's answer: { key, title, narrates, several, entries }.
function groupsOf(data) {
  const voiceOf = (id) => data.voices[id];
  const groups = data.characters.map((one) => ({
    key: one.narrator ? "narrator" : `character/${one.name}`,
    title: one.narrator ? t("voices.narrator") : one.name,
    narrates: one.narrates,
    several: one.members.length > 1,
    entries: one.voices.map(({ id, reads }) => ({ voice: voiceOf(id), reads })),
  }));
  if (data.others.length) {
    groups.push({ key: OTHERS, title: t("cast.others"), narrates: false, several: false,
      entries: data.others.map((id) => ({ voice: voiceOf(id), reads: null })) });
  }
  return groups;
}

// -- the view ------------------------------------------------------------------------------

function mount() {
  if (view.root) return view.root;
  installShortcuts();
  const root = element("section", "cast-view");
  view.hint = element("p", "hint", t("cast.hint"));
  view.problem = element("p", "action-error");
  view.message = element("pre", "voices-cast-message");
  view.hidden = element("p", "hint cast-hidden");
  view.hiddenCharacters = element("p", "hint cast-hidden");
  view.toolbar = element("div", "toolbar");
  const box = element("label", "search cast-search");
  view.input = element("input");
  view.input.type = "search";
  view.input.placeholder = t("cast.search");
  view.input.addEventListener("input", () => {
    view.search = plain(view.input.value.trim());
    filter();
  });
  box.append(icon("search"), element("span", "visually-hidden", t("cast.search")), view.input);
  view.toolbar.append(box);
  view.noMatch = element("p", "card pad hint", t("cast.no_match"));
  view.noMatch.setAttribute("role", "status");
  view.loading = element("p", "empty", t("follow.loading"));
  view.list = element("div", "cast-characters");
  root.append(view.hint, view.hidden, view.hiddenCharacters, view.problem, view.message,
    view.toolbar, view.loading, view.noMatch, view.list, shortcutHelp());
  view.root = root;
  return root;
}

// The folders whose name is looked for, whole; else those of which a voice, or one of the
// characters it reads, is: those voices alone.
function filter() {
  let shown = 0;
  for (const { folder, group, voices } of view.folders.values()) {
    const whole = plain(group.title).includes(view.search);
    let some = false;
    for (const item of voices.values()) {
      const found = whole || item.names.some((name) => plain(name).includes(view.search));
      item.folder.root.hidden = !found;
      some ||= found;
    }
    folder.root.hidden = !some;
    if (some) shown += 1;
  }
  view.noMatch.hidden = shown > 0 || view.folders.size === 0;
}

function render(panel, state) {
  const root = mount();
  if (!panel.contains(root)) panel.replaceChildren(root);
  view.hint.textContent = t("cast.hint"); // the view may be older than the first overview
  const data = state?.all_voices ?? null;
  view.loading.hidden = !awaiting(state, "all_voices");
  const unreadable = data?.cast === "unreadable";
  setText(view.problem, unreadable ? t("voices.cast_unreadable") : "");
  setText(view.message, unreadable ? data.message : "");
  view.hint.hidden = view.toolbar.hidden = view.list.hidden = !data || unreadable;
  setText(view.hidden, data?.hidden ? tn("cast.hidden", data.hidden) : "");
  setText(view.hiddenCharacters, data?.hidden_characters
    ? tn("cast.hidden_characters", data.hidden_characters) : "");
  view.noMatch.hidden = true;
  if (!data || unreadable) return;
  const folders = groupsOf(data).map((group) => updateFolder(group, data.bounded));
  for (const [key, folder] of view.folders) {
    if (folders.includes(folder)) continue;
    for (const item of folder.voices.values()) dropSounds(item);
    view.folders.delete(key);
  }
  const order = JSON.stringify(folders.map((folder) => folder.key));
  if (view.order !== order) {
    view.order = order;
    view.list.replaceChildren(...folders.map((folder) => folder.folder.root));
  }
  filter();
}

// Beside the title: how many voices the view holds.
function meta(state) {
  const count = Object.keys(state?.all_voices?.voices ?? {}).length;
  return count ? tn("count.voices", count) : "";
}

registerView("cast", render, { meta });
