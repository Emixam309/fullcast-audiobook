// The Media voices view (#/media-voices): the voices found in media (ui/media_api.py).
//
// A folder per dub (transition.js createFolder): in its head the dub and how many of its
// groups carry a decision, and how many are to listen to again; in it, its media items prepared,
// its lines matched to a voice or not, its alerts, what is past the owner's reading (a count
// only), and a folder per group nobody named. A group's head gives its name (the label or the
// voice the owner gave it; an unnamed group says so) with its id in small, and where it stands.
// Open, a group has one player per representative clip (never joined into one sound), built
// the first time it is opened, a field to name it (free text, or a voice of the book among
// those `cast show` names), "same voice as" another group, "two voices mixed", "discard", and
// for a group whose tie is doubtful, its confirmation. Each gesture is written by the server in
// media/speakers.tsv, refused if the table changed since the page read it (`stamp`).
//
// A group is the tool's guess: the view says so. A name being typed is kept in the page
// (answers.js tables), and a field is never written over under the owner's cursor. Every text
// of the server is set as text. The view fetches only while it is shown.

import { table, withEntry } from "./answers.js";
import { api, ApiError } from "./api.js";
import { createPlayer, markGroup } from "./player.js";
import { format, t, tn } from "./strings.js";
import { awaiting, registerSource, registerView } from "./views.js";
import { createFolder, trackText } from "./transition.js";

const MAX_LABEL = 200;

const view = { root: null, state: null, dubs: new Map(), drafts: table(), opened: false,
  order: null };

registerSource("media_voices", (client) => client.get("/api/media/voices"), { view: "media" });

// -- small builders -----------------------------------------------------------------------

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text) {
  const node = element("button", "action", text);
  node.type = "button";
  return node;
}

function setText(node, text) {
  const value = text ?? "";
  if (node.textContent !== value) node.textContent = value;
  node.hidden = value === "";
}

let uid = 0;
function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

function labelled(text, control, prefix) {
  const label = element("label", null, text);
  control.id = nextId(prefix);
  label.htmlFor = control.id;
  return label;
}

function errorText(error) {
  const code = error instanceof ApiError ? error.code : "unreachable";
  const text = t(`media.error.${code}`);
  return text === `media.error.${code}` ? t("error.generic", { code }) : text;
}

// -- what a group is ---------------------------------------------------------------------

function nameOf(group) {
  const name = group.label || group.voice || "";
  return name && name !== group.id ? name : "";
}

function headTrack(group) {
  return { id: group.id, label: nameOf(group) || t("media.group.title") };
}

function decided(group) {
  return Boolean(group.label || group.voice || group.same_as || group.split === "yes"
    || group.use === "no");
}

const settled = (groups) => groups.filter((g) => decided(g) && !g.recheck).length;

function stateWord(group, groups) {
  if (group.recheck) return t("media.group.state.recheck");
  if (group.same_as) {
    const target = groups.find((g) => g.id === group.same_as);
    return t("media.group.state.same_as", { target: target ? trackText(headTrack(target))
      : group.same_as });
  }
  if (group.split === "yes") return t("media.group.state.split");
  if (group.use === "no") return t("media.group.state.discarded");
  return t(nameOf(group) ? "media.group.state.named" : "media.group.state.unnamed");
}

// -- the view ------------------------------------------------------------------------------

function mount() {
  if (view.root) return view.root;
  const root = element("section", "media-voices");
  view.pending = element("p", "warning");
  view.pending.setAttribute("role", "status");
  view.pending.hidden = true;
  view.loading = element("p", "empty", t("follow.loading"));
  view.list = element("div", "media-dubs");
  view.hint = element("p", "hint", t("media.hint"));
  view.nothing = element("p", "empty", t("empty.media"));
  root.append(view.hint, view.pending, view.loading, view.nothing, view.list);
  view.root = root;
  return root;
}

function render(panel, state) {
  const root = mount();
  if (!panel.contains(root)) panel.replaceChildren(root);
  view.panel = panel;
  view.state = state;
  const data = state?.media_voices;
  const dubs = Array.isArray(data?.dubs) ? data.dubs : [];
  view.loading.hidden = !awaiting(state, "media_voices");
  view.nothing.hidden = !data || dubs.length > 0;
  view.hint.hidden = view.list.hidden = dubs.length === 0;
  if (!dubs.length) return;
  setText(view.pending, data.pending_reveal ? t("media.pending_reveal") : "");
  const blocks = dubs.map((dub) => updateDub(dub, data));
  const order = JSON.stringify(dubs.map((dub) => dub.dub));
  if (view.order !== order) {
    view.order = order;
    view.list.replaceChildren(...blocks.map((block) => block.folder.root));
  }
  if (!view.opened) { // the first dub opens by itself, once
    view.opened = true;
    blocks[0].folder.root.open = true;
  }
}

// -- a dub ----------------------------------------------------------------------------------

function buildDub(name) {
  const block = { name, folder: createFolder(null, name), groups: new Map(), order: null };
  block.facts = element("p", "media-dub-facts");
  block.prepare = element("p", "hint media-prepare");
  block.hidden = element("p", "hint");
  block.empty = element("p", "empty", t("media.empty"));
  block.list = element("div", "media-groups");
  block.folder.body.append(block.facts, block.prepare, block.hidden, block.empty, block.list);
  view.dubs.set(name, block);
  return block;
}

function updateDub(dub, data) {
  const block = view.dubs.get(dub.dub) ?? buildDub(dub.dub);
  const groups = Array.isArray(dub.groups) ? dub.groups : [];
  setText(block.facts, format.sentences([
    tn("media.dub.media_items", dub.media_items?.total ?? 0,
      { prepared: format.number(dub.media_items?.prepared ?? 0) }),
    t("media.dub.rows", { matched: format.number(dub.rows?.matched ?? 0),
      unmatched: format.number(dub.rows?.unmatched ?? 0) }),
    dub.alerts ? tn("media.dub.alerts", dub.alerts) : "",
  ]));
  // media items left to prepare: the command that does it, for each of their sources
  const left = dub.media_items?.unprepared ?? [];
  setText(block.prepare, left.length ? t("media.dub.media_items.prepare", {
    commands: format.list(left.map((source) => t("media.dub.media_items.command", { source }))) })
    : "");
  // past the owner's reading: how many, never what
  const hidden = (dub.hidden?.rows ?? 0) + (dub.hidden?.groups ?? 0);
  setText(block.hidden, hidden ? tn("media.hidden", hidden) : "");
  block.empty.hidden = groups.length > 0;
  const done = settled(groups);
  if (groups.length) block.folder.setCount(done, groups.length, "media.folder.count");
  else block.folder.setCountText(t("media.folder.none"));
  const recheck = groups.filter((g) => g.recheck).length;
  if (recheck) {
    block.folder.setCountText(format.list([tn("media.folder.count", groups.length,
      { answered: format.number(done) }), tn("media.folder.recheck", recheck)]), "warn");
  }
  const items = groups.map((group) => updateGroup(block, group, groups, data));
  for (const [id, item] of block.groups) {
    if (!groups.some((g) => g.id === id)) {
      for (const player of item.players.values()) player.destroy();
      block.groups.delete(id);
    }
  }
  const order = JSON.stringify(groups.map((g) => g.id));
  if (block.order !== order) {
    block.order = order;
    block.list.replaceChildren(...items.map((item) => item.folder.root));
  }
  return block;
}

// -- a group --------------------------------------------------------------------------------

function buildGroup(block, group) {
  const item = { dub: block.name, id: group.id, key: `${block.name}/${group.id}`,
    folder: createFolder(headTrack(group)), players: new Map(), built: false, busy: false,
    sounds: [] };
  item.folder.root.classList.add("media-group");
  const body = item.folder.body;
  item.facts = element("p", "media-group-facts");
  item.note = element("p", "hint");
  item.recheck = element("div", "media-recheck");
  item.recheckText = element("p", "warning", t("media.group.recheck"));
  item.confirm = button(t("media.group.confirm"));
  item.recheck.append(item.recheckText, item.confirm);
  item.clips = element("div", "media-clips");

  // the name: free text, or a voice of the book
  item.input = element("input");
  item.input.type = "text";
  item.input.maxLength = MAX_LABEL;
  item.select = element("select");
  item.save = button(t("media.group.name.save"));
  const naming = element("div", "controls media-name");
  naming.append(labelled(t("media.group.name"), item.input, "media-name"), item.input,
    labelled(t("media.group.name.voice"), item.select, "media-voice"), item.select, item.save);
  const keep = () => {
    view.drafts = withEntry(view.drafts, item.key,
      { label: item.input.value, voice: item.select.value });
  };
  item.input.addEventListener("input", keep);
  item.select.addEventListener("change", keep);
  item.save.addEventListener("click", () => {
    const label = item.input.value.trim();
    const voice = item.select.value;
    if (!label && !voice && !nameOf(item.group ?? {})) {
      setText(item.error, t("media.group.name.empty"));
      item.input.focus();
      return;
    }
    // the server keeps a value left empty: a gesture that changes nothing is not sent, and
    // the page never says it wrote what it did not
    const group = item.group ?? {};
    if ((!label || label === group.label) && (!voice || voice === group.voice)) {
      setText(item.said, "");
      setText(item.error, t("media.group.name.unchanged"));
      return;
    }
    send(item, { action: "name", label, voice });
  });

  // the other gestures
  item.target = element("select");
  item.merge = button(t("media.group.merge"));
  const joining = element("div", "controls media-merge");
  joining.append(labelled(t("media.group.merge.target"), item.target, "media-target"),
    item.target, item.merge);
  item.split = button(t("media.group.split"));
  item.discard = button(t("media.group.discard"));
  const more = element("div", "controls media-gestures");
  more.append(item.split, item.discard);
  item.merge.addEventListener("click", () => {
    if (item.target.value) send(item, { action: "merge", target: item.target.value });
  });
  item.split.addEventListener("click", () => send(item, { action: "split" }));
  item.discard.addEventListener("click", () => send(item, { action: "discard" }));
  item.confirm.addEventListener("click", () => send(item, { action: "confirm" }));

  item.said = element("p", "action-said");
  item.said.setAttribute("role", "status");
  item.said.hidden = true;
  item.error = element("p", "action-error");
  item.error.setAttribute("role", "alert");
  item.error.hidden = true;
  item.gestures = [item.save, item.merge, item.split, item.discard, item.confirm];
  body.append(item.facts, item.note, item.recheck, item.clips, naming, joining, more,
    item.said, item.error);
  // its players: built the first time it is opened, not for every group of the dub
  item.folder.root.addEventListener("toggle", () => {
    if (item.folder.root.open) buildSounds(item);
  });
  block.groups.set(group.id, item);
  return item;
}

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
  if (select.value !== value) select.value = value;
}

function updateGroup(block, group, groups, data) {
  const item = block.groups.get(group.id) ?? buildGroup(block, group);
  item.group = group;
  // the head: its name, its id in small, where it stands
  const head = item.folder.summary.children[0];
  const shown = headTrack(group);
  const label = head?.children[0];
  if (label && label.textContent !== shown.label) label.textContent = shown.label;
  head?.setAttribute("title", trackText(shown));
  item.folder.setCountText(stateWord(group, groups), group.recheck || !decided(group) ? "warn"
    : nameOf(group) && !group.same_as && group.split !== "yes" && group.use !== "no" ? "ok" : "none");

  setText(item.facts, format.sentences([
    tn("media.group.clips", group.clips ?? 0, { duration: format.duration(group.seconds ?? 0),
      media_items: format.number(group.media_items ?? 0) }),
    group.voice ? t("media.group.voice", { voice: group.voice }) : "",
  ]));
  const marked = group.same_as || group.split === "yes" || group.use === "no";
  setText(item.note, marked ? stateWord({ ...group, recheck: "" }, groups) : "");
  item.recheck.hidden = !group.recheck;

  // the name field: the owner's draft, else the table's; never written under the cursor
  const draft = view.drafts[item.key];
  const typing = document.activeElement === item.input || document.activeElement === item.select;
  const voices = Array.isArray(data.voices) ? data.voices : [];
  const options = [["", t("media.group.name.none")], ...voices.map((v) => [v, v])];
  if (!typing) {
    item.input.value = draft ? draft.label : group.label ?? "";
    fillSelect(item.select, options, draft ? draft.voice : group.voice ?? "");
  } else fillSelect(item.select, options, item.select.value);
  const others = groups.filter((g) => g.id !== group.id && !g.same_as)
    .map((g) => [g.id, trackText(headTrack(g))]);
  fillSelect(item.target, others, others.some(([id]) => id === item.target.value)
    ? item.target.value : others[0]?.[0] ?? "");

  for (const node of item.gestures) node.disabled = item.busy || data.pending_reveal === true;
  item.merge.disabled = item.merge.disabled || others.length === 0;
  item.sounds = Array.isArray(group.sounds) ? group.sounds : [];
  if (item.built) updateSounds(item);
  return item;
}

// One player per clip, by its id: a poll that gives the same address keeps the player as it
// is (a clip that is playing goes on).
function buildSounds(item) {
  item.built = true;
  updateSounds(item);
}

function updateSounds(item) {
  const name = trackText(headTrack(item.group));
  const rows = [];
  for (const sound of item.sounds) {
    let entry = item.players.get(sound.clip);
    if (!entry) {
      const player = createPlayer({ url: sound.url, label: t("media.group.clip_player",
        { clip: sound.clip, name }), seconds: sound.seconds ?? NaN });
      const row = element("div", "media-clip");
      row.append(element("span", "track-id", sound.clip), player.element);
      entry = { player, row };
      item.players.set(sound.clip, entry);
    } else entry.player.setUrl(sound.url);
    rows.push(entry);
  }
  for (const [clip, entry] of item.players) {
    if (!item.sounds.some((s) => s.clip === clip)) {
      entry.player.destroy();
      item.players.delete(clip);
    }
  }
  const key = JSON.stringify(item.sounds.map((s) => s.clip));
  if (item.clips.dataset.key !== key) {
    item.clips.dataset.key = key;
    item.clips.replaceChildren(...rows.map((entry) => entry.row));
    markGroup(item.clips, rows.map((entry) => entry.player));
  }
}

// -- the gestures -------------------------------------------------------------------------

async function send(item, body) {
  const data = view.state?.media_voices;
  if (!data || item.busy || data.pending_reveal) return;
  item.busy = true;
  for (const node of item.gestures) node.disabled = true;
  setText(item.said, "");
  setText(item.error, "");
  try {
    const dub = encodeURIComponent(item.dub);
    const group = encodeURIComponent(item.id);
    view.state.media_voices = await api.post(`/api/media/voices/${dub}/groups/${group}`,
      { stamp: data.stamp, ...body });
    if (body.action === "name") view.drafts = withEntry(view.drafts, item.key, undefined);
    setText(item.said, t("media.group.saved"));
  } catch (error) {
    setText(item.error, errorText(error));
    // refused for what the page showed: read it again, the stamp with it
    if (error instanceof ApiError && (error.status === 404 || error.status === 409)) {
      try {
        view.state.media_voices = await api.get("/api/media/voices");
      } catch {
        // the next turn of the loop reads it
      }
    }
  } finally {
    item.busy = false;
  }
  render(view.panel, view.state);
}

// Beside the title: how far the groups of every dub are.
function meta(state) {
  const groups = (state?.media_voices?.dubs ?? []).flatMap((dub) => dub.groups ?? []);
  return groups.length ? tn("media.folder.count", groups.length,
    { answered: format.number(settled(groups)) }) : "";
}

registerView("media", render, { meta });
