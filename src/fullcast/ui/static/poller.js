// The page's one polling loop, kept apart from the page so that it can be run alone.
//
// There is never more than one timer pending: every way in (the next turn, "try again now",
// the page shown again) goes through run(), which cancels the pending timer first, and the
// only place a timer is armed is arm(), which cancels the previous one too. A turn already
// running is never doubled: the call is dropped and the running turn arms the next one.
//
// createPoller({ turn, onError, isHidden, base, max, timers })
//   turn()                 async: one turn of the loop (fetch, then render)
//   onError(error, delay)  after a failed turn; delay: the wait before the next try (ms);
//                          return "stop" to end the loop (an invalid session key)
//   isHidden()             true while the page is hidden: no timer is armed then
//   timers                 { setTimeout, clearTimeout } (the tests give their own)
//
// soon() (a view opened): a turn now, or as soon as the running one ends (unless it failed: the
// back-off then decides).
//
// restart() (a new session key) during a turn: that turn's outcome belongs to the old key and
// is dropped (a refusal of the old key must not stop the loop); a new turn starts at once.

export function createPoller({ turn, onError, isHidden, base = 2000, max = 30000, timers = globalThis }) {
  let timer = null;
  let delay = base;
  let running = false;
  let stopped = false;
  let again = false; // soon() was called during the running turn
  let generation = 0; // counts restart(): a turn's outcome counts only in its own generation

  function cancel() {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
  }

  function arm(ms) {
    cancel();
    if (!stopped && !isHidden()) timer = timers.setTimeout(run, ms);
  }

  async function run() {
    cancel();
    if (running || stopped || isHidden()) return;
    running = true;
    again = false;
    const mine = generation;
    let failure = null;
    let failed = false;
    try {
      await turn();
    } catch (error) {
      failed = true;
      failure = error;
    } finally {
      running = false;
    }
    if (mine !== generation) return run(); // restarted meanwhile: the old key's outcome
    if (failed) {
      delay = Math.min(delay * 2, max);
      if (onError(failure, delay) === "stop") stopped = true;
    } else {
      delay = base;
      if (again) return run();
    }
    arm(delay);
  }

  return {
    run,
    // "try again now": the back-off starts over
    retry() {
      delay = base;
      return run();
    },
    soon() {
      delay = base;
      again = running;
      return run();
    },
    pause: cancel,
    // a new session key: the loop starts again even after a refusal stopped it
    restart() {
      generation += 1;
      stopped = false;
      delay = base;
      return run();
    },
    stop() {
      stopped = true;
      cancel();
    },
  };
}

// One turn's data (sources: [key, fetch(client, previous, state), { view, flush, first }]): the
// sources of no view, all at once, then those of the view shown (shownView()), all at once as well
// and as soon as the sources marked `first` (the overview, which they read) have answered: a
// slow one holds back no other. drawn(key) is called at each answer, or failure kept for a view:
// the page shows it without waiting for the rest. The turn ends once every answer is in.
// A source of a view left is not asked: its last value is kept, and flush() saves what was
// typed there and not sent yet, before the open view is read. A view opened or left during the
// turn is left to the next one (soon() above).
// A source in `shared` (the overview, the events: every view needs them) must answer, and so
// must the server: a failure of a shared source, no answer at all (status 0) or a refused key
// (401) fails the turn. Any other failure of a view's source (a 404, a 500, no answer in time
// from that route, a fault of the page's own code) is that view's: its last value is kept, the
// error is kept in failures[key] for its view to show, and the other sources are still fetched. A
// source that answers again, or whose view is left, has its failure removed. A fault of
// drawn() fails the turn too, once everything was fetched.
export async function fetchSources(sources, client, state, shared, failures,
  shownView = () => null, drawn = () => {}) {
  const shown = shownView();
  const viewOf = ([, , options]) => options?.view ?? null;
  let lost = null; // why the turn fails: the first failure that is not a view's own
  let fault = null;

  // never rejects: true once the source has answered, or failed for its view only
  async function ask([key, fetch]) {
    try {
      state[key] = await fetch(client, state[key], state);
      delete failures[key];
    } catch (error) {
      const status = error?.status;
      const silent = status === 0 && error?.code !== "timeout"; // the server is gone
      if (shared.has(key) || silent || status === 401) {
        lost ??= error;
        return false;
      }
      failures[key] = error;
    }
    try {
      drawn(key);
    } catch (error) {
      fault ??= error;
    }
    return true;
  }

  const common = sources.filter((source) => viewOf(source) === null)
    .map((source) => ({ first: source[2]?.first === true, answered: ask(source) }));
  const read = await Promise.all(common.filter((one) => one.first).map((one) => one.answered));
  if (read.every(Boolean)) {
    for (const source of sources) {
      const [key, , options] = source;
      if (viewOf(source) === null || viewOf(source) === shown) continue;
      delete failures[key];
      await options.flush?.();
    }
    if (shownView() === shown) {
      await Promise.all(sources.filter((source) => viewOf(source) !== null
        && viewOf(source) === shown).map(ask));
    }
  }
  await Promise.all(common.map((one) => one.answered));
  if (lost !== null || fault !== null) throw lost ?? fault;
}
