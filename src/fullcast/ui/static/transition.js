// One item of a transition request, answered by keeping or refusing it. Shared by the
// Requests view and the Tracks view.
//
// What it shows, compact: a head line (kind, points, length, from the item's facts; its answer
// as a mark), the tracks for a crossing, one player for the listening sound with a line across
// its slider at each splice, the splice times beside it (a click plays from just before one),
// the two answers as buttons, the defects heard (once refused, optional); folded under
// "Details": the other facts, "skip for now" and a remark. A track is named by the label the
// server gives (`{ id, label }`, the titles rule).
// spliceTimes writes those times beside a player, here and in the Music view of a volume.
// createFolder makes a folder (its head: a track or a title, the count answered).
//
//   const node = renderTransitionItem(item, entry, onChange);
//   // entry: the item's answer as answers.js keeps it; onChange(next, now): the owner changed
//   // it (now: save at once; false while a remark is being typed, true when it is left)
//   node.applyEntry(entry, locked);  // show another entry (a draft of another page), or lock
//   node.controls, node.problem;     // its controls (to lock them), where a problem is said
//   node.present();                  // brought into view, its player's button focused
//
//   transitionKeys(event, point)     // k keeps, r refuses the point, then the next one is
//                                    // presented; point: { entry, onChange, next }. False (and
//                                    // nothing done) while the owner types in a field, or for
//                                    // a skipped point.

import { decide, markDefect, TRANSITION_CHOICES } from "./answers.js";
import { setPill } from "./components.js";
import { formatClock } from "./playback.js";
import { createPlayer } from "./player.js";
import { format, LANGUAGE, t, tn } from "./strings.js";

const KEYS = { k: "keep", r: "refuse" };
const BEFORE_SPLICE = 2; // seconds heard before a splice when its time is clicked
const MAX_TEXT = 10000; // the store's limit for a remark
const TEXT_INPUTS = new Set(["", "text", "search", "email", "url", "tel", "number", "password"]);

let uid = 0;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function labelled(input, text) {
  const label = element("label", "check");
  label.append(input, element("span", null, text));
  return label;
}

function checkbox() {
  const input = document.createElement("input");
  input.type = "checkbox";
  return input;
}

// A word of the server (a kind, a fact's label) by the page's string music.<group>.<word, any
// run of characters outside a-z0-9 as "_">, else as it is.
function wordOf(group, word) {
  const key = `music.${group}.${String(word).toLowerCase().replace(/[^a-z0-9]+/g, "_")}`;
  const text = t(key);
  return text === key ? word : text;
}

function factsList(facts) {
  const list = element("dl", "splice-facts");
  for (const fact of facts) {
    list.append(element("dt", null, wordOf("fact", fact.label)), element("dd", null, fact.value));
  }
  return list;
}

const HEAD_FACTS = new Set(["Kind", "From → to", "Length"]);

// The kind of a transition in the page's words: the first part of the server's "Kind" fact
// ("loop", "jump to the ending", "cross, t0005 to t0007" -> "cross").
export function kindLabel(value) {
  const word = String(value ?? "").split(",")[0].trim();
  return word ? wordOf("kind", word) : "";
}

// "4 bars (even), 9.60 s" -> "9,60 s · 4 mesures" in the page's language; the bars only when
// the grid is reliable (music.asking.facts_of says "unreliable" or "unknown" otherwise, in
// Length or in Grid: the seconds alone then); a value it does not read, as it is.
function lengthText(value, grid) {
  const seconds = /([0-9]+(?:\.[0-9]+)?) s\b/.exec(value ?? "");
  const bars = /([0-9]+) bars/.exec(value ?? "");
  if (!seconds) return value ?? "";
  const parts = [t("music.transition.seconds", { seconds: Number(seconds[1]).toLocaleString(
    LANGUAGE, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) })];
  const unsure = /unreliable|unknown/.test(`${value} ${grid ?? ""}`);
  if (bars && !unsure) parts.push(tn("music.count.bars", Number(bars[1])));
  return parts.join(t("music.transition.sep"));
}

// The head line of a transition: its kind, its points and its length, from its facts.
export function headLine(facts) {
  const value = (label) => (facts ?? []).find((fact) => fact.label === label)?.value;
  const length = value("Length");
  return [kindLabel(value("Kind")), value("From → to"), length && lengthText(length, value("Grid"))]
    .filter((part) => part).join(t("music.transition.sep"));
}

// A track as the page names it: its label (the server's, by the titles rule), then its id in
// small when they differ. `track`: { id, label }.
export function trackNode(track) {
  const node = element("span", "track-name");
  if (!track) return node;
  node.append(element("span", "track-label", track.label ?? track.id));
  if (track.label && track.label !== track.id) node.append(element("span", "track-id", track.id));
  return node;
}

// The same in plain text: "Label (t0005)".
export function trackText(track) {
  if (!track) return "";
  return track.label && track.label !== track.id
    ? t("music.track.with_id", { label: track.label, id: track.id }) : track.id;
}

// Whether an item has an answer: kept, refused or put off.
export function answered(entry) {
  return Boolean(entry?.skipped || entry?.chosen?.some((c) => TRANSITION_CHOICES.includes(c)));
}

// A folder: its head always shown (a track or a title, how many points have an answer),
// closed until opened. The one folder of the page: a track's in the Requests and Tracks views,
// every request of the Requests view, a collection of the Tracks view, a chapter of the Music
// view. While open, its head stays at the top of the panel as its content scrolls
// (components.css); folded from there, the page comes back to it instead of leaving it far above.
//   const folder = createFolder(track);   // { id, label } or null (then `title`)
//   folder.root;  folder.body;            // the <details>, where its content goes
//   folder.setCount(answered, total, key); // "7 / 20 transitions answered" (key: its string),
//                                         // a pill: to see, then done
//   folder.setCountText(text, state);     // another count in its head (a collection's
//                                         // tracks); with a state (components.js), a pill
//   folder.setTitle(text);                // another title (one made with no track)
//   folder.marks;                         // the end of its head, for pills of the view's own
export function createFolder(track, title = "") {
  const root = element("details", "track-folder");
  const summary = element("summary", "folder-head");
  const name = track ? trackNode(track) : element("span", "track-name", title);
  name.setAttribute("title", track ? trackText(track) : title); // whole, when cut to a line
  const count = element("span", "folder-count");
  const marks = element("span", "folder-marks");
  summary.append(name, count, marks);
  const body = element("div", "folder-body");
  root.append(summary, body);
  // folded by the owner while its head was held at the top (away from its place)
  let back = false;
  summary.addEventListener("click", () => {
    const head = summary.getBoundingClientRect?.();
    const box = root.getBoundingClientRect?.();
    back = Boolean(root.open && head && box && head.top - box.top > 1);
  });
  root.addEventListener("toggle", () => {
    if (back && !root.open) root.scrollIntoView?.({ block: "start" });
    back = false;
  });
  function setCountText(text, state = null) {
    count.classList.toggle("pill", state !== null);
    if (state !== null) {
      setPill(count, state, text);
      return;
    }
    delete count.dataset.state;
    if (count.textContent !== text) count.textContent = text;
  }
  return {
    root,
    summary,
    body,
    marks,
    // the track by its label, once it is known
    setTrack(named) {
      name.replaceChildren(...trackNode(named).childNodes);
      name.setAttribute("title", trackText(named));
    },
    setTitle(text) {
      if (name.textContent === text) return;
      name.textContent = text;
      name.setAttribute("title", text);
    },
    setCount(done, total, key = "music.folder.count") {
      const all = total > 0 && done >= total;
      const state = all ? "ok" : total > 0 ? "warn" : "none";
      setCountText(tn(key, total, { answered: format.number(done) }), state);
    },
    setCountText,
  };
}

// A defect's label as the page says it: the server's label, by its string when the page has
// one (music.defect.<label, any character outside a-z0-9 as "_">), else as it is.
export function defectLabel(label) {
  const key = `music.defect.${String(label).replace(/[^a-z0-9]/g, "_")}`;
  const text = t(key);
  return text === key ? label : text;
}

// Where each splice falls, beside its player: a click plays from just before it. splices: { at:
// its second in the sound, shown: the second written (in the chapter, for an extract of a mix) }.
export function spliceTimes(player, splices) {
  const times = element("span", "splice-times");
  times.append(element("span", null,
    t(splices.length > 1 ? "music.transition.splices_at" : "music.transition.splice_at")));
  splices.forEach(({ at, shown = at }, index) => {
    if (index) times.append(element("span", null, t("music.transition.times_sep")));
    const button = element("button", "splice-time", formatClock(shown));
    button.type = "button";
    button.setAttribute("aria-label", t("music.transition.splice_from",
      { time: formatClock(shown), seconds: BEFORE_SPLICE }));
    button.addEventListener("click", () => player.playFrom(Math.max(at - BEFORE_SPLICE, 0)));
    times.append(button);
  });
  return times;
}

export function renderTransitionItem(item, entry, onChange) {
  let current = entry;
  let locked = false;
  const variant = item.variants?.[0] ?? {};
  const splices = Array.isArray(item.splices) ? item.splices : [];
  const box = element("fieldset", "splice-item");
  // the head line: kind, points, length (the question is the request's, said once above)
  const legend = element("legend", "splice-head");
  const state = element("span", "splice-state pill");
  legend.append(element("span", null, headLine(item.facts) || item.question), state);
  box.append(legend);
  // the tracks, when the item names more than the folder's one (a crossing)
  const tracks = Array.isArray(item.tracks) ? item.tracks : [];
  if (tracks.length > 1) {
    const line = element("p", "splice-track");
    tracks.forEach((track, index) => {
      if (index) line.append(element("span", null, t("music.transition.arrow")));
      line.append(trackNode(track));
    });
    box.append(line);
  }

  const player = createPlayer({ url: variant.url, label: t("music.transition.player"),
    marks: splices });
  const row = element("div", "splice-row");
  row.append(player.element);
  if (splices.length) row.append(spliceTimes(player, splices.map((at) => ({ at }))));
  box.append(row);

  const answers = element("div", "splice-answers");
  answers.setAttribute("role", "group");
  answers.setAttribute("aria-label", t("music.transition.choices"));
  const buttons = new Map();
  for (const choice of TRANSITION_CHOICES) {
    const button = element("button", `action splice-${choice}`,
      t(`music.transition.${choice}`));
    button.type = "button";
    button.addEventListener("click", () => {
      change(decide(current, choice, !current.chosen.includes(choice)), true);
    });
    buttons.set(choice, button);
    answers.append(button);
  }
  row.append(answers);

  // the defects heard: offered only once the transition is refused, and optional
  const defects = new Map();
  let group = null;
  if (item.defects?.length) {
    group = element("fieldset", "defects");
    group.append(element("legend", null, t("music.transition.defects")));
    for (const label of item.defects) {
      const input = checkbox();
      input.addEventListener("change", () => change(markDefect(current, variant.media, label,
        input.checked), true));
      defects.set(label, input);
      group.append(labelled(input, defectLabel(label)));
    }
    box.append(group);
  }

  const skip = checkbox();
  skip.addEventListener("change", () => change({ ...current, skipped: skip.checked }, true));
  uid += 1;
  const remarkLabel = element("label", "remark-label", t("music.transition.remark"));
  const remark = element("textarea", "remark");
  remark.id = `splice-remark-${uid}`;
  remarkLabel.htmlFor = remark.id;
  remark.rows = 2;
  remark.maxLength = MAX_TEXT;
  remark.dataset.field = "remark";
  remark.dataset.item = item.id;
  remark.addEventListener("input", () => change({ ...current, remark: remark.value }, false));
  remark.addEventListener("change", () => change(current, true));
  const problem = element("p", "action-error");
  problem.setAttribute("role", "alert");
  problem.hidden = true;
  // the rest, folded: where the splices are, the other facts, "not now" and a remark
  const more = element("details", "splice-details fold");
  more.append(element("summary", null, t("music.transition.details")));
  const others = (item.facts ?? []).filter((fact) => !HEAD_FACTS.has(fact.label));
  if (others.length) more.append(factsList(others));
  more.append(labelled(skip, t("music.transition.skip")), remarkLabel, remark);
  more.open = Boolean(entry?.skipped || entry?.remark); // what the owner wrote is not hidden
  box.append(more, problem);

  function change(next, now) {
    if (locked) return;
    apply(next, false);
    onChange(next, now);
  }

  function apply(next, lock) {
    current = next;
    locked = lock;
    for (const [choice, button] of buttons) {
      const on = current.chosen.includes(choice);
      button.setAttribute("aria-pressed", on ? "true" : "false");
      button.classList.toggle("chosen", on);
      button.disabled = locked || current.skipped;
    }
    for (const [label, input] of defects) {
      input.checked = (current.defects?.[variant.media] ?? []).includes(label);
      input.disabled = locked || current.skipped;
    }
    if (group) group.hidden = current.skipped || !current.chosen.includes("refuse");
    const said = current.skipped ? "skipped" : TRANSITION_CHOICES.find((c) => current.chosen.includes(c));
    const word = said ? t(`music.transition.state.${said}`) : "";
    if (state.textContent !== word) state.textContent = word; // the word has its own sign
    state.dataset.state = { keep: "ok", refuse: "bad" }[said] ?? "none";
    state.hidden = word === "";
    for (const name of ["keep", "refuse", "skipped"]) box.classList.toggle(`is-${name}`, said === name);
    skip.checked = current.skipped;
    skip.disabled = remark.disabled = locked;
    if (document.activeElement !== remark) remark.value = current.remark;
  }

  box.applyEntry = (next, lock = false) => apply(next, lock);
  box.controls = [...buttons.values(), ...defects.values(), skip, remark];
  box.problem = problem;
  box.present = () => {
    // its folders opened first (the next item can be in the next track's folder)
    for (let node = box.parentElement; node; node = node.parentElement) {
      if (node.tagName === "DETAILS" && !node.open) node.open = true;
    }
    box.scrollIntoView?.({ block: "nearest" });
    player.button.focus();
  };
  apply(entry, false);
  return box;
}

function typing(target) {
  const tag = String(target?.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return true;
  return tag === "INPUT" && TEXT_INPUTS.has(String(target.type ?? "").toLowerCase());
}

export function transitionKeys(event, entry) {
  if (event?.repeat) return false; // a key held down: each item is answered by its own press
  if (!event || !entry || event.defaultPrevented || event.isComposing) return false;
  if (entry.entry?.skipped) return false; // skipped: its buttons are off, so are the keys
  if (event.ctrlKey || event.altKey || event.metaKey || typing(event.target)) return false;
  const choice = KEYS[String(event.key ?? "").toLowerCase()];
  if (!choice) return false;
  event.preventDefault?.();
  entry.onChange(decide(entry.entry, choice), true);
  entry.next?.();
  return true;
}
