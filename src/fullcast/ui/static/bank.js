// The Voice bank view (#/voice-bank): the voices kept outside every work, to be used again in
// this one (ui/bank_api.py). To look at and to listen to only: a command moves a voice into the
// bank, another makes a voice of the work read it there.
//
// A folder per entry (transition.js createFolder), its label in the head with its language, its
// number of references and their length. Open, it has the description, the emotions it holds,
// where it comes from, the note on the rights, the commands that use it here, to copy, and one
// player per reference (never joined into one sound), built the first time it is opened. An
// entry of a voice its owner had not met in the story says that alone: the server names nothing.
//
// Every text of the server is set as text. The view fetches only while it is shown; a poll that
// changes nothing leaves the folders and their players as they are.

import { pill } from "./components.js";
import { icon } from "./icons.js";
import { createPlayer, installShortcuts, markGroup, shortcutHelp } from "./player.js";
import { emotionName, format, LANGUAGE, oneBook, t, tn } from "./strings.js";
import { createFolder } from "./transition.js";
import { awaiting, registerSource, registerView } from "./views.js";
import { plain } from "./voices.js";

const FOLDER_COMMAND = "fullcast bank folder <path>";

const view = { root: null, entries: new Map(), order: null, search: "" };

registerSource("bank", (client) => client.get("/api/bank"), { view: "bank" });

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
  node.hidden = text === "";
}

const languages = new Intl.DisplayNames([LANGUAGE], { type: "language" });

// -- a command to copy ---------------------------------------------------------------------

function commandLine(label, command) {
  const line = element("div", "bank-command");
  const code = element("code", null, command);
  const copy = element("button", "action", t("bank.copy"));
  copy.type = "button";
  const said = element("span", "hint");
  said.setAttribute("role", "status");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(command);
      said.textContent = t("bank.copied");
    } catch { // refused by the browser: the command is there to be selected
      said.textContent = t("bank.not_copied");
    }
  });
  if (label) line.append(element("span", "bank-command-name", label));
  line.append(code, copy, said);
  return line;
}

function commandsOf(entry) {
  const command = `fullcast bank use ${entry.id} <voice>`;
  if (oneBook()) return [commandLine(t("bank.use"), command)];
  return [commandLine(t("bank.use"), command),
    commandLine(t("bank.use_volume"), `${command} --volume <vol>`)];
}

// -- an entry ------------------------------------------------------------------------------

const originText = ({ unread, work, voice, date }) => (unread
  ? t("bank.origin.unread", { work, date }) : t("bank.origin", { work, voice, date }));

function notesOf(entry, language) {
  return [
    t("bank.keys", { keys: format.list(entry.keys.map(emotionName)) }),
    originText(entry),
    entry.rights ? t("bank.rights", { rights: entry.rights }) : t("bank.no_rights"),
    entry.timbre_only ? t("voices.timbre_only") : "",
    !entry.timbre_only && entry.language !== language ? t("bank.other_language") : "",
    entry.lora ? t("bank.lora") : "",
  ].filter((text) => text);
}

function buildEntry(entry, language) {
  const item = { entry, folder: createFolder(null, entry.label), players: [],
    key: JSON.stringify([entry, language, oneBook()]), built: false };
  item.folder.root.classList.add("bank-entry");
  item.folder.setCountText(format.list([languages.of(entry.language),
    tn("cast.references", entry.refs.length),
    ...(entry.seconds === null ? [] : [format.duration(entry.seconds)])]));
  if (entry.timbre_only) item.folder.marks.append(pill("none", t("bank.timbre_only")));
  const description = element("p", "bank-description");
  setText(description, entry.description);
  const notes = element("ul", "hint cast-voice-notes");
  notes.append(...notesOf(entry, language).map((text) => element("li", null, text)));
  item.refs = element("div", "cast-refs");
  item.folder.body.append(description, notes, ...commandsOf(entry), item.refs);
  item.folder.root.addEventListener("toggle", () => {
    if (item.folder.root.open) buildSounds(item);
  });
  // what it is looked for by
  item.words = plain([entry.id, entry.label, entry.description, entry.rights, entry.work,
    entry.voice ?? "", languages.of(entry.language), ...entry.keys,
    ...entry.keys.map(emotionName)].join("\n"));
  return item;
}

function buildSounds(item) {
  if (item.built) return;
  item.built = true;
  item.refs.replaceChildren(...item.entry.refs.map((ref) => {
    const box = element("section", "cast-ref");
    box.append(element("h4", null, emotionName(ref.key)));
    if (ref.audio) {
      const player = createPlayer({ url: ref.audio, seconds: ref.seconds ?? NaN,
        label: t("voices.ref.player", { key: emotionName(ref.key), name: item.entry.label }) });
      item.players.push(player);
      box.append(player.element);
    } else box.append(element("p", "hint", t("bank.no_sound")));
    if (ref.transcript) {
      box.append(element("p", "line-text cast-ref-words", format.quoted(ref.transcript)));
    }
    return box;
  }));
  markGroup(item.refs, item.players);
}

function dropEntry(item) {
  for (const player of item.players) player.destroy();
  view.entries.delete(item.entry.id);
}

// The folder of an entry, made again only when something of it changed.
function updateEntry(entry, language) {
  const known = view.entries.get(entry.id);
  if (known?.key === JSON.stringify([entry, language, oneBook()])) return known;
  if (known) dropEntry(known);
  const item = buildEntry(entry, language);
  view.entries.set(entry.id, item);
  if (known?.folder.root.open) {
    item.folder.root.open = true;
    buildSounds(item);
  }
  return item;
}

// -- the view ------------------------------------------------------------------------------

function mount() {
  if (view.root) return view.root;
  installShortcuts();
  const root = element("section", "bank-view");
  view.hint = element("p", "hint", t("bank.hint"));
  view.loading = element("p", "empty", t("follow.loading"));
  view.nothing = element("p", "empty");
  view.setting = commandLine("", FOLDER_COMMAND);
  view.adding = commandLine("", "fullcast bank add <voice>");
  view.unreadable = element("p", "warning");
  view.toolbar = element("div", "toolbar");
  const box = element("label", "search cast-search");
  view.input = element("input");
  view.input.type = "search";
  view.input.placeholder = t("bank.search");
  view.input.addEventListener("input", () => {
    view.search = plain(view.input.value);
    filter();
  });
  box.append(icon("search"), element("span", "visually-hidden", t("bank.search")), view.input);
  view.toolbar.append(box);
  view.noMatch = element("p", "card pad hint", t("bank.no_match"));
  view.noMatch.setAttribute("role", "status");
  view.list = element("div", "bank-entries");
  view.keys = shortcutHelp();
  root.append(view.hint, view.loading, view.nothing, view.setting, view.adding, view.unreadable,
    view.toolbar, view.noMatch, view.list, view.keys);
  view.root = root;
  return root;
}

// The entries that hold every word looked for.
function filter() {
  const words = view.search.split(/\s+/).filter((word) => word);
  let shown = 0;
  for (const item of view.entries.values()) {
    const found = words.every((word) => item.words.includes(word));
    item.folder.root.hidden = !found;
    if (found) shown += 1;
  }
  view.noMatch.hidden = shown > 0 || view.entries.size === 0;
}

function render(panel, state) {
  const root = mount();
  if (!panel.contains(root)) panel.replaceChildren(root);
  const data = state?.bank ?? null;
  view.loading.hidden = !awaiting(state, "bank");
  const entries = data?.entries ?? [];
  const ready = data?.folder === "ok";
  setText(view.nothing, !data || entries.length ? ""
    : t(ready ? "bank.empty" : `bank.folder.${data.folder}`));
  view.setting.hidden = !data || ready;
  view.adding.hidden = !ready || entries.length > 0;
  setText(view.unreadable, data?.unreadable ? tn("bank.unreadable", data.unreadable) : "");
  view.hint.hidden = view.toolbar.hidden = view.list.hidden = view.keys.hidden
    = entries.length === 0;
  const items = entries.map((entry) => updateEntry(entry, data.language));
  if (data) {
    for (const item of [...view.entries.values()]) if (!items.includes(item)) dropEntry(item);
  }
  const order = JSON.stringify(items.map((item) => item.key));
  if (view.order !== order) {
    view.order = order;
    view.list.replaceChildren(...items.map((item) => item.folder.root));
  }
  filter();
}

// Beside the title: how many voices the bank holds.
function meta(state) {
  const count = state?.bank?.entries?.length ?? 0;
  return count ? tn("count.voices", count) : "";
}

registerView("bank", render, { meta });
