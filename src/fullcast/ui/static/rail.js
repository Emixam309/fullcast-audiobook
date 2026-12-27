// The left column: the views of the work, then its volumes, each a link to its address, with
// what is to be known without opening it: requests and transitions waiting (a count), where the
// GPU guard stands (a word), each volume's state (a dot) and its chapters, or that it is at
// work. A volume past the owner's reading comes under a lock, by its name and its dot alone.
//
// All of it from the two shared sources (sources.js: the overview, the volumes' cards), so it
// is right whatever the view shown. Entries are built once and updated in place.
//
//   const rail = buildRail(nav);   rail.update(state, route)   route: routes.js

import { icon } from "./icons.js";
import { hashOf, MUSIC_VIEWS } from "./routes.js";
import { volumeState } from "./stages.js";
import { oneBook, t, tn, volumeName } from "./strings.js";
import { volumesOf } from "./views.js";

const WORK = [["home", "home"], ["requests", "inbox"], ["guard", "shield"], ["journal", "list"],
  ["library", "music"], ["cast", "people"], ["bank", "archive"], ["media", "mic"]];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
  node.hidden = text === "";
}

function entry(className) {
  const node = { root: element("a", className), label: element("span", "nav-label") };
  // a count is seen in its badge and read, as a sentence, from a visually hidden text
  node.badge = element("span", "badge");
  node.badge.setAttribute("aria-hidden", "true");
  node.spoken = element("span", "visually-hidden");
  node.status = element("span", "nav-status");
  for (const part of [node.badge, node.spoken, node.status]) part.hidden = true;
  return node;
}

function setCount(node, count) {
  setText(node.badge, count ? String(count) : "");
  setText(node.spoken, count ? tn("view.badge", count) : "");
}

function setCurrent(node, current) {
  if (current) node.root.setAttribute("aria-current", "page");
  else node.root.removeAttribute("aria-current");
}

export function buildRail(nav) {
  const work = new Map();
  const group = element("ul", "nav-list");
  const workTitle = element("h2", "nav-title", t("rail.work"));
  for (const [view, drawing] of WORK) {
    const node = entry("nav-link");
    node.root.setAttribute("href", hashOf({ view }));
    node.label.textContent = t(`view.${view}`);
    node.root.append(icon(drawing), node.label, node.badge, node.spoken, node.status);
    node.item = element("li");
    node.item.append(node.root);
    group.append(node.item);
    work.set(view, node);
  }
  work.get("media").item.hidden = true;
  const volumesTitle = element("h2", "nav-title", t("rail.volumes"));
  const read = element("ul", "nav-list");
  const far = element("section");
  const farTitle = element("h3", "nav-note");
  farTitle.id = "rail-far";
  farTitle.append(icon("lock"), element("span", null, t("rail.far")));
  far.setAttribute("aria-labelledby", farTitle.id);
  const past = element("ul", "nav-list");
  far.append(farTitle, past);
  nav.replaceChildren(workTitle, group, volumesTitle, read, far);

  const volumes = new Map(); // name -> its entry
  let listed = null;

  function layOut(names) {
    const key = JSON.stringify(names);
    if (key === listed) return;
    listed = key;
    for (const { name, restricted } of names) {
      let node = volumes.get(name);
      if (!node) {
        node = entry("nav-link");
        node.root.setAttribute("href", hashOf({ view: "summary", volume: name }));
        node.dot = element("span", "state-dot");
        node.dot.setAttribute("aria-hidden", "true");
        node.state = element("span", "visually-hidden");
        node.label.textContent = volumeName(name);
        node.root.append(node.dot, node.label, node.state, node.status);
        node.item = element("li");
        node.item.append(node.root);
        volumes.set(name, node);
      }
      node.root.classList.toggle("far", restricted);
    }
    const items = (kept) => names.filter(kept).map(({ name }) => volumes.get(name).item);
    read.replaceChildren(...items((one) => !one.restricted));
    past.replaceChildren(...items((one) => one.restricted));
    volumesTitle.hidden = names.length === 0 || oneBook(); // one entry, which says it all
    read.hidden = read.children.length === 0;
    far.hidden = past.children.length === 0;
  }

  // A folder that holds music only: its views alone, Tracks first.
  function showMusicOnly() {
    for (const [view, node] of work) node.item.hidden = !MUSIC_VIEWS.includes(view);
    const first = work.get(MUSIC_VIEWS[0]).item;
    if (group.children[0] !== first) group.insertBefore(first, group.children[0]);
    workTitle.textContent = t("rail.music");
  }

  function update(state, route) {
    const { overview } = state;
    for (const [view, node] of work) setCurrent(node, route?.view === view);
    const names = volumesOf(overview);
    layOut(names);
    setCount(work.get("requests"), overview?.requests?.answerable);
    setCount(work.get("library"), overview?.requests?.transitions);
    setText(work.get("guard").status, overview?.guard ? t(`rail.guard.${overview.guard}`) : "");
    work.get("media").item.hidden = !overview?.media_voices && route?.view !== "media";
    if (overview?.project?.music_only === true) showMusicOnly();
    for (const { name, restricted } of names) {
      const node = volumes.get(name);
      const card = state.volumes?.[name] ?? null;
      const fact = overview.volumes.find((one) => one.volume === name);
      const dot = volumeState(card, fact, overview.at_work?.volume === name).state;
      if (node.dot.dataset.state !== dot) {
        node.dot.dataset.state = dot;
        node.root.title = node.state.textContent = t(`rail.state.${dot}`);
      }
      const chapters = card?.exists?.chapters ?? 0;
      const status = dot === "run" ? t("rail.at_work")
        : chapters ? tn("rail.chapters", chapters) : "";
      setText(node.status, restricted ? "" : status);
      setCurrent(node, route?.volume === name);
    }
  }

  return { update };
}
