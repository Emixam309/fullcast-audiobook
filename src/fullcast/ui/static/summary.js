// The Summary view of a volume: its figures (takes, places to listen to, music, book), its eight
// steps with their counts, the library beside its book, its last run step by step (folded), and
// what is wrong with it if anything is. The state in a word, the counts and the actions are in
// the head of the volume (volume_head.js).
//
// A volume past the owner's reading, whose only view it is, shows under a lock everything the
// page counts of it: its voices by state, its music, its chapters. Numbers and fixed words only,
// as the server gives them.
//
// The card of the volume is in the shared source `volumes`: a volume read asks nothing of its
// own. One past the reading asks three more answers, each a source, shown when it comes: one
// that is slow or fails holds back no other.

import { stepMark } from "./components.js";
import { icon } from "./icons.js";
import { libraryText, stagesOf, stepName } from "./stages.js";
import { format, t, tn } from "./strings.js";
import { createFolder } from "./transition.js";
import { awaiting, openView, registerSource, registerView, shownVolume,
  volumesOf } from "./views.js";
import { actions, awaitingCards, buildWork, element, existsText, runRows, setText, startHint, stateText,
  updateFacts, updateWork, warningsText } from "./volume_card.js";
import { startProduction } from "./volume_head.js";

const isPast = (state, volume) => volumesOf(state.overview)
  .find((one) => one.name === volume)?.restricted === true;
const dotted = (parts) => parts.filter((part) => part).join(t("music.transition.sep"));

// state[key]: { volume, data }, data null for a volume read (nothing asked)
function registerPart(key, path) {
  registerSource(key, async (client, previous, state) => {
    const volume = shownVolume();
    return { volume, data: isPast(state, volume)
      ? await client.get(`/api/volumes/${volume}${path}`) : null };
  }, { view: "summary" });
}
registerPart("summaryTakes", "/chapters");
registerPart("summaryVoices", "/voices");
registerPart("summaryMusic", "/music");

let page = null;

// -- small parts --------------------------------------------------------------------------

function heading(key, id) {
  const node = element("h3", null, t(key));
  node.id = id;
  return node;
}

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

// Draw `node`'s content again only when what it shows changed.
function redraw(node, shown, draw) {
  const key = JSON.stringify(shown);
  if (node.key === key) return;
  node.key = key;
  draw();
}

function fill(found, rows) {
  redraw(found, rows, () => found.body.replaceChildren(...rows.map(([name, ...values]) => {
    const row = element("tr");
    const head = element("th", null, name);
    head.scope = "row";
    row.append(head, ...values.map((value) => element("td", null, value)));
    return row;
  })));
}

// A card of one figure (components.js's, updated in place), with a button when it leads on.
function buildFigure(name) {
  const node = { root: element("div", "card pad stat"), figure: element("b", "stat-figure"),
    note: element("span", "stat-note"), extra: element("span", "stat-note"),
    button: element("button", "action small") };
  node.button.type = "button";
  node.button.hidden = true;
  node.button.addEventListener("click", () => node.open?.());
  node.root.append(element("span", "stat-name", t(name)), node.figure, node.button, node.note,
    node.extra);
  return node;
}

function updateFigure(node, figure, note, { extra = "", warn = false } = {}) {
  setText(node.figure, figure);
  setText(node.note, note);
  setText(node.extra, extra);
  node.extra.classList.toggle("warning", warn);
}

// A step in a row of steps: its square, its name, and what is said of it.
function stepItem(state, said, name, about) {
  const item = element("li", "step");
  const mark = stepMark(state, said);
  item.append(mark, element("b", null, name));
  if (about) item.append(element("span", null, about));
  item.title = said;
  return item;
}

// One part of the counts of a volume past the reading: its title, then its content once it has
// answered.
function section(key, title, ...content) {
  const root = element("section", "summary-counts");
  const head = element("h4", null, t(title));
  head.id = `summary-${key}`;
  root.setAttribute("aria-labelledby", head.id);
  const loading = element("p", "hint", t("follow.loading"));
  const body = element("div");
  body.append(...content);
  root.append(head, loading, body);
  return { root, loading, body };
}

// -- the page -----------------------------------------------------------------------------

function buildPage(panel) {
  page = { root: element("div", "summary"), work: new Map(),
    loading: element("p", "empty", t("follow.loading")), body: element("div") };
  page.state = element("p", "volume-state");
  page.warning = element("p", "warning");
  page.lastRun = element("p", "hint");
  page.job = element("p", "warning");
  page.working = element("div");

  page.figures = element("div", "grid four");
  page.takes = buildFigure("view.takes");
  page.listen = buildFigure("summary.listen");
  setText(page.listen.button, t("summary.listen.open"));
  page.listen.open = () => openView("takes", { volume: page.shown,
    chapter: page.listen.chapter ?? null, list: "to-listen" });
  page.music = buildFigure("view.music");
  page.book = buildFigure("follow.fact.book");
  page.figures.append(...[page.takes, page.listen, page.music, page.book].map((one) => one.root));

  page.far = buildFar();
  page.stepsTitle = heading("summary.steps", "summary-steps");
  page.steps = { root: element("ul", "steps-row") };
  page.steps.root.setAttribute("aria-labelledby", "summary-steps");

  page.libraryTitle = heading("summary.library", "summary-library");
  page.library = { root: element("section", "card pad library-card"), sign: element("span"),
    text: element("b"), dates: element("p", "hint"), paths: element("p", "hint paths"),
    copy: element("button", "action action-submit", t("summary.copy")) };
  page.library.root.setAttribute("aria-labelledby", "summary-library");
  page.library.copy.type = "button";
  page.library.copy.addEventListener("click", async () => {
    page.library.copy.disabled = true;
    await startProduction(page.shown);
    page.library.copy.disabled = false;
  });
  const words = element("div");
  words.append(page.library.text, page.library.dates, page.library.paths);
  page.library.root.append(page.library.sign, words, page.library.copy);

  page.run = createFolder(null, t("summary.last_run"));
  page.run.steps = { root: element("ul", "steps-row") };
  page.run.facts = element("dl", "facts");
  page.run.log = element("p", "job-log");
  page.run.body.append(page.run.steps.root, page.run.facts, page.run.log);

  page.chapters = createFolder(null, t("summary.chapters"));
  page.chapters.body.append(page.far.parts.summaryTakes.root);
  page.hint = element("p", "hint");

  page.body.append(page.state, page.warning, page.job, page.lastRun, page.working, page.figures,
    page.far.root, page.stepsTitle, page.steps.root, page.libraryTitle, page.library.root,
    page.run.root, page.chapters.root, page.hint);
  page.root.append(page.loading, page.body);
  panel.replaceChildren(page.root);
}

function buildFar() {
  const far = { root: element("section", "far-card card pad"), counts: element("p"),
    voices: table("voices.counts.caption", ["voices.counts.state", "voices.counts.voices"],
      "voices-counts"),
    takes: table("takes.counts.caption", ["takes.counts.chapter", "takes.counts.takes",
      "takes.counts.length", "takes.counts.listen"], "takes-counts"),
    castNote: element("p", "action-error"), music: element("p", "music-counts") };
  far.castNote.hidden = true;
  far.parts = {
    summaryTakes: { ...section("takes", "view.takes", far.takes.root), fill: fillTakes },
    summaryVoices: { ...section("voices", "view.voices", far.castNote, far.voices.root),
      fill: fillVoices },
    summaryMusic: { ...section("music", "view.music", far.music), fill: fillMusic },
  };
  const words = element("div");
  const both = element("div", "grid two");
  both.append(far.parts.summaryVoices.root, far.parts.summaryMusic.root);
  words.append(element("b", null, t("summary.far.title")),
    element("p", "hint", t("summary.far.hint")), far.counts, both);
  far.root.append(icon("lock"), words);
  return far;
}

function word(prefix, code) {
  const text = t(`${prefix}.${code}`);
  return text === `${prefix}.${code}` ? code : text;
}

function fillTakes(takes) {
  fill(page.far.takes, (takes.chapters ?? []).map((c) => {
    const made = c.state === "assembled";
    return [t("takes.chapter_name", { chapter: c.chapter }),
      made ? format.number(c.takes) : word("takes.state", c.state),
      made ? format.duration(c.seconds) : "", made ? format.number(c.to_listen ?? 0) : ""];
  }));
}

function fillVoices(voices) {
  fill(page.far.voices, Object.entries(voices.states ?? {})
    .map(([state, count]) => [word("voices.state", state), format.number(count)]));
  setText(page.far.castNote, voices.cast === "unreadable" ? t("voices.cast_unreadable") : "");
}

function fillMusic(music) {
  const chapters = tn("music.count.chapters", music.chapters ?? 0);
  setText(page.far.music, dotted([
    music.bookends ? t("music.count.with_bookends", { chapters_text: chapters,
      bookends_text: tn("music.count.bookends", music.bookends) }) : chapters,
    tn("music.count.plans", music.plans ?? 0), tn("music.count.mixed", music.mixed ?? 0),
    tn("music.count.fresh", music.fresh ?? 0)]));
}

// -- the figures of a volume read ---------------------------------------------------------

function updateFigures(card, stages) {
  const { exists, book, listen, music } = card;
  const stage = (key) => stages.find((one) => one.key === key).state;
  const counted = typeof exists.planned === "number";
  updateFigure(page.takes, counted ? t("summary.of", { done: format.number(exists.made),
    whole: format.number(exists.planned) }) : t("summary.unknown"),
    exists.plan === "checking" ? t("note.checking") : !counted ? t("follow.made.takes_unknown")
      : exists.made < exists.planned
        ? tn("follow.missing.takes", exists.planned - exists.made)
        : exists.planned ? t("summary.takes.all") : t("summary.takes.none"));

  const known = listen?.known === "known";
  const below = card.below?.count ?? 0;
  page.listen.chapter = listen?.chapter;
  updateFigure(page.listen, known ? format.number(listen.count) : t("summary.unknown"),
    known ? t(listen.count ? "home.listen.optional" : "home.listen.none")
      : listen?.known === "unknown" ? t("home.listen.unknown")
        : t(card.at_work || card.elsewhere ? "home.listen.later" : "home.listen.checking"),
    { extra: below ? tn("count.below", below) : "" });
  page.listen.button.hidden = !(known ? listen.count : below);

  const mixed = exists.mixed || exists.to_mix
    ? t("summary.mixed", { done: format.number(exists.mixed),
      whole: typeof exists.to_mix === "number" ? format.number(exists.to_mix)
        : t("summary.unknown") }) : "";
  const covers = typeof music?.coverage === "number";
  const looking = !covers && music?.known === "checking";
  updateFigure(page.music, covers
    ? t("summary.percent", { percent: format.number(Math.round(music.coverage * 100)) })
    : t(looking ? "summary.unknown" : "summary.nothing"),
  dotted([covers ? t("summary.covered") : looking ? t("home.listen.checking") : "", mixed
    || t(stage("music") === "absent" ? "stage.no_music" : "stage.no_plan"),
  music?.bookends ? tn("count.bookends", music.bookends) : ""]));

  updateFigure(page.book, book.made
    ? book.seconds ? format.length(book.seconds) : t("summary.book.made")
    : t("summary.nothing"),
  book.made ? dotted([book.size ? format.size(book.size) : "",
    book.made_at ? t("summary.made_at", { time: format.moment(book.made_at) }) : ""])
    : t("summary.book.none"),
  { extra: book.stale ? t("follow.book.stale") : "", warn: true });
}

// -- the rest -----------------------------------------------------------------------------

function updateLibrary(card, stages) {
  const { book } = card;
  const stage = stages.find((one) => one.key === "library");
  const nothing = !book.made && (!book.library || ["none", "checking"].includes(book.library));
  page.libraryTitle.hidden = page.library.root.hidden = nothing;
  if (nothing) return;
  setText(page.libraryTitle, t(book.library ? "summary.library" : "follow.fact.book"));
  redraw(page.library, stage, () => {
    const mark = stepMark(stage.state === "absent" ? "ok" : stage.state, stage.text);
    page.library.sign.replaceChildren(mark);
  });
  page.library.text.classList.toggle("warning", stage.state === "warn");
  setText(page.library.text, book.library ? libraryText(book) : t("follow.state.book"));
  // what the copy does to an older book, or why a start would do more than copy
  const start = actions(card).shown.includes("produce");
  const late = book.made && ["none", "older"].includes(book.library);
  const onlyCopy = late && start && card.complete && card.next_step === "copy";
  page.library.copy.hidden = !onlyCopy;
  const dates = dotted([
    book.library_at ? t("summary.library_at", { time: format.moment(book.library_at) }) : "",
    book.made && book.made_at && book.library_at
      ? t("summary.this_book_at", { time: format.moment(book.made_at) }) : ""]);
  setText(page.library.dates, format.sentences([
    dates ? t("summary.sentence", { text: dates }) : "",
    late && book.library === "older" ? t("summary.archived") : "",
    late && start && !onlyCopy && card.next_step
      ? t("summary.next_step", { step: stepName(card.next_step) }) : ""]));
  setText(page.library.paths, format.sentences([
    !book.made ? "" : card.restricted ? t("follow.book.at_restricted", { volume: card.volume })
      : t("follow.book.at", { path: book.path }),
    book.library_path ? t("follow.library.at", { path: book.library_path }) : ""]));
}

function updateRun(card) {
  const steps = card.steps ?? [];
  redraw(page.run.steps, steps, () => page.run.steps.root.replaceChildren(...steps.map((step) => {
    const name = stepName(`produce.${step.step}`);
    const work = step.seconds === null ? "" : format.duration(step.seconds);
    const about = dotted([work, step.waited_seconds
      ? t("summary.waited", { time: format.duration(step.waited_seconds) }) : ""]);
    return stepItem("ok", format.sentences([t("stage.said", { step: name,
      state_text: t("stage.state.ok") }), about]), name, about);
  })));
  updateFacts(page.run.facts, runRows(card));
  let job = "";
  if (card.job) {
    job = card.job.running ? t("follow.job.running")
      : t("follow.job.ended", { code: card.job.code ?? "?" });
    if (card.job.log) job = format.sentences([job, t("follow.job.log", { path: card.job.log })]);
  }
  const failed = Boolean(card.job) && !card.job.running && card.job.code !== 0;
  setText(page.job, failed ? job : "");
  setText(page.run.log, job);
  page.run.setCountText(dotted([
    card.run?.ended_at ? format.moment(card.run.ended_at) : "",
    card.working_seconds ? format.duration(card.working_seconds) : ""]));
  // at work, the figures of the run are in its card
  page.run.root.hidden = steps.length === 0 && !job
    && (card.at_work || page.run.facts.children.length === 0);
}

function updateCard(card) {
  const stages = stagesOf(card);
  const past = card.restricted;
  // "finished" is what the pill of the head says: only what it does not say is said here
  setText(page.state, card.at_work || (card.complete && card.run?.ok !== false
    && !["failed", "stopped"].includes(card.activity?.state)) ? "" : stateText(card));
  setText(page.warning, card.at_work ? "" : warningsText(card));
  // the figures of the last run are a retake's, which made one take again
  setText(page.lastRun, card.job?.retake === true && !card.at_work
    ? t("follow.last_run.retake") : "");
  if (card.at_work) {
    if (!page.work.has(card.volume)) {
      page.work.set(card.volume, buildWork(card.volume, { actions: false }));
    }
    updateWork(page.work.get(card.volume), card);
    page.working.replaceChildren(page.work.get(card.volume).root);
  } else {
    page.working.replaceChildren();
  }
  page.figures.hidden = past;
  if (!past) updateFigures(card, stages);
  const below = card.below?.count ?? 0;
  setText(page.far.counts, past ? format.sentences([existsText(card.exists),
    below ? t("summary.sentence", { text: tn("count.below", below) }) : ""]) : "");
  redraw(page.steps, stages, () => page.steps.root.replaceChildren(...stages.map((one) =>
    stepItem(one.state, one.text, t(`stage.${one.key}`), countOf(one.key, card)))));
  updateLibrary(card, stages);
  updateRun(card);
  const offer = actions(card);
  setText(page.hint, offer.hint ? t("summary.start_hint", { action: t(offer.label),
    text: startHint(card, offer) }) : "");
}

// The count beside a step's name: done out of the whole, or what is lacking.
function countOf(key, card) {
  const { exists } = card;
  const of = (done, whole) => (typeof whole === "number" && whole
    ? t("summary.of", { done: format.number(done), whole: format.number(whole) }) : "");
  switch (key) {
    case "text": return exists.chapters ? tn("rail.chapters", exists.chapters) : "";
    case "annotation": return of(exists.annotated, exists.chapters);
    case "voices": {
      if (card.voices?.known !== "known" || !exists.annotated) return "";
      const lacking = (card.voices.missing ?? 0) + (card.voices.incomplete ?? 0)
        + (card.voices.to_approve ?? 0);
      return lacking ? tn("count.to_see", lacking) : format.number(card.voices.count);
    }
    case "takes": return of(exists.made, exists.planned);
    case "assembly": return of(exists.assembled, exists.chapters);
    case "music": return of(exists.mixed, exists.to_mix);
    default: return "";
  }
}

function render(panel, state) {
  if (!page || !panel.contains(page.root)) buildPage(panel);
  const volume = shownVolume();
  if (page.shown !== volume) {
    page.shown = volume;
    page.run.root.open = page.chapters.root.open = false;
  }
  const past = isPast(state, volume);
  const own = (key) => (state[key]?.volume === volume ? state[key].data : null);
  const expected = (key) => awaiting(state, key) || (!own(key) && !state.failures?.[key]);
  page.far.root.hidden = page.chapters.root.hidden = !past;
  for (const [key, part] of Object.entries(page.far.parts)) {
    const data = past ? own(key) : null;
    part.body.hidden = !data;
    part.loading.hidden = !expected(key);
    if (data) part.fill(data);
  }
  const chapters = own("summaryTakes")?.chapters?.length;
  page.chapters.setCountText(past && chapters ? tn("music.count.chapters", chapters) : "");
  const card = state.volumes?.[volume];
  page.loading.hidden = Boolean(card) || !(!state.overview || awaitingCards(state));
  const parts = [page.stepsTitle, page.steps.root];
  for (const part of parts) part.hidden = !card;
  if (card) {
    updateCard(card);
    return;
  }
  for (const part of [page.figures, page.libraryTitle, page.library.root, page.run.root]) {
    part.hidden = true;
  }
  for (const part of [page.state, page.warning, page.job, page.lastRun, page.hint,
    page.far.counts]) setText(part, "");
  page.working.replaceChildren();
}

registerView("summary", render, { live: true });
