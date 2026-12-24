// The Home view: one block per volume of the work (volume_card.js), the one at work first, the
// name alone of a volume past the boundary with no news, the job common to the whole work, and
// a way to start one of the volumes that show their name only. Built once, updated in place.

import { api } from "./api.js";
import { isCommonWork, refusalText, t, volumeName } from "./strings.js";
import { leaveEmptyState, registerView } from "./views.js";
import { awaitingCards, buildBlock, buildCommon, element, errorText, isBare, setText, updateBlock,
  updateCommon } from "./volume_card.js";

let page = null;
function buildPage(panel) {
  leaveEmptyState(panel);
  page = { blocks: new Map() };
  page.volumes = element("div", "volumes");
  page.nothing = element("p", "empty", t("empty.home"));
  page.loading = element("p", "empty", t("follow.loading"));

  // outside the start section, which is hidden when every volume has its own buttons
  page.common = buildCommon();
  page.start = element("section", "start card pad");
  const startTitle = element("h2", null, t("follow.start.title"));
  startTitle.id = "follow-start-title";
  page.start.setAttribute("aria-labelledby", startTitle.id);
  const label = element("label", null, t("follow.start.label"));
  page.select = element("select");
  page.select.id = "follow-start-volume";
  label.htmlFor = page.select.id;
  page.startButton = element("button", "action", t("follow.action.start"));
  page.startButton.type = "button";
  page.startSaid = element("p", "action-said");
  page.startSaid.setAttribute("role", "status");
  page.startError = element("p", "action-error");
  page.startError.setAttribute("role", "alert");
  page.startSaid.hidden = page.startError.hidden = true;
  page.startButton.addEventListener("click", startChosen);
  page.startRow = element("div", "controls");
  page.startRow.append(label, page.select, page.startButton);
  page.startHint = element("p", "hint", t("follow.start.hint"));
  // another volume at work: no start offered meanwhile (one volume of the work at a time)
  page.startBusy = element("p", "hint");
  page.startBusy.hidden = true;
  page.start.append(startTitle, page.startHint, page.startBusy, page.startRow, page.startSaid,
    page.startError);

  panel.replaceChildren(page.volumes, page.common.root, page.start);
}

async function startChosen() {
  const name = page.select.value;
  if (!name || page.starting === true) return;
  page.starting = true;
  page.startButton.disabled = true;
  setText(page.startError, "");
  setText(page.startSaid, "");
  try {
    await api.post(`/api/volumes/${name}/produce`, {});
    page.started = name;
    setText(page.startSaid, t("follow.said.produce"));
  } catch (error) {
    setText(page.startError, errorText(error));
    page.startErrorKey = page.startKey + JSON.stringify(page.atWork ?? null);
  } finally {
    page.starting = false;
    page.startButton.disabled = false;
  }
}

// The volumes that show their name only: one place to start any of them.
function updateStart(overview, shown, waiting) {
  if (shown.includes(page.started)) {
    page.started = null;
    setText(page.startSaid, "");
  }
  const atWork = overview?.at_work ?? null;
  page.atWork = atWork;
  setText(page.startBusy, atWork ? refusalText("follow.start.busy", atWork) : "");
  page.startRow.hidden = page.startHint.hidden = Boolean(atWork);
  const names = (overview?.volumes ?? []).map((volume) => volume.volume)
    .filter((name) => !shown.includes(name));
  // which volumes have their own button is not known yet: none is offered
  // the common work's own section says already why nothing can be started
  page.start.hidden = waiting || names.length === 0
    || (isCommonWork(atWork?.volume) && !page.common.root.hidden);
  const key = names.join(",");
  if (page.startErrorKey !== undefined && page.startErrorKey !== key + JSON.stringify(atWork)) {
    page.startErrorKey = undefined; // what it refused changed: the refusal goes
    setText(page.startError, "");
  }
  if (page.startKey === key) return;
  page.startKey = key;
  const chosen = page.select.value;
  page.select.replaceChildren(...names.map((name) => {
    const option = element("option", null, volumeName(name));
    option.value = name;
    return option;
  }));
  if (names.includes(chosen)) page.select.value = chosen;
}

function render(panel, state) {
  if (!page || !panel.contains(page.volumes)) buildPage(panel);
  const details = state.volumes;
  const all = details ? Object.keys(details) : [];
  const names = [...all.filter((name) => details[name].at_work),
    ...all.filter((name) => !details[name].at_work)]; // the one at work first
  for (const [name, block] of page.blocks) {
    if (!names.includes(name)) {
      block.root.remove();
      page.blocks.delete(name);
    }
  }
  let previous = null;
  for (const name of names) {
    let block = page.blocks.get(name);
    if (!block) {
      block = buildBlock(name, "home");
      page.blocks.set(name, block);
    }
    const wanted = previous ? previous.nextSibling : page.volumes.firstChild;
    if (block.root !== wanted) page.volumes.insertBefore(block.root, wanted);
    updateBlock(block, details[name]);
    previous = block.root;
  }
  const waiting = awaitingCards(state);
  if (waiting !== page.loading.isConnected) {
    if (waiting) page.volumes.append(page.loading);
    else page.loading.remove();
  }
  const nothing = Boolean(details) && names.length === 0;
  if (nothing !== page.nothing.isConnected) {
    if (nothing) page.volumes.append(page.nothing);
    else page.nothing.remove();
  }
  updateCommon(page.common, state.overview);
  updateStart(state.overview, names.filter((name) => !isBare(details[name])), !details);
}

registerView("home", render, { live: true }); // the start row
