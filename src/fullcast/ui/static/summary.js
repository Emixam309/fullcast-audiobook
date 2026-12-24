// The Summary view of a volume: its block (volume_card.js), and for a volume past the owner's
// reading, whose only view it is, everything the page counts of it: its chapters, its voices by
// state, its music. Numbers and fixed words only, as the server gives them.
//
// A volume read asks nothing of its own: its card is in the shared source `volumes`. One past
// the reading asks its own four answers (the shared source may give its name only).

import { format, t, tn, volumeName } from "./strings.js";
import { awaiting, registerSource, registerView, shownVolume, volumesOf } from "./views.js";
import { buildBlock, element, setText, updateBlock } from "./volume_card.js";

registerSource("summary", async (client, previous, state) => {
  const volume = shownVolume();
  const known = volumesOf(state.overview).find((one) => one.name === volume);
  if (!known?.restricted) return { volume };
  const base = `/api/volumes/${volume}`;
  const [card, takes, voices, music] = await Promise.all([client.get(`/api/volumes/${volume}`),
    client.get(`${base}/chapters`), client.get(`${base}/voices`), client.get(`${base}/music`)]);
  return { volume, card: { ...card, followed: true }, takes, voices, music };
}, { view: "summary" });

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

function section(view, ...content) {
  const root = element("section", "summary-counts");
  const title = element("h3", null, t(`view.${view}`));
  title.id = `summary-${view}`;
  root.setAttribute("aria-labelledby", title.id);
  root.append(title, ...content);
  return root;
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
  page.far.append(
    section("takes", element("p", "hint", t("takes.restricted")), page.takes.root),
    section("voices", element("p", "hint", t("voices.restricted")), page.castNote,
      page.voices.root),
    section("music", element("p", "hint", t("music.volume.restricted")), page.music));
  page.root.append(page.loading, page.card, page.far);
  panel.replaceChildren(page.root);
}

function word(prefix, code) {
  const text = t(`${prefix}.${code}`);
  return text === `${prefix}.${code}` ? code : text;
}

function updateFar({ takes, voices, music }) {
  fill(page.takes, (takes.chapters ?? []).map((c) => {
    const made = c.state === "assembled";
    return [t("takes.chapter_name", { chapter: c.chapter }),
      made ? format.number(c.takes) : word("takes.state", c.state),
      made ? format.duration(c.seconds) : "", made ? format.number(c.to_listen ?? 0) : ""];
  }));
  fill(page.voices, Object.entries(voices.states ?? {})
    .map(([state, count]) => [word("voices.state", state), format.number(count)]));
  setText(page.castNote, voices.cast === "unreadable" ? t("voices.cast_unreadable") : "");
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
  const own = state.summary?.volume === volume ? state.summary : null;
  const restricted = volumesOf(state.overview).find((one) => one.name === volume)?.restricted;
  const card = restricted ? own?.card : state.volumes?.[volume];
  page.far.hidden = !own?.card;
  page.card.hidden = !card;
  page.loading.hidden = Boolean(card) || !(restricted === undefined || awaiting(state, "summary")
    || awaiting(state, "volumes"));
  if (!card) return;
  if (!blocks.has(volume)) blocks.set(volume, buildBlock(volume, "summary"));
  const block = blocks.get(volume);
  if (page.shown !== volume) {
    page.shown = volume;
    page.card.replaceChildren(block.root);
    block.root.setAttribute("aria-label", volumeName(volume));
  }
  updateBlock(block, card);
  if (own?.card) updateFar(own);
}

registerView("summary", render, { live: true });
