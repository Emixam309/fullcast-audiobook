// The head of a volume, the same on each of its views: the pill of its state, its counts, the
// start of its production, after the copy of its book to the library when that is all that is
// left (or, while it is at work, Pause, Resume and Stop), and under them what is asked before
// an action, what it answered, or which other work holds back a start.
//
//   updateVolumeHead({ pill, meta, actions, said }, state, volume)   the four places of the
//                                      head (index.html); volume null: a view of the work
//   askCopy(volume, from)              the same copy, asked from elsewhere on the page by the
//                                      button `from`: it is confirmed, and answers, in the head

import { setPill } from "./components.js";
import { volumeState } from "./stages.js";
import { format, t, tn } from "./strings.js";
import { volumesOf } from "./views.js";
import { act, buildControls, CONTROLS, element, questionOf, setText, startHint,
  updateControls } from "./volume_card.js";

const heads = new Map(); // volume -> its buttons: what an action answered stays with it
let shown = null; // the one in the page

function headOf(name) {
  if (!heads.has(name)) {
    const block = { name, busy: false, ask };
    block.row = buildControls(block, [...CONTROLS, ["copy", "summary.copy"],
      ["produce", "follow.action.start"]]);
    block.buttons.copy.classList.add("action-submit");
    block.hint = element("p", "hint");
    buildConfirm(block);
    heads.set(name, block);
  }
  return heads.get(name);
}

function buildConfirm(block) {
  block.confirm = element("div", "confirm");
  block.confirm.setAttribute("role", "group");
  block.question = element("p");
  block.question.id = `head-question-${block.name}`;
  block.confirm.setAttribute("aria-labelledby", block.question.id);
  block.yes = element("button", "action");
  block.no = element("button", "action", t("follow.confirm.no"));
  block.yes.type = block.no.type = "button";
  block.confirm.append(block.question, block.yes, block.no);
  block.confirm.hidden = true;
  block.yes.addEventListener("click", async () => {
    const { asked, from } = block;
    if (!asked || block.busy) return;
    close(block);
    from.focus();
    await act(block, asked);
  });
  const cancel = () => {
    close(block);
    block.from.focus();
  };
  block.no.addEventListener("click", cancel);
  block.confirm.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      cancel();
    }
  });
}

function close(block) {
  block.asked = null;
  block.confirm.hidden = true;
}

// Ask before an action that needs it; the others are done at once.
function ask(block, action, from = block.buttons[action]) {
  if (block.busy) return;
  const question = block.card ? questionOf(block.card, action) : "";
  if (!question) {
    close(block);
    act(block, action);
    return;
  }
  Object.assign(block, { asked: action, from });
  setText(block.said, "");
  setText(block.error, "");
  setText(block.question, question);
  setText(block.yes, t(`follow.confirm.${action}`));
  block.confirm.hidden = false;
  // a start that can make takes again: a second Enter must not say yes to it
  (action === "copy" ? block.yes : block.no).focus();
}

export function askCopy(name, from) {
  ask(headOf(name), "copy", from);
}

function countsText(card, restricted) {
  const { exists, book } = card ?? {};
  return [
    exists?.chapters ? tn("music.count.chapters", exists.chapters) : "",
    book?.seconds ? format.length(book.seconds) : "",
    exists?.made ? tn("count.takes", exists.made) : "",
    restricted ? t("follow.restricted") : "",
  ].filter((part) => part).join(t("music.transition.sep"));
}

export function updateVolumeHead(places, state, volume) {
  const card = volume ? state.volumes?.[volume] : null;
  if (!volume || !card) {
    places.pill.hidden = true;
    if (volume || shown) places.actions.replaceChildren(); // else what a view of the work put
    places.said.replaceChildren();
    shown = null;
    if (volume) {
      const past = volumesOf(state.overview).find((one) => one.name === volume)?.restricted;
      setText(places.meta, past ? t("follow.restricted") : "");
    }
    return;
  }
  const { state: kind, label } = volumeState(card, null, state.overview?.at_work?.volume === volume);
  setPill(places.pill, kind === "unknown" ? "none" : kind, label);
  setText(places.meta, countsText(card, card.restricted));
  const block = headOf(volume);
  if (shown !== block) {
    shown = block;
    places.actions.replaceChildren(block.row);
    close(block); // asked on an earlier visit
    places.said.replaceChildren(block.hint, block.confirm, block.said, block.error);
  }
  const offer = updateControls(block, card);
  block.card = card;
  if (block.asked) { // what is asked follows the state, and goes with its button
    const question = offer.shown.includes(block.asked) ? questionOf(card, block.asked) : "";
    if (question) setText(block.question, question);
    else close(block);
  }
  if (offer.label) block.buttons.produce.textContent = t(offer.label);
  block.buttons.produce.title = startHint(card, offer);
  setText(block.hint, offer.hintText ?? "");
}
