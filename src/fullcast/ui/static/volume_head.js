// The head of a volume, the same on each of its views: the pill of its state, its counts, the
// start of its production (or, while it is at work, Pause, Resume and Stop), and under them
// what an action answered, or which other work holds back a start.
//
//   updateVolumeHead({ pill, meta, actions, said }, state, volume)   the four places of the
//                                      head (index.html); volume null: a view of the work
//   startProduction(volume)            the same start, asked from elsewhere on the page (the
//                                      copy to the library): it answers in the head

import { setPill } from "./components.js";
import { volumeState } from "./stages.js";
import { format, t, tn } from "./strings.js";
import { volumesOf } from "./views.js";
import { act, buildControls, CONTROLS, element, setText, startHint,
  updateControls } from "./volume_card.js";

const heads = new Map(); // volume -> its buttons: what an action answered stays with it
let shown = null; // the one in the page

function headOf(name) {
  if (!heads.has(name)) {
    const block = { name, busy: false };
    block.row = buildControls(block, [...CONTROLS, ["produce", "follow.action.start"]]);
    block.hint = element("p", "hint");
    heads.set(name, block);
  }
  return heads.get(name);
}

export function startProduction(name) {
  return act(headOf(name), "produce");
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
    places.said.replaceChildren(block.hint, block.said, block.error);
  }
  const offer = updateControls(block, card);
  if (offer.label) block.buttons.produce.textContent = t(offer.label);
  block.buttons.produce.title = startHint(card, offer);
  setText(block.hint, offer.hintText ?? "");
}
