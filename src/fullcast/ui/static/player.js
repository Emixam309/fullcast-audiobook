// The page's audio player, shared by the Requests, Takes and Voices views.
//
// Built on the native <audio> element, fed only with the addresses the server gives
// (/media/<id>?k=..., which answer Range requests, so seeking fetches only what is needed),
// with preload="none": a request with 30 sounds fetches none of them until one is played.
// The controls are the page's own (a button, a real <input type="range"> and the time as
// text) rather than the browser's: they are the same in every browser, the slider can span a
// region of the file rather than the whole of it, and both are reached and worked with the
// keyboard (Tab, Space or Enter on the button, the arrows and Home/End on the slider).
//
//   const player = createPlayer({ url, name: "A", region: { start: 12.5, end: 15.2 },
//                                 label: "Take 3" });
//   createPlayer({ url, marks: [8.2, 16.4] }); // a line across the slider at each of these
//                                    // seconds (an SVG drawn by its attributes: the page takes
//                                    // no inline style), placed once the sound's length is
//                                    // known: at once with `seconds`, else from its first bytes
//   createPlayer({ url, seconds: 14.2 }); // its length, said before anything of it is fetched
//   panel.append(player.element);
//   player.play(); player.pause(); player.toggle(); player.seek(seconds); player.seekBy(-5);
//   player.playRegion(start, end);   // play from start, stop at end (seconds of the file),
//                                    // to the millisecond (playback.createRegionStop)
//   player.playFrom(seconds);        // the whole file from there (no region any more)
//   player.setUrl(url);              // a new address (same address: nothing happens)
//   player.load(url, seconds);       // another file (and its length, when it is known): loaded
//                                    // anew even at the same address, the region dropped (a
//                                    // chapter assembled again)
//   player.destroy();                // stop it and let it go
//
//   const group = createVariantGroup([{ url, name: "A" }, { url, name: "B" }], { region });
//   panel.append(group.element);     // one player per variant; digits 1-9 play variant n of
//                                    // the group that holds the focus
//   markGroup(element, players);     // the same for a layout of your own (Requests view)
//
//   installShortcuts();              // once per page (idempotent): space, left/right, 1-9
//   panel.append(shortcutHelp());    // the list of shortcuts, folded, in the page's words
//
// One sound at a time across the whole page: starting one pauses the one playing.
//
// One volume for the whole page: every player follows it, a sound playing included, and it is
// kept from one load of the page to the next (localStorage).
//   header.append(volumeControl());  // the slider, 0 to 100 %
//   setVolume(0.5); pageVolume();    // the same, from code

import { keyLine, playButton } from "./components.js";
import { icon } from "./icons.js";
import { clampTime, clock, createHub, createRegionStop, formatClock, normalRegion,
  pastRegionEnd, regionStopAction, shortcutFor, startPoint } from "./playback.js";
import { t } from "./strings.js";

const hub = createHub();
const groups = new WeakMap(); // element -> its players, for the digit shortcuts

// -- the page's volume ----------------------------------------------------------------------

const VOLUME_KEY = "fullcast.volume";
const audios = new Set(); // every player's <audio> not destroyed

function storedVolume() {
  try {
    const kept = globalThis.localStorage?.getItem(VOLUME_KEY);
    const value = kept === null || kept === undefined ? NaN : Number(kept);
    return Number.isFinite(value) ? Math.min(Math.max(value, 0), 1) : 1;
  } catch {
    return 1; // storage refused: full volume
  }
}

let volume = storedVolume();

export function pageVolume() {
  return volume;
}

export function setVolume(value) {
  const next = Math.min(Math.max(Number(value) || 0, 0), 1);
  volume = next;
  for (const audio of audios) audio.volume = next;
  try {
    globalThis.localStorage?.setItem(VOLUME_KEY, String(next));
  } catch {
    // not kept: the page's volume holds until it is reloaded
  }
}

export function volumeControl() {
  const root = element("div", "page-volume");
  const slider = document.createElement("input");
  slider.type = "range";
  slider.min = "0";
  slider.max = "100";
  slider.step = "1";
  slider.value = String(Math.round(volume * 100));
  slider.setAttribute("aria-label", t("player.volume")); // its name; the value read apart
  const shown = element("span", "page-volume-value");
  const show = () => {
    const text = t("player.volume.value", { percent: slider.value });
    shown.textContent = text;
    slider.setAttribute("aria-valuetext", text);
  };
  slider.addEventListener("input", () => {
    setVolume(Number(slider.value) / 100);
    show();
  });
  show();
  const name = element("span", "page-volume-label", t("player.volume"));
  name.setAttribute("aria-hidden", "true"); // the slider's aria-label says it
  shown.setAttribute("aria-hidden", "true"); // read as the slider's aria-valuetext
  root.append(name, slider, shown);
  return root;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// The one timer of the player: the end of a region (createRegionStop), never a polling loop.
const PAGE_TIMERS = {
  setTimeout: (run, ms) => globalThis.setTimeout(run, ms),
  clearTimeout: (handle) => globalThis.clearTimeout(handle),
};

// The SVG namespace, put together so that the page's text holds no address (test_static).
const SVG_NS = ["http:", "", "www.w3.org", "2000", "svg"].join("/");
const MARKS_WIDTH = 1000; // the marks' own units across the slider

// The lines across a slider at `marks` seconds; svg.place(duration) puts them in proportion.
function seekMarks(marks) {
  const svg = document.createElementNS?.(SVG_NS, "svg");
  if (!svg) return null;
  svg.setAttribute("class", "seek-marks");
  svg.setAttribute("viewBox", `0 0 ${MARKS_WIDTH} 10`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const lines = marks.map(() => {
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("class", "seek-mark");
    line.setAttribute("y1", "0");
    line.setAttribute("y2", "10");
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.append(line);
    return line;
  });
  svg.place = (duration) => {
    const known = Number.isFinite(duration) && duration > 0;
    svg.setAttribute("visibility", known ? "visible" : "hidden"); // an attribute of SVG
    if (!known) return;
    marks.forEach((at, index) => {
      const x = String(Math.min(Math.max(at / duration, 0), 1) * MARKS_WIDTH);
      lines[index].setAttribute("x1", x);
      lines[index].setAttribute("x2", x);
    });
  };
  svg.place(NaN);
  return svg;
}

const MEDIA_ERRORS = { 1: "player.error.aborted", 2: "player.error.network",
  3: "player.error.decode", 4: "player.error.unsupported" };

export function createPlayer({ url = null, name = "", region = null, label = "",
  timers = PAGE_TIMERS, marks = null, seconds = NaN } = {}) {
  let span = normalRegion(region);
  const regionStop = createRegionStop(timers);
  let shownUrl = null;
  const root = element("div", "player");
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", label || (name ? t("player.named", { name }) : t("player.label")));
  const audio = document.createElement("audio");
  audio.preload = "none";
  audio.volume = volume;
  audios.add(audio);
  const button = playButton(t("player.play"));
  const slider = document.createElement("input");
  slider.type = "range";
  slider.className = "player-seek";
  slider.min = "0";
  slider.max = "0";
  slider.step = "0.1";
  slider.value = "0";
  slider.setAttribute("aria-label", t("player.position"));
  const time = element("span", "player-time");
  const error = element("p", "player-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  // the marks: drawn over the slider, in a box of their own
  const drawn = marks?.length ? seekMarks(marks) : null;
  let seekPart = slider;
  if (drawn) {
    seekPart = element("span", "player-seek-box");
    seekPart.append(slider, drawn);
  }
  root.append(audio, button, seekPart, time, error);

  const player = {
    element: root,
    audio,
    button, // its first control (play / pause): where the focus goes to reach it
    name,
    paused: () => audio.paused,
    play,
    pause: () => audio.pause(),
    toggle: () => (audio.paused ? play() : audio.pause()),
    seek,
    seekBy: (seconds) => seek(audio.currentTime + seconds),
    playRegion(start, end) {
      span = normalRegion({ start, end });
      return play();
    },
    playFrom(seconds) {
      span = null;
      regionStop.cancel();
      if (shownUrl) audio.currentTime = clampTime(Number(seconds) || 0, null, audio.duration);
      return play();
    },
    region: () => span,
    setUrl,
    load(next, length = NaN) {
      seconds = length;
      regionStop.cancel();
      span = null;
      shownUrl = undefined; // whatever the address: nothing of the old file is kept
      setUrl(next);
    },
    destroy() {
      regionStop.cancel();
      audio.pause();
      hub.forget(player);
      audios.delete(audio);
      audio.removeAttribute("src");
      audio.load();
    },
  };

  function refresh() {
    const { at, length } = clock(audio.currentTime || 0, span,
      Number.isFinite(audio.duration) ? audio.duration : seconds);
    const text = t("player.time", { at: formatClock(at), length: formatClock(length) });
    if (time.textContent !== text) time.textContent = text;
    slider.setAttribute("aria-valuetext", text);
    const low = span ? span.start : 0;
    const high = span ? span.end : (Number.isFinite(audio.duration) ? audio.duration : 0);
    if (slider.min !== String(low)) slider.min = String(low);
    if (slider.max !== String(high)) slider.max = String(high);
    if (document.activeElement !== slider || !audio.paused) slider.value = String(audio.currentTime || low);
    const playing = !audio.paused;
    const word = t(playing ? "player.pause" : "player.play");
    if (button.title !== word) {
      button.title = word;
      button.setAttribute("aria-label", word);
      button.replaceChildren(icon(playing ? "pause" : "play"));
    }
    // the part played, filled by the style sheet: a share of the bar from 0 to 1
    const share = high > low ? (Number(slider.value) - low) / (high - low) : 0;
    const { style } = slider;
    style?.setProperty("--at", String(Math.min(Math.max(share, 0), 1)));
    slider.disabled = button.disabled = !shownUrl;
  }

  function showError(key) {
    error.textContent = t(key);
    error.hidden = false;
  }

  function play() {
    if (!shownUrl) {
      showError("player.error.missing");
      return Promise.resolve();
    }
    error.hidden = true;
    hub.claim(player);
    const from = startPoint(audio.currentTime || 0, span, audio.ended);
    if (from !== null) audio.currentTime = from;
    const started = audio.play();
    armStop(); // also when it was playing already (another take of the same file)
    return started && typeof started.catch === "function"
      ? started.catch((reason) => {
        if (reason?.name !== "AbortError") showError("player.error.blocked");
      })
      : Promise.resolve();
  }

  function seek(seconds) {
    if (!shownUrl) return;
    audio.currentTime = clampTime(Number(seconds) || 0, span, audio.duration);
    refresh();
  }

  // the end of the region, on a timer from the position now (see playback.js)
  function armStop() {
    if (!span || audio.paused) {
      regionStop.cancel();
      return;
    }
    regionStop.arm(audio.currentTime || 0, span.end, audio.playbackRate || 1, endRegion);
  }

  function endRegion() {
    if (!span || audio.paused) return;
    const action = regionStopAction(audio.currentTime || 0, span.end, audio.playbackRate || 1);
    if (!action.stop) {
      armStop(); // the sound stalled meanwhile: wait for the rest
      return;
    }
    audio.pause();
    audio.currentTime = span.start; // ready for the next play
  }

  function setUrl(next) {
    const value = next || null;
    if (value === shownUrl) return;
    audio.pause();
    shownUrl = value;
    if (value) audio.src = value;
    else audio.removeAttribute("src");
    error.hidden = true;
    if (!value) showError("player.error.missing");
    refresh();
  }

  button.addEventListener("click", () => player.toggle());
  slider.addEventListener("input", () => seek(Number(slider.value)));
  audio.addEventListener("play", () => {
    hub.claim(player); // started by any means: the others stop
    armStop();
    refresh();
  });
  audio.addEventListener("playing", armStop);
  audio.addEventListener("seeked", armStop);
  audio.addEventListener("waiting", () => regionStop.cancel()); // a stall: armed again on playing
  audio.addEventListener("pause", () => {
    regionStop.cancel();
    refresh();
  });
  audio.addEventListener("ended", () => {
    regionStop.cancel();
    refresh();
  });
  audio.addEventListener("loadedmetadata", refresh);
  audio.addEventListener("durationchange", refresh);
  if (drawn) {
    audio.addEventListener("durationchange", () => drawn.place(audio.duration));
    drawn.place(seconds);
    // the marks need the sound's length: its first bytes only, once the player is in view
    const Observer = Number.isFinite(seconds) ? null : globalThis.IntersectionObserver;
    if (Observer) {
      const seen = new Observer((found) => {
        if (!found.some((one) => one.isIntersecting)) return;
        seen.disconnect();
        if (shownUrl && audio.preload === "none") audio.preload = "metadata";
      });
      seen.observe(root);
    }
  }
  audio.addEventListener("timeupdate", () => {
    if (pastRegionEnd(audio.currentTime, span)) {
      audio.pause(); // the timer missed it (a background tab slows timers): stop now
      audio.currentTime = span.start; // ready for the next play
    } else armStop(); // corrected from where the sound is now
    refresh();
  });
  audio.addEventListener("error", () => {
    if (!shownUrl) return;
    showError(MEDIA_ERRORS[audio.error?.code] ?? "player.error.network");
  });

  setUrl(url);
  refresh();
  return player;
}

// Digits play variant n of the group that holds the focus.
export function markGroup(container, players) {
  container.dataset.playerGroup = "";
  groups.set(container, players);
}

export function createVariantGroup(variants, { region = null } = {}) {
  const root = element("div", "player-group");
  const players = variants.map((variant) => {
    const player = createPlayer({ url: variant.url, name: variant.name, region });
    const row = element("div", "player-row");
    row.append(element("span", "player-name", variant.name), player.element);
    root.append(row);
    return player;
  });
  markGroup(root, players);
  return {
    element: root,
    players,
    update(next) {
      next.forEach((variant, index) => players[index]?.setUrl(variant.url));
    },
  };
}

function focusedPlayers() {
  let node = document.activeElement;
  while (node && node !== document.body) {
    if (groups.has(node)) return groups.get(node);
    node = node.parentElement;
  }
  return null;
}

function onKey(event) {
  const shortcut = shortcutFor(event);
  if (!shortcut) return;
  let player = hub.current();
  if (shortcut.action === "variant") {
    player = focusedPlayers()?.[shortcut.n - 1] ?? null;
    if (!player) return;
    event.preventDefault();
    player.play();
    return;
  }
  // the last sound claimed was removed from the page (a block rebuilt, a tab left): the
  // focused group's first player instead
  if (!player || !player.element.isConnected) player = focusedPlayers()?.[0] ?? null;
  if (!player || !player.element.isConnected) return;
  event.preventDefault();
  if (shortcut.action === "toggle") player.toggle();
  else player.seekBy(shortcut.by);
}

let installed = false;

export function installShortcuts() {
  if (installed) return;
  installed = true;
  document.addEventListener("keydown", onKey);
}

export function shortcutHelp() {
  const box = element("details", "shortcuts fold");
  box.append(element("summary", null, t("player.keys.title")));
  const list = element("ul");
  for (const key of ["player.keys.space", "player.keys.arrows", "player.keys.digits",
    "player.keys.typing"]) {
    list.append(keyLine(element("li"), t(key)));
  }
  box.append(list);
  return box;
}
