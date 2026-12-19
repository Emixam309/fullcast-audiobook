// The parts of the page's player that can go wrong, kept apart from the page so that they
// run under plain node (tests/ui/test_playback.py): one sound at a time across the whole
// page, the end of a region, the keyboard shortcuts that never fire while the owner types,
// and the time written as text. It imports nothing and touches no document.

export const SEEK_STEP = 5; // seconds moved by the left and right arrows

// One sound at a time: a player claims the hub when it starts; the one playing before is
// paused. `current()` is the last sound claimed (the one space plays or pauses).
export function createHub() {
  let current = null;
  return {
    claim(sound) {
      if (current && current !== sound && !current.paused()) current.pause();
      current = sound;
    },
    current: () => current,
    forget(sound) {
      if (current === sound) current = null;
    },
  };
}

// A region is { start, end } in seconds of the file; null plays the whole file.
export function normalRegion(region) {
  if (!region) return null;
  const start = Math.max(0, Number(region.start) || 0);
  const end = Number(region.end);
  if (!Number.isFinite(end) || end <= start) return null;
  return { start, end };
}

// Where a sound starts when play is pressed: the start of its region when outside it (or at
// its end), the beginning once the whole file ended; null leaves it where it is.
export function startPoint(time, region, ended) {
  if (region) return time < region.start || time >= region.end - 0.05 ? region.start : null;
  return ended ? 0 : null;
}

// Whether a sound playing a region must stop at `time` (the end reached).
export function pastRegionEnd(time, region) {
  return Boolean(region) && time >= region.end;
}

// The time to seek to, kept inside the region (or the file, when its length is known).
export function clampTime(time, region, duration) {
  const low = region ? region.start : 0;
  let high = region ? region.end : duration;
  if (!Number.isFinite(high)) high = Infinity;
  return Math.min(Math.max(time, low), high);
}

// The position and length shown: relative to the region when there is one.
export function clock(time, region, duration) {
  if (region) return { at: Math.max(0, time - region.start), length: region.end - region.start };
  return { at: Math.max(0, time), length: Number.isFinite(duration) ? duration : NaN };
}

// 75 -> "1:15", 3725 -> "1:02:05"; a length not known yet -> "–:––".
export function formatClock(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "\u2013:\u2013\u2013";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = String(total % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);
const SPACE_ACTIVATES = new Set(["BUTTON", "SUMMARY", "A"]);

// The shortcut a keydown asks for, or null. Never while the owner types in a field (any
// input, text area, list or editable text: arrows and digits are theirs there), never with
// a modifier, never for a key another handler took (the tabs' arrows), and space is left to
// a button, a summary or a link it would press.
//   { action: "toggle" } | { action: "seek", by: ±SEEK_STEP } | { action: "variant", n: 1..9 }
export function shortcutFor(event) {
  if (!event || event.defaultPrevented || event.isComposing) return null;
  if (event.ctrlKey || event.altKey || event.metaKey) return null;
  const target = event.target ?? null;
  const tag = String(target?.tagName ?? "").toUpperCase();
  if (TYPING.has(tag) || target?.isContentEditable) return null;
  const role = target?.getAttribute ? target.getAttribute("role") : null;
  if (role === "tab" || role === "slider" || role === "textbox") return null;
  const key = event.key;
  if (key === " " || key === "Spacebar") {
    return SPACE_ACTIVATES.has(tag) ? null : { action: "toggle" };
  }
  if (key === "ArrowLeft") return { action: "seek", by: -SEEK_STEP };
  if (key === "ArrowRight") return { action: "seek", by: SEEK_STEP };
  if (/^[1-9]$/.test(key ?? "") && !event.shiftKey) return { action: "variant", n: Number(key) };
  return null;
}

// -- the end of a take, to the millisecond ----------------------------------------------------
// `timeupdate` comes about every 250 ms: a take played alone inside a chapter would let the
// first syllable of the next take be heard. The stop is armed on a timer from the position at
// play, and armed again at each `timeupdate` from the position then (a stall, a seek or a
// slower rate moves the end); when the timer fires early (the sound stalled meanwhile) the
// rest is waited for. `timers`: { setTimeout, clearTimeout } (stand-ins in the tests).

export const STOP_SLACK = 0.015; // seconds short of the end that count as the end

// What to do when the stop timer fires at `time`: stop, or wait `wait` seconds more.
export function regionStopAction(time, end, rate = 1) {
  const left = end - time;
  if (!(left > STOP_SLACK)) return { stop: true };
  return { stop: false, wait: left / (rate > 0 ? rate : 1) };
}

export function createRegionStop(timers) {
  let handle = null;
  const stop = {
    // (re)arm the stop at `end` from `time`; `onEnd()` runs once it is reached
    arm(time, end, rate, onEnd) {
      stop.cancel();
      const action = regionStopAction(time, end, rate);
      if (action.stop) {
        onEnd();
        return 0;
      }
      handle = timers.setTimeout(() => {
        handle = null;
        onEnd();
      }, Math.round(action.wait * 1000));
      return action.wait;
    },
    cancel() {
      if (handle !== null) timers.clearTimeout(handle);
      handle = null;
    },
    armed: () => handle !== null,
  };
  return stop;
}

// -- a chapter's takes --------------------------------------------------------------------

// The index of the take playing at `time` in `starts` (ascending start times): the last that
// starts at or before it (a pause belongs to the take after it only once that take starts);
// -1 before the first.
export function indexAt(starts, time) {
  let low = 0;
  let high = starts.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (starts[middle] <= time) {
      found = middle;
      low = middle + 1;
    } else high = middle - 1;
  }
  return found;
}

export const MANUAL_SCROLL_MS = 4000; // the strip follows the sound again this long after

// Whether the list of takes may be scrolled to show the take playing: not while the owner
// scrolls it by hand (their last wheel, touch or key in it less than MANUAL_SCROLL_MS ago).
export function mayFollow(lastManual, now) {
  return !(lastManual > 0 && now - lastManual < MANUAL_SCROLL_MS);
}
