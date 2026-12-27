// Where a volume stands, in eight steps told by what exists of it (its card, from the shared
// source `volumes`), and in one word. The one reading of a card for the squares of Home and of
// a volume's Summary, the pill of its head, its dot in the left column and its tabs' counts.
// Pure: no element, no request.
//
//   stagesOf(card)              the steps, in order: { key, state, text }, the state one of
//                               ok, warn (to see), run (at work), none (not begun), checking
//                               (still looked at), unknown (cannot be told), absent (the work
//                               has none); the text its whole sentence, counts included
//   volumeState(card, fact, atWork)   { state, label, note, late }: ok, warn, run, none or
//                               unknown, the words of its pill, and the line beside it (""
//                               when none); late: that line is of a library to see to
//                               `fact`: its line of the overview, before its card has come
//   tabCount(view, card)        { count, waits, text } of a volume's tab, null when none is known

import { word } from "./journal.js";
import { format, t, tn } from "./strings.js";

const STAGE_OF = { check: "annotation", audition: "voices", plan: "takes", generate: "takes",
  audit: "takes", retakes: "takes", assemble: "assembly", relisten: "assembly", music: "music",
  m4b: "book", copy: "library" };

// The bare step of a status ("produce.m4b", "audition:ilse"): "" while the chain starts.
export const baseStep = (step) => String(step ?? "").replace(/^produce\.?/, "").split(/[.:]/)[0];

export const stepName = (step) => (step ? word(t, "step", baseStep(step) || "start") : null);

// "Chapters annotated: 3 of 12." The total is left out while it is not known.
export const outOf = (key, made, total) => (typeof total === "number"
  ? t(`follow.made.${key}`, { done: format.number(made), whole: format.number(total) })
  : t(`follow.made.${key}_only`, { done: format.number(made) }));

function share(key, done, total) {
  if (typeof total !== "number") return ["unknown", t("stage.uncounted")];
  if (total === 0) return ["none", ""];
  return [done >= total ? "ok" : done ? "warn" : "none", outOf(key, done, total)];
}

// Who speaks without a voice, the voices without a reference, those to approve, those refused.
export function voicesText(voices) {
  return format.list([["missing", "count.voices_missing"],
    ["incomplete", "count.voices_incomplete"], ["to_approve", "count.voices_to_approve"],
    ["refused", "count.voices_refused"]]
    .filter(([field]) => voices?.[field]).map(([field, key]) => tn(key, voices[field])));
}

const READ = {
  text: ({ exists }) => (exists.chapters
    ? ["ok", tn("music.count.chapters", exists.chapters)] : ["none", ""]),
  annotation: ({ exists }) => share("annotated", exists.annotated, exists.chapters),
  voices({ exists, voices, restricted, elsewhere }) {
    if (!exists.annotated) return ["none", ""];
    // a volume past the reading is not looked at beside a work
    if (voices.known === "checking" && restricted && elsewhere) {
      return ["unknown", t("stage.later")];
    }
    if (voices?.known !== "known") return [voices?.known === "unknown" ? "unknown" : "checking", ""];
    const lacks = voicesText(voices);
    return lacks ? ["warn", lacks] : ["ok", tn("count.voices", voices.count)];
  },
  takes({ exists, elsewhere }) {
    if (!exists.annotated && !exists.planned) return ["none", ""];
    if (exists.planned === null || exists.planned === undefined) {
      return exists.plan === "checking" ? ["checking", ""]
        : ["unknown", elsewhere ? t("stage.uncounted_now") : t("stage.uncounted")];
    }
    const [state, text] = share("takes", exists.made, exists.planned);
    return exists.plan === "checking" ? ["checking", text] : [state, text];
  },
  assembly: ({ exists }) => share("assembled", exists.assembled, exists.chapters),
  music({ exists, music }) {
    if (!music && !exists.to_mix && !exists.mixed) return ["absent", t("stage.no_music")];
    if (exists.to_mix === 0) return ["none", t("stage.no_plan")];
    if (typeof exists.to_mix !== "number") return ["unknown", t("stage.uncounted_music")];
    return share("mixed", exists.mixed, exists.to_mix);
  },
  book({ book }) {
    if (!book.made) return ["none", ""];
    return book.stale ? ["warn", t("follow.book.stale")] : ["ok", ""];
  },
  library({ book }) {
    if (!book.library) return ["absent", t("stage.no_library")];
    if (book.library === "checking") return ["checking", ""];
    if (book.library === "none") return ["none", t("follow.library.none")];
    return [book.library === "same" ? "ok" : "warn", libraryText(book)];
  },
};

export function libraryText(book) {
  const alone = !book.made && !["none", "checking", "unreachable"].includes(book.library);
  return t(`follow.library.${alone ? "alone" : book.library}`);
}

export function stagesOf(card) {
  const now = card.at_work ? STAGE_OF[baseStep(card.activity?.step)] : null;
  return Object.entries(READ).map(([key, read]) => {
    const [found, details] = read(card);
    const state = key === now ? "run" : found;
    return { key, state, text: format.sentences([t("stage.said", { step: t(`stage.${key}`),
      state_text: t(`stage.state.${state}`) }), details]) };
  });
}

const WAITING = { paused: "pill.paused", paused_game: "pill.paused_game",
  waiting_gpu: "pill.waiting_gpu" };

// Whether the last production of a volume stopped or failed before its end (none now at work).
export function endedEarly(card) {
  return !card.at_work
    && (card.run?.ok === false || ["failed", "stopped"].includes(card.activity?.state));
}

function noteOf(card) {
  const { exists, book, voices } = card;
  if (card.at_work) {
    return typeof card.estimate_seconds === "number"
      ? t("work.left", { time: format.duration(card.estimate_seconds) }) : "";
  }
  if (endedEarly(card)) return t("note.ended");
  if (voicesText(voices)) return voicesText(voices);
  if (exists.made < exists.planned) return tn("follow.missing.takes", exists.planned - exists.made);
  if (exists.plan === "checking") return t("note.checking");
  if (book.stale) return t("note.stale");
  if (book.library === "checking") return book.made ? t("note.library.checking") : "";
  if (book.library === "none") return book.made ? t("note.library.none") : "";
  return libraryNote(card);
}

// The library's own book is another one than this one, or cannot be seen.
function libraryNote({ book }) {
  if (!["older", "newer", "unreachable"].includes(book.library)) return "";
  return t(`note.library.${book.made || book.library === "unreachable" ? book.library : "alone"}`);
}

export function volumeState(card, fact, atWork = false) {
  if (atWork || card?.at_work) {
    const waiting = WAITING[card?.activity?.state];
    const step = card?.at_work ? stepName(card.activity?.step) : null;
    return { state: "run", note: card ? noteOf(card) : "",
      label: waiting ? t(waiting) : step ? t("pill.work_step", { step }) : t("pill.work") };
  }
  const note = card ? noteOf(card) : "";
  const late = note !== "" && note === libraryNote(card);
  const said = (state, key) => ({ state, label: t(`pill.${key}`), note, late });
  if (!card) { // its line of the overview, until its card has come
    if (fact?.book_made) return said("ok", "book");
    return fact?.steps_done?.length ? said("warn", "begun") : said("unknown", "checking");
  }
  const { exists, book } = card;
  if (card.standing === "book") {
    if (book.stale) return said("warn", "book_stale");
    const missing = exists.made < exists.planned || exists.assembled < exists.chapters
      || exists.mixed < exists.to_mix;
    return missing ? said("warn", "book_incomplete") : said("ok", "book");
  }
  if (!exists.annotated) {
    if (["mixed", "assembled", "takes"].includes(card.standing)) return said("warn", "begun");
    if (exists.chapters) return said("none", "annotation");
    if (["empty", "library"].includes(card.standing)) return said("none", card.standing);
    return said("unknown", "checking");
  }
  const cells = new Map(stagesOf(card).map((one) => [one.key, one.state]));
  const first = ["annotation", "voices", "takes", "assembly", "music"].find((key) =>
    !["ok", "absent"].includes(cells.get(key)) && !(key === "music" && exists.to_mix === 0));
  if (cells.get(first) === "checking") return said("unknown", "checking");
  if (cells.get(first) === "unknown") {
    return said("unknown", first === "voices" ? "later" : "uncounted");
  }
  return said("warn", first ?? "book_to_make");
}

export function tabCount(view, card) {
  if (!card || card.restricted) return null;
  const { listen, voices, exists } = card;
  if (view === "takes" && listen?.count) {
    return { count: listen.count, waits: true, text: tn("count.to_listen", listen.count) };
  }
  if (view === "voices" && voices?.count) {
    const waits = voices.to_approve > 0;
    const count = waits ? voices.to_approve : voices.count;
    return { count, waits, text: tn(waits ? "count.voices_to_approve" : "count.voices", count) };
  }
  if (view === "music" && exists?.to_mix) {
    return { count: exists.to_mix, waits: false, text: tn("count.with_music", exists.to_mix) };
  }
  return null;
}
