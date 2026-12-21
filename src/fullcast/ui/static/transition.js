// One item of a transition request, answered by keeping or refusing it. Shared by the
// Requests tab and the Music tab.
//
// What it shows: the track's label (the id the request carries), the facts, one player for
// the listening sound with a mark on its slider at each splice and the splice times said in
// words, the two answers as buttons, the defects heard, "skip for now" and a remark.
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
import { formatClock } from "./playback.js";
import { createPlayer } from "./player.js";
import { format, t } from "./strings.js";

const KEYS = { k: "keep", r: "refuse" };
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

function factsList(facts) {
  const list = element("dl", "splice-facts");
  for (const fact of facts) list.append(element("dt", null, fact.label), element("dd", null, fact.value));
  return list;
}

export function renderTransitionItem(item, entry, onChange) {
  let current = entry;
  let locked = false;
  const variant = item.variants?.[0] ?? {};
  const splices = Array.isArray(item.splices) ? item.splices : [];
  const box = element("fieldset", "request-item splice-item");
  box.append(element("legend", "item-question", item.question));
  box.append(element("p", "splice-track",
    t("music.transition.track", { track: variant.label ?? item.transition ?? "" })));
  if (item.facts?.length) box.append(factsList(item.facts));

  const player = createPlayer({ url: variant.url, label: t("music.transition.player") });
  uid += 1;
  const marks = element("datalist");
  marks.id = `splices-${uid}`;
  for (const at of splices) {
    const option = element("option");
    option.value = String(at);
    marks.append(option);
  }
  player.element.querySelector?.('input[type="range"]')?.setAttribute("list", marks.id);
  box.append(player.element, marks, element("p", "hint",
    t("music.transition.splices", { times: format.list(splices.map(formatClock)) })));

  const answers = element("div", "splice-answers");
  answers.setAttribute("role", "group");
  answers.setAttribute("aria-label", t("music.transition.choices"));
  const buttons = new Map();
  for (const choice of TRANSITION_CHOICES) {
    const button = element("button", "action splice-answer", t(`music.transition.${choice}`));
    button.type = "button";
    button.addEventListener("click", () => {
      change(decide(current, choice, !current.chosen.includes(choice)), true);
    });
    buttons.set(choice, button);
    answers.append(button);
  }
  box.append(answers);

  const defects = new Map();
  if (item.defects?.length) {
    const group = element("fieldset", "defects");
    group.append(element("legend", null, t("music.transition.defects")));
    for (const label of item.defects) {
      const input = checkbox();
      input.addEventListener("change", () => change(markDefect(current, variant.media, label,
        input.checked), true));
      defects.set(label, input);
      group.append(labelled(input, label));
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
  box.append(labelled(skip, t("music.transition.skip")), remarkLabel, remark, problem);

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
    skip.checked = current.skipped;
    skip.disabled = remark.disabled = locked;
    if (document.activeElement !== remark) remark.value = current.remark;
  }

  box.applyEntry = (next, lock = false) => apply(next, lock);
  box.controls = [...buttons.values(), ...defects.values(), skip, remark];
  box.problem = problem;
  box.present = () => {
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
