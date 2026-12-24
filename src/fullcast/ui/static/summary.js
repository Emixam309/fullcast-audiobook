// The Summary view of a volume: its block (volume_card.js), and for a volume past the owner's
// reading, whose only view it is, everything the page counts of it: its chapters, its voices by
// state, its music. Numbers and fixed words only, as the server gives them.
//
// A volume read asks nothing of its own: its card is in the shared source `volumes`. One past
// the reading asks four answers of its own (the shared source may give its name only), each a
// source, shown when it comes: one that is slow or fails holds back no other.

import { format, t, tn, volumeName } from "./strings.js";
import { awaiting, registerSource, registerView, shownVolume, volumesOf } from "./views.js";
import { awaitingCards, buildBlock, element, setText, updateBlock } from "./volume_card.js";

const isPast = (state, volume) => volumesOf(state.overview)
  .find((one) => one.name === volume)?.restricted === true;

// state[key]: { volume, data }, data null for a volume read (nothing asked)
function registerPart(key, path) {
  registerSource(key, async (client, previous, state) => {
    const volume = shownVolume();
    return { volume, data: isPast(state, volume)
      ? await client.get(`/api/volumes/${volume}${path}`) : null };
  }, { view: "summary" });
}
registerPart("summaryCard", "");
registerPart("summaryTakes", "/chapters");
registerPart("summaryVoices", "/voices");
registerPart("summaryMusic", "/music");

const blocks = new Map(); // volume -> its block: what an action answered stays with it
let page = null;

function table(caption, heads, className) {
  const root = element("table", `steps ${className}`);
  root.append(element("caption", "visually-hidden", t(caption)));
  const row = element("tr");
  for (const key of heads) {
    const cell = element("th", null, t(key));
    cell.scope = "col";
    row.append(cell);
  }
  const thead = element("thead");
  thead.append(row);
  const body = element("tbody");
  root.append(thead, body);
  return { root, body, key: null };
}

function fill(found, rows) {
  const key = JSON.stringify(rows);
  if (found.key === key) return;
  found.key = key;
  found.body.replaceChildren(...rows.map(([name, ...values]) => {
    const row = element("tr");
    const head = element("th", null, name);
    head.scope = "row";
    row.append(head, ...values.map((value) => element("td", null, value)));
    return row;
  }));
}

// One part of the counts: its title, why only counts, then its content once it has answered.
function section(view, hint, ...content) {
  const root = element("section", "summary-counts card pad");
  const title = element("h3", null, t(`view.${view}`));
  title.id = `summary-${view}`;
  root.setAttribute("aria-labelledby", title.id);
  const loading = element("p", "hint", t("follow.loading"));
  const body = element("div");
  body.append(...content);
  root.append(title, element("p", "hint", t(hint)), loading, body);
  return { root, loading, body };
}

function buildPage(panel) {
  page = { root: element("div", "summary"), card: element("div", "summary-card"),
    loading: element("p", "empty", t("follow.loading")), shown: null };
  page.takes = table("takes.counts.caption", ["takes.counts.chapter", "takes.counts.takes",
    "takes.counts.length", "takes.counts.listen"], "takes-counts");
  page.voices = table("voices.counts.caption", ["voices.counts.state", "voices.counts.voices"],
    "voices-counts");
  page.castNote = element("p", "action-error");
  page.castNote.hidden = true;
  page.music = element("p", "music-counts");
  page.far = element("div", "summary-far");
  page.parts = {
    summaryTakes: { ...section("takes", "takes.restricted", page.takes.root), fill: fillTakes },
    summaryVoices: { ...section("voices", "voices.restricted", page.castNote, page.voices.root),
      fill: fillVoices },
    summaryMusic: { ...section("music", "music.volume.restricted", page.music), fill: fillMusic },
  };
  page.far.append(...Object.values(page.parts).map((one) => one.root));
  page.root.append(page.loading, page.card, page.far);
  panel.replaceChildren(page.root);
}

function word(prefix, code) {
  const text = t(`${prefix}.${code}`);
  return text === `${prefix}.${code}` ? code : text;
}

function fillTakes(takes) {
  fill(page.takes, (takes.chapters ?? []).map((c) => {
    const made = c.state === "assembled";
    return [t("takes.chapter_name", { chapter: c.chapter }),
      made ? format.number(c.takes) : word("takes.state", c.state),
      made ? format.duration(c.seconds) : "", made ? format.number(c.to_listen ?? 0) : ""];
  }));
}

function fillVoices(voices) {
  fill(page.voices, Object.entries(voices.states ?? {})
    .map(([state, count]) => [word("voices.state", state), format.number(count)]));
  setText(page.castNote, voices.cast === "unreadable" ? t("voices.cast_unreadable") : "");
}

function fillMusic(music) {
  const chapters = tn("music.count.chapters", music.chapters ?? 0);
  setText(page.music, [
    music.bookends ? t("music.count.with_bookends", { chapters_text: chapters,
      bookends_text: tn("music.count.bookends", music.bookends) }) : chapters,
    tn("music.count.plans", music.plans ?? 0), tn("music.count.mixed", music.mixed ?? 0),
    tn("music.count.fresh", music.fresh ?? 0)].join(t("music.transition.sep")));
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  const volume = shownVolume();
  const past = isPast(state, volume);
  const own = (key) => (state[key]?.volume === volume ? state[key].data : null);
  const expected = (key) => awaiting(state, key) || (!own(key) && !state.failures?.[key]);
  page.far.hidden = !past;
  for (const [key, part] of Object.entries(page.parts)) {
    const data = past ? own(key) : null;
    part.body.hidden = !data;
    part.loading.hidden = !expected(key);
    if (data) part.fill(data);
  }
  const card = past ? own("summaryCard") && { ...own("summaryCard"), followed: true }
    : state.volumes?.[volume];
  page.card.hidden = !card;
  page.loading.hidden = Boolean(card)
    || !(past ? expected("summaryCard") : !state.overview || awaitingCards(state));
  if (!card) return;
  if (!blocks.has(volume)) blocks.set(volume, buildBlock(volume, "summary"));
  const block = blocks.get(volume);
  if (page.shown !== volume) {
    page.shown = volume;
    page.card.replaceChildren(block.root);
    block.root.setAttribute("aria-label", volumeName(volume));
  }
  updateBlock(block, card);
}

registerView("summary", render, { live: true });
