// The page's small components, built once here and drawn by components.css: every view uses
// these. (The others have a module of their own: the player in player.js, the folder in
// transition.js; or only a class: button, chip, card, table, field, log line.)
//
//   pill("ok", "mixed")              a state in a word: ok (with a check), warn, run, none, bad
//   setPill(node, "warn", text)      the same, in place; an empty text hides it
//   stepMark("ok", label)            the square of a step, its label read and in its tooltip:
//                                    ok, warn, run, none (not begun), checking, unknown,
//                                    absent (this work has none)
//   statCard("Takes", "38", "of 40") a card with one figure: its name, the figure, a note
//   playButton("Play", "own-class")  the round button of the player, before there is a player
//   keyLine(li, "Space: play")       a line of the shortcuts, its keys (up to the colon) as keys

import { icon } from "./icons.js";

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function setPill(node, state, text) {
  node.hidden = text === "";
  if (node.dataset.state === state && node.textContent === text) return node;
  node.classList.add("pill");
  node.dataset.state = state;
  const label = element("span", null, text);
  if (state === "ok") node.replaceChildren(icon("check"), label);
  else node.replaceChildren(label);
  return node;
}

export function pill(state, text, className = "") {
  return setPill(element("span", className), state, text);
}

const SIGNS = { checking: "\u2026", unknown: "?", absent: "\u2013" };

export function stepMark(state, label) {
  const node = element("span", "step-mark");
  node.dataset.state = state;
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", label);
  node.title = label;
  if (state === "ok") node.append(icon("check"));
  else if (state === "warn") node.append("!");
  else if (state === "run") node.append(element("span", "dot"));
  else if (state in SIGNS) node.append(SIGNS[state]);
  return node;
}

export function statCard(name, figure, note = "") {
  const node = element("div", "card pad stat");
  node.append(element("span", "stat-name", name), element("b", "stat-figure", figure));
  if (note) node.append(element("span", "stat-note", note));
  return node;
}

export function playButton(label, className = "") {
  const button = element("button", `player-play ${className}`.trim());
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon("play"));
  return button;
}

export function keyLine(item, text) {
  const found = /^([^:]+?)(\s?:.*)$/.exec(text);
  if (found) item.append(element("kbd", null, found[1]), found[2]);
  else item.append(text);
  return item;
}
